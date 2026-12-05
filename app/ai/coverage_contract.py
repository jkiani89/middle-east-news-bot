"""Phase 19 — Per-dimension search coverage contract (STEP 3f).

The existing ``SearchCoverage`` (``app.ai.facts``) carries a single
``complete_for_this_fact`` flag, which cannot express "entity search complete
but figure search incomplete". This module adds a per-dimension coverage record
and a report, without touching the frozen ``facts.py`` schema.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.ai.facts import Dimension


@dataclass(frozen=True)
class DimensionCoverage:
    """Auditable coverage for one dimension."""

    dimension: Dimension
    searched: bool
    complete: bool
    fields: tuple[str, ...] = ()
    sentence_ids: tuple[int, ...] = ()
    anchors_expected: tuple[str, ...] = ()
    anchors_searched: tuple[str, ...] = ()
    reason: str = "not_searched"

    def __post_init__(self) -> None:
        if self.complete and not self.searched:
            raise ValueError("DimensionCoverage.complete=True requires searched=True")
        if self.complete:
            if not self.fields:
                raise ValueError("DimensionCoverage.complete=True requires fields")
            if not self.sentence_ids:
                raise ValueError("DimensionCoverage.complete=True requires sentence_ids")
            if not (self.anchors_expected or self.anchors_searched):
                raise ValueError("DimensionCoverage.complete=True requires anchors")


@dataclass(frozen=True)
class FactCoverageReport:
    """Per-article coverage report across dimensions."""

    source_scope: str
    persian_scope: str
    dimensions: tuple[DimensionCoverage, ...] = ()
    overall_complete: bool = False
    truncated: bool = False
    cap: int = 50

    def for_dimension(self, dimension: Dimension) -> DimensionCoverage | None:
        for d in self.dimensions:
            if d.dimension == dimension:
                return d
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_scope": self.source_scope,
            "persian_scope": self.persian_scope,
            "overall_complete": self.overall_complete,
            "truncated": self.truncated,
            "cap": self.cap,
            "dimensions": [
                {
                    "dimension": d.dimension.value,
                    "searched": d.searched,
                    "complete": d.complete,
                    "fields": list(d.fields),
                    "sentence_ids": list(d.sentence_ids),
                    "anchors_expected": list(d.anchors_expected),
                    "anchors_searched": list(d.anchors_searched),
                    "reason": d.reason,
                }
                for d in self.dimensions
            ],
        }


def build_dimension_coverage(
    *,
    dimension: Dimension,
    searched: bool,
    complete: bool,
    fields: tuple[str, ...] = (),
    sentence_ids: tuple[int, ...] = (),
    anchors_expected: tuple[str, ...] = (),
    anchors_searched: tuple[str, ...] = (),
    reason: str = "not_searched",
) -> DimensionCoverage:
    if complete:
        reason = "complete"
    elif searched:
        if not reason or reason == "not_searched":
            reason = "scope_insufficient"
    else:
        reason = "not_searched"
    return DimensionCoverage(
        dimension=dimension,
        searched=searched,
        complete=complete,
        fields=fields,
        sentence_ids=sentence_ids,
        anchors_expected=anchors_expected,
        anchors_searched=anchors_searched,
        reason=reason,
    )


def build_fact_coverage_report(
    *,
    source_scope: str,
    persian_scope: str,
    dimensions: list[DimensionCoverage] | tuple[DimensionCoverage, ...],
    truncated: bool = False,
    cap: int = 50,
) -> FactCoverageReport:
    dims = tuple(dimensions)
    overall = bool(dims) and all(d.complete for d in dims)
    return FactCoverageReport(
        source_scope=source_scope,
        persian_scope=persian_scope,
        dimensions=dims,
        overall_complete=overall,
        truncated=truncated,
        cap=cap,
    )
