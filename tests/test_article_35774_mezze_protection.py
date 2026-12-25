"""Regression tests for parked article 35774: context-bound «مطار المزه» protection.

The stored summary of article 35774 combined a genuine corrupted token
(«گردեց», with two Armenian letters), the proper place name «مطار المزه» and the
generic Arabic word «الحقیقه». Protection is bound to the complete place-name
phrase only: a standalone «المزه» stays detectable Arabic residue.
"""

from __future__ import annotations

from app.ai.persian_lint import (
    ARABIC_ALLOWED_TOKENS,
    detect_arabic_residue,
    is_protected_proper_noun_in_context,
)
from app.ai.summarizer import (
    _flagged_arabic_tokens,
    _has_unprotected_arabic_evidence,
    _repair_field_decision,
)

# Real stored text of article 35774 (2026-12-21).
SOURCE = (
    "هيئة المفقودين بسوريا: نتابع ملف مطار المزة ونتعهد بالحفاظ على \"الأدلة المحتملة\""
)
HEADLINE_REAL = (
    "هیئت ملی مفقودان در سوریه: پرونده مطار المزه را دنبال می‌کنیم و بر حفظ ادله احتمالی متعهد هستیم"
)
SUMMARY_REAL = (
    "به گزارش الجزیره عربی، هیئت ملی مفقودان در سوریه در بیانیه‌ای اعلام کرد که با همکاری مؤسسه "
    "«نگهبانان الحقیقه» در حال پیگیری پرونده مطار المزه نظامی در دمشق است و تیم‌های فنی آن طی "
    "هفته‌های گذشته عملیات معاینه و تحقق میدانی را با هدف حفاظت از اماکن مشکوک و نگهداری از ادله "
    "احتمالی انجام داده‌اند.\n"
    "این بیانیه پس از تجمع اعتراضی خانواده‌های مفقودان و زنان جست‌وجوگر سرنوشت عزیزانشان در روز "
    "شنبه در برابر مطار المزه صادر شد؛ تجمعی که همزمان با روز جهانی تکریم زنان جست‌وجوگر مفقودان "
    "برگزار گردեց و طی آن شرکت‌کنندگان خواستار توقف فعالیت‌های جاری در این فرودگاه و بررسی وجود "
    "احتمالی گورهای دسته‌جمعی و حمایت از ادله مربوط به بازداشت‌شدگان شدند.\n"
    "طبق گزارش‌های حقوقی و اسناد سازمان‌های ذی‌ربط، مطار المزه که در دوران حکومت پیشین برای "
    "مقاصد نظامی و اجرای احکام اعدام صادر شده از سوی دادگاه‌های میدانی استفاده می‌شد، اخیراً "
    "طرح‌هایی برای تغییر کاربری آن به فرودگاه بین‌المللی مدنی مطرح شده است که این امر نگرانی "
    "خانواده‌های مفقودان را در پی داشته است."
)


def test_complete_place_name_phrase_is_protected() -> None:
    text = "پرونده مطار المزه را دنبال می‌کنیم"
    report = detect_arabic_residue("", text)
    assert "المزه" not in report["signals"]["al_tokens"]
    assert is_protected_proper_noun_in_context(text, "المزه") is True


def test_equivalent_spelling_of_complete_phrase_is_protected() -> None:
    for phrase in ("مطار المزة", "مطار مزه"):
        text = f"پرونده {phrase} را دنبال می‌کنیم"
        report = detect_arabic_residue("", text)
        assert report["signals"]["al_tokens"] == []
        assert is_protected_proper_noun_in_context(text, phrase.split()[-1]) is True


def test_punctuation_between_phrase_words_does_not_form_protected_phrase() -> None:
    for text in (
        "پرونده مطار، المزه را دنبال می‌کنیم",
        "پرونده مطار؟ المزه را دنبال می‌کنیم",
    ):
        report = detect_arabic_residue("", text)
        assert "المزه" in report["signals"]["al_tokens"]
        assert is_protected_proper_noun_in_context(text, "المزه") is False


def test_zwnj_between_phrase_words_is_not_ordinary_space() -> None:
    text = "پرونده مطار\u200cالمزه را دنبال می‌کنیم"
    assert is_protected_proper_noun_in_context(text, "المزه") is False


def test_parenthetical_gloss_protects_only_phrase_occurrence() -> None:
    phrase_only = detect_arabic_residue("", "مطار المزه (فرودگاه)")
    assert phrase_only["signals"]["parenthetical_gloss"] == []

    mixed = detect_arabic_residue(
        "",
        "مطار المزه (فرودگاه) و درباره المزه (موضوع دیگر) توضیح داد.",
    )
    assert mixed["signals"]["parenthetical_gloss"] == ["المزه"]
    assert "المزه" in mixed["signals"]["al_tokens"]
    assert mixed["blocking"] is True


