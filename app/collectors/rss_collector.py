"""RSS feed collector with exponential backoff retry, timeout handling, and Trafilatura integration."""

import hashlib
import logging
import re
from datetime import UTC, datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import httpx
import trafilatura
from dateutil import parser as date_parser
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.config import settings

logger = logging.getLogger(__name__)

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "msclkid",
    "mc_cid",
    "mc_eid",
}

DEFAULT_USER_AGENT = (
    "MiddleEastNewsBot/1.0 (+https://github.com/middle-east-news-bot; bot@middleeastnews.internal)"
)

DEFAULT_HEADERS = {
    "User-Agent": DEFAULT_USER_AGENT,
    "Accept": "application/rss+xml, application/xml, text/xml, application/atom+xml, text/html;q=0.9, */*;q=0.8",
    "Accept-Encoding": "gzip, deflate",
}

DEFAULT_ARTICLE_HEADERS = {
    "User-Agent": DEFAULT_USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Encoding": "gzip, deflate",
}

DEFAULT_TIMEOUT = httpx.Timeout(15.0, connect=5.0)


class CollectorError(Exception):
    """Base exception for collector operations."""
    pass


class FeedFetchError(CollectorError):
    """Raised when an RSS feed cannot be retrieved after all retries."""
    pass


class ArticleExtractionError(CollectorError):
    """Raised when full-text article extraction fails."""
    pass


def canonicalize_url(url: str) -> str:
    """Normalize URL by stripping tracking parameters, normalizing host case, and resolving known feed redirect paths."""
    if not url:
        return ""
    p = urlsplit(url)
    path = p.path
    # Normalize known feed tracking paths (e.g. UN News /feed/view/en/story/... -> /en/story/...)
    if "news.un.org" in p.netloc.lower() and path.startswith("/feed/view/"):
        path = path.replace("/feed/view/", "/", 1)
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k.lower() not in TRACKING_PARAMS]
    path = path.rstrip("/")
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), path, urlencode(query), ""))


def make_hash(title: str, text: str) -> str:
    """Compute SHA-256 hash of normalized title and text for deduplication."""
    normalized = " ".join((title + " " + text).lower().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def is_retryable_http_error(exc: BaseException) -> bool:
    """Determine whether an HTTP/network exception warrants an exponential backoff retry."""
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        # Retry server errors and rate limits; do not retry 4xx client errors
        return exc.response.status_code in {429, 500, 502, 503, 504}
    return False


@retry(
    retry=retry_if_exception(is_retryable_http_error),
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=1, min=1, max=10),
    before_sleep=before_sleep_log(logger, logging.WARNING),
    reraise=True,
)
async def _http_get_with_retry(
    url: str,
    headers: dict[str, str],
    timeout: httpx.Timeout,
    client: httpx.AsyncClient | None = None,
) -> httpx.Response:
    """Execute HTTP GET with exponential backoff retry on transient failures."""
    if client is not None:
        response = await client.get(url, headers=headers, timeout=timeout, follow_redirects=True)
        response.raise_for_status()
        return response

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as local_client:
        response = await local_client.get(url, headers=headers)
        response.raise_for_status()
        return response


def extract_full_text_from_html(html_content: str, url: str | None = None) -> str | None:
    """Extract main article body from raw HTML using Trafilatura, stripping ads and navigation."""
    if not html_content or not html_content.strip():
        return None
    try:
        extracted = trafilatura.extract(
            html_content,
            url=url,
            include_comments=False,
            include_tables=True,
            no_fallback=False,
            output_format="txt",
        )
        if extracted and extracted.strip():
            return extracted.strip()
    except Exception as exc:
        logger.warning("Trafilatura extraction error for %s: %s", url, exc)
    return None


GOOGLE_NEWS_HOSTS = frozenset({"news.google.com", "www.news.google.com"})
GOOGLE_NEWS_ARTICLE_PATHS = ("/rss/articles/", "/articles/")

