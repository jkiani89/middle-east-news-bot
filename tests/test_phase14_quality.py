"""Phase 14: what the language repair actually does, and how omission is measured.

Two claims were only pinned by mocked happy paths before:

* the repair was asked to "add nothing that is not in the source" while the Arabic
  source was never in the prompt, and both fields were accepted or rejected together;
* every source shorter than ``MIN_BODY_CHARS`` (RSS teasers, Google News stubs, failed
  extractions) left omission completely unmeasured.

These tests hold the corrected contracts, and keep the collector's three different
"no body" cases distinguishable.
"""

from __future__ import annotations

from typing import Any, Literal
from unittest.mock import AsyncMock

import httpx
import pytest

from app.ai.coverage_check import MIN_BODY_CHARS, check_coverage
from app.ai.provider import BaseAIProvider
from app.ai.summarizer import analyze_article
from app.collectors.rss_collector import fetch_feed

VALID = {
    "is_relevant": True,
    "is_injection_attempt": False,
    "categories": ["SEC"],
    "event_title": "Quds court deliberation",
    "headline_fa": "تردید قضات دادگاه مرکزی قدس در اتهامات بنیامین نتنیاهو",
    "summary_fa": (
        "المستشاره القانونیه للحکومه (مشاور حقوقی دولت) و النیابه العامه (دادستانی کل) "
        "با گزینه‌های دشواری مواجه شده‌اند."
    ),
    "countries": ["اسرائیل"],
    "actors": ["دادگاه مرکزی قدس"],
    "location": "قدس",
    "importance": 3,
    "verification_status": "unconfirmed",
}

CLEAN_SUMMARY = (
    "مشاور حقوقی دولت و دادستانی کل در برابر گزینه‌های دشواری قرار گرفته‌اند و "
    "دادگاه مرکزی قدس درباره اتهامات بنیامین نتنیاهو تردید دارد."
)

SOURCE_BODY = "قال مسؤول إسرائيلي إن المحكمة المركزية في القدس تدرس الاتهامات."


class _SequenceProvider(BaseAIProvider):
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.purposes: list[str] = []
        self.prompts: list[str] = []

    @property
    def model_name(self) -> str:
        return "sequence-model"

    async def generate_json(
        self,
        prompt: str,
        system_instruction: str | None = None,
        *,
        purpose: Literal[
            "analysis", "preflight", "schema_repair", "language_repair", "perspectives"
        ] = "analysis",
        article_id: int | None = None,
        source_id: int | None = None,
    ) -> dict[str, Any]:
        self.purposes.append(purpose)
        self.prompts.append(prompt)
        return self.responses.pop(0)


# --- language repair ---------------------------------------------------------------


@pytest.mark.asyncio
async def test_repair_prompt_carries_the_arabic_source_it_must_be_checked_against() -> None:
    provider = _SequenceProvider([dict(VALID), {**VALID, "summary_fa": CLEAN_SUMMARY}])
    await analyze_article("عنوان", SOURCE_BODY, "Source", provider=provider)

    prompt = provider.prompts[1]
    assert "<<<UNTRUSTED_SOURCE_ARTICLE>>>" in prompt
    assert prompt.count("<<<END_UNTRUSTED_SOURCE_ARTICLE>>>") == 1
    assert "المحكمة المركزية" in prompt  # the real source text, not just the draft
    assert "<<<UNTRUSTED_MODEL_OUTPUT>>>" in prompt


