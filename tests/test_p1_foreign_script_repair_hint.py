"""Regression tests for Phase B P1: foreign-script repair hint."""

from __future__ import annotations

from typing import Any

import pytest

from app.ai.persian_lint import detect_arabic_residue
from app.ai.summarizer import (
    PROMPT_VERSION,
    NewsAnalysis,
    _build_language_repair_prompt,
    analyze_article,
)

FOREIGN_TOKEN = "анститут"


class _SeqProvider:
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.purposes: list[str] = []
        self.prompts: list[str] = []

    @property
    def model_name(self) -> str:
        return "seq-model"

    async def generate_json(
        self,
        prompt: str,
        system_instruction: str | None = None,
        *,
        purpose: str = "analysis",
        article_id: int | None = None,
        source_id: int | None = None,
    ) -> dict[str, Any]:
        self.purposes.append(purpose)
        self.prompts.append(prompt)
        return self.responses.pop(0)


def _foreign_valid() -> dict[str, Any]:
    return {
        "is_relevant": True,
        "is_injection_attempt": False,
        "categories": ["POL"],
        "event_title": "Test event",
        "headline_fa": "عنوان فارسی معتبر",
        "summary_fa": f"مشاور حقوقی دولت در دادگاه حاضر شد و واژه {FOREIGN_TOKEN} در متن آمد.",
        "countries": ["ایران"],
        "actors": ["دادگاه"],
        "location": "تهران",
        "importance": 3,
        "verification_status": "unconfirmed",
    }


def _foreign_clean() -> dict[str, Any]:
    return {
        "is_relevant": True,
        "is_injection_attempt": False,
        "categories": ["POL"],
        "event_title": "Test event",
        "headline_fa": "عنوان فارسی معتبر",
        "summary_fa": "مشاور حقوقی دولت در دادگاه حاضر شد و واژه انستیتوت در متن آمد.",
        "countries": ["ایران"],
        "actors": ["دادگاه"],
        "location": "تهران",
        "importance": 3,
        "verification_status": "unconfirmed",
    }


@pytest.mark.asyncio
async def test_p1_foreign_script_in_repair_prompt() -> None:
    provider = _SeqProvider([_foreign_valid(), _foreign_valid()])
    await analyze_article("Title", "Body", "Source", provider=provider)
    repair_prompt = provider.prompts[1]
    assert provider.purposes[1] == "language_repair"
    assert FOREIGN_TOKEN in repair_prompt
    assert "non-Persian script" in repair_prompt


@pytest.mark.asyncio
async def test_p1_foreign_script_candidate_rejected() -> None:
    provider = _SeqProvider([_foreign_valid(), _foreign_valid()])
    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert meta["blocking_after"] is True
    assert meta["attempts_detail"][0]["fields"]["summary_fa"]["initial_decision"] == "still_arabic"


@pytest.mark.asyncio
async def test_p1_foreign_script_candidate_accepted_when_fixed() -> None:
    provider = _SeqProvider([_foreign_valid(), _foreign_clean()])
    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is True
    assert meta["blocking_after"] is False
    assert FOREIGN_TOKEN not in analysis.summary_fa


@pytest.mark.asyncio
async def test_p1_prompt_version_unchanged() -> None:
    assert PROMPT_VERSION == "v2-2e78040f"


def test_p1_foreign_token_not_duplicated_in_hint() -> None:
    analysis = NewsAnalysis(
        is_relevant=True,
        categories=["POL"],
        event_title="Test",
        headline_fa="عنوان فارسی",
        summary_fa=f"مشاور حقوقی دولت در دادگاه حاضر شد و واژه {FOREIGN_TOKEN} در متن آمد.",
        countries=[],
        actors=[],
    )
    residue = detect_arabic_residue(analysis.headline_fa, analysis.summary_fa)
    prompt = _build_language_repair_prompt(analysis, residue, "Title", "Body")
    assert "non-Persian script (" + FOREIGN_TOKEN + ")" in prompt
