"""Phase 20-A: Arabic-to-Persian repair acceptance and validation gate.

Synthetic fixtures only; no external API or DB access.
"""

from __future__ import annotations

from typing import Any, Literal

import pytest

from app.ai.persian_lint import (
    PROTECTED_PROPER_NOUNS,
    _normalize_for_overlap,
    _source_overlap_tokens,
    detect_arabic_residue,
)
from app.ai.provider import BaseAIProvider
from app.ai.summarizer import _flagged_arabic_tokens, analyze_article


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


def _base() -> dict[str, Any]:
    return {
        "is_relevant": True,
        "is_injection_attempt": False,
        "categories": ["SEC"],
        "event_title": " synthetic event ",
        "headline_fa": "عنوان آزمایشی",
        "summary_fa": "متن آزمایشی",
        "countries": ["ایران"],
        "actors": [],
        "location": None,
        "importance": 3,
        "verification_status": "unconfirmed",
    }


@pytest.mark.asyncio
async def test_a_phrase_overlap_still_present_after_repair_is_rejected() -> None:
    source = "أعلنت مصادر محلية أن فواتير الكهرباء في المنطقة ارتفعت"
    bad = {**_base(), "headline_fa": "افزایش فواتیر برق", "summary_fa": "فواتیر برق در منطقه افزایش یافت."}
    unchanged_repair = {"headline_fa": bad["headline_fa"], "summary_fa": bad["summary_fa"]}
    provider = _SequenceProvider([bad, unchanged_repair])
    analysis = await analyze_article("Title", source, "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert meta["repair_validated"] is False
    assert "still_arabic" in str(meta["fields"])


@pytest.mark.asyncio
async def test_b_phrase_overlap_successfully_removed_is_accepted() -> None:
    source = "أعلنت مصادر محلية أن فواتير الكهرباء في المنطقة ارتفعت"
    bad = {**_base(), "headline_fa": "افزایش فواتیر برق", "summary_fa": "فواتیر برق در منطقه افزایش یافت."}
    good = {"headline_fa": "افزایش قبوض برق در منطقه", "summary_fa": "قبوض برق در منطقه افزایش یافت."}
    provider = _SequenceProvider([bad, good])
    analysis = await analyze_article("Title", source, "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is True
    assert meta["repair_validated"] is True
    assert meta["repair_outcome"] == "accepted"
    assert meta["source_overlap_after"] is False


def test_c_legitimate_proper_nouns_are_protected() -> None:
    for phrase in ("ردع العدوان", "ردع عدوان", "عبدالله الأسعد"):
        normalized = _normalize_for_overlap(phrase).casefold().replace("\u200c", " ").strip()
        assert normalized in PROTECTED_PROPER_NOUNS
    source = "عملیات «ردع العدوان» و عبدالله الأسعد"
    headline = "عملیات ردع العدوان و عبدالله الأسعد"
    summary = "عبدالله الأسعد در عملیات ردع العدوان حضور داشت."
    tokens, phrases = _source_overlap_tokens(headline, summary, source, None)
    assert "ردع عدوان" not in phrases
    assert "ردع" not in tokens
    assert "عدوان" not in tokens
    assert "اسعد" not in tokens


def test_d_shared_persian_arabic_vocabulary_not_rejected() -> None:
    report = detect_arabic_residue("در این گزارش", "در این گزارش از که و در استفاده شد.", source_text="في هذا التقرير")
    assert report["blocking"] is False
    assert (report["signals"].get("source_overlap_tokens") or []) == []
    assert (report["signals"].get("source_overlap_phrases") or []) == []


@pytest.mark.asyncio
async def test_e_repair_provider_returns_unchanged_candidate() -> None:
    source = "أعلنت مصادر محلية أن فواتير الكهرباء في المنطقة ارتفعت"
    bad = {**_base(), "headline_fa": "افزایش فواتیر برق", "summary_fa": "فواتیر برق در منطقه افزایش یافت."}
    provider = _SequenceProvider([bad, {"headline_fa": bad["headline_fa"], "summary_fa": bad["summary_fa"]}])
    analysis = await analyze_article("Title", source, "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert meta["repair_outcome"] == "unchanged"
    assert meta["repair_validated"] is False


@pytest.mark.asyncio
async def test_f_partially_corrected_candidate_is_rejected() -> None:
    source = "أعلنت مصادر محلية أن فواتير الكهرباء في المنطقة ارتفعت"
    bad = {**_base(), "headline_fa": "افزایش فواتیر برق", "summary_fa": "فواتیر برق در منطقه افزایش یافت."}
    partial = {"headline_fa": "افزایش قبوض برق", "summary_fa": "فواتیر برق در منطقه افزایش یافت."}
    provider = _SequenceProvider([bad, partial])
    analysis = await analyze_article("Title", source, "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert meta["repair_validated"] is False


@pytest.mark.asyncio
async def test_g_post_repair_validation_catches_remaining_residue() -> None:
    # Candidate passes field decision for headline but leaves residue in summary;
    # post-repair validation must reject the whole applied result.
    source = "أعلنت مصادر محلية أن فواتير الكهرباء في المنطقة ارتفعت"
    bad = {**_base(), "headline_fa": "افزایش فواتیر برق", "summary_fa": "فواتیر برق در منطقه افزایش یافت."}
    # Candidate "fixes" headline but summary still contains the Arabic token.
    candidate = {"headline_fa": "افزایش قبوض برق", "summary_fa": "فواتیر برق در منطقه افزایش یافت."}
    provider = _SequenceProvider([bad, candidate])
    analysis = await analyze_article("Title", source, "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert meta["repair_validated"] is False
    assert "فواتیر" in analysis.summary_fa


@pytest.mark.asyncio
async def test_h_article_19796_regression_synthetic() -> None:
    source = (
        "عبدالله الأسعد در عملیات ردع العدوان از اسناد دفاعی استفاده کرد."
    )
    bad = {
        **_base(),
        "headline_fa": "عبدالله الأسعد در عملیات ردع العدوان از اسناد دفاعی استفاده کرد",
        "summary_fa": (
            "عبدالله الأسعد از استفاده از اسناد دفاعی در عملیات ردع العدوان گفت."
        ),
    }
    good = {
        "headline_fa": "عبدالله اسعد در عملیات ردع العدوان از مدارک نظامی بهره برد",
        "summary_fa": (
            "عبدالله اسعد از بهره‌برداری از مدارک نظامی در عملیات ردع العدوان گفت."
        ),
    }
    provider = _SequenceProvider([bad, good])
    analysis = await analyze_article("Title", source, "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]
    assert meta["repair_triggered_by"] == "source_overlap"
    assert meta["applied"] is True
    assert meta["repair_validated"] is True
    assert meta["repair_outcome"] == "accepted"
    # Protected proper noun remains, but is not reported as residue.
    assert meta["source_overlap_after"] is False
    assert "ردع عدوان" not in (meta.get("source_overlap_phrases_after") or [])
    # Content residue tokens should be gone from flagged signals.
    assert not any(tok in (meta.get("source_overlap_tokens_after") or []) for tok in ("استفاده", "اسناد", "تحیید"))


def test_flagged_tokens_excludes_protected() -> None:
    residue = detect_arabic_residue(
        "بررسی اسرار عملیات ردع العدوان",
        "عبدالله الأسعد و استفاده از اسناد دفاعی",
        source_text="بررسی اسرار عملیات ردع العدوان عبدالله الأسعد استفاده اسناد دفاعی",
    )
    flagged = _flagged_arabic_tokens(
        residue,
        "بررسی اسرار عملیات ردع العدوان Abdullah الأسعد و استفاده از اسناد دفاعی",
    )
    assert "ردع" not in flagged
    assert "عدوان" not in flagged
    assert "اسعد" not in flagged
    # A genuinely overlapping content token remains flagged.
    assert "استفاده" in flagged or "اسناد" in flagged or "دفاعی" in flagged


# ---------------------------------------------------------------------------
# B2-A: post-validation uses the same protected-name exemption as the first gate
# ---------------------------------------------------------------------------

PROTECTED_DRAFT = {
    **_base(),
    "headline_fa": "عبدالله در منطقه",
    "summary_fa": "المستشاره (مشاور) در دادگاه حاضر شد.",
}
PROTECTED_REPAIR = {
    "headline_fa": "عبدالله در منطقه حضور داشت",
    "summary_fa": "مشاور حقوقی دولت در دادگاه حاضر شد.",
}
PROTECTED_SOURCE = "عبدالله فی المنطقه"


@pytest.mark.asyncio
async def test_post_validation_keeps_a_single_token_protected_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B2-A: a field the first gate accepted is not thrown away one step later.

    The draft's flagged set is stubbed empty so the post-validation layer is the only
    remaining barrier: ``_source_overlap_tokens`` returns ``['عبدالله']``, a protected
    proper noun. The first gate exempts it; before B2-A post-validation did not.
    """
    import app.ai.summarizer as summ

    monkeypatch.setattr(summ, "_flagged_arabic_tokens", lambda *args, **kwargs: set())
    provider = _SequenceProvider([dict(PROTECTED_DRAFT), dict(PROTECTED_REPAIR)])

    analysis = await analyze_article(
        "Title", PROTECTED_SOURCE, "Source", provider=provider
    )

    meta = analysis.prompt_meta["language_repair"]
    assert meta["repair_outcome"] == "accepted"
    assert meta["attempts_detail"][0]["post_validation_rejected_fields"] == []
    assert meta["attempts_detail"][0]["fields"]["headline_fa"]["post_validation"] == "kept"
    assert analysis.headline_fa == PROTECTED_REPAIR["headline_fa"]


@pytest.mark.asyncio
async def test_single_token_protected_name_is_still_rejected_by_the_first_gate() -> None:
    """The exemption must not turn into a licence to keep Arabic text.

    With the real flagged set, the same single-token name is still rejected upstream:
    the first gate dominates and the original text is kept. This documents today's
    behaviour; it is not a change in the gate.
    """
    provider = _SequenceProvider([dict(PROTECTED_DRAFT), dict(PROTECTED_REPAIR), dict(PROTECTED_REPAIR)])

    analysis = await analyze_article(
        "Title", PROTECTED_SOURCE, "Source", provider=provider
    )

    meta = analysis.prompt_meta["language_repair"]
    assert meta["fields"]["headline_fa"] == "still_arabic"
    assert analysis.headline_fa == PROTECTED_DRAFT["headline_fa"]


@pytest.mark.asyncio
async def test_unprotected_arabic_phrase_is_still_rejected_after_b2a() -> None:
    """A real Arabic phrase is not protected by the new exemption."""
    draft = {
        **_base(),
        "headline_fa": "خبر کوتاه",
        "summary_fa": "المستشاره (مشاور) توضیح داد.",
    }
    candidate = {
        "headline_fa": "قوات التحالف در منطقه",
        "summary_fa": "مشاور حقوقی توضیح داد.",
    }
    provider = _SequenceProvider([dict(draft), dict(candidate), dict(candidate)])

    analysis = await analyze_article(
        "Title", "قوات التحالف فی المنطقه", "Source", provider=provider
    )

    meta = analysis.prompt_meta["language_repair"]
    assert meta["fields"]["headline_fa"] == "still_arabic"
    assert analysis.headline_fa == draft["headline_fa"]


# ---------------------------------------------------------------------------
# Root-cause fix unit: gloss common-word allowlist + accepted_partial outcome
# ---------------------------------------------------------------------------


def test_gloss_common_persian_word_is_not_flagged() -> None:
    # «بین‌المللی (ISF)»: «المللی» is a normal Persian word, not residue.
    report = detect_arabic_residue(
        "نیروی تثبیت بین\u200cالمللی (ISF) در نوار غزه",
        "",
    )
    assert "المللی" not in (report["signals"].get("parenthetical_gloss") or [])


def test_gloss_protected_proper_noun_is_not_flagged() -> None:
    report = detect_arabic_residue(
        "عبدالله الأسعد (مشاور) در منطقه",
        "",
    )
    assert "الأسعد" not in (report["signals"].get("parenthetical_gloss") or [])


@pytest.mark.asyncio
async def test_accepted_field_with_persistent_blocking_is_reported_as_accepted_partial() -> None:
    source = "أعلنت مصادر محلية أن فواتير الكهرباء في المنطقة ارتفعت"
    bad = {
        **_base(),
        "headline_fa": "المستشاره (مشاور) در دادگاه",
        "summary_fa": "النیابه (دادستانی) در منطقه.",
    }
    # Candidate fixes the headline but leaves the Arabic gloss in the summary.
    candidate = {
        "headline_fa": "مشاور حقوقی در دادگاه",
        "summary_fa": "النیابه (دادستانی) در منطقه.",
    }
    provider = _SequenceProvider([bad, dict(bad), candidate])
    analysis = await analyze_article("Title", source, "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is True
    assert meta["repair_validated"] is True
    assert meta["repair_outcome"] == "accepted_partial"
    assert meta["blocking_after"] is True
    assert meta["final_blocking"] is True
