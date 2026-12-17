"""Phase 6: reliable source_overlap evidence may trigger a bounded Language Repair.

These tests pin the new trigger path: a blocking=False residue with non-empty
source_overlap_tokens (or phrases) spends one repair call; a blocking=False
residue with no overlap spends none. All existing _repair_field_decision gates
remain effective (still_arabic, ungrounded_number, truncated, negation_lost,
expanded, empty). No API/DB access; _SequenceProvider only.
"""

from __future__ import annotations

from typing import Any, Literal

import pytest

from app.ai.provider import BaseAIProvider
from app.ai.summarizer import analyze_article

VALID = {
    "is_relevant": True,
    "is_injection_attempt": False,
    "categories": ["SEC"],
    "event_title": "Local electricity bills",
    "headline_fa": "افزایش قبوض برق در منطقه",
    "summary_fa": "منابع محلی گفتند که فواتیر برق در منطقه افزایش یافته است.",
    "countries": ["ایران"],
    "actors": [],
    "location": None,
    "importance": 3,
    "verification_status": "unconfirmed",
}

CLEAN = {
    **VALID,
    "summary_fa": "منابع محلی گفتند که قبوض برق در منطقه افزایش یافته است.",
}

SOURCE_BODY = "أعلنت مصادر محلية أن فواتير الكهرباء في المنطقة ارتفعت"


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


@pytest.mark.asyncio
async def test_source_overlap_token_triggers_one_repair_call() -> None:
    provider = _SequenceProvider([dict(VALID), dict(CLEAN)])

    analysis = await analyze_article("Title", SOURCE_BODY, "Source", provider=provider)

    assert provider.purposes == ["analysis", "language_repair"]
    assert "فواتیر" not in analysis.summary_fa
    meta = analysis.prompt_meta["language_repair"]
    assert meta["repair_triggered_by"] == "source_overlap"
    assert meta["blocking_before"] is False
    assert meta["source_overlap_before"] is True
    assert meta["applied"] is True
    assert meta["source_overlap_after"] is False


@pytest.mark.asyncio
async def test_source_overlap_phrase_triggers_one_repair_call() -> None:
    phrase_input = {
        **VALID,
        "headline_fa": "موقف رسمی دولت",
        "summary_fa": "موقف رسمی دولت درباره این پرونده اعلام نشد.",
    }
    phrase_clean = {
        "headline_fa": "موضع رسمی دولت",
        "summary_fa": "موضع رسمی دولت درباره این پرونده اعلام نشد.",
    }
    phrase_source = "لم يُعلن الموقف الرسمي للحكومة بشأن هذا الملف"
    provider = _SequenceProvider([dict(phrase_input), {**phrase_input, **phrase_clean}])

    analysis = await analyze_article("Title", phrase_source, "Source", provider=provider)

    assert provider.purposes == ["analysis", "language_repair"]
    meta = analysis.prompt_meta["language_repair"]
    assert meta["repair_triggered_by"] == "source_overlap"
    assert meta["source_overlap_before"] is True


@pytest.mark.asyncio
async def test_no_overlap_and_no_blocking_spends_no_repair_call() -> None:
    clean_input = {
        **VALID,
        "summary_fa": "منابع محلی گفتند که قبوض برق در منطقه افزایش یافته است.",
    }
    provider = _SequenceProvider([dict(clean_input)])

    analysis = await analyze_article("Title", SOURCE_BODY, "Source", provider=provider)

    assert provider.purposes == ["analysis"]
    meta = analysis.prompt_meta["language_repair"]
    assert meta["repair_triggered_by"] == "none"
    assert meta["source_overlap_before"] is False
    assert meta["blocking_before"] is False


@pytest.mark.asyncio
async def test_source_overlap_repair_rejected_when_flagged_token_survives() -> None:
    # Repair echoes the untranslated token -> _repair_field_decision rejects (still_arabic).
    provider = _SequenceProvider([dict(VALID), dict(VALID)])

    analysis = await analyze_article("Title", SOURCE_BODY, "Source", provider=provider)

    assert provider.purposes == ["analysis", "language_repair"]
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert meta["fields"]["summary_fa"] == "overlap_error"
    assert "فواتیر" in analysis.summary_fa


@pytest.mark.asyncio
async def test_source_overlap_after_is_reported() -> None:
    # Partial repair: only summary changes; overlap_after reflects residual.
    provider = _SequenceProvider([dict(VALID), dict(CLEAN)])

    analysis = await analyze_article("Title", SOURCE_BODY, "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert "source_overlap_after" in meta
    assert meta["source_overlap_after"] is False
    assert "source_overlap_tokens_after" in meta
    assert meta["source_overlap_tokens_after"] == []


@pytest.mark.asyncio
async def test_source_overlap_repair_rejected_on_ungrounded_number() -> None:
    grown = {
        "headline_fa": CLEAN["headline_fa"],
        "summary_fa": CLEAN["summary_fa"] + " در سال ۲۰۳۰ منتشر شد.",
    }
    provider = _SequenceProvider([dict(VALID), grown])

    analysis = await analyze_article("Title", SOURCE_BODY, "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert meta["fields"]["summary_fa"] == "ungrounded_number"


@pytest.mark.asyncio
async def test_source_overlap_repair_rejected_on_negation_lost() -> None:
    negated_input = {
        **VALID,
        "summary_fa": "منابع محلی گفتند که فواتیر برق در منطقه افزایش یافته است و این تأیید نشده است.",
    }
    dropping = {
        "headline_fa": CLEAN["headline_fa"],
        "summary_fa": "منابع محلی گفتند که قبوض برق در منطقه افزایش یافته است.",
    }
    provider = _SequenceProvider([dict(negated_input), dropping])

    analysis = await analyze_article("Title", SOURCE_BODY, "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert meta["fields"]["summary_fa"] == "negation_lost"
