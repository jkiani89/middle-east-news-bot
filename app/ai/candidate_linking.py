"""Phase 19 — Candidate Linking (STEP 3a).

Pure, deterministic candidate linking between a source ``Fact`` and Persian text spans.

This module contains **no** I/O, **no** API calls, **no** scoring and **no** mutation of
its inputs. It only locates candidate Persian spans that share at least one *identity*
anchor with the source fact, and separately records *search hints* (figure/date-only
overlaps) that never count as candidates.

Design invariants (see ``docs/audits/v2_final_readiness/PHASE19_PLAN.md`` §12 / unit 3a):

* A candidate requires >= 1 identity anchor (glossary_id) shared with the Persian span.
* Figure/date-only overlap is a search hint, never a candidate.
* ``None == None`` is never treated as "preserved".
* ``persian_surface_forms`` injection carries provenance (glossary_id, text, source).
* Fallback is activated only when ``injected_forms is None`` (exact None).
* Span dedup uses offsets when valid; otherwise includes ``text_excerpt``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

from app.ai.facts import VERIFIABLE_DIMENSIONS, Dimension, Fact, Span

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_PERSIAN_LETTER_MAP = str.maketrans(
    {"\u064a": "\u06cc", "\u0643": "\u06a9", "\u0649": "\u06cc"}
)
_DIGIT_MAP = str.maketrans(
    "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669"
    "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9",
    "0123456789" * 2,
)


def normalize(text: str) -> str:
    """Single, deterministic normalisation contract for candidate linking.

    * NFKC (unicodedata).
    * Arabic letters ي→ی, ك→ک, ى→ی (ة untouched) — matches
      ``app.ai.persian_text.normalize_letters``.
    * Arabic-Indic (٠-٩) and Persian (۰-۹) digits → Latin (0-9).
    * Collapse consecutive whitespace to a single space.
    * ZWNJ (\\u200c) is preserved (not converted to space).
    """
    s = unicodedata.normalize("NFKC", text or "")
    s = s.translate(_PERSIAN_LETTER_MAP)
    s = s.translate(_DIGIT_MAP)
    return " ".join(s.split())


def _format_number(value: float) -> str:
    """Deterministic float → string (integer-valued floats drop '.0')."""
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    return repr(value)


def word_boundary_match(form: str, text: str) -> bool:
    """Word-boundary substring match (Unicode-aware)."""
    if not form or not text:
        return False
    pattern = re.compile(
        r"(?<!\w)" + re.escape(form) + r"(?!\w)", re.UNICODE
    )
    return bool(pattern.search(text))


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InjectedForm:
    """A Persian surface form injected for an identity anchor, with provenance."""

    glossary_id: str
    text: str
    source: Literal["canonical_fa", "variants_fa", "surface_persian"]


@dataclass(frozen=True)
class AnchorMatch:
    """One matched anchor with structured provenance."""

    anchor_key: str
    anchor_kind: Literal["identity", "supporting"]
    persian_form: str
    form_source: Literal[
        "canonical_fa",
        "variants_fa",
        "surface_persian",
        "figure_value",
        "figure_raw",
        "figure_unit",
        "date_string",
    ]


@dataclass(frozen=True)
class CandidateMatch:
    persian_span: Span
    identity_anchors: tuple[str, ...]
    supporting_anchors: tuple[str, ...]
    anchor_matches: tuple[AnchorMatch, ...]
    match_type: Literal["identity", "search_hint"]
    source_fact_id: str


@dataclass(frozen=True)
class CandidateLinkResult:
    candidates: tuple[CandidateMatch, ...]
    search_hints: tuple[CandidateMatch, ...]
    reason: Literal["ok", "hints_only", "no_match", "no_persian_spans"]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _span_key(span: Span) -> tuple:
    """Dedup key: offsets when both valid, else include text_excerpt."""
    if span.start is not None and span.end is not None:
        return (span.sentence_id, span.start, span.end)
    return (span.sentence_id, None, None, span.text_excerpt)


def _identity_anchors(fact: Fact) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    entities = fact.anchors.get("entities") or []
    if not isinstance(entities, list):
        return out
    for ent in entities:
        if not isinstance(ent, dict):
            continue
        gid = ent.get("glossary_id")
        if isinstance(gid, str) and gid.strip() and gid not in seen:
            seen.add(gid)
            out.append(gid)
    return out


def build_from_surface_persian(fact: Fact) -> tuple[InjectedForm, ...]:
    """Build injected forms from EntityAnchor.surface_persian (fallback)."""
    out: list[InjectedForm] = []
    entities = fact.anchors.get("entities") or []
    if not isinstance(entities, list):
        return tuple(out)
    for ent in entities:
        if not isinstance(ent, dict):
            continue
        gid = ent.get("glossary_id")
        if not (isinstance(gid, str) and gid.strip()):
            continue
        sp = ent.get("surface_persian")
        if isinstance(sp, str) and sp.strip():
            out.append(
                InjectedForm(glossary_id=gid, text=sp, source="surface_persian")
            )
    return tuple(out)


def _figure_forms(fig: Any) -> list[tuple[str, str]]:
    """Return list of (normalized_form, source) for a FigureAnchor (dict)."""
    out: list[tuple[str, str]] = []
    if not isinstance(fig, dict):
        return out
    raw = fig.get("raw")
    if isinstance(raw, str) and raw.strip():
        out.append((normalize(raw), "figure_raw"))
    value = fig.get("value")
    if value is not None and isinstance(value, (int, float)) and not isinstance(value, bool):
        num_str = _format_number(float(value))
        out.append((normalize(num_str), "figure_value"))
        unit = fig.get("unit")
        if isinstance(unit, str) and unit.strip():
            out.append((normalize(f"{num_str} {unit}"), "figure_unit"))
    # dedup by form text
    seen: set[str] = set()
    deduped: list[tuple[str, str]] = []
    for form, src in out:
        if form and form not in seen:
            seen.add(form)
            deduped.append((form, src))
    return deduped


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def find_candidates(
    source_fact: Fact,
    persian_spans: Sequence[Span],
    injected_forms: tuple[InjectedForm, ...] | None = None,
) -> CandidateLinkResult:
    """Locate candidate Persian spans sharing identity anchors with ``source_fact``.

    Pure function: no I/O, no mutation, no exceptions for incomplete-but-valid
    input. Out-of-contract input (wrong types) may propagate AttributeError/TypeError.
    """
    # Resolve forms: fallback ONLY when injected_forms is None (exact).
    if injected_forms is None:
        resolved_forms: tuple[InjectedForm, ...] = build_from_surface_persian(source_fact)
    else:
        resolved_forms = injected_forms

    identity_ids = _identity_anchors(source_fact)

    spans = list(persian_spans) if persian_spans is not None else []

    if not spans:
        return CandidateLinkResult(
            candidates=(), search_hints=(), reason="no_persian_spans"
        )

    # Per-span results before dedup.
    span_results: list[tuple[Span, list[str], list[str], list[AnchorMatch]]] = []

    for span in spans:
        if not isinstance(span, Span):
            # out-of-contract: propagate
            raise TypeError("persian_spans must contain Span instances")
        span_text_norm = normalize(span.text_excerpt or "")
        if not span_text_norm:
            continue

        matched_identity: list[str] = []
        matched_supporting: list[str] = []
        anchor_matches: list[AnchorMatch] = []

        # identity anchors
        for gid in identity_ids:
            forms_for_gid = [f for f in resolved_forms if f.glossary_id == gid]
            for form in forms_for_gid:
                form_norm = normalize(form.text)
                if len(form_norm) < 2:
                    continue
                if word_boundary_match(form_norm, span_text_norm):
                    matched_identity.append(gid)
                    anchor_matches.append(
                        AnchorMatch(
                            anchor_key=gid,
                            anchor_kind="identity",
                            persian_form=form.text,
                            form_source=form.source,
                        )
                    )
                    break

        # supporting anchors: figures
        figures = source_fact.anchors.get("figures") if isinstance(source_fact.anchors, dict) else None
        if isinstance(figures, list):
            for fig in figures:
                for form_text, form_source in _figure_forms(fig):
                    if len(form_text) < 2:
                        continue
                    if word_boundary_match(form_text, span_text_norm):
                        val = fig.get("value") if isinstance(fig, dict) else None
                        raw = fig.get("raw") if isinstance(fig, dict) else None
                        if val is not None:
                            key = f"figure:{_format_number(float(val))}"
                        else:
                            key = f"figure:{raw}"
                        if key not in matched_supporting:
                            matched_supporting.append(key)
                        anchor_matches.append(
                            AnchorMatch(
                                anchor_key=key,
                                anchor_kind="supporting",
                                persian_form=form_text,
                                form_source=form_source,  # type: ignore[arg-type]
                            )
                        )

        # supporting anchors: dates
        dates = source_fact.anchors.get("dates") if isinstance(source_fact.anchors, dict) else None
        if isinstance(dates, list):
            for d in dates:
                if not isinstance(d, str):
                    continue
                form = normalize(d)
                if len(form) < 2:
                    continue
                if word_boundary_match(form, span_text_norm):
                    key = f"date:{d}"
                    if key not in matched_supporting:
                        matched_supporting.append(key)
                    anchor_matches.append(
                        AnchorMatch(
                            anchor_key=key,
                            anchor_kind="supporting",
                            persian_form=d,
                            form_source="date_string",
                        )
                    )

        if matched_identity or matched_supporting:
            span_results.append(
                (span, matched_identity, matched_supporting, anchor_matches)
            )

    # Dedup by _span_key, merging anchors.
    merged: dict[tuple, tuple[Span, list[str], list[str], list[AnchorMatch]]] = {}
    for span, mi, ms, am in span_results:
        key = _span_key(span)
        if key in merged:
            _s, e_mi, e_ms, e_am = merged[key]
            for x in mi:
                if x not in e_mi:
                    e_mi.append(x)
            for x in ms:
                if x not in e_ms:
                    e_ms.append(x)
            # merge anchor_matches by (anchor_key, persian_form)
            seen_am = {(a.anchor_key, a.persian_form) for a in e_am}
            for a in am:
                if (a.anchor_key, a.persian_form) not in seen_am:
                    seen_am.add((a.anchor_key, a.persian_form))
                    e_am.append(a)
        else:
            merged[key] = (span, list(mi), list(ms), list(am))

    candidates: list[CandidateMatch] = []
    search_hints: list[CandidateMatch] = []

    for span, mi, ms, am in merged.values():
        if mi:
            mt = "identity"
            candidates.append(
                CandidateMatch(
                    persian_span=span,
                    identity_anchors=tuple(mi),
                    supporting_anchors=tuple(ms),
                    anchor_matches=tuple(am),
                    match_type=mt,
                    source_fact_id=source_fact.fact_id if isinstance(source_fact.fact_id, str) else "",
                )
            )
        elif ms:
            search_hints.append(
                CandidateMatch(
                    persian_span=span,
                    identity_anchors=tuple(mi),
                    supporting_anchors=tuple(ms),
                    anchor_matches=tuple(am),
                    match_type="search_hint",
                    source_fact_id=source_fact.fact_id if isinstance(source_fact.fact_id, str) else "",
                )
            )

    if candidates:
        reason = "ok"
    elif search_hints:
        reason = "hints_only"
    else:
        reason = "no_match"

    return CandidateLinkResult(
        candidates=tuple(candidates),
        search_hints=tuple(search_hints),
        reason=reason,
    )


class CandidateCorrespondence(StrEnum):
    """Semantic correspondence level between a source fact and a located candidate."""

    IDENTITY_ONLY = "identity_only"
    SEMANTIC = "semantic"


def candidate_correspondence(
    source_fact: Fact,
    candidate: CandidateMatch,
    source_values: dict[Dimension, Any],
    persian_values: dict[Dimension, Any],
) -> CandidateCorrespondence:
    """Classify whether a located candidate is only identity-linked or semantic.

    A candidate is SEMANTIC only when it shares at least one verifiable dimension
    value with the source in addition to its identity anchor. Identity alone is
    never enough for semantic preservation/addition reasoning.
    """
    if not getattr(candidate, "identity_anchors", ()):
        return CandidateCorrespondence.IDENTITY_ONLY
    shared = (
        set((source_values or {}).keys())
        & set((persian_values or {}).keys())
        & set(VERIFIABLE_DIMENSIONS)
    )
    if shared:
        return CandidateCorrespondence.SEMANTIC
    return CandidateCorrespondence.IDENTITY_ONLY