TELEGRAM_POST_HOSTS = frozenset({"t.me", "telegram.me"})
_TELEGRAM_CHANNEL_RE = re.compile(r"^[A-Za-z0-9_]+$")
_TELEGRAM_MESSAGE_ID_RE = re.compile(r"^\d+$")


def is_telegram_post_url(url: str) -> bool:
    """Whether a URL points to a single Telegram post (``t.me/<channel>/<id>``).

    Such pages are Telegram's own widget/preview surface: Trafilatura extracts the
    embed markup (script tag + UI labels) instead of the message text, which then
    overwrites the collector's clean text. They are therefore treated like Google
    News redirect stubs -- no HTTP request, no Trafilatura run.
    """
    if not url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme.lower() not in ("http", "https"):
        return False
    if parts.netloc.lower() not in TELEGRAM_POST_HOSTS:
        return False
    path = parts.path.strip("/")
    if not path:
        return False
    segments = path.split("/")
    if len(segments) != 2:
        return False
    channel, message_id = segments
    if not channel or not message_id:
        return False
    if not _TELEGRAM_CHANNEL_RE.match(channel):
        return False
    if not _TELEGRAM_MESSAGE_ID_RE.match(message_id):
        return False
    return True


def is_google_news_wrapper_url(url: str) -> bool:
    """Whether a URL is an obfuscated Google News redirect stub, not the article.

    A Google News RSS entry links to ``https://news.google.com/rss/articles/CBMi...?oc=5``.
    Fetching it returns a JavaScript redirect page with no article text, so the only
    possible outcomes are an empty extraction and a ``discarding data`` warning. The
    publisher's own title and summary from the feed are the usable text.
    """
    if not url:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.netloc.lower() not in GOOGLE_NEWS_HOSTS:
        return False
    path = parts.path.lower()
    return any(path.startswith(prefix) for prefix in GOOGLE_NEWS_ARTICLE_PATHS)


async def fetch_article_full_text(
    url: str,
    client: httpx.AsyncClient | None = None,
    timeout: httpx.Timeout | None = None,
) -> str | None:
    """Fetch article web page and extract clean body text using Trafilatura.

    A Google News RSS link is a redirect stub, not the publisher's page: the request
    only ever returns a JavaScript interstitial, so Trafilatura discards it and the
    worker slot was spent for nothing. Those URLs return ``None`` without any HTTP
    call, and the stored RSS title/summary is analyzed instead.
    """
    if is_google_news_wrapper_url(url):
        logger.debug("Skipping Google News redirect stub; the RSS title/summary is used: %s", url)
        return None
    if is_telegram_post_url(url):
        logger.debug("Skipping Telegram post URL; the collector text is used: %s", url)
        return None
    req_timeout = timeout or DEFAULT_TIMEOUT
    try:
        response = await _http_get_with_retry(
            url=url,
            headers=DEFAULT_ARTICLE_HEADERS,
            timeout=req_timeout,
            client=client,
        )
        return extract_full_text_from_html(response.text, url=url)
    except Exception as exc:
        logger.warning("Failed to fetch/extract article body for %s: %s", url, exc)
        return None


