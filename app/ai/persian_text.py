"""Persian orthography normalisation and Arabic-vs-Persian discrimination (Phase Y-3).

The language guard in :mod:`app.ai.summarizer` rejects output that uses Arabic
orthography (``ي ك ى``). Before spending a schema-repair call on such text, the
letters are normalised — but only when the field is genuinely Persian. The
discriminator is deliberately **not** the Arabic-only ratio: measurement on real
paragraphs showed an Arabic-orthography Persian sentence scoring 0.106, inside
the 0.099–0.156 band of fully Arabic paragraphs (see docs/DEVELOPMENT_LOG.md).

Instead two independent signals are combined:

* at least one Persian-specific letter (``پ چ ژ گ``), which Arabic news copy
  essentially never contains, and
* the density of Arabic marker tokens (``ال``-prefixed words plus the
  unambiguous function words ``في على التي الذي``) staying under a ceiling, so an
  untranslated Arabic paragraph that happens to contain one Persian letter is
  still left alone and rejected by the guard.

Phase 3 (C-1) added two corrections, both measured on real output:

* the decision is taken **per field**, not on headline+summary combined, so a
  long Persian summary can no longer launder an Arabic headline into passing the
  guard (article 12484), and
* a length-independent language signal (:func:`looks_arabic`) runs next to the
  orthography metrics, because the Arabic-only ratio is diluted by length — an
  Arabic headline carrying a single ``ى`` in 55 letters scores 0.018 and slipped
  under the 0.02 ceiling.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.ai.persian_lint import ARABIC_FUNCTION_WORDS

# Arabic-only letters never used in Persian orthography (shared with the guard).
ARABIC_ORTHOGRAPHY_LETTERS = frozenset("\u064a\u0643\u0629\u0649")
# ي→ی, ك→ک, ى→ی. «ة» is intentionally left untouched.
_TO_PERSIAN = str.maketrans({"\u064a": "\u06cc", "\u0643": "\u06a9", "\u0649": "\u06cc"})
PERSIAN_SPECIFIC_LETTERS = frozenset("پچژگ")
# Unambiguous in Arabic and absent from normal Persian prose ("من" is excluded on
# purpose: it is an everyday Persian pronoun and would inflate the density).
_ARABIC_MARKERS = frozenset({"في", "على", "التي", "الذي", "الذين", "إلى", "الى", "هذا", "هذه", "ذلك"})
_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
MAX_ARABIC_MARKER_DENSITY = 0.25
MIN_PERSIAN_SPECIFIC_LETTERS = 1

# Phase 3 (C-1): length-independent language signal. A field is read as Arabic when
# it is long enough to carry structure, has at least one unambiguous Arabic function
# word (the list ``app/ai/persian_lint.py`` already uses for its residue detector) and
# has no Persian function word at all. «و» is shared by both languages and is
# deliberately absent from the Persian set, so it cannot excuse an Arabic field.
PERSIAN_FUNCTION_WORDS = frozenset(
    {
        "آن",
        "از",
        "است",
        "این",
        "اما",
        "با",
        "برای",
        "بر",
        "به",
        "بود",
        "بی",
        "پس",
        "تا",
        "خود",
        "دارد",
        "دارند",
        "در",
        "را",
        "شد",
        "شده",
        "شدند",
        "شوند",
        "که",
        "کرد",
        "می",
        "نیز",
        "هستند",
        "هم",
        "یا",
        "یکی",
    }
)
ARABIC_LANGUAGE_MIN_TOKENS = 4


@dataclass(frozen=True)
class OrthographyMetrics:
    """Letter and token counts for one text field."""

    letters: int
    arabic_only: int
    persian_specific: int
    tokens: int
    arabic_marker_tokens: int

    @property
    def arabic_marker_density(self) -> float:
        return self.arabic_marker_tokens / self.tokens if self.tokens else 0.0

    def as_dict(self) -> dict[str, float | int]:
        return {
            "letters": self.letters,
            "arabic_only_letters": self.arabic_only,
            "persian_specific_letters": self.persian_specific,
            "tokens": self.tokens,
            "arabic_marker_tokens": self.arabic_marker_tokens,
            "arabic_marker_density": round(self.arabic_marker_density, 4),
        }


def measure(text: str) -> OrthographyMetrics:
    """Count letters and Arabic marker tokens without changing the text."""
    letters = [ch for ch in (text or "") if ch.isalpha()]
    tokens = _WORD_RE.findall((text or "").casefold())
    marker_tokens = 0
    for token in tokens:
        if token in _ARABIC_MARKERS:
            marker_tokens += 1
        elif token.startswith("ال") and len(token) > 2:
            marker_tokens += 1
    return OrthographyMetrics(
        letters=len(letters),
        arabic_only=sum(1 for ch in letters if ch in ARABIC_ORTHOGRAPHY_LETTERS),
        persian_specific=sum(1 for ch in letters if ch in PERSIAN_SPECIFIC_LETTERS),
        tokens=len(tokens),
        arabic_marker_tokens=marker_tokens,
    )


def normalize_letters(text: str) -> str:
    """Rewrite Arabic orthography as Persian letters (``ة`` untouched)."""
    return (text or "").translate(_TO_PERSIAN)


def normalize_structured_field(text: str) -> str:
    """Letter-only rewrite for stored names, places and event titles (Phase Y-8).

    The same mapping the headline/summary pass uses (ي→ی, ك→ک, ى→ی) is applied to
    fields that are saved verbatim, so one actor does not appear with Arabic letters
    in ``actors`` and Persian letters in the summary. Nothing else changes: Latin
    names and «ة» stay exactly as the model wrote them.
    """
    return normalize_letters(text)


def normalize_structured_list(values: list[str]) -> list[str]:
    """Apply :func:`normalize_structured_field` to every entry of a structured list."""
    return [normalize_structured_field(str(value)) for value in values or []]


def looks_arabic(text: str) -> bool:
    """Whether a field reads as Arabic prose rather than Persian (Phase 3, C-1).

    Orthography is normalised inside this check (ي→ی) so the function-word lists,
    which are written with Persian letters, match the model's Arabic spelling.
    """
    tokens = [normalize_letters(token) for token in _WORD_RE.findall((text or "").casefold())]
    if len(tokens) < ARABIC_LANGUAGE_MIN_TOKENS:
        return False
    if not any(token in ARABIC_FUNCTION_WORDS for token in tokens):
        return False
    return not any(token in PERSIAN_FUNCTION_WORDS for token in tokens)


def field_decision(text: str) -> tuple[bool, str]:
    """Decide, for one field alone, whether its letters may be normalised.

    Returns ``(apply, reason)``. The decision is per field: a Persian summary may no
    longer launder an Arabic headline into passing the language guard, which is
    exactly how article 12484 survived (Phase 3, C-1).
    """
    metrics = measure(text or "")
    if looks_arabic(text or ""):
        return False, "looks_arabic"
    if metrics.arabic_only == 0:
        return False, "no_arabic_orthography"
    if metrics.persian_specific < MIN_PERSIAN_SPECIFIC_LETTERS:
        return False, "no_persian_specific_letters"
    if metrics.arabic_marker_density > MAX_ARABIC_MARKER_DENSITY:
        return False, "too_many_arabic_markers"
    return True, "normalized"


def normalize_pair(headline: str, summary: str) -> tuple[str, str, dict]:
    """Decide per field, then normalise each field that passes on its own.

    Each field is judged alone (:func:`field_decision`), and every field also reports
    its metrics *after* the rewrite so the guard is measured on what is actually
    stored, not only on what the model sent.
    """
    headline = headline or ""
    summary = summary or ""
    originals = {"headline": headline, "summary": summary}
    new_values: dict[str, str] = {}
    fields: dict[str, dict] = {}
    for name, text in originals.items():
        applied, reason = field_decision(text)
        new_text = normalize_letters(text) if applied else text
        new_values[name] = new_text
        fields[name] = {
            "applied": applied,
            "reason": reason,
            "arabic_only_before": measure(text).arabic_only,
            "arabic_only_after": measure(new_text).arabic_only,
            "looks_arabic": looks_arabic(text),
        }

    applied = fields["headline"]["applied"] or fields["summary"]["applied"]
    if applied:
        reason = "normalized"
    else:
        reasons = [fields["headline"]["reason"], fields["summary"]["reason"]]
        reason = next(
            (item for item in reasons if item != "no_arabic_orthography"),
            "no_arabic_orthography",
        )

    combined = measure(f"{headline}\n{summary}")
    return new_values["headline"], new_values["summary"], {
        "applied": applied,
        "reason": reason,
        "thresholds": {
            "max_arabic_marker_density": MAX_ARABIC_MARKER_DENSITY,
            "min_persian_specific_letters": MIN_PERSIAN_SPECIFIC_LETTERS,
            "arabic_language_min_tokens": ARABIC_LANGUAGE_MIN_TOKENS,
        },
        "combined": combined.as_dict(),
        "headline": measure(headline).as_dict(),
        "summary": measure(summary).as_dict(),
        "fields": fields,
        "looks_arabic": {
            "headline": fields["headline"]["looks_arabic"],
            "summary": fields["summary"]["looks_arabic"],
        },
        "post_normalization": {
            name: {
                **measure(new_values[name]).as_dict(),
                "looks_arabic": looks_arabic(new_values[name]),
            }
            for name in ("headline", "summary")
        },
        "arabic_only_before": combined.arabic_only,
        "arabic_only_after": measure(f"{new_values['headline']}\n{new_values['summary']}").arabic_only,
    }
