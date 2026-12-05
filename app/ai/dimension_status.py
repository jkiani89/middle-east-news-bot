"""Phase 19 — Dimension Status (STEP 3b).

Pure, deterministic per-dimension status computation.

This module is **independent** of candidate linking (Step 3a) and of overall status
aggregation (Step 3d). It only answers, for one dimension at a time:

    present_and_equal / present_but_different / absent / not_observable

It never turns a shared anchor into ``preserved`` by itself, never mutates its inputs,
and never performs I/O or API calls.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any

from app.ai.facts import (
    UNVERIFIABLE_DIMENSIONS,
    VERIFIABLE_DIMENSIONS,
    Dimension,
    Fact,
    Modality,
    Polarity,
)


class DimensionStatus(str, Enum):  # noqa: UP042
    PRESENT_AND_EQUAL = "present_and_equal"
    PRESENT_BUT_DIFFERENT = "present_but_different"
    ABSENT = "absent"
    NOT_OBSERVABLE = "not_observable"


@dataclass(frozen=True)
class DimensionReport:
    """Per-dimension status for one candidate evaluation."""

    dimension: Dimension
    status: DimensionStatus
    source_present: bool
    persian_present: bool
    source_value: Any = None
    persian_value: Any = None
    reason: str = ""


def is_verifiable(dimension: Dimension) -> bool:
    return dimension in VERIFIABLE_DIMENSIONS


def _values_equal(a: Any, b: Any) -> bool:
    # Tuples/lists compared as sorted tuples (order irrelevant).
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return sorted(a, key=lambda x: str(x)) == sorted(b, key=lambda x: str(x))
    if isinstance(a, Enum) and isinstance(b, Enum):
        return a.value == b.value
    return a == b


def assess_dimension(
    dimension: Dimension,
    *,
    source_present: bool,
    persian_present: bool,
    source_value: Any = None,
    persian_value: Any = None,
    absence_verified: bool = False,
    search_complete: bool = False,
    verifiable: bool | None = None,
) -> DimensionStatus:
    """Compute the 4-state status for a single dimension.

    Rules:
    - Unverifiable dimensions → not_observable.
    - ``None == None`` is NOT present_and_equal → not_observable.
    - Both present → equal/changed by value comparison.
    - Source present, Persian absent → absent (if absence_verified & search_complete)
      else not_observable.
    - Source absent, Persian present → present_but_different (signals addition).
    - Both absent → not_observable.
    """
    if verifiable is None:
        verifiable = dimension in VERIFIABLE_DIMENSIONS
    if not verifiable or dimension in UNVERIFIABLE_DIMENSIONS:
        return DimensionStatus.NOT_OBSERVABLE

    # P0: source did not assert polarity/modality (unknown) → not_observable,
    # not a contradiction, even if Persian has a value.
    if dimension in (Dimension.POLARITY, Dimension.MODALITY):
        if not source_present and persian_present:
            return DimensionStatus.NOT_OBSERVABLE

    if source_present and persian_present:
        # P1a: entity subset containment (extra Persian entities != contradiction).
        if dimension == Dimension.ENTITY:
            src = set(source_value) if isinstance(source_value, (list, tuple)) else {source_value}
            per = set(persian_value) if isinstance(persian_value, (list, tuple)) else {persian_value}
            # drop None
            src = {x for x in src if x is not None}
            per = {x for x in per if x is not None}
            if src and src <= per:
                return DimensionStatus.PRESENT_AND_EQUAL
            if src & per:
                if absence_verified and search_complete:
                    return DimensionStatus.ABSENT
                return DimensionStatus.NOT_OBSERVABLE
            if absence_verified and search_complete:
                return DimensionStatus.ABSENT
            return DimensionStatus.NOT_OBSERVABLE

        # P1b: figure/date changed vs omitted.
        if dimension in (Dimension.FIGURE, Dimension.DATE):
            def _norm(v):
                if isinstance(v, dict):
                    if v.get("value") is not None:
                        return ("v", v.get("value"))
                    return ("r", v.get("raw"))
                return v
            if isinstance(source_value, (list, tuple)):
                src = {_norm(x) for x in source_value}
            else:
                src = {_norm(source_value)}
            if isinstance(persian_value, (list, tuple)):
                per = {_norm(x) for x in persian_value}
            else:
                per = {_norm(persian_value)}
            src = {x for x in src if x is not None and x != ("v", None) and x != ("r", None)}
            per = {x for x in per if x is not None and x != ("v", None) and x != ("r", None)}
            if src and src <= per:
                return DimensionStatus.PRESENT_AND_EQUAL
            if per - src:
                # conflicting/additional value
                return DimensionStatus.PRESENT_BUT_DIFFERENT
            if absence_verified and search_complete:
                return DimensionStatus.ABSENT
            return DimensionStatus.NOT_OBSERVABLE

        if source_value is None and persian_value is None:
            # None == None is NOT present_and_equal
            return DimensionStatus.NOT_OBSERVABLE
        if source_value is None or persian_value is None:
            return DimensionStatus.PRESENT_BUT_DIFFERENT
        if _values_equal(source_value, persian_value):
            return DimensionStatus.PRESENT_AND_EQUAL
        return DimensionStatus.PRESENT_BUT_DIFFERENT

    if source_present and not persian_present:
        if absence_verified and search_complete:
            return DimensionStatus.ABSENT
        return DimensionStatus.NOT_OBSERVABLE

    if (not source_present) and persian_present:
        # Persian has a value the source lacks → mismatch/addition signal.
        return DimensionStatus.PRESENT_BUT_DIFFERENT

    # both absent
    return DimensionStatus.NOT_OBSERVABLE


def assess_dimensions(
    source_values: dict[Dimension, Any],
    persian_values: dict[Dimension, Any],
    *,
    absence_verified: bool = False,
    search_complete: bool = False,
) -> dict[Dimension, DimensionStatus]:
    """Assess all dimensions present in either side. Missing key → not present."""
    result: dict[Dimension, DimensionStatus] = {}
    all_dims = set(source_values) | set(persian_values)
    for dim in all_dims:
        sp = dim in source_values
        pp = dim in persian_values
        # refine presence for None values: a present None is still present if key exists
        result[dim] = assess_dimension(
            dim,
            source_present=sp,
            persian_present=pp,
            source_value=source_values.get(dim),
            persian_value=persian_values.get(dim),
            absence_verified=absence_verified,
            search_complete=search_complete,
        )
    return result


def source_dimension_values(fact: Fact) -> dict[Dimension, Any]:
    """Derive source-side dimension values from a Fact (best-effort, deterministic)."""
    out: dict[Dimension, Any] = {}
    entities = fact.anchors.get("entities") if isinstance(fact.anchors, dict) else None
    if isinstance(entities, list):
        ids = tuple(
            e.get("glossary_id")
            for e in entities
            if isinstance(e, dict) and e.get("glossary_id")
        )
        if ids:
            out[Dimension.ENTITY] = ids
    figures = fact.anchors.get("figures") if isinstance(fact.anchors, dict) else None
    if isinstance(figures, list) and figures:
        out[Dimension.FIGURE] = tuple(figures)
    dates = fact.anchors.get("dates") if isinstance(fact.anchors, dict) else None
    if isinstance(dates, list) and dates:
        out[Dimension.DATE] = tuple(dates)
    if fact.polarity not in (Polarity.UNKNOWN,):
        out[Dimension.POLARITY] = fact.polarity
    if fact.modality not in (Modality.UNKNOWN,):
        out[Dimension.MODALITY] = fact.modality
    if fact.attribution is not None:
        out[Dimension.ATTRIBUTION] = fact.attribution
    return out


def detect_conflict(
    candidate_statuses: list[dict[Dimension, DimensionStatus]],
) -> bool:
    """True if any verifiable dimension has both present_and_equal and
    present_but_different across candidates."""
    if len(candidate_statuses) < 2:
        return False
    for dim in VERIFIABLE_DIMENSIONS:
        vals = {cs.get(dim) for cs in candidate_statuses if dim in cs}
        if (
            DimensionStatus.PRESENT_AND_EQUAL in vals
            and DimensionStatus.PRESENT_BUT_DIFFERENT in vals
        ):
            return True
    return False


def is_partially_preserved(statuses: dict[Dimension, DimensionStatus]) -> bool:
    """True if at least one verifiable dim is absent (verified) and all present
    verifiable dims are equal, with at least one present_and_equal."""
    present_equal = [
        d for d, s in statuses.items()
        if s == DimensionStatus.PRESENT_AND_EQUAL and d in VERIFIABLE_DIMENSIONS
    ]
    absent_verified = [
        d for d, s in statuses.items()
        if s == DimensionStatus.ABSENT and d in VERIFIABLE_DIMENSIONS
    ]
    changed = [
        d for d, s in statuses.items()
        if s == DimensionStatus.PRESENT_BUT_DIFFERENT and d in VERIFIABLE_DIMENSIONS
    ]
    if not present_equal:
        return False
    if not absent_verified:
        return False
    if changed:
        return False
    return True


def all_verifiable_equal(statuses: dict[Dimension, DimensionStatus]) -> bool:
    """True if every observed verifiable dim is present_and_equal and at least one
    verifiable dim was observed (present)."""
    observed = [s for d, s in statuses.items() if d in VERIFIABLE_DIMENSIONS]
    if not observed:
        return False
    if not any(s == DimensionStatus.PRESENT_AND_EQUAL for s in observed):
        return False
    if any(s == DimensionStatus.PRESENT_BUT_DIFFERENT for s in observed):
        return False
    if any(s == DimensionStatus.ABSENT for s in observed):
        return False
    return True
