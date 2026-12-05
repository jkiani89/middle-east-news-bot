"""Phase 19 — Absence Verification (STEP 3c).

Pure, independent absence verification.

Absence is **never** inferred from an empty candidate list or a ``None`` value alone.
It requires a complete, auditable ``SearchCoverage`` and a verified search result.

This module is independent of candidate linking (3a) and dimension status (3b); it only
produces a verification verdict that those modules consume.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.ai.candidate_linking import CandidateMatch
from app.ai.facts import (
    UNVERIFIABLE_DIMENSIONS,
    VERIFIABLE_DIMENSIONS,
    Dimension,
    PersianTextScope,
    SearchCoverage,
)


@dataclass(frozen=True)
class AbsenceResult:
    """Verdict of an absence verification attempt."""

    verified: bool
    reason: str  # absence_verified | search_incomplete | candidate_found |
    #              not_verifiable | insufficient_evidence | scope_insufficient
    dimension: Dimension | None = None
    search_complete: bool = False
    candidates_checked: int = 0


# Dimension -> candidate anchor-kind relevance.
_ANCHOR_DIMENSIONS = {Dimension.ENTITY, Dimension.FIGURE, Dimension.DATE}


def _is_verifiable(dimension: Dimension) -> bool:
    return dimension in VERIFIABLE_DIMENSIONS and dimension not in UNVERIFIABLE_DIMENSIONS


def _dimension_complete(
    search_coverage: SearchCoverage | None,
    dimension: Dimension,
    dimension_searched: bool | None,
) -> bool:
    if dimension_searched is not None:
        return bool(dimension_searched)
    if search_coverage is None or not search_coverage.complete_for_this_fact:
        return False
    # If anchors lists are populated, check dimension relevance.
    searched = set(search_coverage.searched_anchors) | set(search_coverage.anchors_searched)
    expected = set(search_coverage.expected_anchors)
    pool = searched | expected
    if not pool:
        # No anchor info recorded → rely on complete_for_this_fact (complete for all).
        return True
    # Map dimension to candidate anchor tokens loosely.
    dim_tokens = {dimension.value, f"{dimension.value}s"}
    if pool & dim_tokens:
        return True
    # If the dimension is an anchor dimension and its token is absent from pool,
    # but complete_for_this_fact is True and pool non-empty for OTHER dims → incomplete.
    if dimension in _ANCHOR_DIMENSIONS:
        return False
    # Non-anchor verifiable dims (polarity/modality/attribution): complete if any pool.
    return True


def _candidate_contains_dimension(candidate: CandidateMatch, dimension: Dimension) -> bool:
    if dimension == Dimension.ENTITY:
        return bool(candidate.identity_anchors)
    if dimension == Dimension.FIGURE:
        return any(a.startswith("figure:") for a in candidate.supporting_anchors)
    if dimension == Dimension.DATE:
        return any(a.startswith("date:") for a in candidate.supporting_anchors)
    # For non-anchor verifiable dims, any candidate implies possible presence.
    return True


def verify_absence(
    dimension: Dimension,
    candidates: list[CandidateMatch] | tuple[CandidateMatch, ...],
    search_coverage: SearchCoverage | None,
    *,
    dimension_searched: bool | None = None,
    verifiable: bool | None = None,
) -> AbsenceResult:
    """Verify whether ``dimension`` is genuinely absent.

    Returns AbsenceResult with verified=True only when all conditions hold.
    """
    cands = list(candidates) if candidates is not None else []
    if verifiable is None:
        verifiable = _is_verifiable(dimension)

    if not verifiable:
        return AbsenceResult(
            verified=False,
            reason="not_verifiable",
            dimension=dimension,
            search_complete=False,
            candidates_checked=len(cands),
        )

    complete = _dimension_complete(search_coverage, dimension, dimension_searched)

    if not complete:
        return AbsenceResult(
            verified=False,
            reason="search_incomplete",
            dimension=dimension,
            search_complete=False,
            candidates_checked=len(cands),
        )

    # Check if any candidate contains the dimension.
    for cand in cands:
        if _candidate_contains_dimension(cand, dimension):
            return AbsenceResult(
                verified=False,
                reason="candidate_found",
                dimension=dimension,
                search_complete=True,
                candidates_checked=len(cands),
            )

    # Also require searched fields non-empty (evidence).
    if search_coverage is None or not search_coverage.persian_fields_searched:
        return AbsenceResult(
            verified=False,
            reason="insufficient_evidence",
            dimension=dimension,
            search_complete=False,
            candidates_checked=len(cands),
        )

    return AbsenceResult(
        verified=True,
        reason="absence_verified",
        dimension=dimension,
        search_complete=True,
        candidates_checked=len(cands),
    )


def verify_fact_absence(
    candidates: list[CandidateMatch] | tuple[CandidateMatch, ...],
    search_coverage: SearchCoverage | None,
    *,
    persian_text_scope: PersianTextScope = PersianTextScope.SUMMARY,
    source_from_body: bool = False,
) -> AbsenceResult:
    """Fact-level absence (omitted). Scope check: body fact vs summary → insufficient."""
    cands = list(candidates) if candidates is not None else []

    if search_coverage is None or not search_coverage.complete_for_this_fact:
        return AbsenceResult(
            verified=False,
            reason="search_incomplete",
            search_complete=False,
            candidates_checked=len(cands),
        )

    if cands:
        return AbsenceResult(
            verified=False,
            reason="candidate_found",
            search_complete=True,
            candidates_checked=len(cands),
        )

    if source_from_body and persian_text_scope in (
        PersianTextScope.HEADLINE,
        PersianTextScope.SUMMARY,
    ):
        return AbsenceResult(
            verified=False,
            reason="scope_insufficient",
            search_complete=True,
            candidates_checked=len(cands),
        )

    if not search_coverage.persian_fields_searched:
        return AbsenceResult(
            verified=False,
            reason="insufficient_evidence",
            search_complete=True,
            candidates_checked=len(cands),
        )

    return AbsenceResult(
        verified=True,
        reason="absence_verified",
        search_complete=True,
        candidates_checked=len(cands),
    )
