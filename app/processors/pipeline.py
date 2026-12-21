import asyncio
import html
import logging
import os
import re
import socket
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from sqlalchemy import and_, case, distinct, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.coverage_check import safe_check_coverage
from app.ai.number_check import safe_check_numbers
from app.ai.persian_lint import (
    detect_arabic_residue,
    detect_latin_leakage,
    empty_arabic_residue,
    lint_persian_output,
)
from app.ai.provider import BaseAIProvider, get_ai_provider, is_retryable_ai_error
from app.ai.summarizer import (
    MODEL_BODY_CHAR_LIMIT,
    PROMPT_VERSION,
    NewsAnalysis,
    analyze_article,
    analyze_perspectives,
)
from app.collectors.rss_collector import fetch_article_full_text, fetch_feed, is_telegram_post_url
from app.collectors.telegram_collector import collect_telegram_posts
from app.config import IMMEDIATE_PUBLISH_DELAY_CAP_SECONDS, settings
from app.database.connection import SessionLocal
from app.database.models import Article, ArticleEvent, Event, JobLog, Source, Summary
from app.editorial.content_quality import classify_content_quality
from app.editorial.glossary import canonicalize_approved_names
from app.editorial.liveblog import is_live_digest
from app.editorial.newsworthiness import non_political_story_reason
from app.editorial.perspectives import check_perspectives_gate, load_orientations, orientation_for
from app.editorial.prefilter import prefilter_analysis
from app.editorial.regions import (
    has_middle_east_nexus,
    is_primary_actor,
    is_regional_only_story,
)
from app.editorial.topics import REGIONAL_TOPIC, match_topics
from app.processors.event_matcher import EventMatcher
from app.telegram.publisher import (
    ImmediateAnalysis,
    publish_flag_alert,
    publish_immediate_analysis,
)

logger = logging.getLogger(__name__)

# Set when a batch stopped early because every AI call was failing transiently.
_circuit_breaker_tripped = False

# Monotonic timestamp of the last immediate Telegram message, used to pace sends.
_last_immediate_publish_at = 0.0

# A commit slower than this is logged. A normal commit is milliseconds, so anything
# above the threshold is a lock wait or a stalled connection that would otherwise be
# invisible (run #247: 265 seconds of silence between two log lines).
SLOW_COMMIT_WARNING_SECONDS = 5.0


async def _count_event_sources(session: AsyncSession, event_id: int) -> int:
    """Count the distinct sources backing an event (two independent sources = confirmed)."""
    stmt = (
        select(func.count(distinct(Article.source_id)))
        .select_from(ArticleEvent)
        .join(Article, Article.id == ArticleEvent.article_id)
        .where(ArticleEvent.event_id == event_id)
    )
    count = await session.scalar(stmt)
    return count if isinstance(count, int) else 1


def resolve_verification_status(model_status: str, source_count: int) -> str:
    """Derive the published verification label from real corroboration.

    A single source can never be presented as confirmed, regardless of how
    confident the model was; two or more independent sources allow the model's
    own ``confirmed``/``partially_confirmed`` verdict to stand.
    """
    if model_status in {"disputed", "false"}:
        return model_status
    if source_count >= 2:
        if model_status in {"confirmed", "partially_confirmed"}:
            return model_status
        return "partially_confirmed"
    return "unconfirmed"


def _suppress_irrelevant_summary(result: NewsAnalysis, payload_dict: dict) -> None:
    """C-4: an irrelevant verdict must not leave a publishable summary behind.

    The model answers ``is_relevant: false`` with an ordinary summary of the story it
    has just ruled out of scope. A rejected article creates no Summary row, but a topic
    match can still carry its text through the publishing path, so the field is cleared
    where the verdict is known rather than relying on every downstream gate to re-check
    the flag. Only the character count stays in the payload: the audit trail needs to
    show that text was suppressed, not reproduce it.

    The injection branch keeps its text. It is quarantined (status
    ``flagged_for_review``, event status ``flagged``) and never publishes, and stripping
    it would remove the evidence a human reviewer opens the article to read.
    """
    if result.is_relevant or result.is_injection_attempt:
        return
    suppressed = (result.summary_fa or "").strip()
    payload_dict["irrelevant_summary"] = {
        "suppressed": True,
        "chars": len(suppressed),
    }
    result.summary_fa = ""
    payload_dict["summary_fa"] = ""


# P4 (F4 + F5): one status vocabulary, shared by the decision and the branches below.
FINAL_STATUS_FLAGGED = "flagged_for_review"
FINAL_STATUS_REJECTED = "rejected"
FINAL_STATUS_BLOCKED = "arabic_residue_blocked"
FINAL_STATUS_LATIN_LEAKAGE = "latin_leakage_blocked"
FINAL_STATUS_PUBLISH = "publish"

DECISION_INJECTION = "injection_detected"
DECISION_EDITORIAL_EXCLUSION = "editorial_exclusion"
DECISION_NO_NEXUS = "no_middle_east_nexus"
DECISION_PASSING_MENTION = "passing_mention"
DECISION_IRRELEVANT = "irrelevant_verdict"
DECISION_NUMBER_MISMATCH = "number_mismatch"
DECISION_ARABIC_RESIDUE = "arabic_residue"
DECISION_LATIN_LEAKAGE = "latin_leakage"
DECISION_PUBLISH = "publishable"


@dataclass(frozen=True)
class FinalStatus:
    """The single status decision for one article, with the reason that produced it."""

    status: str
    reason: str


def decide_final_status(
    *,
    is_injection_attempt: bool,
    editorial_exclusion: str | None,
    matched_topics: list[Any],
    is_relevant: bool,
    has_nexus: bool,
    primary_actor: bool,
    number_blocking: bool,
    number_check_mode: str,
    residue_blocking: bool,
    latin_leakage_blocking: bool = False,
) -> FinalStatus:
    """Decide the one final status, in the approved order (document 11 §P4.2).

    Rank 1 is security, rank 2 the editorial verdict, rank 3 number grounding, rank 4
    the residue gate. The order is a product decision, not the historical order of an
    ``elif`` chain: a story we would not publish must be rejected, never parked as a
    translation defect, because that hid the real reason and inflated the leak metric.

    Every input above is already computed by the caller before this runs, so moving a
    signal earlier or later changes where the call sits, never what it decides.
    """
    if is_injection_attempt:
        return FinalStatus(FINAL_STATUS_FLAGGED, DECISION_INJECTION)
    if editorial_exclusion:
        return FinalStatus(FINAL_STATUS_REJECTED, DECISION_EDITORIAL_EXCLUSION)
    if not matched_topics and (not is_relevant or not has_nexus):
        return FinalStatus(
            FINAL_STATUS_REJECTED,
            DECISION_IRRELEVANT if not is_relevant else DECISION_NO_NEXUS,
        )
    if not matched_topics and not primary_actor:
        return FinalStatus(FINAL_STATUS_REJECTED, DECISION_PASSING_MENTION)
    if not is_relevant:
        return FinalStatus(FINAL_STATUS_REJECTED, DECISION_IRRELEVANT)
    if number_check_mode == "flag" and number_blocking:
        return FinalStatus(FINAL_STATUS_FLAGGED, DECISION_NUMBER_MISMATCH)
    if residue_blocking:
        return FinalStatus(FINAL_STATUS_BLOCKED, DECISION_ARABIC_RESIDUE)
    if latin_leakage_blocking:
        return FinalStatus(FINAL_STATUS_LATIN_LEAKAGE, DECISION_LATIN_LEAKAGE)
    return FinalStatus(FINAL_STATUS_PUBLISH, DECISION_PUBLISH)


YEMEN_TOPIC_KEY = "ye"

# The Yemen war has three sides the reader named explicitly; when one of them has no
# excerpt, the silence line must still name it in those words rather than a generic label.
YEMEN_REQUIRED_SIDES: dict[str, str] = {
    "houthi": "انصارالله (حوثی)",
    "saudi": "رسانه‌های رسمی عربستان (سعودی)",
    "yemen_gov": "دولت یمن (یمن گو)",
}


