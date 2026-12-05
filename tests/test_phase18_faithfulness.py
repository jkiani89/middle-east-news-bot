"""Phase 18: independent faithfulness measures, pinned to the Phase 17 live defects.

Three measures, each with a positive and a negative case so a "pass" cannot come from a
detector that fires on everything:

* a precise figure turned into «میلیون‌ها» (source «3.5 ملايين صورة»);
* an Arabic phrase left in published Persian («سلاح الجو الملکی», «قوات التحالف»);
* a meaning change (source «غارات» airstrikes -> «غارت» looting).

They report findings only; nothing here changes a text, a status or a stored record.
"""

from __future__ import annotations

from app.ai.faithfulness import (
    detect_known_mistranslations,
    detect_vague_number_loss,
    loses_negation,
    negation_count,
)
from app.ai.persian_lint import detect_arabic_residue


# ── precise figure -> vague quantity ─────────────────────────────────────────
def test_three_and_a_half_million_turned_into_millions_is_reported() -> None:
    hits = detect_vague_number_loss(
        "رفع الجيش الإسرائيلي 3.5 ملايين صورة إلى خوادم أمازون.",
        "ارتش اسرائیل میلیون‌ها تصویر را به سرورهای آمازون منتقل کرده است.",
    )
    assert hits == [{"value": 3_500_000.0, "vague_form": "میلیون ها"}]


def test_the_same_figure_kept_precisely_is_not_reported() -> None:
    assert (
        detect_vague_number_loss(
            "رفع 3.5 ملايين صورة.",
            "ارتش اسرائیل ۳٫۵ میلیون تصویر را منتقل کرده است.",
        )
        == []
    )


def test_a_vague_quantity_with_no_precise_source_figure_is_not_reported() -> None:
    assert detect_vague_number_loss("ملايين الصور", "میلیون‌ها تصویر") == []


def test_figures_below_one_thousand_are_left_to_the_number_checker() -> None:
    assert detect_vague_number_loss("3 أسيرات", "چند اسیر زن") == []


def test_a_precise_figure_kept_elsewhere_is_not_reported() -> None:
    """«۳.۵ میلیون» present in the text means the figure was not lost."""
    assert (
        detect_vague_number_loss(
            "3.5 ملايين صورة و 73 ألف جندي.",
            "۳٫۵ میلیون تصویر؛ ارتش ۷۳ هزار نفر دارد و میلیون‌ها فایل دیگر نیز هست.",
        )
        == []
    )


# ── negation survives a rewrite ──────────────────────────────────────────────
def test_negation_count_sees_prefixes_and_denial_verbs() -> None:
    assert negation_count("این ادعا تأیید نشده است و او مسئول نیست.") == 2
    assert negation_count("گزارش تکذیب شد و مقام‌ها انکار کردند.") == 2
    assert negation_count("ارتش اعلام کرد که حمله انجام شده است.") == 0


def test_losing_a_denial_is_detected_and_keeping_it_is_not() -> None:
    draft = "این ادعا تأیید نشده است و او مسئول نیست."
    assert loses_negation(draft, "این ادعا تأیید نشده است و او مسئول است.") is True
    assert loses_negation(draft, "این ادعا تأیید نشده و او مسئول نیست.") is False


# ── meaning change ───────────────────────────────────────────────────────────
def test_gharat_translated_as_looting_is_reported() -> None:
    assert detect_known_mistranslations(
        "شنّت طائرات التحالف غارات على مواقع الحوثيين.",
        "جنگنده‌های ائتلاف غارت‌هایی علیه مواضع حوثی‌ها انجام دادند.",
    ) == ["gharat_looting"]


def test_the_correct_rendering_of_gharat_is_not_reported() -> None:
    assert (
        detect_known_mistranslations(
            "شنّت طائرات التحالف غارات على مواقع الحوثيين.",
            "جنگنده‌های ائتلاف حملات هوایی علیه مواضع حوثی‌ها انجام دادند.",
        )
        == []
    )


def test_a_text_without_the_source_term_is_never_reported() -> None:
    assert detect_known_mistranslations("انفجارات في صنعاء.", "غارت در بازار صنعا") == []


# ── Arabic phrases left in Persian ───────────────────────────────────────────
def test_the_real_leaked_phrases_are_reported_as_a_warning() -> None:
    residue = detect_arabic_residue(
        "آمادگی نظامی بریتانیا",
        "همچنین سلاح الجو الملکی انتقال هواپیماها را آغاز کرده و قوات التحالف نیز آماده است.",
    )
    assert residue["signals"]["leak_phrases"] == ["سلاح الجو", "قوات التحالف"]
    assert residue["level"] == "warn"
    # Report-only: a leak is evidence, not a policy change decided by this module.
    assert residue["blocking"] is False


def test_clean_persian_with_an_allowlisted_place_name_is_not_reported() -> None:
    residue = detect_arabic_residue(
        "اخطار تخریب برای دو ساختمان در الخلیل",
        "ارتش اسرائیل به مالکان دو ساختمان در الخلیل اخطار تخریب داد و شهرداری پاسخ داد.",
    )
    assert residue["signals"]["leak_phrases"] == []
    assert residue["level"] in {"none", "log"}
