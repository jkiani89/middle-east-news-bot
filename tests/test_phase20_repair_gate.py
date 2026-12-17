"""Phase 20-A: Arabic-to-Persian repair acceptance and validation gate.

Synthetic fixtures only; no external API or DB access.
"""

from __future__ import annotations

from typing import Any, Literal

import pytest

from app.ai import summarizer as summarizer_module
from app.ai.persian_lint import (
    PROTECTED_PROPER_NOUNS,
    _normalize_for_overlap,
    _source_overlap_tokens,
    detect_arabic_residue,
)
from app.ai.provider import BaseAIProvider
from app.ai.summarizer import (
    NewsAnalysis,
    _attempt_repair,
    _build_language_repair_prompt,
    _flagged_arabic_tokens,
    _has_unprotected_arabic_evidence,
    _overlap_improves,
    _repair_field_decision,
    _residual_overlap_items,
    analyze_article,
)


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
    assert "overlap_error" in str(meta["fields"])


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
    # Overlap-only words are not residue evidence: the default set leaves them out.
    assert not ({"استفاده", "اسناد", "دفاعی"} & flagged)
    # They stay available for reporting, so a real overlap can still be inspected.
    flagged_with_overlap = _flagged_arabic_tokens(
        residue,
        "بررسی اسرار عملیات ردع العدوان Abdullah الأسعد و استفاده از اسناد دفاعی",
        include_overlap=True,
    )
    assert {"استفاده", "اسناد", "دفاعی"} & flagged_with_overlap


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
async def test_single_token_protected_name_is_not_a_reason_to_reject_a_repair() -> None:
    """The exemption must not turn into a licence to keep Arabic text.

    This test used to assert that the repaired candidate was rejected, because every
    source-overlap token was treated as residue. Article 31125 showed that rule threw
    away a correct translation, so the candidate that removes the gloss is accepted
    now. Real Arabic is still rejected: see the two tests below.
    """
    provider = _SequenceProvider([dict(PROTECTED_DRAFT), dict(PROTECTED_REPAIR), dict(PROTECTED_REPAIR)])

    analysis = await analyze_article(
        "Title", PROTECTED_SOURCE, "Source", provider=provider
    )

    meta = analysis.prompt_meta["language_repair"]
    assert meta["fields"]["headline_fa"] == "accepted"
    assert analysis.headline_fa == PROTECTED_REPAIR["headline_fa"]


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


# ---------------------------------------------------------------------------
# Article 31125: overlap must improve, not disappear
# ---------------------------------------------------------------------------

SHARED_SOURCE = (
    "وقال المسؤول إن منظمة التعاون الاقتصادی عقدت اجتماعها بحضور رئیس الحکومة فی العاصمة."
)
SHARED_FIXED = (
    "این مقام گفت که سازمان همکاری اقتصادی نشست خود را با حضور رئیس‌جمهور در پایتخت برگزار کرد."
)


def test_correct_persian_translation_with_shared_words_is_accepted() -> None:
    """«اقتصادی» and «رئیس‌جمهور» are Persian too; keeping them is not residue.

    The draft still carries Arabic words; the repair removes them and keeps only the
    words that both languages share, so overlap falls and the field is accepted.
    """
    draft = "منظمه التعاون الاقتصادی و رئیس الحکومه در پایتخت."
    accepted, reason = _repair_field_decision(draft, SHARED_FIXED, SHARED_SOURCE, set())
    assert (accepted, reason) == (True, "accepted")


def test_candidate_that_keeps_arabic_residue_is_still_rejected() -> None:
    accepted, reason = _repair_field_decision(
        "منابع محلی از افزایش قیمت گفتند.",
        "منابع محلی گفتند که فواتیر برق افزایش یافته است.",
        SHARED_SOURCE,
        {"فواتیر"},
    )
    assert (accepted, reason) == (False, "still_arabic")


def test_gloss_candidate_is_still_rejected() -> None:
    accepted, reason = _repair_field_decision(
        "خبر کوتاه",
        "المستشاره (مشاور حقوقی) در دادگاه حاضر شد.",
        SHARED_SOURCE,
        set(),
    )
    assert (accepted, reason) == (False, "still_arabic")


def test_candidate_with_more_overlap_than_the_draft_is_rejected() -> None:
    worse = "منظمه التعاون الاقتصادی و رئیس الحکومه در پایتخت."
    accepted, reason = _repair_field_decision("خبر کوتاه در پایتخت", worse, SHARED_SOURCE, set())
    assert (accepted, reason) == (False, "still_arabic")