async def _refresh_event_perspectives(
    session: AsyncSession,
    event_id: int,
    event_title: str,
    provider: BaseAIProvider,
    topic_key: str | None = None,
    topic_fa: str | None = None,
) -> bool:
    """Rebuild the narrative matrix of an event after a new editorial camp joined it.

    One call per event, and only when the event is covered by at least two camps: a
    single-camp story has nothing to compare, so spending a model call on it would
    add cost without adding information. The matrix is skipped when the stored one
    already covers every camp, which keeps repeated merges idempotent.
    """
    if not settings.perspectives_enabled:
        return False

    try:
        rows = (
            await session.execute(
                select(
                    Article.id,
                    Article.title,
                    Article.original_text,
                    Source.name,
                    Article.ai_payload,
                    Article.canonical_url,
                    Article.original_url,
                )
                .join(ArticleEvent, ArticleEvent.article_id == Article.id)
                .join(Source, Source.id == Article.source_id)
                .where(ArticleEvent.event_id == event_id)
                .order_by(ArticleEvent.confidence.desc().nullslast(), Article.collected_at.asc())
            )
        ).all()
    except Exception:
        logger.exception("Could not load the coverage of event #%d for a perspective matrix.", event_id)
        return False

    # One excerpt per camp is enough to show the difference and keeps the prompt small.
    chosen: dict[str, dict[str, Any]] = {}
    for row in rows:
        if len(row) < 4:
            continue
        _article_id, title, text, source_name = row[:4]
        payload = row[4] if len(row) > 4 and isinstance(row[4], dict) else {}
        can_u = row[5] if len(row) > 5 else None
        orig_u = row[6] if len(row) > 6 else None

        if payload.get("is_live_digest") or is_live_digest(can_u or orig_u, title):
            continue
        if not source_name:
            continue
        orientation = orientation_for(source_name)
        if orientation.key in chosen or len(chosen) >= settings.max_perspective_articles:
            continue
        excerpt = (f"{title}\n{text or ''}").strip()[: settings.perspective_excerpt_chars]
        chosen[orientation.key] = {
            "source_name": source_name,
            "orientation": orientation.label_fa,
            "text": excerpt,
            "actors": payload.get("actors") or [],
            "location": payload.get("location") or "",
        }

    logger.info(
        "Event #%d coverage before the matrix: %d linked article(s), camps=%s.",
        event_id,
        len(rows),
        sorted(chosen),
    )
    if len(chosen) < 2:
        logger.info(
            "Event #%d stays without a perspective matrix: one editorial camp only (%s).",
            event_id,
            sorted(chosen),
        )
        return False

    # Phase Y-13: Perspectives Gate — Require shared non-country actors/locations
    has_any_actor_data = any(bool(art.get("actors") or art.get("location")) for art in chosen.values())
    passed_gate, shared_entities = check_perspectives_gate(
        list(chosen.values()),
        min_shared_actors=settings.perspective_min_shared_actors,
    )
    if not passed_gate:
        reason = "insufficient_data" if not has_any_actor_data else "disjoint_entities"
        logger.info(
            "Event #%d rejected by perspective gate (reason=%s): camps %s share no non-country actor or city.",
            event_id,
            reason,
            sorted(chosen),
        )
        return False

    summary = None
    try:
        res = await session.scalars(select(Summary).where(Summary.event_id == event_id))
        if hasattr(res, "first"):
            summary = res.first()
        elif hasattr(res, "all"):
            items = res.all()
            summary = items[0] if items else None
    except Exception:
        logger.exception("Could not load summary for event #%d for perspectives.", event_id)
        return False

    if summary is None:
        return False

    details = dict(summary.details_fa or {})
    # Phase Y-13: Live digests never receive a perspective matrix
    if details.get("is_live_digest") or details.get("article_kind") == "live_digest":
        logger.info("Event #%d is a live digest; skipping perspective matrix.", event_id)
        return False

    covered = sorted(chosen)
    if sorted(details.get("perspectives_orientations") or []) == covered and details.get("perspectives"):
        return False

    # Persist pending event/summary changes before the network call so the session
    # is not left "idle in transaction" while the model is generating.
    await session.commit()

    try:
        result = await analyze_perspectives(
            event_title=event_title,
            articles=list(chosen.values()),
            provider=provider,
            max_items=settings.max_perspective_articles,
            topic_fa=topic_fa,
        )
    except Exception:
        # The matrix is an enrichment: a model failure must never lose the event itself.
        logger.exception(
            "Perspective comparison failed for event #%d; the summary stays without a matrix.",
            event_id,
        )
        return False

    if not result.perspectives:
        logger.warning(
            "Perspective comparison for event #%d returned no usable claim from %s; "
            "the summary keeps its single voice.",
            event_id,
            covered,
        )
        return False

    # Silence is derived from the data, never guessed by the model: an absent camp has
    # no excerpt to reason about, so the only verifiable statement is that it did not
    # cover this event inside the window.
    absent_pairs: list[tuple[str, str]] = [
        (
            orientation.key,
            f"{orientation.label_fa} ({'، '.join(orientation.sources[:3])})"
            if orientation.sources
            else orientation.label_fa,
        )
        for orientation in load_orientations()
        if orientation.key not in chosen
    ]
    if topic_key == YEMEN_TOPIC_KEY:
        # Name the three sides in the reader's own terms instead of their registry labels.
        absent_pairs = [
            (key, text) for key, text in absent_pairs if key not in YEMEN_REQUIRED_SIDES
        ]
        absent_pairs += [
            (key, label)
            for key, label in YEMEN_REQUIRED_SIDES.items()
            if key not in chosen
        ]
    # A camp with no excerpt is a fact and comes first; the model's own list follows it.
    # For Yemen the three named sides must never be pushed out of the line by the cap.
    required = [text for key, text in absent_pairs if key in YEMEN_REQUIRED_SIDES]
    others = [text for key, text in absent_pairs if key not in YEMEN_REQUIRED_SIDES]
    limit = settings.max_perspective_articles
    if topic_key == YEMEN_TOPIC_KEY:
        limit = max(limit, len(YEMEN_REQUIRED_SIDES) + 1)
    silent = list(dict.fromkeys([*required, *others, *result.silent_parties_fa]))[:limit]

    details["perspectives"] = [
        {
            **item.model_dump(mode="json"),
            "claim_fa": canonicalize_approved_names(item.claim_fa),
        }
        for item in result.perspectives
    ]
    details["perspectives_orientations"] = covered
    details["disagreement_fa"] = canonicalize_approved_names(result.disagreement_fa)
    details["silent_parties_fa"] = silent
    details["shared_actors"] = sorted(shared_entities)
    summary.details_fa = details
    logger.info(
        "Narrative matrix for event #%d rebuilt from %d camp(s): %d claim(s), disagreement=%s.",
        event_id,
        len(covered),
        len(result.perspectives),
        "yes" if result.disagreement_fa else "no",
    )
    return True


async def _publish_immediate_safely(analysis: ImmediateAnalysis, admin_only: bool = False) -> bool:
    """Send one analysis to Telegram without ever breaking the processing batch.

    Honors the enable flag, the test environment, and the inter-message delay, and
    swallows delivery errors: a Telegram outage must never roll back stored work.
    """
    global _last_immediate_publish_at

    if not settings.immediate_publish_enabled or settings.app_env == "test":
        return False

    pause = min(
        max(0.0, settings.immediate_publish_delay_seconds),
        IMMEDIATE_PUBLISH_DELAY_CAP_SECONDS,
    )
    elapsed = time.monotonic() - _last_immediate_publish_at
    if 0 < elapsed < pause:
        await asyncio.sleep(pause - elapsed)

    try:
        sent = await publish_immediate_analysis(analysis, admin_only=admin_only)
        _last_immediate_publish_at = time.monotonic()
        logger.info(
            "Immediate Telegram publish for '%s' completed (%d message(s)%s).",
            analysis.headline_fa,
            len(sent),
            ", admin-only" if admin_only else "",
        )
        return True
    except Exception:
        _last_immediate_publish_at = time.monotonic()
        logger.exception(
            "Immediate Telegram publish failed for '%s'; the article stays summarized.",
            analysis.headline_fa,
        )
        return False


def article_age_hours(
    published_at: datetime | None,
    collected_at: datetime | None = None,
    now: datetime | None = None,
) -> float:
    """Age of an article in hours, from publication time when it is known (Phase Y-9).

    ``COALESCE(published_at, collected_at)`` is the reference: a stale publication
    date keeps governing even when the row was collected minutes ago (a feed that
    re-serves week-old stories), while a future ``published_at`` (a broken feed
    clock) counts as age 0 instead of a negative age.
    """
    moment = now or datetime.now(UTC)
    reference = published_at or collected_at
    if reference is None:
        return 0.0
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    return max(0.0, (moment - reference).total_seconds() / 3600.0)


def article_reference_at():
    """SQL reference timestamp for freshness: publication time, else collection time."""
    return func.coalesce(Article.published_at, Article.collected_at)


def freshness_cutoff(now: datetime | None = None) -> datetime:
    """The oldest reference timestamp still worth an AI call."""
    return (now or datetime.now(UTC)) - timedelta(hours=settings.article_max_age_hours)


def expire_stale_retry(article: Article, now: datetime | None = None) -> bool:
    """Park a processable article as ``expired`` once it is older than the policy.

    Both groups that enter the queue are covered: ``collected`` may cross the 24h
    limit while its analysis runs, and ``failed`` may stay for the 48h retry window.
    The row is parked before any Event, Summary or publish call, so Daily Report and
    Telegraph never see it (both start from ``ArticleEvent``). ``attempt_count`` keeps
    its value and the stored ``ai_payload`` is kept; it is only annotated with the
    reason. Other statuses are terminal and are left untouched.
    """
    if article.status not in {"collected", "failed"}:
        return False
    age = article_age_hours(article.published_at, article.collected_at, now)
    if age <= settings.article_max_age_hours:
        return False
    history = dict(article.ai_payload or {})
    history["publication_decision"] = "expired_before_publication"
    history["stale_retry"] = {
        "published_at": article.published_at.isoformat() if article.published_at else None,
        "collected_at": article.collected_at.isoformat() if article.collected_at else None,
        "age_hours": round(age, 2),
        "retry_window_hours": settings.failed_retry_window_hours,
    }
    article.ai_payload = history
    article.status = "expired"
    return True


async def expire_stale_collected(
    session: AsyncSession,
    *,
    now: datetime | None = None,
    dry_run: bool = False,
) -> tuple[int, float | None]:
    """Park collected articles past the age limit as ``expired`` (one statement).

    Returns ``(expired_count, oldest_age_hours)``. The write is a single UPDATE of
    ``status`` only, so it is reversible and never loses the article. A dry run only
    measures the queue and writes nothing.

    Y-12: ``oldest_age_h`` now reflects the *oldest* (minimum reference timestamp)
    row across the full ``articles`` table where ``status='collected'``, not the
    newest. ``func.min`` gives us the article furthest back in time; ``func.max``
    would give the most-recently-collected row (age ≈ 0), which is the bug that
    caused the log to show ``oldest_age_h=0.1`` while 36-hour-old rows sat in the DB.
    """
    if now is None:
        moment = await _db_now(session)
    else:
        moment = now
    cutoff = freshness_cutoff(moment)
    reference = article_reference_at()

    # Y-12 fix: MIN of the reference timestamp across the whole collected queue
    # gives the article that has been waiting longest (highest age).
    oldest = await session.scalar(
        select(func.min(reference)).where(Article.status == "collected")
    )
    oldest_age: float | None = None
    if isinstance(oldest, datetime):
        oldest_age = round(article_age_hours(oldest, oldest, moment), 1)

    if dry_run:
        return 0, oldest_age

    result = await session.execute(
        update(Article)
        .where(
            Article.status == "collected",
            reference < cutoff,
            # An article owned by an active processing claim is not stale queue tail:
            # the claiming worker makes the final expiry decision under its fence.
            or_(
                Article.processing_lease_expires_at.is_(None),
                Article.processing_lease_expires_at <= moment,
            ),
        )
        .values(status="expired")
    )
    rowcount = getattr(result, "rowcount", 0)
    return (rowcount if isinstance(rowcount, int) and rowcount > 0 else 0), oldest_age