def test_parenthetical_gloss_occurrence_with_zwnj_before_phrase() -> None:
    text = (
        "می‌کنیم مطار المزه (فرودگاه) و درباره المزه (موضوع دیگر) توضیح می‌دهیم."
    )
    report = detect_arabic_residue("", text)
    assert report["signals"]["parenthetical_gloss"] == ["المزه"]
    assert "المزه" in report["signals"]["al_tokens"]
    assert report["blocking"] is True


def test_standalone_mezze_remains_detectable_arabic_residue() -> None:
    text = "این هیئت درباره المزه توضیح داد."
    report = detect_arabic_residue("", text)
    assert "المزه" in report["signals"]["al_tokens"]
    assert is_protected_proper_noun_in_context(text, "المزه") is False
    assert _has_unprotected_arabic_evidence(text) is True


def test_standalone_mezze_is_not_suppressed_next_to_protected_phrase() -> None:
    text = "پرونده مطار المزه دنبال شد و هیئت درباره المزه توضیح داد."
    report = detect_arabic_residue("", text)
    assert "المزه" in report["signals"]["al_tokens"]
    assert is_protected_proper_noun_in_context(text, "المزه") is False
    flagged = _flagged_arabic_tokens(report, text)
    assert "المزه" in flagged
    assert _has_unprotected_arabic_evidence(text) is True


def test_alhaqiqa_remains_detectable_and_not_allowlisted() -> None:
    text = "مؤسسه «نگهبانان الحقیقه» در سوریه فعال است."
    report = detect_arabic_residue("", text)
    assert "الحقیقه" in report["signals"]["al_tokens"]
    assert "الحقیقه" not in ARABIC_ALLOWED_TOKENS
    assert _has_unprotected_arabic_evidence(text) is True
    flagged = _flagged_arabic_tokens(report, text)
    assert "الحقیقه" in flagged
    draft = "مؤسسه نگهبانان الحقیقه فعال است."
    assert _repair_field_decision(draft, text, "", flagged) == (
        False,
        "still_arabic",
    )


def test_candidate_keeping_protected_phrase_and_fixing_residue_is_accepted() -> None:
    draft = "این هیئت درباره مطار المزه و پرونده الحقیقه توضیح داد."
    candidate = "این هیئت درباره مطار المزه و پرونده حقیقت توضیح داد."
    residue = detect_arabic_residue(draft, "")
    flagged = _flagged_arabic_tokens(residue, draft)
    assert "المزه" not in flagged
    assert "الحقیقه" in flagged
    assert _has_unprotected_arabic_evidence(candidate) is False
    assert _repair_field_decision(draft, candidate, "", flagged) == (True, "accepted")


def test_candidate_retaining_standalone_mezze_is_not_accepted() -> None:
    draft = "این هیئت درباره پرونده الحقیقه توضیح داد."
    candidate = "این هیئت درباره المزه و پرونده حقیقت توضیح داد."
    # No flagged token names «المزه»: the evidence gate must still reject it.
    assert _has_unprotected_arabic_evidence(candidate) is True
    assert _repair_field_decision(draft, candidate, "", set()) == (
        False,
        "still_arabic",
    )


def test_foreign_script_corrupted_token_still_blocks() -> None:
    report = detect_arabic_residue("خبر کوتاه", "این مراسم برگزار گردեց.")
    assert report["blocking"] is True
    assert report["level"] == "block"
    assert report["signals"]["foreign_script"] == ["گردեց"]


def test_original_article_combination_stays_blocking() -> None:
    report = detect_arabic_residue(HEADLINE_REAL, SUMMARY_REAL, source_text=SOURCE)
    assert report["blocking"] is True
    assert report["level"] == "block"
    assert report["signals"]["foreign_script"] == ["گردեց"]
    assert "الحقیقه" in report["signals"]["al_tokens"]
    assert "المزه" not in report["signals"]["al_tokens"]
    flagged = _flagged_arabic_tokens(report, f"{HEADLINE_REAL}\n{SUMMARY_REAL}")
    assert "الحقیقه" in flagged
    assert "المزه" not in flagged


def test_previously_protected_exact_name_keeps_baseline_al_token_behavior() -> None:
    # Baseline (67bb9658) reported «الأسعد» in al_tokens with no gloss and no block.
    # The Mezzeh fix must not change that pre-existing detector behavior.
    text = "پرونده الأسعد را دنبال می‌کنیم"
    report = detect_arabic_residue("", text)
    assert report["signals"]["al_tokens"] == ["الأسعد"]
    assert report["signals"]["parenthetical_gloss"] == []
    assert report["blocking"] is False