def test_unchanged_candidate_is_rejected_by_the_overlap_rule() -> None:
    draft = "منظمه التعاون الاقتصادی در پایتخت."
    accepted, reason = _repair_field_decision(draft, draft, SHARED_SOURCE, set())
    assert (accepted, reason) == (False, "still_arabic")


R1_DRAFT = "منظمه التعاون الاقتصادی نشست خود را در پایتخت برگزار کرد."


def test_candidate_that_drops_one_shared_word_but_keeps_arabic_is_rejected() -> None:
    """R-1 from the phase-1 audit: a smaller overlap alone must not pass.

    Deleting «اقتصادی» lowers the overlap, but «التعاون» is still untranslated. The
    detector does not block on that word alone, so the gate must check the evidence
    itself.
    """
    candidate = R1_DRAFT.replace("اقتصادی ", "")
    assert "التعاون" in candidate
    accepted, reason = _repair_field_decision(R1_DRAFT, candidate, SHARED_SOURCE, set())
    assert (accepted, reason) == (False, "still_arabic")


def test_candidate_with_arabic_words_and_no_marker_is_rejected() -> None:
    candidate = "منظمه التعاون نشست خود را در پایتخت برگزار کرد."
    accepted, reason = _repair_field_decision(R1_DRAFT, candidate, SHARED_SOURCE, set())
    assert (accepted, reason) == (False, "still_arabic")


def test_protected_proper_noun_alone_does_not_reject_the_candidate() -> None:
    source = "وقال عبدالله الأسعد إن منظمة التعاون الاقتصادی عقدت اجتماعها فی العاصمة."
    candidate = "عبدالله الأسعد گفت که سازمان همکاری اقتصادی نشست خود را برگزار کرد."
    accepted, reason = _repair_field_decision(R1_DRAFT, candidate, source, set())
    assert (accepted, reason) == (True, "accepted")


def test_persian_preposition_khallal_is_not_treated_as_arabic_evidence() -> None:
    """«در خلال» is ordinary Persian; it must not reject a correct translation."""
    draft = "در خلال این نشست، منظمه التعاون الاقتصادی حاضر بود."
    candidate = "در خلال این نشست، سازمان همکاری اقتصادی حاضر بود."
    accepted, reason = _repair_field_decision(draft, candidate, SHARED_SOURCE, set())
    assert (accepted, reason) == (True, "accepted")


def test_gate_and_post_validation_use_the_same_evidence_rule() -> None:
    candidate = R1_DRAFT.replace("اقتصادی ", "")
    gate = _repair_field_decision(R1_DRAFT, candidate, SHARED_SOURCE, set())
    # Exactly the predicate ``_attempt_repair`` applies after the first gate.
    post_validation = (
        not detect_arabic_residue(candidate, "", source_text=SHARED_SOURCE)["blocking"]
        and _overlap_improves(R1_DRAFT, candidate, SHARED_SOURCE)
    )
    assert gate == (False, "still_arabic")
    assert post_validation is False


def test_detector_error_returns_controlled_rejection(monkeypatch: pytest.MonkeyPatch) -> None:
    """R-1.1: a detector error rejects the candidate instead of escaping the gate."""

    def _boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("detector failed")

    monkeypatch.setattr(summarizer_module, "detect_arabic_residue", _boom)
    assert _has_unprotected_arabic_evidence(SHARED_FIXED) is True
    assert _overlap_improves(R1_DRAFT, SHARED_FIXED, SHARED_SOURCE) is False
    assert _repair_field_decision(R1_DRAFT, SHARED_FIXED, SHARED_SOURCE, set()) == (
        False,
        "detector_error",
    )


def test_empty_source_with_unprotected_al_token_is_rejected() -> None:
    """R-1 hardening: an empty source must not disable the Arabic evidence check."""
    candidate = "منظمه التعاون نشست خود را در پایتخت برگزار کرد."
    assert _has_unprotected_arabic_evidence(candidate) is True
    accepted, reason = _repair_field_decision(R1_DRAFT, candidate, "", set())
    assert (accepted, reason) == (False, "still_arabic")
    post_validation = (
        not detect_arabic_residue(candidate, "", source_text="")["blocking"]
        and _overlap_improves(R1_DRAFT, candidate, "")
    )
    assert post_validation is False


def test_empty_source_with_correct_persian_translation_is_accepted() -> None:
    """R-1 hardening: with no Arabic evidence, empty source keeps the old behavior."""
    assert _has_unprotected_arabic_evidence(SHARED_FIXED) is False
    assert _overlap_improves(R1_DRAFT, SHARED_FIXED, "") is True
    accepted, reason = _repair_field_decision(R1_DRAFT, SHARED_FIXED, "", set())
    assert (accepted, reason) == (True, "accepted")