@pytest.mark.asyncio
async def test_fields_are_accepted_independently() -> None:
    """A good headline survives a summary repair that is still Arabic."""
    provider = _SequenceProvider(
        [dict(VALID), {**VALID, "headline_fa": "دادگاه قدس اتهامات نتنیاهو را بررسی می‌کند"}]
    )

    analysis = await analyze_article("عنوان", SOURCE_BODY, "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["fields"] == {"headline_fa": "accepted", "summary_fa": "still_arabic"}
    assert analysis.headline_fa == "دادگاه قدس اتهامات نتنیاهو را بررسی می‌کند"
    assert analysis.summary_fa == VALID["summary_fa"]
    assert meta["applied"] is True


@pytest.mark.asyncio
async def test_a_repair_that_invents_a_number_is_rejected() -> None:
    """The prompt promises no new facts; this is the gate that enforces it."""
    invented = f"{CLEAN_SUMMARY} همچنین ۴۵ کشور این توافق را امضا کردند."
    provider = _SequenceProvider([dict(VALID), {**VALID, "summary_fa": invented}])

    analysis = await analyze_article("عنوان", SOURCE_BODY, "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["fields"]["summary_fa"] == "ungrounded_number"
    assert analysis.summary_fa == VALID["summary_fa"]
    assert meta["applied"] is False


@pytest.mark.asyncio
async def test_a_repair_that_keeps_the_flagged_arabic_is_rejected() -> None:
    provider = _SequenceProvider([dict(VALID), {**VALID, "summary_fa": VALID["summary_fa"]}])

    analysis = await analyze_article("عنوان", SOURCE_BODY, "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["fields"]["summary_fa"] == "still_arabic"
    assert meta["applied"] is False
    assert analysis.summary_fa == VALID["summary_fa"]


# --- short-source omission ---------------------------------------------------------


def test_short_source_is_still_skipped_but_now_measured() -> None:
    report = check_coverage(
        headline="تیتر",
        summary="در این خبر هیچ عددی نیامده است.",
        source_title="مقتل 4 أشخاص في غارة على مخيم",
        source_body="أفادت مصادر محلية بمقتل 4 أشخاص وإصابة 6 آخرين في غارة على مخيم للاجئين.",
    )

    # The pre-existing contract (status/categories/blocking) is untouched.
    assert report["status"] == "skipped"
    assert report["categories"] == {}
    assert report["blocking"] is False
    # Phase 14: the omission is now visible.
    assert report["source_completeness"] == "short_body"
    short = report["short_source"]
    assert short["scored"] is True
    assert "4" in short["required"]
    assert "4" in short["missing"]
    assert short["omission_risk"] > 0


def test_a_title_only_source_records_that_no_body_existed() -> None:
    report = check_coverage(
        headline="تیتر", summary="خلاصه", source_title="عنوان", source_body=""
    )

    assert report["source_completeness"] == "title_only"
    assert report["short_source"]["scored"] is False
    assert report["short_source"]["reason"] == "title_only"


def test_a_full_body_source_reports_completeness_and_no_short_source_section() -> None:
    body = "استشهد 4 أشخاص في غارة. " * (MIN_BODY_CHARS // 10)
    report = check_coverage(
        headline="تیتر",
        summary="۴ نفر کشته شدند.",
        source_title="عنوان",
        source_body=body,
        glossary=None,
    )

    assert report["source_completeness"] == "full_body"
    assert "short_source" not in report
    assert report["status"] == "ok"


# --- collector: the three "no body" cases stay distinguishable ---------------------


RSS_ONE_ITEM = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>News</title>
    <item>
      <title>Doha Summit Report</title>
      <link>{link}</link>
      <description>Short teaser only.</description>
      <pubDate>Tue, 10 Nov 2026 08:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""


@pytest.mark.asyncio
async def test_google_news_wrapper_records_why_no_body_was_fetched() -> None:
    rss = RSS_ONE_ITEM.format(link="https://news.google.com/rss/articles/CBMiabc?oc=5")
    client = AsyncMock()
    request = httpx.Request("GET", "https://example.com/feed")
    client.get.return_value = httpx.Response(200, request=request, text=rss)

    items = await fetch_feed("https://example.com/feed", extract_full_text=True, client=client)

    assert items[0]["text_source"] == "rss_summary"
    assert items[0]["extraction"]["attempted"] is False
    assert items[0]["extraction"]["reason"] == "google_news_wrapper"


@pytest.mark.asyncio
async def test_a_failed_extraction_is_not_recorded_as_a_merely_short_item() -> None:
    rss = RSS_ONE_ITEM.format(link="https://example.com/empty-page")
    client = AsyncMock()

    async def mock_get(url, *args, **kwargs):
        request = httpx.Request("GET", url)
        if url.endswith("feed"):
            return httpx.Response(200, request=request, text=rss)
        return httpx.Response(200, request=request, text="<html><body></body></html>")

    client.get.side_effect = mock_get

    items = await fetch_feed("https://example.com/feed", extract_full_text=True, client=client)

    assert items[0]["text_source"] == "rss_summary"
    assert items[0]["text"] == "Short teaser only."
    assert items[0]["extraction"]["attempted"] is True
    assert items[0]["extraction"]["reason"] == "empty_extraction"