async def fetch_feed(
    feed_url: str,
    extract_full_text: bool | None = None,
    min_summary_length: int | None = None,
    client: httpx.AsyncClient | None = None,
    timeout: httpx.Timeout | None = None,
) -> list[dict]:
    """Fetch and parse an RSS feed with retry, timeout, error isolation, and Trafilatura full-text extraction.

    Returns a list of article dicts with keys:
    - title: str
    - url: str
    - canonical_url: str
    - published_at: datetime | None (UTC)
    - text: str (extracted body or summary)
    - text_source: str ('full_body' or 'rss_summary')
    - content_hash: str (SHA-256)
    """
    req_timeout = timeout or DEFAULT_TIMEOUT
    should_extract_full = (
        extract_full_text if extract_full_text is not None else settings.require_full_text_for_ai
    )
    threshold_len = (
        min_summary_length if min_summary_length is not None else settings.min_summary_len_for_full_text
    )
    logger.info(
        "Fetching RSS feed from %s (require_full_text=%s, min_summary_len=%d)",
        feed_url,
        should_extract_full,
        threshold_len,
    )

    try:
        response = await _http_get_with_retry(
            url=feed_url,
            headers=DEFAULT_HEADERS,
            timeout=req_timeout,
            client=client,
        )
    except Exception as exc:
        msg = f"Failed to fetch RSS feed {feed_url} after retries: {exc}"
        logger.error(msg)
        raise FeedFetchError(msg) from exc

    parsed = feedparser.parse(response.text)
    if parsed.bozo:
        logger.warning(
            "Feedparser reported bozo exception for %s: %s",
            feed_url,
            getattr(parsed, "bozo_exception", "Unknown XML parse warning"),
        )

    results: list[dict] = []
    missing_pubdate_count = 0
    for entry in parsed.entries:
        raw_url = entry.get("link")
        title = entry.get("title", "").strip()
        if not raw_url or not title:
            continue

        canonical = canonicalize_url(raw_url)

        # Parse publication date to UTC timezone
        published = None
        raw_date = entry.get("published") or entry.get("updated")
        if raw_date:
            try:
                published = date_parser.parse(raw_date)
                if published and not published.tzinfo:
                    published = published.replace(tzinfo=UTC)
                elif published and published.tzinfo:
                    published = published.astimezone(UTC)
            except Exception:
                published = None

        if not published and hasattr(entry, "published_parsed") and entry.published_parsed:
            try:
                published = datetime(*entry.published_parsed[:6], tzinfo=UTC)
            except Exception:
                published = None

        if published is None:
            missing_pubdate_count += 1

        summary = (entry.get("summary") or entry.get("description") or "").strip()
        article_text = summary
        text_source = "rss_summary"
        # Phase 14: "text_source == rss_summary" covers three very different cases — a
        # feed with no body, a Google News stub that cannot be fetched, and a failed
        # extraction. They used to be indistinguishable, so omission caused by a failed
        # extraction could never be told apart from a genuinely short item. This record
        # is additive: ``text_source`` keeps its two existing values.
        extraction: dict[str, object] = {
            "attempted": False,
            "extracted_chars": 0,
            "kept": "rss_summary",
            "reason": "not_attempted",
        }

        # Fallback to Trafilatura full-text extraction if requested or summary is too short (< threshold_len)
        target_url = canonical or raw_url
        if is_google_news_wrapper_url(target_url):
            # No request: Google News answers with a JS redirect stub that Trafilatura
            # always discards. The feed's own title/summary is the usable text here.
            extraction["reason"] = "google_news_wrapper"
        elif should_extract_full or (len(summary) < threshold_len and bool(target_url)):
            extraction["attempted"] = True
            full_text = await fetch_article_full_text(target_url, client=client, timeout=req_timeout)
            len_summary = len(summary)
            len_extracted = len(full_text) if full_text else 0
            logger.info(
                "Trafilatura triggered: url=%s, rss_summary_len=%d, extracted_len=%d",
                target_url,
                len_summary,
                len_extracted,
            )
            extraction["extracted_chars"] = len_extracted
            if full_text and len(full_text) > len_summary:
                article_text = full_text
                text_source = "full_body"
                extraction["kept"] = "full_body"
                extraction["reason"] = "full_body"
            else:
                extraction["reason"] = (
                    "empty_extraction" if not full_text else "extraction_shorter_than_summary"
                )

        content_hash = make_hash(title, article_text)

        results.append({
            "title": title,
            "url": raw_url,
            "canonical_url": canonical,
            "published_at": published,
            "text": article_text,
            "text_source": text_source,
            "extraction": extraction,
            "content_hash": content_hash,
        })

    if missing_pubdate_count > 0:
        logger.warning(
            "pubDate missing for %d entries from %s (published_at will remain NULL)",
            missing_pubdate_count,
            feed_url,
        )

    logger.info("Successfully fetched %d entries from %s", len(results), feed_url)
    return results
