"""Phase 3 / C-2: coverage of the source's important facts, measured not guessed."""

from __future__ import annotations

import json

import pytest

from app.ai import coverage_check
from app.ai.coverage_check import (
    MAX_ITEMS_PER_CATEGORY,
    MIN_BODY_CHARS,
    build_coverage_brief,
    check_coverage,
    safe_check_coverage,
)
from app.editorial.glossary import Glossary, GlossaryEntry

FILLER = (
    "وقال مسؤول كبير إن التحقيقات مستمرة في عدة مدن، وإن السلطات المحلية تعمل على "
    "تقييم الأضرار التي لحقت بالمباني والمنشآت الحيوية في المنطقة. "
)


def _body(*lines: str) -> str:
    """A source long enough to be scored (an RSS summary never is)."""
    text = " ".join(lines)
    while len(text) < MIN_BODY_CHARS + 50:
        text += FILLER
    return text


def _glossary() -> Glossary:
    return Glossary(
        version=1,
        entries=(
            GlossaryEntry(
                id="putin",
                kind="person",
                canonical_fa="ولادیمیر پوتین",
                source_forms=("بوتين",),
            ),
            GlossaryEntry(
                id="un",
                kind="organization",
                canonical_fa="سازمان ملل متحد",
                source_forms=("الأمم المتحدة",),
                variants_fa=("سازمان ملل",),
            ),
            GlossaryEntry(
                id="tehran",
                kind="place",
                canonical_fa="تهران",
                source_forms=("طهران",),
            ),
        ),
    )


def test_figures_are_scored_against_the_persian_output() -> None:
    report = check_coverage(
        headline="تیتر",
        summary="در این حادث ۱۲۰۰ نفر زخمی شدند.",
        source_title="عنوان",
        source_body=_body("أعلن المسؤول أن 1200 شخص أصيبوا في الحادث."),
    )

    figures = report["categories"]["figures"]
    assert report["status"] == "ok"
    assert "1200" in figures["required"]
    assert "1200" in figures["covered"]
    assert figures["missing"] == []


def test_calendar_year_is_a_date_not_a_figure() -> None:
    report = check_coverage(
        headline="تیتر",
        summary="این حادث روز گذشته رخ داد.",
        source_title="عنوان",
        source_body=_body("وقع الحادث في سنة 2026 في العاصمة."),
    )

    assert report["categories"]["figures"]["required"] == []


def test_dates_are_mapped_to_their_persian_form() -> None:
    report = check_coverage(
        headline="تیتر",
        summary="این نشست روز جمعه در ژانویه برگزار شد.",
        source_title="عنوان",
        source_body=_body("عقد الاجتماع يوم الجمعة في يناير بحضور عدد من المسؤولين."),
    )

    dates = report["categories"]["dates"]
    assert dates["required"] == ["جمعه", "ژانویه"]
    assert dates["covered"] == ["جمعه", "ژانویه"]
    assert dates["missing"] == []


def test_a_dropped_date_is_reported_as_missing() -> None:
    report = check_coverage(
        headline="تیتر",
        summary="این نشست در پایتخت برگزار شد.",
        source_title="عنوان",
        source_body=_body("عقد الاجتماع يوم الجمعة في يناير بحضور عدد من المسؤولين."),
    )

    assert report["categories"]["dates"]["missing"] == ["جمعه", "ژانویه"]


def test_glossary_entities_are_scored_by_kind() -> None:
    report = check_coverage(
        headline="تیتر",
        summary="ولادیمیر پوتین با مقام‌ها دیدار کرد و سازمان ملل متحد بیانیه‌ای منتشر کرد.",
        source_title="عنوان",
        source_body=_body("التقى بوتين بالمسؤولين، وأصدرت الأمم المتحدة بيانا، ووصل وفد إلى طهران."),
        glossary=_glossary(),
    )

    actors = report["categories"]["actors"]
    places = report["categories"]["places"]
    assert actors["required"] == ["ولادیمیر پوتین", "سازمان ملل متحد"]
    assert actors["covered"] == ["ولادیمیر پوتین", "سازمان ملل متحد"]
    assert places["required"] == ["تهران"]
    assert places["missing"] == ["تهران"]


def test_policy_details_are_bilingual_and_high_confidence() -> None:
    report = check_coverage(
        headline="تیتر",
        summary="مذاکرات آتش‌بس ادامه دارد.",
        source_title="عنوان",
        source_body=_body("تستمر مفاوضات وقف إطلاق النار، في وقت هددت فيه الحكومة بفرض عقوبات."),
        glossary=Glossary(version=1, entries=()),
    )

    policy = report["categories"]["policy_military"]
    assert policy["required"] == ["آتش‌بس", "تحریم", "مذاکرات"]
    assert policy["covered"] == ["آتش‌بس", "مذاکرات"]
    assert policy["missing"] == ["تحریم"]


def test_short_source_is_skipped_and_never_blocking() -> None:
    report = check_coverage(
        headline="تیتر",
        summary="خلاصه",
        source_title="عنوان",
        source_body="متن کوتاه خبرگزاری که به عنوان خلاصهٔ خبر منتشر شده است.",
    )

    assert report["status"] == "skipped"
    assert report["blocking"] is False
    assert report["categories"] == {}


def test_mode_off_skips_every_category() -> None:
    report = check_coverage(
        headline="تیتر",
        summary="خلاصه",
        source_title="عنوان",
        source_body=_body("أعلن المسؤول أن 1200 شخص أصيبوا."),
        mode="off",
    )

    assert report["status"] == "skipped"
    assert report["blocking"] is False


def test_items_per_category_are_bounded() -> None:
    numbers = " ".join(f"{value} شخص" for value in range(11, 41))
    report = check_coverage(
        headline="تیتر",
        summary="خلاصه",
        source_title="عنوان",
        source_body=_body(numbers),
        glossary=Glossary(version=1, entries=()),
    )

    figures = report["categories"]["figures"]
    assert len(figures["required"]) == MAX_ITEMS_PER_CATEGORY
    assert figures["truncated"] > 0


def test_safe_wrapper_contains_a_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    def _explode(**_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(coverage_check, "check_coverage", _explode)

    report = safe_check_coverage(
        headline="تیتر",
        summary="خلاصه",
        source_title="عنوان",
        source_body=_body("متن"),
    )

    assert report["status"] == "error"
    assert report["blocking"] is False
    assert "boom" in report["error"]


def test_report_is_json_serialisable_and_brief_is_one_line() -> None:
    report = check_coverage(
        headline="تیتر",
        summary="مذاکرات آتش‌بس ادامه دارد.",
        source_title="عنوان",
        source_body=_body("تستمر مفاوضات وقف إطلاق النار."),
        glossary=Glossary(version=1, entries=()),
    )

    json.dumps(report, ensure_ascii=False)
    brief = build_coverage_brief(report)
    assert "\n" not in brief
    assert brief.startswith("coverage ")
    assert report["blocking"] is False
