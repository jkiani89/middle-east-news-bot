"""Phase 18: independent faithfulness measures for the Arabic -> Persian translation.

Three deterministic checks, each answering a defect the Phase 17 live run produced:

* :func:`negation_count` / :func:`loses_negation` — a hedge or denial must survive a
  rewrite. Used by the language-repair gate, not by the pipeline guard.
* :func:`detect_vague_number_loss` — a precise source figure that came back as
  «میلیون‌ها»/«هزاران» (source: «3.5 ملايين صورة» -> «میلیون‌ها تصویر»).
* :func:`detect_known_mistranslations` — a source word translated into a different
  meaning (source: «غارات» airstrikes -> «غارت» looting).

None of these changes text or data. They return findings; the caller decides.
"""

from __future__ import annotations

import re

from app.ai.number_check import extract_numbers
from app.ai.persian_text import normalize_letters

# ── negation and hedging ──────────────────────────────────────────────────────
# Persian negation is a prefix (نمی‌کند), a standalone word (نیست، هرگز) or a verb of
# denial (تکذیب کرد، رد کرد). Counting the forms is enough for a *comparison* between a
# draft and its rewrite: the rewrite may not carry fewer of them than the draft.
_NEGATION_RE = re.compile(
    r"(?<![\w\u200c])(?:نمی|نمی‌|نیست|نبود|نشد|نشده|بدون|هرگز|هیچ|نه|"
    r"تکذیب|انکار|رد کرد|رد کرده|تأیید نکرد|تایید نکرد)"
)


def negation_count(text: str) -> int:
    """Number of negation/denial markers in a text (comparison only, not a verdict)."""
    return len(_NEGATION_RE.findall((text or "").casefold()))


def loses_negation(before: str, after: str) -> bool:
    """Whether a rewrite dropped a negation the draft had."""
    return negation_count(after) < negation_count(before)


# ── precise figure -> vague quantity ──────────────────────────────────────────
# Forms that turn a number into a range. Written without ZWNJ so one normalised form
# matches «میلیون‌ها» and «میلیون ها» alike.
_VAGUE_FORMS: tuple[tuple[float, tuple[str, ...]], ...] = (
    (1_000_000_000, ("میلیاردها", "میلیارد ها")),
    (1_000_000, ("میلیونها", "میلیون ها")),
    (1_000, ("هزاران", "هزارها", "هزار ها")),
)


def _flat(text: str) -> str:
    return normalize_letters(text or "").replace("\u200c", " ")


def detect_vague_number_loss(source: str, output: str) -> list[dict[str, object]]:
    """Precise source figures that the output only renders as a vague quantity.

    A figure counts as lost when it is at least 1 000, is absent from the output's
    numbers, and the output uses the vague plural of that magnitude. Anything the
    output still states precisely is never reported, so a summary that keeps «۳.۵
    میلیون» and also says «میلیون‌ها» elsewhere is not flagged for that figure.
    """
    output_values = {value for value, _, _ in extract_numbers(output)}
    flattened = _flat(output)
    hits: list[dict[str, object]] = []
    for value in sorted({value for value, _, _ in extract_numbers(source)}):
        if abs(value) < 1_000 or value in output_values:
            continue
        # A year is not a quantity: «۲۰۲۲» must never be reported as «هزاران» just
        # because it is numerically above 1 000 (the first evaluation did exactly that).
        if 1900 <= abs(value) <= 2100:
            continue
        for scale, forms in _VAGUE_FORMS:
            if abs(value) < scale:
                continue
            form = next((candidate for candidate in forms if candidate in flattened), None)
            if form is not None:
                hits.append({"value": value, "vague_form": form})
                break
    return hits


# ── known meaning changes ─────────────────────────────────────────────────────
# Each entry is evidence from a reviewed output, not a guess: the Arabic source uses the
# first term, the Persian text uses the "wrong" term, and none of the "right" terms
# appear. All strings are matched after letter normalisation.
_MISTRANSLATION_RULES: tuple[dict[str, object], ...] = (
    {
        "id": "gharat_looting",
        "source": ("غارات", "غارة", "غارات جوية"),
        "wrong": ("غارت",),
        "right": ("حمله", "حملات", "یورش", "بمباران", "حمله هوایی"),
    },
)


def detect_known_mistranslations(source: str, output: str) -> list[str]:
    """Rule ids whose meaning change is present in the output."""
    source_flat = _flat(source)
    output_flat = _flat(output)
    hits: list[str] = []
    for rule in _MISTRANSLATION_RULES:
        source_terms = tuple(rule["source"])  # type: ignore[arg-type]
        wrong_terms = tuple(rule["wrong"])  # type: ignore[arg-type]
        if not any(term in source_flat for term in source_terms):
            continue
        # A correct rendering elsewhere in the text does not undo a wrong one here: the
        # first evaluation suppressed «غارت» because «حملات» appeared in another
        # sentence, which is a false negative. Only the wrong form is decisive; the
        # right terms stay in the table as documentation of the expected rendering.
        if any(term in output_flat for term in wrong_terms):
            hits.append(str(rule["id"]))
    return hits