def build_processing_query(limit: int):
    """Select articles eligible for AI analysis.

    Y-12: Gives failed/retry articles priority over fresh articles to prevent
    Retry Starvation.

    When new articles (``collected``, ``attempt_count=0``) exceed batch capacity,
    a simple ``attempt_count ASC`` sort puts all new articles first and starves
    transiently failed articles (``failed``, ``attempt_count >= 1``) until they
    age out and expire.

    By ordering with ``CASE WHEN status = 'failed' THEN 0 ELSE 1 END ASC``,
    any retryable failed articles are served first before fresh articles fill
    the remainder of the batch, guaranteeing slots for retries.
    Within each group, articles drain newest-first via ``collected_at DESC, id DESC``
    so that a backed-up queue always publishes the freshest stories first instead of
    spending a whole cycle on an old tail. ``id DESC`` breaks ties deterministically
    for articles collected in the same run.

    The two groups have separate freshness windows on purpose. A ``collected``
    article is judged by its publication age (``COALESCE(published_at,
    collected_at)``), because a re-served week-old story is not worth a call. A
    ``failed`` article is judged by ``collected_at`` instead: the failure is ours,
    not the story's, and the publication window can close before the next hourly
    run. Without this, a single transient error near the 24h limit left the row
    ``failed`` forever with unused attempts.
    """
    now = datetime.now(UTC)
    retry_cutoff = now - timedelta(hours=settings.failed_retry_window_hours)
    reference = article_reference_at()
    return (
        select(Article)
        .where(
            or_(
                and_(
                    Article.status == "collected",
                    reference >= freshness_cutoff(now),
                ),
                and_(
                    Article.status == "failed",
                    Article.attempt_count < settings.ai_max_attempts,
                    Article.collected_at >= retry_cutoff,
                ),
            ),
        )
        .order_by(
            case((Article.status == "failed", 0), else_=1).asc(),
            Article.collected_at.desc(),
            Article.id.desc(),
        )
        .limit(limit)
    )


def last_batch_stopped_by_circuit_breaker() -> bool:
    """Whether the most recent processing batch was halted by the circuit breaker."""
    return _circuit_breaker_tripped


async def _db_now(session: AsyncSession) -> datetime:
    """Reference time taken from PostgreSQL, not the Worker's local clock.

    There is deliberately no fallback to the Worker clock: an operational session
    that cannot provide a database timestamp must fail rather than silently use a
    possibly-skewed local clock. Test sessions may expose a ``clock_value``
    attribute to provide a deterministic database time without a round-trip.
    """
    if hasattr(session, "clock_value"):
        value = session.clock_value
    else:
        try:
            result = session.scalar(select(func.clock_timestamp()))
            if asyncio.iscoroutine(result):
                result = await result
        except Exception as exc:
            # Operational path: do NOT fall back to the Worker clock.
            raise RuntimeError("database clock unavailable") from exc
        value = result
    if not isinstance(value, datetime):
        # Fail closed for real sessions: never substitute the Worker clock.
        # Test scaffolding (mock sessions) is identified by its mock marker and
        # keeps a deterministic convenience value; production never reaches here.
        if hasattr(session, "_mock_name"):
            return datetime.now(UTC)
        raise ValueError("database clock unavailable")
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value


@dataclass(slots=True)
class ArticleClaim:
    """Ownership of one Article's current processing attempt."""

    article_id: int
    token: str
    generation: int
    worker_id: str
    lease_expires_at: datetime
    lost: bool = False