def test_overlap_calculation_error_rejects_the_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R-1 hardening: an overlap error must fail closed, not accept the candidate."""

    def _boom(*args: Any, **kwargs: Any) -> list[str]:
        raise RuntimeError("overlap failed")

    monkeypatch.setattr(summarizer_module, "_residual_overlap_items", _boom)
    assert _overlap_improves(R1_DRAFT, SHARED_FIXED, SHARED_SOURCE) is False
    accepted, reason = _repair_field_decision(R1_DRAFT, SHARED_FIXED, SHARED_SOURCE, set())
    assert (accepted, reason) == (False, "overlap_error")


def test_detector_still_blocks_the_31125_output() -> None:
    """The publication gate is unchanged: this text still blocks on the gloss."""
    headline = (
        "برگزاری نشست سه‌جانبه سران چین، روسیه و آمریکا در شنژن و بررسی تحولات داخلی حزب کمونیست چین"
    )
    summary = (
        "به گزارش شبکه الجزیره، مقاله منتشرشده به بررسی رویکرد «الثوره الذاتیه» (انقلاب ذاتی) "
        "و مدیریت داخلی حزب کمونیست چین پرداخته و به برگزاری نشست قا‌دندان منظمه التعاون "
        "الاقتصادی لمنطقه آسیا-الباسیفیک (أبیک) در شهر شنژن اشاره کرده است."
    )
    report = detect_arabic_residue(headline, summary)
    assert report["blocking"] is True
    assert report["score"] == 4
    assert report["signals"]["parenthetical_gloss"] == ["الذاتیه", "الباسیفیک"]


def test_repair_hint_does_not_offer_shared_words_as_residue() -> None:
    residue = {
        "signals": {
            "al_tokens": ["الثوره"],
            "markers": [],
            "parenthetical_gloss": ["الذاتیه"],
            "source_overlap_tokens": ["اقتصادی", "رئیس"],
            "source_overlap_phrases": ["تعاون اقتصادی"],
        }
    }
    analysis = NewsAnalysis.model_validate(_base())
    prompt = _build_language_repair_prompt(analysis, residue, "عنوان", "متن")
    head = prompt.split("<<<UNTRUSTED_SOURCE_ARTICLE>>>")[0]
    assert "الذاتیه" in head
    assert "رئیس" not in head
    assert "اقتصادی" not in head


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


# ---------------------------------------------------------------------------
# R-1.1 corrective hardening: leak phrases, خلال, detector failures
# ---------------------------------------------------------------------------


def test_r11_empty_source_with_leak_phrase_is_rejected() -> None:
    candidate = "این گزارش درباره سلاح الجو است."
    residue = detect_arabic_residue("عنوان", candidate)
    assert residue["blocking"] is False
    assert residue["signals"]["leak_phrases"] == ["سلاح الجو"]
    assert "سلاح الجو" in _flagged_arabic_tokens(residue)
    assert _has_unprotected_arabic_evidence(candidate) is True
    assert _repair_field_decision("خبر کوتاه درباره سلاح الجو", candidate, "", set()) == (
        False,
        "still_arabic",
    )


def test_r11_non_empty_source_decreasing_overlap_with_leak_phrase_is_rejected() -> None:
    source = "وقال المسؤول إن سلاح الجو قصف منظمة التعاون الاقتصادی فی العاصمة."
    draft = "منظمه التعاون الاقتصادی گفت که سلاح الجو قصف کرد."
    candidate = "این مقام گفت که سلاح الجو حمله کرد."
    assert len(_residual_overlap_items(draft, source)) > len(
        _residual_overlap_items(candidate, source)
    )
    assert _overlap_improves(draft, candidate, source) is False
    assert _repair_field_decision(draft, candidate, source, set()) == (False, "still_arabic")


def test_r11_persian_khallal_with_real_flagged_set_is_accepted() -> None:
    draft = "در خلال این نشست، منظمه التعاون الاقتصادی حاضر بود."
    candidate = "در خلال این نشست، سازمان همکاری اقتصادی حاضر بود."
    residue = detect_arabic_residue(draft, "")
    flagged = _flagged_arabic_tokens(residue, draft)
    assert "خلال" not in flagged
    assert "التعاون" in flagged or "الاقتصادی" in flagged
    assert _repair_field_decision(draft, candidate, SHARED_SOURCE, flagged) == (
        True,
        "accepted",
    )


def test_r11_khallal_post_validation_uses_same_rule() -> None:
    draft = "در خلال این نشست، منظمه التعاون الاقتصادی حاضر بود."
    candidate = "در خلال این نشست، سازمان همکاری اقتصادی حاضر بود."
    residue = detect_arabic_residue(draft, "")
    flagged = _flagged_arabic_tokens(residue, draft)
    accepted, reason = _repair_field_decision(draft, candidate, SHARED_SOURCE, flagged)
    assert (accepted, reason) == (True, "accepted")
    field_residue = detect_arabic_residue(candidate, "", source_text=SHARED_SOURCE)
    assert field_residue["blocking"] is False
    assert _overlap_improves(draft, candidate, SHARED_SOURCE) is True


def test_r11_arabic_residue_alongside_khallal_is_still_rejected() -> None:
    draft = "در خلال این نشست، منظمه التعاون الاقتصادی حاضر بود."
    candidate = "در خلال این نشست، منظمه التعاون حاضر بود."
    residue = detect_arabic_residue(draft, "")
    flagged = _flagged_arabic_tokens(residue, draft)
    assert _repair_field_decision(draft, candidate, SHARED_SOURCE, flagged) == (
        False,
        "still_arabic",
    )


def test_r11_protected_proper_noun_is_exempt_from_evidence_helper() -> None:
    assert _has_unprotected_arabic_evidence("عبدالله الأسعد (مشاور) در منطقه") is False


def test_r11_helper_exception_in_overlap_improves_rejects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("helper failed")

    monkeypatch.setattr(summarizer_module, "_has_unprotected_arabic_evidence", _boom)
    assert _overlap_improves(R1_DRAFT, SHARED_FIXED, SHARED_SOURCE) is False
    assert _repair_field_decision(R1_DRAFT, SHARED_FIXED, SHARED_SOURCE, set()) == (
        False,
        "detector_error",
    )


@pytest.mark.asyncio
async def test_r11_detector_exception_during_attempt_1_is_controlled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = NewsAnalysis.model_validate(
        {**_base(), "headline_fa": R1_DRAFT, "summary_fa": R1_DRAFT}
    )
    residue = detect_arabic_residue(analysis.headline_fa, analysis.summary_fa)
    provider = _SequenceProvider(
        [{"headline_fa": SHARED_FIXED, "summary_fa": SHARED_FIXED}]
    )

    def _boom(*args: Any, **kwargs: Any) -> dict[str, Any]:
        raise RuntimeError("detector failed")

    monkeypatch.setattr(summarizer_module, "detect_arabic_residue", _boom)
    merged, outcome, validated, decisions, changed, after, model, supplied, rejection, detail = (
        await _attempt_repair(
            analysis, residue, "Title", "Body", SHARED_SOURCE, provider, None, None
        )
    )
    assert outcome == "error"
    assert validated is False
    assert changed == {}
    assert merged.headline_fa == analysis.headline_fa
    assert merged.summary_fa == analysis.summary_fa
    assert decisions == {"headline_fa": "detector_error", "summary_fa": "detector_error"}
    assert after == residue
    assert detail["error"] == "detector_error"


@pytest.mark.asyncio
async def test_r11_detector_exception_during_post_validation_is_controlled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = NewsAnalysis.model_validate(
        {**_base(), "headline_fa": R1_DRAFT, "summary_fa": R1_DRAFT}
    )
    residue = detect_arabic_residue(analysis.headline_fa, analysis.summary_fa)
    provider = _SequenceProvider(
        [{"headline_fa": SHARED_FIXED, "summary_fa": SHARED_FIXED}]
    )
    real_detect = summarizer_module.detect_arabic_residue
    calls = {"n": 0}

    def _flaky(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] >= 6:
            raise RuntimeError("post-validation detector failed")
        return real_detect(*args, **kwargs)

    monkeypatch.setattr(summarizer_module, "detect_arabic_residue", _flaky)
    merged, outcome, validated, decisions, changed, after, model, supplied, rejection, detail = (
        await _attempt_repair(
            analysis, residue, "Title", "Body", SHARED_SOURCE, provider, None, None
        )
    )
    assert outcome == "error"
    assert validated is False
    assert changed == {}
    assert merged.headline_fa == analysis.headline_fa
    assert merged.summary_fa == analysis.summary_fa
    assert detail["error"] == "detector_error"


@pytest.mark.asyncio
async def test_r11_detector_exception_during_attempt_2_exception_handler_is_contained(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad = {
        **_base(),
        "headline_fa": "المستشاره (مشاور) در دادگاه",
        "summary_fa": "المستشاره (مشاور) در دادگاه",
    }
    provider = _SequenceProvider([dict(bad)])
    real_detect = summarizer_module.detect_arabic_residue
    calls = {"n": 0}

    def _flaky(*args: Any, **kwargs: Any) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] >= 2:
            raise RuntimeError("attempt 2 detector failed")
        return real_detect(*args, **kwargs)

    async def _fake_attempt_repair(
        analysis: NewsAnalysis,
        residue: dict[str, Any],
        title: str,
        body: str,
        source_text: str,
        provider: BaseAIProvider,
        article_id: int | None,
        source_id: int | None,
        latin_leakage_mode: str = "log",
    ) -> tuple[Any, ...]:
        after1 = {"blocking": True, "score": 3, "level": "block", "signals": {}}
        return (
            analysis,
            "unchanged",
            False,
            {"headline_fa": "still_arabic", "summary_fa": "still_arabic"},
            {},
            after1,
            "model-1",
            ["headline_fa", "summary_fa"],
            None,
            {
                "outcome": "unchanged",
                "supplied_fields": ["headline_fa", "summary_fa"],
                "changed_fields": [],
                "post_validation_rejected_fields": [],
                "fields": {},
                "rejection": None,
            },
        )

    monkeypatch.setattr(summarizer_module, "detect_arabic_residue", _flaky)
    monkeypatch.setattr(summarizer_module, "_attempt_repair", _fake_attempt_repair)
    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]
    assert meta["attempts"] == 2
    # R-1.2: attempt 2 reuses the last known residue and does not call the detector again.
    assert meta["outcomes"] == ["unchanged", "unchanged"]
    assert calls["n"] == 1
    assert meta["final_blocking"] is True


def test_r121_no_module_level_last_known_state() -> None:
    assert not hasattr(summarizer_module, "_last_known_residue")
    assert not hasattr(summarizer_module, "_last_known_text")


@pytest.mark.asyncio
async def test_r121_concurrent_state_isolation(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    from collections import defaultdict

    source = "أعلنت مصادر محلية أن فواتير الكهرباء في المنطقة ارتفعت"
    bad_a = {
        **_base(),
        "headline_fa": "المستشاره (مشاور حقوقی) الف",
        "summary_fa": "المستشاره (مشاور حقوقی) در دادگاه.",
    }
    unchanged_a = {"headline_fa": bad_a["headline_fa"], "summary_fa": bad_a["summary_fa"]}
    bad_b = {
        **_base(),
        "headline_fa": "المستشاره ( consultancy ) ب".replace("consultancy", "مشاور حقوقی"),
        "summary_fa": "المستشاره (مشاور حقوقی) در دادگاه.",
    }
    unchanged_b = {"headline_fa": bad_b["headline_fa"], "summary_fa": bad_b["summary_fa"]}

    class _YieldingProvider(_SequenceProvider):
        async def generate_json(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
            await asyncio.sleep(0.001)
            return await super().generate_json(*args, **kwargs)

    provider_a = _YieldingProvider([bad_a, unchanged_a, unchanged_a])
    provider_b = _YieldingProvider([bad_b, unchanged_b, unchanged_b])

    original_detect = summarizer_module.detect_arabic_residue

    def _fake_detect(headline: str, summary: str, source_text: str | None = None) -> dict[str, Any]:
        report = original_detect(headline, summary, source_text=source_text)
        report = dict(report)
        signals = dict(report.get("signals") or {})
        signals["state_id"] = headline
        report["signals"] = signals
        return report

    monkeypatch.setattr(summarizer_module, "detect_arabic_residue", _fake_detect)

    repair_calls: list[tuple[str, str | None]] = []
    original_attempt = summarizer_module._attempt_repair

    async def _wrapped_attempt(*args: Any, **kwargs: Any) -> Any:
        analysis_arg = args[0]
        residue_arg = args[1] if len(args) > 1 else kwargs.get("residue")
        state_id = None
        if isinstance(residue_arg, dict):
            state_id = (residue_arg.get("signals") or {}).get("state_id")
        repair_calls.append((analysis_arg.headline_fa, state_id))
        return await original_attempt(*args, **kwargs)

    monkeypatch.setattr(summarizer_module, "_attempt_repair", _wrapped_attempt)

    results = await asyncio.gather(
        analyze_article("Title", source, "Source", provider=provider_a),
        analyze_article("Title", source, "Source", provider=provider_b),
    )

    for analysis in results:
        meta = analysis.prompt_meta["language_repair"]
        assert meta["attempts"] == 2

    by_headline: dict[str, list[str | None]] = defaultdict(list)
    for headline, state_id in repair_calls:
        by_headline[headline].append(state_id)

    assert len(by_headline) == 2
    for headline, state_ids in by_headline.items():
        assert len(state_ids) == 2, state_ids
        assert all(state_id == headline for state_id in state_ids), (headline, state_ids)
