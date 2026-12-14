"""Phase B1: additive audit metadata for the language-repair attempts.

These tests pin the *record*, not the decision. The existing outcome vocabulary
(``accepted`` / ``unchanged`` / ``invalid_payload`` / ``error``) and its meaning must
stay exactly as it was; ``attempts_detail`` only explains why a field ended the way
it did, separately for each attempt.

No API and no database: ``_SequenceProvider`` only.
"""

from __future__ import annotations

from typing import Any, Literal

import pytest

from app.ai.provider import BaseAIProvider
from app.ai.summarizer import _attempt_detail, analyze_article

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

CLEAN = {
    **VALID,
    "summary_fa": (
        "مشاور حقوقی دولت و دادستانی کل در برابر گزینه‌های دشواری قرار گرفته‌اند و "
        "دادگاه مرکزی قدس درباره اتهامات بنیامین نتنیاهو تردید دارد."
    ),
}


class _SequenceProvider(BaseAIProvider):
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.purposes: list[str] = []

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
        return self.responses.pop(0)


class _RepairErrorProvider(BaseAIProvider):
    """Analysis succeeds; every repair call raises."""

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
        if purpose == "language_repair":
            raise RuntimeError("simulated repair failure")
        return dict(VALID)


@pytest.mark.asyncio
async def test_first_attempt_success_records_each_field() -> None:
    provider = _SequenceProvider([dict(VALID), dict(CLEAN)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    detail = analysis.prompt_meta["language_repair"]["attempts_detail"]
    assert len(detail) == 1
    assert detail[0]["attempt"] == 1
    assert detail[0]["model"] == "sequence-model"
    assert detail[0]["outcome"] == "accepted"
    assert detail[0]["supplied_fields"] == ["headline_fa", "summary_fa"]
    assert detail[0]["post_validation_rejected_fields"] == []
    assert detail[0]["fields"]["summary_fa"] == {
        "supplied": True,
        "initial_decision": "accepted",
        "post_validation": "kept",
        "final": "accepted",
    }


@pytest.mark.asyncio
async def test_second_attempt_is_recorded_separately() -> None:
    """Attempt 1 echoes the draft; attempt 2 fixes it."""
    provider = _SequenceProvider([dict(VALID), dict(VALID), dict(CLEAN)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    detail = meta["attempts_detail"]
    assert [item["attempt"] for item in detail] == [1, 2]
    assert [item["outcome"] for item in detail] == ["unchanged", "accepted"]
    # The decision contract is untouched: the last attempt still owns these keys.
    assert meta["repair_outcome"] == "accepted"
    assert meta["applied"] is True


@pytest.mark.asyncio
async def test_echoed_field_is_reported_as_unchanged_value() -> None:
    provider = _SequenceProvider([dict(VALID), dict(VALID), dict(VALID)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    detail = analysis.prompt_meta["language_repair"]["attempts_detail"]
    assert detail[0]["outcome"] == "unchanged"
    # Headline is identical to the draft, so no value changed.
    assert detail[0]["fields"]["headline_fa"]["final"] == "unchanged_value"
    # The summary still carries the flagged Arabic token.
    assert detail[0]["fields"]["summary_fa"]["final"] == "still_arabic"
    assert detail[0]["fields"]["summary_fa"]["post_validation"] == "not_applicable"


@pytest.mark.asyncio
async def test_invalid_payload_marks_the_missing_field() -> None:
    provider = _SequenceProvider(
        [dict(VALID), {"headline_fa": CLEAN["headline_fa"]}, {"headline_fa": CLEAN["headline_fa"]}]
    )

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    detail = meta["attempts_detail"][0]
    assert detail["outcome"] == "invalid_payload"
    assert detail["supplied_fields"] == ["headline_fa"]
    assert detail["fields"]["summary_fa"]["final"] == "not_supplied"
    assert detail["fields"]["headline_fa"]["final"] == "not_evaluated"
    assert "both headline_fa and summary_fa" in detail["rejection"]


@pytest.mark.asyncio
async def test_error_attempt_records_the_exception_type_only() -> None:
    provider = _RepairErrorProvider()

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    detail = analysis.prompt_meta["language_repair"]["attempts_detail"]
    assert len(detail) == 2
    for item in detail:
        assert item["outcome"] == "error"
        assert item["error"].startswith("RuntimeError: simulated repair failure")
        assert item["supplied_fields"] == []


@pytest.mark.asyncio
async def test_clean_output_has_no_attempt_records() -> None:
    provider = _SequenceProvider([dict(CLEAN)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["attempts"] == 0
    assert meta["attempts_detail"] == []
    assert meta["repair_outcome"] == "not_triggered"


def test_post_validation_rejection_is_distinguishable_from_the_first_gate() -> None:
    """A field accepted by `_repair_field_decision` then removed by post-validation."""
    detail = _attempt_detail(
        outcome="unchanged",
        supplied={"headline_fa", "summary_fa"},
        decisions={"headline_fa": "accepted", "summary_fa": "accepted"},
        changed_before={"headline_fa": "متن تغییر‌یافته"},
        post_validation_rejected=["headline_fa"],
        rejection=None,
    )

    assert detail["changed_fields"] == ["headline_fa"]
    assert detail["post_validation_rejected_fields"] == ["headline_fa"]
    assert detail["fields"]["headline_fa"]["initial_decision"] == "accepted"
    assert detail["fields"]["headline_fa"]["post_validation"] == "rejected"
    assert detail["fields"]["headline_fa"]["final"] == "post_validation_rejected"
    # No field text is stored in the audit record.
    assert "متن تغییر‌یافته" not in str(detail)


@pytest.mark.asyncio
async def test_outcome_vocabulary_is_unchanged() -> None:
    """Backwards compatibility: the keys older payloads rely on keep their meaning."""
    provider = _SequenceProvider([dict(VALID), dict(VALID), dict(VALID)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    for key in (
        "applied",
        "repair_validated",
        "repair_outcome",
        "blocking_before",
        "blocking_after",
        "attempts",
        "outcomes",
        "models_used",
        "fields",
        "final_blocking",
        "recovery_path",
    ):
        assert key in meta
    assert meta["repair_outcome"] == "unchanged"
    assert meta["applied"] is False
    assert meta["repair_validated"] is False
    assert meta["fields"]["summary_fa"] == "still_arabic"