def default_worker_id() -> str:
    """Identify this process in processing_worker_id for diagnostics."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


def _claim_lease_seconds(lease_seconds: int | None = None) -> int:
    value = settings.article_claim_lease_seconds if lease_seconds is None else lease_seconds
    return max(1, int(value))


def build_claim_query(limit: int, *, now: datetime | None = None):
    """Select eligible, unclaimed Articles and lock them for a short claim transaction.

    The eligibility and ordering rules mirror ``build_processing_query`` exactly. Only
    rows with no active lease (NULL or expired) are claimable; ``FOR UPDATE SKIP LOCKED``
    lets a competing worker move on to other rows instead of waiting on this lock.
    """
    moment = now or datetime.now(UTC)
    retry_cutoff = moment - timedelta(hours=settings.failed_retry_window_hours)
    reference = article_reference_at()
    return (
        select(Article)
        .where(
            or_(
                and_(
                    Article.status == "collected",
                    reference >= freshness_cutoff(moment),
                ),
                and_(
                    Article.status == "failed",
                    Article.attempt_count < settings.ai_max_attempts,
                    Article.collected_at >= retry_cutoff,
                ),
            ),
            or_(
                Article.processing_lease_expires_at.is_(None),
                Article.processing_lease_expires_at <= moment,
            ),
        )
        .order_by(
            case((Article.status == "failed", 0), else_=1).asc(),
            Article.collected_at.desc(),
            Article.id.desc(),
        )
        .limit(limit)
        .with_for_update(skip_locked=True)
    )


async def claim_processing_articles(
    session: AsyncSession,
    limit: int,
    *,
    worker_id: str | None = None,
    now: datetime | None = None,
    lease_seconds: int | None = None,
) -> list[tuple[Article, ArticleClaim]]:
    """Atomically claim up to ``limit`` articles with a lease and fencing generation.

    The SELECT locks candidate rows with ``FOR UPDATE SKIP LOCKED`` and commits the
    claim fields immediately, before any model or network work starts. Claiming does
    not increment ``attempt_count``; that remains the count of processing attempts.
    """
    lease_seconds_value = _claim_lease_seconds(lease_seconds)
    operational = now is None
    if operational:
        moment = await _db_now(session)
    else:
        moment = now
    expiry = moment + timedelta(seconds=lease_seconds_value)
    res = await session.scalars(build_claim_query(limit, now=moment))
    rows = res.all() if hasattr(res, "all") else list(res)
    if asyncio.iscoroutine(rows):
        rows = await rows
    articles = list(rows)
    if not articles:
        return []

    owner = worker_id or default_worker_id()
    claimed: list[tuple[Article, ArticleClaim]] = []
    for article in articles:
        token = uuid.uuid4().hex
        generation = int(getattr(article, "processing_generation", 0) or 0) + 1
        article.processing_claim_token = token
        article.processing_generation = generation
        article.processing_worker_id = owner
        if operational:
            # Compute lease boundaries in PostgreSQL, not from a possibly stale moment.
            article.processing_claimed_at = func.clock_timestamp()
            article.processing_lease_expires_at = func.clock_timestamp() + timedelta(
                seconds=lease_seconds_value
            )
        else:
            article.processing_claimed_at = moment
            article.processing_lease_expires_at = expiry
        claimed.append(
            (
                article,
                ArticleClaim(
                    article_id=article.id,
                    token=token,
                    generation=generation,
                    worker_id=owner,
                    lease_expires_at=expiry,
                ),
            )
        )
    await session.commit()
    return claimed


async def renew_article_claim(
    session: AsyncSession,
    article_id: int,
    token: str,
    generation: int,
    *,
    now: datetime | None = None,
    lease_seconds: int | None = None,
) -> bool:
    """Extend a live claim only if the exact token/generation still owns it.

    An already expired claim is not revived: another worker may take it over as soon as
    the lease ends, so renewal must fail once the lease is no longer valid.

    In production (``now is None``) the lease validity and the new expiry are evaluated
    by PostgreSQL at statement execution time, so a row-lock wait cannot revive an
    expired lease. Tests may inject ``now`` for deterministic arithmetic.
    """
    lease = _claim_lease_seconds(lease_seconds)
    if now is None:
        # Acquire the row lock first so the expiry check below runs after any lock wait.
        await session.execute(
            select(Article.id)
            .where(Article.id == article_id)
            .with_for_update()
        )
        stmt = (
            update(Article)
            .where(
                Article.id == article_id,
                Article.processing_claim_token == token,
                Article.processing_generation == generation,
                Article.processing_lease_expires_at.is_not(None),
                Article.processing_lease_expires_at > func.clock_timestamp(),
            )
            .values(processing_lease_expires_at=func.clock_timestamp() + timedelta(seconds=lease))
            .returning(Article.id)
            .execution_options(synchronize_session=False)
        )
    else:
        moment = now
        new_expiry = moment + timedelta(seconds=lease)
        stmt = (
            update(Article)
            .where(
                Article.id == article_id,
                Article.processing_claim_token == token,
                Article.processing_generation == generation,
                Article.processing_lease_expires_at.is_not(None),
                Article.processing_lease_expires_at > moment,
            )
            .values(processing_lease_expires_at=new_expiry)
            .returning(Article.id)
            .execution_options(synchronize_session=False)
        )
    result = await session.execute(stmt)
    rows = result.all() if hasattr(result, "all") else list(result)
    if asyncio.iscoroutine(rows):
        rows = await rows
    return bool(rows)


async def verify_and_lock_claim(
    session: AsyncSession,
    article: Article,
    claim: ArticleClaim,
    *,
    now: datetime | None = None,
) -> bool:
    """Lock the Article row only while the exact claim is still valid.

    The statement both verifies token, generation and unexpired lease and takes the row
    lock held through finalization commit, so a takeover cannot happen between the check
    and the Article/Event/Summary writes.

    In production (``now is None``) the lease is checked against PostgreSQL time at
    statement execution, so a stale worker cannot pass after its lease expired.
    """
    if now is None:
        await session.execute(
            select(Article.id)
            .where(Article.id == claim.article_id)
            .with_for_update()
        )
        lease_condition = Article.processing_lease_expires_at > func.clock_timestamp()
    else:
        lease_condition = Article.processing_lease_expires_at > now
    stmt = (
        update(Article)
        .where(
            Article.id == claim.article_id,
            Article.processing_claim_token == claim.token,
            Article.processing_generation == claim.generation,
            Article.processing_lease_expires_at.is_not(None),
            lease_condition,
        )
        .values(processing_lease_expires_at=Article.processing_lease_expires_at)
        .returning(Article.id)
        .execution_options(synchronize_session=False)
    )
    result = await session.execute(stmt)
    rows = result.all() if hasattr(result, "all") else list(result)
    if asyncio.iscoroutine(rows):
        rows = await rows
    return bool(rows)


def release_claim_fields(article: Article) -> None:
    """Clear ownership columns on the ORM row; generation is kept as fence history."""
    article.processing_claim_token = None
    article.processing_claimed_at = None
    article.processing_lease_expires_at = None
    article.processing_worker_id = None


class _ClaimLeaseKeeper:
    """Lightweight heartbeat that renews active claims on a separate session."""

    def __init__(self, claims: list[ArticleClaim], *, session_factory, lease_seconds: int) -> None:
        self._claims = {claim.token: claim for claim in claims}
        self._session_factory = session_factory
        self._lease_seconds = max(1, int(lease_seconds))
        self._stop = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    def discard(self, claim: ArticleClaim) -> None:
        self._claims.pop(claim.token, None)

    def is_active(self, claim: ArticleClaim) -> bool:
        return claim.token in self._claims and not claim.lost

    def active_claims(self) -> list[ArticleClaim]:
        return [claim for claim in self._claims.values() if not claim.lost]

    def start(self) -> None:
        if self._claims and self._task is None:
            self._task = asyncio.create_task(self._run(), name="article-claim-heartbeat")

    async def _run(self) -> None:
        interval = max(1.0, self._lease_seconds / 3)
        while True:
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=interval)
                return
            except TimeoutError:
                pass
            await self._renew_once()

    async def _renew_once(self) -> None:
        active = self.active_claims()
        if not active:
            return
        try:
            async with self._session_factory() as hb_session:
                for claim in active:
                    renewed = await renew_article_claim(
                        hb_session,
                        claim.article_id,
                        claim.token,
                        claim.generation,
                        lease_seconds=self._lease_seconds,
                    )
                    if not renewed:
                        claim.lost = True
                        self.discard(claim)
                        logger.warning(
                            "Lost article processing claim for article ID %d (token=%s, generation=%d); "
                            "the stale worker will not finalize.",
                            claim.article_id,
                            claim.token[:8],
                            claim.generation,
                        )
                await hb_session.commit()
        except Exception:
            logger.warning(
                "Article claim lease renewal failed; leases will expire unless the next heartbeat succeeds.",
                exc_info=True,
            )

    async def stop(self) -> None:
        task = self._task
        if task is None:
            return
        self._task = None
        self._stop.set()
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


async def is_duplicate_article(
    session: AsyncSession,
    canonical_url: str,
    content_hash: str,
) -> bool:
    """Check if an article already exists in the database by canonical_url OR content_hash.

    Implements Phase 3 deduplication (ISS-004 Part B).
    """
    stmt = (
        select(Article.id)
        .where(
            or_(
                Article.canonical_url == canonical_url,
                Article.content_hash == content_hash,
            )
        )
        .limit(1)
    )
    existing_id = await session.scalar(stmt)
    return existing_id is not None


async def _hydrate_article_body(article: Article) -> None:
    """Extract the full article body for an article that is about to be analyzed.

    Ingestion stores RSS metadata only, so full-text extraction happens here, once
    per article that actually reaches the AI queue instead of once per feed entry.
    A failed extraction is not fatal: the stored RSS summary is analyzed instead.

    The fetch is capped by ``article_body_fetch_timeout_seconds`` (6s by default) so a
    slow or hanging publisher cannot occupy a worker slot for the retry chain of the
    HTTP client; on timeout the article falls back to its stored RSS summary.
    """
    if article.text_source == "full_body" or not settings.require_full_text_for_ai:
        return
    target_url = article.canonical_url or article.original_url
    if not target_url:
        return
    if is_telegram_post_url(target_url):
        logger.debug("Skipping hydration for Telegram post URL; collector text is used: %s", target_url)
        return
    try:
        full_text = await asyncio.wait_for(
            fetch_article_full_text(target_url),
            timeout=settings.article_body_fetch_timeout_seconds,
        )
    except TimeoutError:
        logger.warning(
            "Full-text extraction for article ID %s exceeded %.1fs; analyzing the RSS summary instead.",
            article.id,
            settings.article_body_fetch_timeout_seconds,
        )
        return
    if full_text and len(full_text) > len(article.original_text or ""):
        article.original_text = full_text
        article.text_source = "full_body"
        logger.info("Extracted full body for article ID %s (%d chars).", article.id, len(full_text))


def should_flag_title_only(mode: str | None, original_text: str | None) -> bool:
    """Whether a body-less item must be parked instead of summarised (Phase 15 policy A).

    A summary cannot be faithful to a body that does not exist: with only a headline the
    model must invent the substance. ``title_only_mode = "flag"`` therefore parks the
    item before any model call, and the default ``"publish"`` preserves the old
    behaviour so the change is reversible through configuration alone.
    """
    if (mode or "publish").strip().lower() != "flag":
        return False
    return not (original_text or "").strip()


_WIDGET_UI_LABELS = frozenset(
    {"download", "context", "embed", "view in channel", "copy"}
)


def _is_widget_only(text: str | None) -> bool:
    """Whether *text* consists only of Telegram widget markup and UI labels.

    This is a detection-only helper: it never mutates *text*. It returns True only
    when, after stripping script tags, HTML tags and the known Telegram widget UI
    labels, no meaningful prose remains. Any real prose (including short news or
    suspicious natural-language text) makes it return False.
    """
    if not (text or "").strip():
        return False
    # Remove <script>...</script> blocks (the widget loader) entirely.
    cleaned = re.sub(
        r"<script\b[^>]*>.*?</script>", "", text, flags=re.IGNORECASE | re.DOTALL
    )
    # Remove any remaining HTML tags.
    cleaned = re.sub(r"<[^>]+>", "", cleaned)
    cleaned = html.unescape(cleaned)
    # Drop lines that are exactly a known widget UI label.
    meaningful = []
    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower() in _WIDGET_UI_LABELS:
            continue
        meaningful.append(stripped)
    # Widget-only means prose is empty but the original had (markup/label) content.
    return len(meaningful) == 0


@dataclass(frozen=True, slots=True)
class _ArticleAnalysisInput:
    """Immutable values copied from the ORM row before a worker is scheduled."""

    article_id: int
    source_id: int
    title: str
    original_text: str | None
    text_source: str
    canonical_url: str | None
    original_url: str | None


@dataclass(slots=True)
class _AnalysisAttempt:
    """Network result; ORM mutations are applied later by the serial consumer."""

    article: Article
    source_name: str
    hydrated_text: str | None = None
    hydrated_text_source: str | None = None
    prefilter: dict[str, object] | None = None
    result: NewsAnalysis | None = None
    error: Exception | None = None
    transient: bool = False
    skipped_title_only: bool = False
    skipped_widget_only: bool = False


class _ConcurrentAnalysis:
    """Hydrate and analyze articles concurrently, hand the results over in queue order.

    The slow half of a batch is network wait (full-text fetch plus one model call per
    article), so up to ``ai_processing_concurrency`` (4) tasks run it in parallel.

    The database half is deliberately *not* concurrent: an ``AsyncSession`` must never
    be used by two tasks at once, and the editorial rules are order-dependent (an
    article's event matching sees the events created by the articles before it). Every
    database step therefore stays in the caller's single loop, which receives one
    finished attempt per iteration, in the same order the queue returned them.

    The circuit breaker keeps its exact meaning: the pool may only hold
    ``ai_max_consecutive_failures - transient_failures`` requests, so a batch that
    trips after N consecutive failures has spent exactly N model calls and the rest of
    the queue is never touched.

    A finished slot is refilled immediately, from the task's own completion callback
    rather than from the consumer. Awaiting the head of the queue used to be enough to
    keep the pool full only while every article took the same time: one slow article
    (a full-text fetch that hits its ceiling, or a model call that runs into its
    timeout) left the other slots idle for its whole duration, which in production
    produced 200-second stretches with no model call at all. Dispatch and consumption
    are therefore decoupled: requests keep flowing while the serial half (event
    matching, a perspective matrix, an immediate Telegram send) is busy.
    """

    def __init__(
        self,
        articles: list[Article],
        provider: BaseAIProvider,
        sources_map: dict[int, str],
    ) -> None:
        self._articles = articles
        self._provider = provider
        self._sources_map = sources_map
        self._concurrency = max(1, settings.ai_processing_concurrency)
        self._failure_budget = max(1, settings.ai_max_consecutive_failures)
        self._semaphore = asyncio.Semaphore(self._concurrency)
        self._tasks: dict[int, asyncio.Task[_AnalysisAttempt]] = {}
        self._running: set[asyncio.Task[_AnalysisAttempt]] = set()
        self._transient_failures = 0
        self._next_index = 0
        self._consume_index = 0
        self._accepting = True

    @staticmethod
    def _snapshot_article(article: Article) -> _ArticleAnalysisInput:
        """Copy every ORM value a worker needs before it can yield control."""
        return _ArticleAnalysisInput(
            article_id=article.id,
            source_id=article.source_id,
            title=article.title or "",
            original_text=article.original_text,
            text_source=getattr(article, "text_source", None) or "rss_summary",
            canonical_url=getattr(article, "canonical_url", None),
            original_url=getattr(article, "original_url", None),
        )

    async def _attempt(
        self,
        article: Article,
        analysis_input: _ArticleAnalysisInput | None = None,
    ) -> _AnalysisAttempt:
        # Workers only receive a detached value snapshot. In particular, hydration
        # mutates this namespace, never the SQLAlchemy instance attached to AsyncSession.
        snapshot = analysis_input or self._snapshot_article(article)
        hydration_target = SimpleNamespace(
            id=snapshot.article_id,
            text_source=snapshot.text_source,
            canonical_url=snapshot.canonical_url,
            original_url=snapshot.original_url,
            original_text=snapshot.original_text,
        )
        attempt = _AnalysisAttempt(
            article=article,
            source_name=self._sources_map.get(snapshot.source_id, "Unknown Source"),
        )
        async with self._semaphore:
            try:
                await _hydrate_article_body(hydration_target)
                # Only return fields that hydration actually changed. In particular,
                # preserve a database NULL when extraction fails or returns no longer
                # text; the previous implementation left that value untouched.
                if hydration_target.original_text != snapshot.original_text:
                    attempt.hydrated_text = hydration_target.original_text
                if hydration_target.text_source != snapshot.text_source:
                    attempt.hydrated_text_source = hydration_target.text_source
                # Telegram widget gate (defense in depth): a Telegram post whose body is
                # only widget markup + UI labels has no meaningful text to analyse.
                _target_url = snapshot.canonical_url or snapshot.original_url
                if is_telegram_post_url(_target_url) and _is_widget_only(hydration_target.original_text):
                    attempt.skipped_widget_only = True
                    logger.warning(
                        "Article ID %d has no meaningful text (Telegram widget only); "
                        "rejecting it without a model call.",
                        snapshot.article_id,
                    )
                    return attempt
                # Phase 15 (policy A): no body means no faithful summary is possible, so
                # the item is parked before the model is paid for. Full-text hydration
                # runs first, so an item whose body was just recovered is analysed normally.
                if should_flag_title_only(settings.title_only_mode, hydration_target.original_text):
                    attempt.skipped_title_only = True
                    logger.warning(
                        "Article ID %d has no source body (title only); parking it for review "
                        "without a model call (title_only_mode=flag).",
                        snapshot.article_id,
                    )
                    return attempt
                # Phase Y-11: cheap, log-only relevance check over exactly the text the
                # model is about to see. It never rejects, changes a status or calls the model.
                attempt.prefilter = prefilter_analysis(
                    snapshot.title, (hydration_target.original_text or "")[:MODEL_BODY_CHAR_LIMIT]
                )
                attempt.result = await analyze_article(
                    title=snapshot.title,
                    body=hydration_target.original_text or "",
                    source_name=attempt.source_name,
                    provider=self._provider,
                    article_id=snapshot.article_id,
                    source_id=snapshot.source_id,
                )
            except Exception as exc:  # noqa: BLE001 - the caller owns status handling
                attempt.error = exc
                attempt.transient = is_retryable_ai_error(exc)
        return attempt

    def _slot_budget(self) -> int:
        """Requests that may be in flight right now, after the breaker's spending.

        ``max(0, ...)`` matters: once the budget is spent, a negative headroom must mean
        "dispatch nothing", never "dispatch while count < negative" (which would be
        false and hide the trip).
        """
        return max(0, min(self._concurrency, self._failure_budget - self._transient_failures))

    def _dispatch(self) -> None:
        """Fill every free slot from the queue, within the breaker's budget."""
        limit = self._slot_budget()
        while (
            self._accepting
            and self._next_index < len(self._articles)
            and len(self._running) < limit
        ):
            index = self._next_index
            article = self._articles[index]
            snapshot = self._snapshot_article(article)
            task = asyncio.create_task(self._attempt(article, snapshot))
            self._tasks[index] = task
            self._running.add(task)
            task.add_done_callback(self._on_attempt_done)
            self._next_index += 1

    def _on_attempt_done(self, task: asyncio.Task[_AnalysisAttempt]) -> None:
        """Release the slot and immediately start the next article in the queue."""
        self._running.discard(task)
        if not task.cancelled():
            try:
                attempt = task.result()
            except Exception:  # noqa: BLE001 - _attempt already contains its own errors
                attempt = None
            if attempt is not None:
                if attempt.error is None:
                    # One success clears the run of transient failures, exactly like the
                    # serial half's ``consecutive_failures = 0``.
                    self._transient_failures = 0
                elif attempt.transient:
                    self._transient_failures += 1
        self._dispatch()

    async def next_attempt(self) -> _AnalysisAttempt | None:
        """Await the next queued article's attempt, in queue order."""
        self._dispatch()
        task = self._tasks.pop(self._consume_index, None)
        if task is None:
            return None
        self._consume_index += 1
        return await task

    async def aclose(self) -> None:
        """Cancel anything still in flight so an aborted batch leaves no orphaned request."""
        self._accepting = False
        pending = list(self._running)
        self._tasks.clear()
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


async def _finalize_claim_commit(
    session: AsyncSession,
    article: Article,
    claim: ArticleClaim,
    lease_keeper: _ClaimLeaseKeeper,
) -> None:
    """Release the claim and commit the article's final writes in one transaction."""
    release_claim_fields(article)
    await session.commit()
    lease_keeper.discard(claim)


async def _release_unprocessed_claims(
    session: AsyncSession,
    claimed: list[tuple[Article, ArticleClaim]],
    lease_keeper: _ClaimLeaseKeeper,
) -> None:
    """Release claims for articles the batch did not finalize (e.g. breaker stopped)."""
    pending = [claim for _article, claim in claimed if lease_keeper.is_active(claim)]
    if not pending:
        return
    for claim in pending:
        stmt = (
            update(Article)
            .where(
                Article.id == claim.article_id,
                Article.processing_claim_token == claim.token,
                Article.processing_generation == claim.generation,
            )
            .values(
                processing_claim_token=None,
                processing_claimed_at=None,
                processing_lease_expires_at=None,
                processing_worker_id=None,
            )
            .returning(Article.id)
            .execution_options(synchronize_session=False)
        )
        await session.execute(stmt)
        lease_keeper.discard(claim)
    await session.commit()


async def process_collected_articles(
    session: AsyncSession,
    limit: int = 50,
    provider: BaseAIProvider | None = None,
    queue_stats: dict[str, object] | None = None,
) -> int:
    """Process unanalyzed articles from database with AI Provider.

    Strict financial guardrail (ISS-013 / Re-processing Prevention):
    ONLY queries articles with status 'collected', plus 'failed' articles that
    still have retry attempts left. Articles with status IN
    ('summarized', 'rejected', 'flagged_for_review') and exhausted failures are
    STRICTLY EXCLUDED, preventing redundant LLM calls and unnecessary costs.

    Durability: every article is committed on its own, so a cancelled or
    timed-out run keeps all the work it already finished.

    Speed: full-text extraction and the model call run up to
    ``ai_processing_concurrency`` articles at a time, while every database write
    (event matching, summaries, commits) still happens serially on this session.

    Resilience: transient provider errors (503/429/timeouts) mark the article
    'failed' with an incremented ``attempt_count`` so a later run retries it,
    and ``ai_max_consecutive_failures`` consecutive transient errors stop the
    batch leaving the remaining queue untouched.
    """
    global _circuit_breaker_tripped
    _circuit_breaker_tripped = False

    # Phase Y-9 (A4): drain the stale tail of the queue before selecting anything. A
    # dry run performs the same measurement but writes nothing.
    expired_now, oldest_age = await expire_stale_collected(
        session, dry_run=settings.immediate_publish_dry_run
    )
    if queue_stats is not None:
        queue_stats["expired_now"] = expired_now
        queue_stats["oldest_age_h"] = oldest_age
    if expired_now:
        logger.info(
            "Expired %d collected article(s) older than %d hours; they will not reach the model.",
            expired_now,
            settings.article_max_age_hours,
        )

    # Phase A: atomically claim eligible Articles before any model or network work.
    # The claim transaction commits immediately; only the winning worker may call the
    # model or finalize the article. A competing worker receives no claim for that row.
    claimed = await claim_processing_articles(session, limit)
    if not claimed:
        logger.info("No unanalyzed articles found. Skipping AI processing (Gemini calls = 0).")
        return 0
    articles_list = [article for article, _claim in claimed]
    claims_by_object = {id(article): claim for article, claim in claimed}
    lease_keeper: _ClaimLeaseKeeper | None = None

    ai_provider = provider or get_ai_provider()
    _created_provider = provider is None
    processed_count = 0
    consecutive_failures = 0
    immediate_published = 0
    # Phase Z: this run's parked articles, for a single admin alert at the end.
    flag_alerts: list[dict[str, object]] = []

    # Cache source names to minimize DB roundtrips
    sources_stmt = select(Source.id, Source.name)
    s_res = await session.execute(sources_stmt)
    s_rows = s_res.all() if hasattr(s_res, "all") else list(s_res)
    if asyncio.iscoroutine(s_rows):
        s_rows = await s_rows
    sources_map = dict(s_rows)

    try:
        lease_keeper = _ClaimLeaseKeeper(
            [claim for _article, claim in claimed],
            session_factory=SessionLocal,
            lease_seconds=_claim_lease_seconds(),
        )
        lease_keeper.start()
        analysis = _ConcurrentAnalysis(articles_list, ai_provider, sources_map)
        for _ in range(len(articles_list)):
            attempt = await analysis.next_attempt()
            if attempt is None:
                break

            article = attempt.article
            source_name = attempt.source_name
            claim = claims_by_object.get(id(article))
            if claim is None or claim.lost:
                logger.warning(
                    "Discarding result for article ID %s: processing claim is missing or lost.",
                    article.id,
                )
                if claim is not None:
                    lease_keeper.discard(claim)
                rollback = getattr(session, "rollback", None)
                if rollback is not None:
                    await rollback()
                continue
            # Fence: verify the exact token/generation and take the row lock that stays
            # held until this article's final commit. A stale worker fails here before
            # any Article, Event, ArticleEvent or Summary write and before publication.
            if not await verify_and_lock_claim(session, article, claim):
                claim.lost = True
                lease_keeper.discard(claim)
                logger.warning(
                    "Stale article processing claim rejected for article ID %s "
                    "(token=%s, generation=%d); discarding result without finalizing.",
                    article.id,
                    claim.token[:8],
                    claim.generation,
                )
                rollback = getattr(session, "rollback", None)
                if rollback is not None:
                    await rollback()
                continue
            # Hydration results are applied only here, in the serial consumer, never by
            # a concurrent worker mutating an ORM object during another commit/flush.
            if attempt.hydrated_text is not None:
                article.original_text = attempt.hydrated_text
            if attempt.hydrated_text_source is not None:
                article.text_source = attempt.hydrated_text_source
            # Attempt bookkeeping stays in the serial half: a request the breaker cancels
            # must not consume one of the article's remaining retries.
            article.attempt_count = (article.attempt_count or 0) + 1
            article.last_attempt_at = datetime.now(UTC)

            if attempt.skipped_title_only:
                # Policy A: intelligence is kept, publication is blocked, and the row
                # stays available for a later run once a real body can be fetched.
                article.status = "flagged_for_review"
                article.ai_payload = {
                    "flag_reason": "title_only",
                    "source_completeness": "title_only",
                    "policy": "title_only_flag",
                    "note": "no source body; re-queue after the full text is available",
                }
                processed_count += 1
                await _finalize_claim_commit(session, article, claim, lease_keeper)
                continue

            if attempt.skipped_widget_only:
                # Telegram widget-only: no meaningful text, no model call, no Event/Summary.
                article.status = "rejected"
                article.ai_payload = {
                    "final_status_reason": "no_meaningful_content",
                    "source_completeness": "widget_only",
                    "policy": "widget_markup_gate",
                }
                processed_count += 1
                await _finalize_claim_commit(session, article, claim, lease_keeper)
                continue

            immediate_analysis: ImmediateAnalysis | None = None
            immediate_admin_only = False
            perspective_event_id: int | None = None
            perspective_event_title = ""
            perspective_topic_key: str | None = None
            perspective_topic_fa: str | None = None

            if attempt.error is not None:
                exc = attempt.error
                if attempt.transient:
                    article.status = "failed"
                    consecutive_failures += 1
                    logger.warning(
                        "Transient AI failure for article ID %d (%s), attempt %d/%d; "
                        "it stays queued for a later run: %s",
                        article.id,
                        article.title,
                        article.attempt_count,
                        settings.ai_max_attempts,
                        exc,
                    )
                    await _finalize_claim_commit(session, article, claim, lease_keeper)
                    if consecutive_failures >= settings.ai_max_consecutive_failures:
                        _circuit_breaker_tripped = True
                        logger.error(
                            "Circuit breaker tripped after %d consecutive transient AI failures; "
                            "stopping this batch and leaving the rest of the queue untouched.",
                            consecutive_failures,
                        )
                        break
                    continue

                logger.error("AI analysis failed for article ID %d (%s): %s", article.id, article.title, exc)
                article.status = "failed"
                processed_count += 1
                await _finalize_claim_commit(session, article, claim, lease_keeper)
                continue

            result = attempt.result
            if result is None:
                # Defensive: a worker returns either a result or an error. A silent gap must
                # never leave the article looking analyzed.
                logger.error("Analysis of article ID %d produced no result; marking it failed.", article.id)
                article.status = "failed"
                processed_count += 1
                await _finalize_claim_commit(session, article, claim, lease_keeper)
                continue

            # Phase Y-11 prefilter, computed by the worker over exactly the text the model saw.
            prefilter = attempt.prefilter or {}
            consecutive_failures = 0
            payload_dict = result.model_dump(mode="json")
            payload_dict["model_name"] = ai_provider.model_name

            # Phase Y-13: Liveblog / Rolling Digest detection
            is_digest = is_live_digest(article.canonical_url or article.original_url, article.title)
            article_kind = "live_digest" if is_digest else "standard"
            payload_dict["article_kind"] = article_kind
            payload_dict["is_live_digest"] = is_digest
            if is_digest:
                result.importance = min(result.importance, getattr(settings, "liveblog_max_importance", 3))
                payload_dict["importance"] = result.importance

            # Phase Y-13: Closed-set canonicalization of approved names
            result.headline_fa = canonicalize_approved_names(result.headline_fa)
            result.summary_fa = canonicalize_approved_names(result.summary_fa)
            if result.event_title:
                result.event_title = canonicalize_approved_names(result.event_title)
            if result.actors:
                result.actors = [canonicalize_approved_names(a) for a in result.actors]
            if result.countries:
                result.countries = [canonicalize_approved_names(c) for c in result.countries]
            payload_dict["headline_fa"] = result.headline_fa
            payload_dict["summary_fa"] = result.summary_fa
            payload_dict["event_title"] = result.event_title
            payload_dict["actors"] = result.actors
            payload_dict["countries"] = result.countries

            # Phase Y-1: every number in the Persian output must be grounded in the exact
            # text the model saw (title + body truncated by the prompt builder). A checker
            # failure is contained (Y-1b) so one odd article cannot abort the batch.
            number_check = safe_check_numbers(
                headline=result.headline_fa,
                summary=result.summary_fa,
                source_title=article.title or "",
                source_body=article.original_text or "",
                mode=settings.number_check_mode,
            )
            payload_dict["number_check"] = number_check
            # Phase 3 (C-2): coverage of the source's figures, dates, entities and
            # political/military detail. Diagnostic only: it never blocks a publication
            # and never changes the output text, so it cannot lengthen a summary.
            payload_dict["coverage_check"] = safe_check_coverage(
                headline=result.headline_fa,
                summary=result.summary_fa,
                source_title=article.title or "",
                source_body=article.original_text or "",
            )
            # Phase 19 (3f): source-to-translation fact coverage (diagnostic only).
            if getattr(settings, "fact_status_enabled", False):
                try:
                    from app.ai.fact_status_runner import run_fact_status

                    payload_dict["fact_status"] = run_fact_status(
                        record_id=str(article.id),
                        title=article.title or "",
                        body=article.original_text or "",
                        headline=result.headline_fa or "",
                        summary=result.summary_fa or "",
                    )
                except Exception as exc:  # noqa: BLE001 - diagnostic only
                    logger.exception(
                        "Fact status runner failed for article ID %d: %s", article.id, exc
                    )
                    payload_dict["fact_status"] = {
                        "enabled": True,
                        "status": "error",
                        "error": f"{type(exc).__name__}: {exc}"[:200],
                    }
            # Phase Y-8: log-only watchlist for Arabic-flavoured Persian words. It never
            # changes the status or blocks a publication.
            payload_dict["persian_lint"] = lint_persian_output(
                result.headline_fa, result.summary_fa
            )
            # Phase P1: scored untranslated-Arabic gate. It never blocks on a bare «ال»
            # count, and the status change happens further down, where every other gate
            # lives, so this stays a measurement here.
            # A: the same off/log/warn/block contract as Latin. `off` switches the gate
            # off; `log` and `warn` only record (warn also logs); `block` parks. The
            # detector still returns its full result so the record stays auditable.
            arabic_residue_mode = getattr(settings, "arabic_residue_mode", "block")
            arabic_residue = (
                empty_arabic_residue()
                if arabic_residue_mode == "off"
                else detect_arabic_residue(
                    result.headline_fa,
                    result.summary_fa,
                    source_text=f"{article.title or ''}\n{article.original_text or ''}",
                )
            )
            if arabic_residue_mode != "off":
                # P0: the policy that ran is part of the record, so the reports can tell
                # a blocked article from a published one that merely carries the finding.
                arabic_residue["policy"] = arabic_residue_mode
                payload_dict["arabic_residue"] = arabic_residue
                if arabic_residue_mode == "warn" and arabic_residue.get("blocking"):
                    logger.warning(
                        "Arabic residue (WARN only, no publish effect) for article ID %d: "
                        "score=%s signals=%s",
                        article.id,
                        arabic_residue.get("score"),
                        arabic_residue.get("signals"),
                    )
            latin_leakage_mode = getattr(settings, "latin_leakage_mode", "log")
            latin_leakage = detect_latin_leakage(
                result.headline_fa,
                result.summary_fa,
                mode=latin_leakage_mode,
            )
            if latin_leakage_mode != "off":
                payload_dict["latin_leakage"] = latin_leakage
            # Phase 19 RC-A (B): source-overlap is diagnostic only. It never changes
            # blocking/publishing/retry; it only emits a structured WARN so that real
            # false-positive/false-negative rates can be measured over a 7-day window.
            overlap_tokens = arabic_residue.get("signals", {}).get("source_overlap_tokens") or []
            overlap_phrases = arabic_residue.get("signals", {}).get("source_overlap_phrases") or []
            if overlap_tokens or overlap_phrases:
                logger.warning(
                    "Arabic source-overlap (WARN only, no publish effect) for article ID %d: "
                    "tokens=%d phrases=%d token_list=%s phrase_list=%s",
                    article.id,
                    len(overlap_tokens),
                    len(overlap_phrases),
                    overlap_tokens[:5],
                    overlap_phrases[:5],
                )
            payload_dict["prefilter"] = prefilter
            content_quality = classify_content_quality(
                article.title, article.original_text, article.text_source
            )
            payload_dict["content_quality"] = content_quality
            if result.prompt_meta:
                payload_dict["normalization"] = result.prompt_meta.get("normalization")
                payload_dict["glossary"] = result.prompt_meta.get("glossary")
                payload_dict["language_repair"] = result.prompt_meta.get("language_repair")

            # The channel now covers several briefings, not only the Middle East: a story
            # is accepted when it is the primary subject of a configured topic. Without a
            # topic it falls back to the audited regional rule below, unchanged.
            topic_title = result.event_title or article.title
            topic_summary = f"{result.headline_fa} {result.summary_fa}"
            # RC-17 newsworthiness gate: a regional league result, a resort promotion or a
            # routine road accident names a regional country and clears the geography gate,
            # but there is nothing to brief. The gate runs before topic matching and before
            # the regional rescue, and any political/security term vetoes it inside the gate.
            editorial_exclusion = non_political_story_reason(
                topic_title,
                topic_summary,
                result.countries,
                result.actors,
                result.location,
            )
            payload_dict["editorial_exclusion"] = editorial_exclusion
            # Evaluate matched topics right after the newsworthiness gate: a specific topic
            # match (anchor country + keyword/actor/place + importance floor) means the
            # story is about that briefing, even if the regional "primary actor" gate
            # would otherwise treat the Middle East as a passing mention.
            matched_topics = (
                []
                if editorial_exclusion
                else match_topics(
                    result.countries,
                    result.actors,
                    result.location,
                    topic_title,
                    result.importance,
                    topic_summary,
                )
            )
            # Phase B: a story whose whole country list is regional cannot be a "passing
            # mention" of the region. It used to be rejected when no configured briefing
            # topic covered it (the Qatari emir's Berlin visit, WFP aid cuts for Yemen), even
            # though the region was its entire subject. The model's relevance flag and an
            # importance floor guard the rescue, so an incidental single country in a global
            # round-up and a low-value local item stay out.
            if (
                not editorial_exclusion
                and not matched_topics
                and result.is_relevant
                and result.importance >= 2
                and has_middle_east_nexus(result.countries, result.location)
                and is_regional_only_story(result.countries)
            ):
                matched_topics = [REGIONAL_TOPIC]
                logger.info(
                    "Article ID %d has no specific briefing topic; publishing it under "
                    "the regional topic (importance=%d, countries=%s).",
                    article.id,
                    result.importance,
                    result.countries,
                )
            topic = matched_topics[0] if matched_topics else None
            payload_dict["topic_key"] = topic.key if topic else None
            payload_dict["topic_keys"] = [t.key for t in matched_topics]
            # Freshness guard: retry may run for 48h from collection, but a story that
            # crossed the 24h publication limit must not publish. Park it before any
            # Event/Summary is written; reports and Telegraph only see linked rows.
            if expire_stale_retry(article):
                processed_count += 1
                await _finalize_claim_commit(session, article, claim, lease_keeper)
                continue

            # P4 (F4 + F5): every signal the approved precedence reads is available
            # here — number check, residue, editorial exclusion and topic matching — so
            # one decision sets the status. Suppression then follows that decision
            # instead of preceding it, so no parked article loses the text a reviewer
            # needs. This sits after the last signal on purpose; it has no fixed line.
            decision = decide_final_status(
                is_injection_attempt=result.is_injection_attempt,
                editorial_exclusion=editorial_exclusion,
                matched_topics=matched_topics,
                is_relevant=result.is_relevant,
                has_nexus=has_middle_east_nexus(result.countries, result.location),
                primary_actor=is_primary_actor(
                    result.countries, result.actors, result.location
                ),
                number_blocking=bool(number_check["blocking"]),
                number_check_mode=settings.number_check_mode,
                # A: only `block` may stop an article. `log` and `warn` record the
                # finding and leave publishing to the other gates.
                residue_blocking=bool(
                    arabic_residue["blocking"] and arabic_residue_mode == "block"
                ),
                latin_leakage_blocking=bool(latin_leakage.get("blocking")),
            )
            payload_dict["final_status"] = decision.status
            payload_dict["final_status_reason"] = decision.reason
            if decision.status == FINAL_STATUS_REJECTED:
                # C-4: only a final editorial rejection clears the model's summary.
                payload_dict["publication_decision"] = "rejected_before_publication"
                _suppress_irrelevant_summary(result, payload_dict)
            article.ai_payload = payload_dict

            if decision.reason == DECISION_INJECTION:
                logger.warning(
                    "Security Alert: Article ID %d contains potential prompt injection. "
                    "Setting status to 'flagged_for_review' (preserving intelligence for human review).",
                    article.id,
                )
                article.status = "flagged_for_review"
                flag_alerts.append(
                    {
                        "article_id": article.id,
                        "reason": "injection_detected",
                        "headline_fa": result.headline_fa,
                        "source_name": source_name,
                        "source_url": article.original_url,
                        "numbers": [],
                    }
                )
                # Intelligence is preserved in DB, but blocked from automatic publishing
                event = Event(
                    title=f"[FLAGGED] {result.event_title}",
                    event_type=result.categories[0] if result.categories else "SEC",
                    countries=result.countries,
                    actors=result.actors,
                    location=result.location,
                    importance=result.importance,
                    status="flagged",
                )
                session.add(event)
                await session.flush()
                session.add(ArticleEvent(article_id=article.id, event_id=event.id, match_type="initial", confidence=0.50))
                session.add(
                    Summary(
                        event_id=event.id,
                        headline_fa=result.headline_fa,
                        summary_fa=result.summary_fa,
                        details_fa={"source": source_name, "url": article.original_url, "flag": "injection_detected"},
                        verification_status="disputed",
                        model_name=ai_provider.model_name,
                        prompt_version=PROMPT_VERSION,
                    )
                )
            elif decision.status == FINAL_STATUS_FLAGGED:
                logger.warning(
                    "Number grounding check failed for article ID %d (%d ungrounded number(s): %s); "
                    "status set to 'flagged_for_review' and automatic publishing is blocked.",
                    article.id,
                    len(number_check["unmatched"]),
                    ", ".join(item["value"] for item in number_check["unmatched"]),
                )
                article.status = "flagged_for_review"
                flag_alerts.append(
                    {
                        "article_id": article.id,
                        "reason": "number_mismatch",
                        "headline_fa": result.headline_fa,
                        "source_name": source_name,
                        "source_url": article.original_url,
                        "numbers": [item["value"] for item in number_check["unmatched"]],
                    }
                )
                # Intelligence is preserved like the injection path, but the event is parked
                # with status='flagged' so EventMatcher never merges a later article into it.
                event = Event(
                    title=f"[FLAGGED: NUM] {result.event_title}",
                    event_type=result.categories[0] if result.categories else "GEN",
                    countries=result.countries,
                    actors=result.actors,
                    location=result.location,
                    importance=result.importance,
                    status="flagged",
                )
                session.add(event)
                await session.flush()
                session.add(ArticleEvent(article_id=article.id, event_id=event.id, match_type="initial", confidence=0.50))
                session.add(
                    Summary(
                        event_id=event.id,
                        headline_fa=result.headline_fa,
                        summary_fa=result.summary_fa,
                        details_fa={
                            "source": source_name,
                            "url": article.original_url,
                            "flag": "number_mismatch",
                            "number_check": number_check,
                        },
                        verification_status="unconfirmed",
                        model_name=ai_provider.model_name,
                        prompt_version=PROMPT_VERSION,
                    )
                )
            elif decision.status in (FINAL_STATUS_BLOCKED, FINAL_STATUS_LATIN_LEAKAGE):
                # Phase 20-A2: Recovery-first. If blocking residue or Latin leakage
                # persists after all repair attempts, block publication regardless of mode.
                _latin = decision.status == FINAL_STATUS_LATIN_LEAKAGE
                _detector = latin_leakage if _latin else arabic_residue
                _lr = (payload_dict.get("language_repair") or {})
                logger.warning(
                    "%s detected in article ID %d (score %d, signals %s); "
                    "recovery failed (attempts=%s, outcomes=%s); "
                    "status set to '%s' and automatic publishing is blocked.",
                    "Latin script leakage" if _latin else "Untranslated Arabic",
                    article.id,
                    _detector.get("score", 0),
                    _detector.get("signals", {}),
                    _lr.get("attempts", 0),
                    _lr.get("outcomes", []),
                    "latin_leakage_blocked" if _latin else "arabic_residue_blocked",
                )
                article.status = "latin_leakage_blocked" if _latin else "arabic_residue_blocked"
                flag_alerts.append(
                    {
                        "article_id": article.id,
                        "reason": "latin_leakage" if _latin else "arabic_residue",
                        "headline_fa": result.headline_fa,
                        "source_name": source_name,
                        "source_url": article.original_url,
                        "numbers": [],
                        "repair_attempts": _lr.get("attempts", 0),
                        "repair_outcomes": _lr.get("outcomes", []),
                        "repair_models": _lr.get("models_used", []),
                        "final_detector_result": _detector,
                        "recovery_status": "failed",
                        "db_status": "preserved",
                    }
                )
                # Intelligence is preserved like the other parked paths, but the event is
                # kept out of EventMatcher (status='flagged') so nothing merges into it.
                event = Event(
                    title=f"[FLAGGED: {'LL' if _latin else 'AR'}] {result.event_title}",
                    event_type=result.categories[0] if result.categories else "GEN",
                    countries=result.countries,
                    actors=result.actors,
                    location=result.location,
                    importance=result.importance,
                    status="flagged",
                )
                session.add(event)
                await session.flush()
                session.add(ArticleEvent(article_id=article.id, event_id=event.id, match_type="initial", confidence=0.50))
                session.add(
                    Summary(
                        event_id=event.id,
                        headline_fa=result.headline_fa,
                        summary_fa=result.summary_fa,
                        details_fa={
                            "source": source_name,
                            "url": article.original_url,
                            "flag": "latin_leakage" if _latin else "arabic_residue",
                            "arabic_residue": arabic_residue,
                            "latin_leakage": latin_leakage,
                            "language_repair": payload_dict.get("language_repair"),
                        },
                        verification_status="unconfirmed",
                        model_name=ai_provider.model_name,
                        prompt_version=PROMPT_VERSION,
                    )
                )
            elif decision.status == FINAL_STATUS_REJECTED:
                # P4 (F5): log the real editorial reason. A residue finding on a rejected
                # story stays visible in ``ai_payload`` but no longer decides the status.
                if decision.reason == DECISION_EDITORIAL_EXCLUSION:
                    logger.info(
                        "Article ID %d rejected by the newsworthiness gate (%s; importance=%d, "
                        "countries=%s): sport, tourism and routine incidents are not briefed.",
                        article.id,
                        editorial_exclusion,
                        result.importance,
                        result.countries,
                    )
                elif decision.reason == DECISION_NO_NEXUS:
                    logger.info(
                        "Article ID %d rejected by the editorial gate: no Middle East country or waterway in countries=%s location=%r.",
                        article.id,
                        result.countries,
                        result.location,
                    )
                elif decision.reason == DECISION_PASSING_MENTION:
                    logger.info(
                        "Article ID %d rejected by the editorial gate: Middle East is only a passing mention "
                        "(countries=%s actors=%s location=%r).",
                        article.id,
                        result.countries,
                        result.actors,
                        result.location,
                    )
                else:
                    logger.info(
                        "Article ID %d rejected: irrelevant verdict (matched_topics=%s) left no "
                        "publishable summary.",
                        article.id,
                        [t.key for t in matched_topics],
                    )
                article.status = "rejected"
            elif decision.status == FINAL_STATUS_PUBLISH:
                # Phase 5: Event Matching & Clustering
                matcher = EventMatcher()
                match_res = await matcher.match_or_create_event(
                    session=session,
                    article=article,
                    analysis_data=result.model_dump(mode="json"),
                    source_name=source_name,
                )

                session.add(
                    ArticleEvent(
                        article_id=article.id,
                        event_id=match_res.event_id,
                        match_type=match_res.match_type,
                        confidence=match_res.confidence,
                    )
                )
                await session.flush()

                source_count = await _count_event_sources(session, match_res.event_id)
                verification_status = resolve_verification_status(result.verification_status, source_count)
                payload_dict["verification_status_resolved"] = verification_status

                if source_count >= 2:
                    perspective_event_id = match_res.event_id
                    perspective_event_title = result.event_title or article.title
                    perspective_topic_key = topic.key if topic else None
                    perspective_topic_fa = topic.name_fa if topic else None

                if match_res.is_new_event:
                    session.add(
                        Summary(
                            event_id=match_res.event_id,
                            headline_fa=result.headline_fa,
                            summary_fa=result.summary_fa,
                            details_fa={
                                "source": source_name,
                                "url": article.original_url,
                                "topic": topic.key if topic else None,
                                "topics": [t.key for t in matched_topics],
                                "content_quality": content_quality,
                                "article_kind": payload_dict.get("article_kind", "standard"),
                                "is_live_digest": is_digest,
                                "sources": [{
                                    "source": source_name,
                                    "url": article.original_url,
                                    "article_id": article.id,
                                    "added_at": (article.collected_at or datetime.now(UTC)).isoformat(),
                                }],
                            },
                                                verification_status=verification_status,
                        model_name=ai_provider.model_name,
                        prompt_version=PROMPT_VERSION,
                    )
                )
                else:
                    # A second source corroborates an existing event: refresh its label.
                    await session.execute(
                        update(Summary)
                        .where(Summary.event_id == match_res.event_id)
                        .values(verification_status=verification_status)
                    )

                article.status = "summarized"

                should_publish = match_res.is_new_event or not settings.immediate_publish_only_new_events
                if should_publish and result.importance >= settings.immediate_publish_min_importance:
                    immediate_analysis = ImmediateAnalysis.from_analysis_result(
                        result, source_name, article.original_url
                    )
                    immediate_analysis.verification_status = verification_status
                    if content_quality:
                        immediate_analysis.content_quality = content_quality.get("status", "full_text")
                        immediate_analysis.content_quality_fa = content_quality.get("label_fa", "متن کامل")
                        immediate_analysis.is_insufficient = content_quality.get("is_insufficient", False)
                    # Only rank 4-5 stories are published to the public channel, regardless of
                    # single vs. multi source. Nothing is routed to the admin/personal chat.
                    immediate_admin_only = False
            else:
                # Default-deny: a status this chain does not handle must never publish.
                # Only FINAL_STATUS_PUBLISH reaches the branch above, so a future status
                # added to ``decide_final_status`` fails closed until it is handled.
                logger.critical(
                    "Article ID %d has an unrecognised final status %r (reason=%r); "
                    "parking it as 'flagged_for_review' instead of publishing.",
                    article.id,
                    decision.status,
                    decision.reason,
                )
                article.status = "flagged_for_review"

            processed_count += 1
            commit_started = time.monotonic()
            await _finalize_claim_commit(session, article, claim, lease_keeper)
            commit_elapsed = time.monotonic() - commit_started
            if commit_elapsed > SLOW_COMMIT_WARNING_SECONDS:
                logger.warning(
                    "Slow session.commit() for article ID %d: %.1fs.",
                    article.id,
                    commit_elapsed,
                )

            if perspective_event_id is not None:
                await _refresh_event_perspectives(
                    session=session,
                    event_id=perspective_event_id,
                    event_title=perspective_event_title,
                    provider=ai_provider,
                    topic_key=perspective_topic_key,
                    topic_fa=perspective_topic_fa,
                )
                # Persist any rebuilt perspective matrix and close the transaction before
                # immediate publishing or the next article's model wait.
                await session.commit()

            if immediate_analysis is not None:
                if immediate_published < settings.immediate_publish_max_per_run:
                    await _publish_immediate_safely(immediate_analysis, admin_only=immediate_admin_only)
                    immediate_published += 1
                else:
                    logger.info(
                        "Immediate publish cap (%d) reached; article ID %d stays for the daily report only.",
                        settings.immediate_publish_max_per_run,
                        article.id,
                    )

        await analysis.aclose()
        if lease_keeper is not None:
            await lease_keeper.stop()
            await _release_unprocessed_claims(session, claimed, lease_keeper)

        if flag_alerts:
            try:
                await publish_flag_alert(flag_alerts, total=len(flag_alerts))
            except Exception:  # noqa: BLE001 - the alert is a convenience, never a gate
                logger.exception("Failed to send the flag alert; the batch continues.")

        logger.info("Successfully processed %d articles via %s.", processed_count, ai_provider.model_name)
        return processed_count
    finally:
        if lease_keeper is not None:
            await lease_keeper.stop()
        if _created_provider:
            try:
                ai_provider.close()
            except Exception:  # noqa: BLE001
                logger.warning("Failed to close AI provider", exc_info=True)


async def collect_new_articles(session: AsyncSession) -> int:
    """Fetch every active feed and insert new, non-duplicate articles.

    Performs no AI work and leaves the transaction to the caller, so ingestion
    keeps running even when the AI models are unavailable or the queue is empty.
    Feed parsing is metadata-only: extracting full bodies during collection meant
    hundreds of page fetches per run for entries that never reached the AI queue,
    so bodies are now extracted lazily by ``_hydrate_article_body``.
    Returns the number of newly inserted articles.
    """
    inserted_count = 0
    sources = (
        await session.scalars(
            select(Source).where(
                Source.is_active.is_(True),
                Source.feed_url.is_not(None),
                Source.source_type != "telegram",
            )
        )
    ).all()
    for source in sources:
        try:
            entries = await fetch_feed(
                source.feed_url,
                extract_full_text=False,
                min_summary_length=0,
            )
        except Exception as exc:
            logger.warning("Failed to collect feed for source %s: %s", source.name, exc)
            continue

        for item in entries[: settings.max_articles_per_batch]:
            if await is_duplicate_article(session, item["canonical_url"], item["content_hash"]):
                logger.debug("Skipping duplicate article: %s (%s)", item["title"], item["canonical_url"])
                continue

            # Phase Y-9 (A2): a story past the age limit is stored as 'expired' rather
            # than skipped, so the dedup indexes refuse to insert it on the next run.
            insert_age = article_age_hours(item.get("published_at"))
            article = Article(
                source_id=source.id,
                title=item["title"],
                original_url=item["url"],
                canonical_url=item["canonical_url"],
                original_language=source.language,
                original_text=item["text"],
                published_at=item["published_at"],
                content_hash=item["content_hash"],
                text_source=item.get("text_source", "rss_summary"),
                status="expired" if insert_age > settings.article_max_age_hours else "collected",
            )
            try:
                async with session.begin_nested():
                    session.add(article)
                    await session.flush()
            except IntegrityError:
                logger.debug(
                    "Duplicate article skipped via DB constraint: %s",
                    item["canonical_url"],
                )
                continue
            inserted_count += 1

    return inserted_count


async def collect_and_process(provider: BaseAIProvider | None = None):
    count = 0
    async with SessionLocal() as session:
        log = JobLog(job_name="hourly_collection")
        session.add(log)
        await session.flush()
        try:
            inserted = await collect_new_articles(session)
            telegram_inserted = await collect_telegram_posts(session)
            inserted += telegram_inserted
            # Commit the collected rows before any AI call. Collection must survive a
            # processing failure: the except block below rolls the session back, and
            # without this commit every article ingested in the same run would be lost
            # with it (the next run would see it as never collected).
            await session.commit()

            # Process collected articles adhering strictly to status filtering
            queue_stats: dict[str, object] = {}
            count = await process_collected_articles(
                session,
                limit=settings.max_articles_per_batch,
                provider=provider,
                queue_stats=queue_stats,
            )
            # Phase Y-9 (A5): one line per run makes the queue measurable.
            pending = await session.scalar(
                select(func.count(Article.id)).where(Article.status == "collected")
            )
            oldest_age = queue_stats.get("oldest_age_h")
            logger.info(
                "Queue: inserted=%d collected=%d expired_now=%d oldest_age_h=%s",
                inserted,
                pending if isinstance(pending, int) else 0,
                queue_stats.get("expired_now", 0),
                f"{oldest_age:.1f}" if isinstance(oldest_age, (int, float)) else "—",
            )
            if last_batch_stopped_by_circuit_breaker():
                log.status = "stopped_unavailable"
            else:
                log.status = "success"
            log.processed_count = count
            log.finished_at = datetime.now(UTC)
            await session.commit()
        except Exception as exc:
            await session.rollback()
            log.status, log.error_message = "failed", str(exc)[:3000]
            log.finished_at = datetime.now(UTC)
            session.add(log)
            await session.commit()
            raise
    return count
