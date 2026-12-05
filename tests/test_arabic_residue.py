"""Phase P1: untranslated-Arabic detection and the terminology prompt block.

The gate exists because the language guard in ``summarizer`` only rejects Arabic
*orthography*: real output «المستشاره القانونیه للحکومه (مشاور حقوقی دولت)» passed it
with ``arabic_char_hits = 0``. Equally important, the gate must never fire on Arabic
proper nouns that are correct Persian usage (الجزیره، الاهلی، الهلال) or on personal
names (علی), so most of these tests are negative ones.
"""

from __future__ import annotations

from app.ai.persian_lint import detect_arabic_residue
from app.editorial.glossary import canonicalize_approved_names, glossary_for_prompt


def test_parenthetical_self_gloss_blocks_publication() -> None:
    """The real 2026-11-29 failure (article 12928): Arabic term left in place and
    glossed in parentheses instead of translated."""
    result = detect_arabic_residue(
        "تردید قضات دادگاه مرکزی قدس در اتهامات بنیامین نتنیاهو",
        "المستشاره القانونیه للحکومه (مشاور حقوقی دولت) و النیابه العامه (دادستانی کل) "
        "با گزینه‌های دشواری مواجه شده‌اند.",
    )
    assert result["blocking"] is True
    assert result["level"] == "block"
    assert result["signals"]["parenthetical_gloss"]


def test_outlet_and_club_names_never_block() -> None:
    """الجزیره is the source's own name; الاهلی/الهلال/النصر are clubs written the
    same way in Persian. A bare «ال» must not turn them into untranslated text."""
    for text in (
        "شبکه الجزیره گزارش داد که مذاکرات ادامه دارد.",
        "باشگاه الاهلی و الهلال و النصر در لیگ عربستان.",
        "الاتحاد و الشباب نیز بیانیه دادند.",
    ):
        result = detect_arabic_residue("خبر کوتاه درباره فوتبال", text)
        assert result["blocking"] is False, text
        assert result["level"] in {"none", "log"}, text
        assert "الجزیره" not in result["signals"]["al_tokens"]


def test_clean_persian_scores_nothing() -> None:
    result = detect_arabic_residue(
        "نشست منطقه‌ای در ژنو برگزار شد",
        "هیئت‌های منطقه‌ای درباره آتش‌بس گفت‌وگو کردند و بیانیه‌ای منتشر نشد.",
    )
    assert result["level"] == "none"
    assert result["score"] == 0
    assert result["blocking"] is False


def test_persian_words_starting_with_al_are_not_evidence() -> None:
    result = detect_arabic_residue(
        "البته این خبر تأیید نشده است",
        "التماس و الزام و التزام در متن گزارش دیده می‌شود.",
    )
    assert result["level"] == "none"
    assert result["signals"]["al_tokens"] == []


def test_person_name_ali_is_not_a_marker() -> None:
    result = detect_arabic_residue(
        "علی خامنه‌ای سخن گفت",
        "علی لاریجانی هم در پاسخ توضیح داد.",
    )
    assert result["blocking"] is False
    assert result["signals"]["markers"] == []


def test_arabic_function_words_alone_warn_without_blocking() -> None:
    """Two Arabic function words are strong evidence but not strong enough to park an
    article on their own; the level stays below block."""
    result = detect_arabic_residue("خبر", "وقال مسؤول ان هذا جيد.")
    assert result["blocking"] is False
    assert result["level"] in {"warn", "log"}


def test_terms_block_is_injected_separately_from_names() -> None:
    block, meta = glossary_for_prompt("مضيق هرمز وقارب صيد", "")
    assert "term-hormuz" in meta["terms"]
    assert "term-fishing-boat" in meta["terms"]
    assert "تنگه هرمز" in block
    assert "قایق ماهیگیری" in block
    assert meta["entries"] == []


def test_no_glossary_match_returns_no_block() -> None:
    block, meta = glossary_for_prompt("هیچ‌یک از این واژه‌ها در واژه‌نامه نیست", "")
    assert block == ""
    assert meta["entries"] == []
    assert meta["terms"] == []


def test_review_required_terms_are_never_injected() -> None:
    _, meta = glossary_for_prompt("ستارلينك", "")
    assert "term-starlink" not in meta["terms"]


def test_context_required_terms_stay_prompt_only() -> None:
    """A context-dependent term is guidance for the model; it must never become a
    global replacement, which would rewrite sentences where it means something else."""
    text = "مضیق هرمز و مشاطئ و عسکرة"
    once = canonicalize_approved_names(text)
    assert "تنگه هرمز" not in once
    assert once == canonicalize_approved_names(once)


def test_cyrillic_run_inside_a_persian_sentence_blocks() -> None:
    """Real published output: «جنگ‌های هجбри». Three Cyrillic letters inside a long
    Persian summary passed every existing gate, because the orthography guard measures a
    ratio over the whole field and the residue detector only looked for Arabic markers."""
    result = detect_arabic_residue(
        "آمادگی نظامی بریتانیا در پی افزایش تهدیدها",
        "این تغییرات واکنشی به افزایش تنش‌ها و خطرات ناشی از جنگ‌های هجбри و فعالیت‌های "
        "منسوب به روسیه در اروپا است. مقامات تأکید کرده‌اند که این اقدامات جنبه پیشگیرانه دارد.",
    )
    assert result["blocking"] is True
    assert result["level"] == "block"
    assert "هجбри" in result["signals"]["foreign_script"]


def test_latin_acronyms_are_not_foreign_script() -> None:
    """NATO, EU, AP and model names are legitimate in Persian copy; only non-Latin,
    non-Perso-Arabic scripts count as contamination."""
    result = detect_arabic_residue(
        "نشست فرماندهان ناتو در بروکسل",
        "نمایندگان NATO و اتحادیه اروپا (EU) با اشاره به گزارش AP دیدار کردند.",
    )
    assert result["signals"]["foreign_script"] == []
    assert result["blocking"] is False


def test_persian_quotation_marks_and_half_spaces_are_not_foreign_script() -> None:
    result = detect_arabic_residue(
        "گزارش وزارت دفاع",
        "سخنگو گفت: «هیچ‌کدام از این ادعاها تأیید نشده است» و افزود که بررسی ادامه دارد.",
    )
    assert result["signals"]["foreign_script"] == []
    assert result["level"] == "none"
