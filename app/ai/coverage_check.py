"""Coverage check (Phase 3, C-2): are the source's important facts still in the output?

The Phase 2 review found that summaries on full-body sources lost topic detail even
though they were not shorter than before. This module measures that loss instead of
inferring it, and it is strictly diagnostic:

* nothing here edits, rewrites or lengthens a headline or summary;
* nothing here blocks an article — ``blocking`` is always ``False`` and the report is
  only stored under ``articles.ai_payload["coverage_check"]``;
* only *definite* matches count. Figures reuse :func:`app.ai.number_check.extract_numbers`
  (the same parser C-5 fixed, so the two reports never disagree), dates come from month
  and weekday names plus numeric ``d/m`` dates, and named entities come from the curated
  glossary. There is no NER model and no new dependency: an Arabic source whose actors
  are not in the glossary simply reports ``detected: 0`` for that category, which is
  the honest lower bound rather than a guess.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any, Literal

from app.ai.number_check import MODEL_BODY_CHAR_LIMIT, extract_numbers
from app.ai.persian_text import normalize_letters
from app.editorial.glossary import Glossary, load_glossary, match_entries

logger = logging.getLogger(__name__)

CoverageMode = Literal["log", "off"]

# A short RSS summary cannot be expected to carry every figure of the article it
# introduces; coverage is only scored when the model actually saw a full body.
MIN_BODY_CHARS = 800
MAX_ITEMS_PER_CATEGORY = 8
MAX_ITEM_CHARS = 60
ERROR_MESSAGE_MAX_CHARS = 200
CATEGORIES = ("figures", "dates", "actors", "places", "policy_military")

_DIGIT_FOLD = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_DASHES = str.maketrans({"\u200c": " ", "\u200f": "", "\u200e": "", "\u0640": ""})


def _norm(text: str) -> str:
    """Fold letters, digits, ZWNJ and spacing so two spellings compare equal."""
    folded = unicodedata.normalize("NFKC", text or "").translate(_DIGIT_FOLD).translate(_DASHES)
    folded = normalize_letters(folded).casefold()
    return " ".join(folded.split())

# Arabic month names (as the sources spell them) -> the Persian form the project uses.
_ARABIC_MONTHS_RAW = {
    "يناير": "ژانویه",
    "فبراير": "فوریه",
    "مارس": "مارس",
    "أبريل": "آوریل",
    "ابريل": "آوریل",
    "مايو": "مه",
    "يونيو": "ژوئن",
    "يوليو": "ژوئیه",
    "أغسطس": "اوت",
    "اغسطس": "اوت",
    "سبتمبر": "سپتامبر",
    "أكتوبر": "اکتبر",
    "اكتوبر": "اکتبر",
    "نوفمبر": "نوامبر",
    "ديسمبر": "دسامبر",
}
_ARABIC_WEEKDAYS_RAW = {
    "الجمعة": "جمعه",
    "السبت": "شنبه",
    "الأحد": "یکشنبه",
    "الاثنين": "دوشنبه",
    "الثلاثاء": "سه‌شنبه",
    "الأربعاء": "چهارشنبه",
    "الخميس": "پنجشنبه",
}
# Persian forms map to themselves, so a Persian-language source is scored as well.
_DATE_WORDS: dict[str, str] = {
    **{_norm(key): value for key, value in _ARABIC_MONTHS_RAW.items()},
    **{_norm(key): value for key, value in _ARABIC_WEEKDAYS_RAW.items()},
    **{
        _norm(name): name
        for name in (
            "ژانویه", "فوریه", "مارس", "آوریل", "مه", "ژوئن", "ژوئیه", "اوت",
            "سپتامبر", "اکتبر", "نوامبر", "دسامبر", "فروردین", "اردیبهشت", "خرداد",
            "تیر", "مرداد", "شهریور", "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
            "جمعه", "شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه",
        )
    },
}
# Word boundaries keep two-letter Persian month names ("مه", "دی") from matching
# inside ordinary words such as «عدید».
_DATE_WORD_RE = re.compile(
    r"\b(?:" + "|".join(sorted(map(re.escape, _DATE_WORDS), key=len, reverse=True)) + r")\b"
)
_NUMERIC_DATE_RE = re.compile(r"(?<![\d/])(\d{1,2}[/-]\d{1,2}(?:[/-]\d{2,4})?)(?![\d/])")

# High-confidence political/military details, as (source spelling, Persian rendering).
# Ambiguous words («اتفاق» = event as well as agreement, «قصف» = any shelling) are
# deliberately absent: a false "missing" item would corrupt the measurement.
_POLICY_DETAILS_RAW: tuple[tuple[str, str], ...] = (
    ("وقف إطلاق النار", "آتش‌بس"),
    ("هدنة", "آتش‌بس"),
    ("ceasefire", "آتش‌بس"),
    ("عقوبات", "تحریم"),
    ("sanctions", "تحریم"),
    ("مجلس الأمن", "شورای امنیت"),
    ("Security Council", "شورای امنیت"),
    ("مفاوضات", "مذاکرات"),
    ("talks", "مذاکرات"),
    ("مناورات", "رزمایش"),
    ("drills", "رزمایش"),
    ("غارة جوية", "حمله هوایی"),
    ("airstrike", "حمله هوایی"),
    ("تعزيزات", "تقویت نیرو"),
    ("reinforcements", "تقویت نیرو"),
    ("اشتباكات", "درگیری"),
    ("clashes", "درگیری"),
    ("انسحاب", "خروج"),
    ("withdrawal", "خروج"),
)
_POLICY_DETAILS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(rf"\b{re.escape(normalize_letters(source))}", re.IGNORECASE), target)
    for source, target in _POLICY_DETAILS_RAW
)


def _clip(text: str) -> str:
    return text[:MAX_ITEM_CHARS]


def _figures(source: str, output: str) -> dict[str, Any]:
    """Numbers (with their magnitude/unit readings) that the source states."""
    source_values = [value for value, _, _ in extract_numbers(source)]
    output_values = {value for value, _, _ in extract_numbers(output)}
    required: list[str] = []
    covered: list[str] = []
    seen: set[float] = set()
    truncated = 0
    for value in source_values:
        if value in seen:
            continue
        seen.add(value)
        # A calendar year is a date, and the dates category scores it.
        if 1900 <= value <= 2100 and value == int(value):
            continue
        if len(required) >= MAX_ITEMS_PER_CATEGORY:
            truncated += 1
            continue
        label = f"{value:g}"
        required.append(label)
        if value in output_values:
            covered.append(label)
    return _category(required, covered, truncated)


def _dates(source: str, output: str) -> dict[str, Any]:
    """Month, weekday and numeric dates the source names, in their Persian form."""
    source_norm = _norm(source)
    output_norm = _norm(output)
    required: list[str] = []
    covered: list[str] = []
    truncated = 0
    for match in _DATE_WORD_RE.finditer(source_norm):
        label = _DATE_WORDS[match.group(0)]
        if label in required:
            continue
        if len(required) >= MAX_ITEMS_PER_CATEGORY:
            truncated += 1
            continue
        required.append(label)
        if _norm(label) in output_norm:
            covered.append(label)
    for match in _NUMERIC_DATE_RE.finditer(source_norm):
        label = match.group(1)
        if label in required:
            continue
        if len(required) >= MAX_ITEMS_PER_CATEGORY:
            truncated += 1
            continue
        required.append(label)
        if label in output_norm:
            covered.append(label)
    return _category(required, covered, truncated)


def _glossary_items(
    glossary: Glossary,
    source: str,
    output: str,
    kinds: frozenset[str],
) -> dict[str, Any]:
    """Named entities the glossary can prove the source mentions."""
    entries = match_entries(glossary, source, limit=MAX_ITEMS_PER_CATEGORY, kinds=kinds)
    output_norm = _norm(output)
    required = [_clip(entry.canonical_fa) for entry in entries]
    covered = [
        _clip(entry.canonical_fa)
        for entry in entries
        if any(_norm(form) in output_norm for form in (entry.canonical_fa, *entry.variants_fa))
    ]
    return _category(required, covered, 0)


def _policy_details(source: str, output: str) -> dict[str, Any]:
    source_norm = _norm(source)
    output_norm = _norm(output)
    required: list[str] = []
    covered: list[str] = []
    for pattern, target in _POLICY_DETAILS:
        if not pattern.search(source_norm):
            continue
        if target in required:
            continue
        if len(required) >= MAX_ITEMS_PER_CATEGORY:
            continue
        required.append(target)
        if _norm(target) in output_norm:
            covered.append(target)
    return _category(required, covered, 0)


def _category(required: list[str], covered: list[str], truncated: int) -> dict[str, Any]:
    missing = [item for item in required if item not in covered]
    return {
        "detected": len(required),
        "required": required,
        "covered": covered,
        "missing": missing,
        "coverage": round(len(covered) / len(required), 4) if required else None,
        "truncated": truncated,
    }


def _short_source_report(
    source_title: str,
    body: str,
    headline: str,
    summary: str,
) -> dict[str, Any]:
    """Measure omission on a source too short for the full five-category report.

    An RSS teaser (or a failed full-text extraction, which is indistinguishable from one
    in ``text_source``) cannot be scored on entities the glossary would need a full body
    to prove. Figures and dates, however, are definite: a teaser that states 4 killed and
    a Persian summary that drops the 4 is a measurable omission, not a guess.
    """
    if not (body or "").strip():
        return {
            "scored": False,
            "reason": "title_only",
            "required": [],
            "missing": [],
            "omission_risk": None,
        }
    source = f"{source_title or ''}\n{body}"
    output = f"{headline or ''}\n{summary or ''}"
    figures = _figures(source, output)
    dates = _dates(source, output)
    required = figures["required"] + dates["required"]
    missing = figures["missing"] + dates["missing"]
    return {
        "scored": True,
        "reason": "short_body",
        "required": required,
        "missing": missing,
        "omission_risk": round(len(missing) / len(required), 4) if required else None,
        "note": (
            "figures and dates only: a teaser cannot carry a full article's inventory, "
            "so this is a lower bound on omission, never a completeness proof"
        ),
    }


def check_coverage(
    *,
    headline: str,
    summary: str,
    source_title: str,
    source_body: str,
    mode: CoverageMode = "log",
    glossary: Glossary | None = None,
) -> dict[str, Any]:
    """Score how much of the source's factual detail survived into the Persian output.

    Returns a JSON-serialisable report stored under ``articles.ai_payload["coverage_check"]``.
    ``status`` is ``skipped`` for a short source (an RSS summary cannot carry every
    figure), ``ok`` when the five categories were scored, or ``error`` from the caller's
    :func:`safe_check_coverage` wrapper. ``blocking`` is always ``False``.
    """
    body = (source_body or "")[:MODEL_BODY_CHAR_LIMIT]
    if not (source_body or "").strip():
        completeness = "title_only"
    elif len(body) < MIN_BODY_CHARS:
        completeness = "short_body"
    else:
        completeness = "full_body"
    report: dict[str, Any] = {
        "mode": mode,
        "status": "skipped",
        "source_chars": len(body),
        "source_truncated": len(source_body or "") > MODEL_BODY_CHAR_LIMIT,
        "source_completeness": completeness,
        "min_body_chars": MIN_BODY_CHARS,
        "categories": {},
        "overall": {"required": 0, "covered": 0, "coverage": None},
        "blocking": False,
    }
    if mode == "off":
        return report
    if completeness != "full_body":
        # Phase 14: a short source used to leave omission completely unmeasured. The
        # status and ``categories`` stay exactly as before (the contract other callers
        # and tests rely on); the new section only adds a lower-bound measurement.
        report["short_source"] = _short_source_report(
            source_title, source_body or "", headline, summary
        )
        return report

    source = f"{source_title or ''}\n{body}"
    output = f"{headline or ''}\n{summary or ''}"
    book = glossary if glossary is not None else load_glossary()
    categories = {
        "figures": _figures(source, output),
        "dates": _dates(source, output),
        "actors": _glossary_items(book, source, output, frozenset({"person", "organization"})),
        "places": _glossary_items(book, source, output, frozenset({"place", "country"})),
        "policy_military": _policy_details(source, output),
    }
    required = sum(len(item["required"]) for item in categories.values())
    covered = sum(len(item["covered"]) for item in categories.values())
    report["categories"] = categories
    report["overall"] = {
        "required": required,
        "covered": covered,
        "coverage": round(covered / required, 4) if required else None,
    }
    report["status"] = "ok"
    return report


def build_coverage_brief(report: dict[str, Any]) -> str:
    """One bounded line for logs and phase reports, never for the published channel."""
    if report.get("status") != "ok":
        return f"coverage {report.get('status')}"
    overall = report.get("overall") or {}
    parts = [
        f"{name} {len(item['covered'])}/{len(item['required'])}"
        for name, item in (report.get("categories") or {}).items()
        if item.get("required")
    ]
    detail = ", ".join(parts) if parts else "no items detected"
    return f"coverage {overall.get('covered')}/{overall.get('required')} ({detail})"


def safe_check_coverage(
    *,
    headline: str,
    summary: str,
    source_title: str,
    source_body: str,
    mode: CoverageMode = "log",
    glossary: Glossary | None = None,
) -> dict[str, Any]:
    """Run :func:`check_coverage` without ever breaking article processing (Y-1b pattern).

    Only ``Exception`` is caught on purpose: cancellation and interpreter-level exits
    must propagate. A failure is reported as ``status="error"`` and is never blocking.
    """
    try:
        report = check_coverage(
            headline=headline,
            summary=summary,
            source_title=source_title,
            source_body=source_body,
            mode=mode,
            glossary=glossary,
        )
    except Exception as exc:  # noqa: BLE001 - deliberate boundary around a local check
        logger.exception("Coverage check failed; continuing without it: %s", exc)
        return {
            "mode": mode,
            "status": "error",
            "source_chars": 0,
            "categories": {},
            "overall": {"required": 0, "covered": 0, "coverage": None},
            "blocking": False,
            "error": f"{type(exc).__name__}: {exc}"[:ERROR_MESSAGE_MAX_CHARS],
        }
    if report.get("status") == "ok":
        logger.info("Coverage brief: %s", build_coverage_brief(report))
    return report
