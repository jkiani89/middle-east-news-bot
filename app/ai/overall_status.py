"""Phase 19 — Overall Status Aggregation (STEP 3d).

Pure aggregation of candidate linking (3a), dimension status (3b) and absence
verification (3c) into a single ``FactStatus`` per source fact.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.ai.absence_verification import AbsenceResult
from app.ai.candidate_linking import CandidateCorrespondence, CandidateMatch
from app.ai.dimension_status import DimensionStatus, source_dimension_values
from app.ai.facts import (
    STATUS_REASONS,
    VERIFIABLE_DIMENSIONS,
    Dimension,
    FactStatus,
)


@dataclass(frozen=True)
class OverallResult:
    status: FactStatus
    status_reason: str
    candidate_labels: tuple[str, ...] = ()


def _source_values(source_fact: Any) -> dict[Dimension, Any]:
    try:
        return source_dimension_values(source_fact)
    except Exception:  # noqa: BLE001
        return {}


def _candidate_label(statuses: dict[Dimension, DimensionStatus], source_values: dict[Dimension, Any]) -> str:
    source_dims = set((source_values or {}).keys()) & set(VERIFIABLE_DIMENSIONS)

    # Conflict: present-but-different on a source-present verifiable dimension.
    if any(
        statuses.get(d) == DimensionStatus.PRESENT_BUT_DIFFERENT for d in source_dims
    ):
        return "contradicted"

    # Absent: at least one source-present verifiable dimension is absent.
    if any(statuses.get(d) == DimensionStatus.ABSENT for d in source_dims):
        return "partially_preserved"

    # Preserved: ALL source-present verifiable dimensions must exist and be equal.
    if source_dims and all(
        statuses.get(d) == DimensionStatus.PRESENT_AND_EQUAL for d in source_dims
    ):
        return "preserved"

    return "unknown"


_CHANGED_REASON_PRIORITY = [
    (Dimension.POLARITY, "polarity_mismatch"),
    (Dimension.FIGURE, "figure_mismatch"),
    (Dimension.DATE, "figure_mismatch"),
    (Dimension.MODALITY, "modality_mismatch"),
    (Dimension.ENTITY, "figure_mismatch"),
]


def _changed_reason(statuses_list: Sequence[dict[Dimension, DimensionStatus]]) -> str:
    for dim, reason in _CHANGED_REASON_PRIORITY:
        for sts in statuses_list:
            if sts.get(dim) == DimensionStatus.PRESENT_BUT_DIFFERENT:
                return reason
    return "figure_mismatch"


def _has_verified_verifiable(statuses: dict[Dimension, DimensionStatus]) -> bool:
    return any(
        d in VERIFIABLE_DIMENSIONS
        and s in (DimensionStatus.PRESENT_AND_EQUAL, DimensionStatus.PRESENT_BUT_DIFFERENT)
        for d, s in statuses.items()
    )


def _credible_contradiction(
    statuses: dict[Dimension, DimensionStatus],
    source_values: dict[Dimension, Any],
    persian_values: dict[Dimension, Any],
    correspondence: Any,
) -> bool:
    # Genuine polarity/modality contradiction (both sides asserted, values differ).
    for d in (Dimension.POLARITY, Dimension.MODALITY):
        if statuses.get(d) == DimensionStatus.PRESENT_BUT_DIFFERENT:
            return True
    # Anchor compatibility: at least one preserved verifiable dimension.
    for d, st in statuses.items():
        if d in VERIFIABLE_DIMENSIONS and st == DimensionStatus.PRESENT_AND_EQUAL:
            return True
    return False


_ABSENT_REASON_PRIORITY = [
    Dimension.ENTITY,
    Dimension.FIGURE,
    Dimension.DATE,
    Dimension.POLARITY,
    Dimension.MODALITY,
    Dimension.ATTRIBUTION,
]


def _absent_reason(absent_dimensions: list[Dimension]) -> str:
    absent_set = set(absent_dimensions)
    for dim in _ABSENT_REASON_PRIORITY:
        if dim in absent_set:
            return f"partial_{dim.value}_absent"
    return "partial_figure_absent"


def _is_semantic(correspondence: Any) -> bool:
    return str(correspondence).lower().endswith("semantic") or str(correspondence).lower() == "semantic"


def aggregate_status(
    source_fact: Any,
    candidates: Sequence[CandidateMatch] | None = None,
    candidate_statuses: Sequence[dict[Dimension, DimensionStatus]] | None = None,
    absence: AbsenceResult | None = None,
    *,
    reference_indeterminate: bool = False,
    candidate_correspondences: Sequence[Any] | None = None,
    candidate_persian_values: Sequence[dict[Dimension, Any]] | None = None,
    dimension_absences: dict[Dimension, AbsenceResult] | None = None,
) -> OverallResult:
    """Aggregate into a single FactStatus. Pure, order-independent."""
    cands = list(candidates) if candidates else []
    sts_list = list(candidate_statuses) if candidate_statuses else []
    corrs = list(candidate_correspondences) if candidate_correspondences else []
    cpv = list(candidate_persian_values) if candidate_persian_values else []

    # Safe input validation.
    if cands or sts_list or corrs or cpv:
        non_zero = {len(x) for x in (cands, sts_list, corrs, cpv) if len(x) > 0}
        if len(non_zero) > 1:
            return OverallResult(
                status=FactStatus.UNKNOWN,
                status_reason="candidate_input_mismatch",
                candidate_labels=(),
            )

    if not sts_list:
        sts_list = [{} for _ in cands]
    if not corrs:
        corrs = [CandidateCorrespondence.SEMANTIC for _ in cands]
    if not cpv:
        cpv = [{} for _ in cands]

    if not (len(cands) == len(sts_list) == len(corrs) == len(cpv)):
        return OverallResult(
            status=FactStatus.UNKNOWN,
            status_reason="candidate_input_mismatch",
            candidate_labels=(),
        )

    source_values = _source_values(source_fact)
    # Test/legacy fallback: when no source fact is supplied, derive source dims from
    # candidate statuses so synthetic tests remain meaningful. Production always
    # passes a real Fact.
    if not source_values and source_fact is None and sts_list:
        source_values = {
            d: True
            for sts in sts_list
            for d in sts
            if d in VERIFIABLE_DIMENSIONS
        }

    # No candidates.
    if not cands:
        if absence is not None and getattr(absence, "verified", False):
            return OverallResult(status=FactStatus.OMITTED, status_reason="absence_verified")
        reason = "anchor_not_located"
        if absence is not None and getattr(absence, "reason", "") == "scope_insufficient":
            reason = "persian_text_scope_insufficient"
        elif absence is not None and getattr(absence, "reason", "") == "search_incomplete":
            reason = "search_scope_insufficient"
        if reason not in STATUS_REASONS:
            reason = "anchor_not_located"
        return OverallResult(status=FactStatus.UNKNOWN, status_reason=reason)

    # Reference indeterminate.
    if reference_indeterminate:
        return OverallResult(
            status=FactStatus.UNKNOWN,
            status_reason="persian_counterpart_ambiguous",
            candidate_labels=tuple(
                _candidate_label(s, source_values) for s in sts_list
            ),
        )

    # Compatible (SEMANTIC) candidates only.
    compatible_indices = [i for i in range(len(cands)) if _is_semantic(corrs[i])]
    compatible = [(cands[i], sts_list[i], corrs[i], cpv[i]) for i in compatible_indices]

    if not compatible:
        if absence is not None and getattr(absence, "verified", False):
            return OverallResult(status=FactStatus.OMITTED, status_reason="absence_verified")
        reason = "anchor_not_located"
        if absence is not None and getattr(absence, "reason", "") == "scope_insufficient":
            reason = "persian_text_scope_insufficient"
        elif absence is not None and getattr(absence, "reason", "") == "search_incomplete":
            reason = "search_scope_insufficient"
        if reason not in STATUS_REASONS:
            reason = "anchor_not_located"
        return OverallResult(status=FactStatus.UNKNOWN, status_reason=reason)

    compatible_labels = [
        _candidate_label(sts, source_values) for (_, sts, _, _) in compatible
    ]

    # Candidate disagreement.
    if len(set(compatible_labels)) > 1:
        return OverallResult(
            status=FactStatus.UNKNOWN,
            status_reason="persian_counterpart_ambiguous",
            candidate_labels=tuple(compatible_labels),
        )

    lab = compatible_labels[0]

    # Preserved gate.
    if lab == "preserved":
        has_identity = any(getattr(c, "identity_anchors", ()) for c, _, _, _ in compatible)
        if not has_identity:
            return OverallResult(
                status=FactStatus.UNKNOWN,
                status_reason="anchor_not_located",
                candidate_labels=tuple(compatible_labels),
            )

        insufficient = False
        for (_, sts, corr, _) in compatible:
            if _candidate_label(sts, source_values) != "preserved":
                continue
            if not _is_semantic(corr):
                insufficient = True
                break
            if not all(
                sts.get(d) == DimensionStatus.PRESENT_AND_EQUAL for d in source_values if d in VERIFIABLE_DIMENSIONS
            ) or not source_values:
                # Require all source-present verifiable dims to be present and equal.
                if not (set(source_values) & VERIFIABLE_DIMENSIONS) or not all(
                    sts.get(d) == DimensionStatus.PRESENT_AND_EQUAL
                    for d in (set(source_values) & VERIFIABLE_DIMENSIONS)
                ):
                    insufficient = True
                    break
            if not _has_verified_verifiable(sts):
                insufficient = True
                break

        has_absence = any(
            any(s == DimensionStatus.ABSENT for s in sts.values()) for (_, sts, _, _) in compatible
        )
        if has_absence:
            return OverallResult(
                status=FactStatus.UNKNOWN,
                status_reason="search_scope_insufficient",
                candidate_labels=tuple(compatible_labels),
            )

        if insufficient:
            return OverallResult(
                status=FactStatus.UNKNOWN,
                status_reason="search_scope_insufficient",
                candidate_labels=tuple(compatible_labels),
            )

        if any(_has_verified_verifiable(sts) for (_, sts, _, _) in compatible):
            return OverallResult(
                status=FactStatus.PRESERVED,
                status_reason="",
                candidate_labels=tuple(compatible_labels),
            )
        return OverallResult(
            status=FactStatus.UNKNOWN,
            status_reason="search_scope_insufficient",
            candidate_labels=tuple(compatible_labels),
        )

    # Contradiction gate: all compatible candidates must be contradicted and credible.
    if lab == "contradicted":
        if any(_candidate_label(sts, source_values) != "contradicted" for (_, sts, _, _) in compatible):
            return OverallResult(
                status=FactStatus.UNKNOWN,
                status_reason="persian_counterpart_ambiguous",
                candidate_labels=tuple(compatible_labels),
            )
        credibility = [
            _credible_contradiction(sts, source_values, pv, corr)
            for (_, sts, corr, pv) in compatible
        ]
        if not credibility or not all(credibility):
            return OverallResult(
                status=FactStatus.UNKNOWN,
                status_reason="candidate_contradiction_not_credible",
                candidate_labels=tuple(compatible_labels),
            )
        reason = _changed_reason([sts for (_, sts, _, _) in compatible])
        if reason not in STATUS_REASONS:
            reason = "figure_mismatch"
        return OverallResult(
            status=FactStatus.CONTRADICTED,
            status_reason=reason,
            candidate_labels=tuple(compatible_labels),
        )

    # Partially preserved gate.
    if lab == "partially_preserved":
        source_dims = set(source_values) & VERIFIABLE_DIMENSIONS
        has_pae = any(
            sts.get(d) == DimensionStatus.PRESENT_AND_EQUAL
            for d in source_dims
            for (_, sts, _, _) in compatible
        )
        if not has_pae:
            return OverallResult(
                status=FactStatus.UNKNOWN,
                status_reason="search_scope_insufficient",
                candidate_labels=tuple(compatible_labels),
            )

        absent_dimensions: list[Dimension] = []
        for (_, sts, _, _) in compatible:
            for d in source_dims:
                if sts.get(d) == DimensionStatus.ABSENT:
                    ar = (dimension_absences or {}).get(d)
                    if not (
                        ar is not None
                        and getattr(ar, "dimension", None) == d
                        and getattr(ar, "verified", False)
                        and getattr(ar, "search_complete", False)
                    ):
                        return OverallResult(
                            status=FactStatus.UNKNOWN,
                            status_reason="search_scope_insufficient",
                            candidate_labels=tuple(compatible_labels),
                        )
                    absent_dimensions.append(d)

        if not absent_dimensions:
            return OverallResult(
                status=FactStatus.UNKNOWN,
                status_reason="search_scope_insufficient",
                candidate_labels=tuple(compatible_labels),
            )

        if any(
            sts.get(d) == DimensionStatus.PRESENT_BUT_DIFFERENT
            for d in source_dims
            for (_, sts, _, _) in compatible
        ):
            return OverallResult(
                status=FactStatus.UNKNOWN,
                status_reason="persian_counterpart_ambiguous",
                candidate_labels=tuple(compatible_labels),
            )

        reason = _absent_reason(absent_dimensions)
        if reason not in STATUS_REASONS:
            reason = "partial_figure_absent"
        return OverallResult(
            status=FactStatus.PARTIALLY_PRESERVED,
            status_reason=reason,
            candidate_labels=tuple(compatible_labels),
        )

    if lab == "unknown":
        return OverallResult(
            status=FactStatus.UNKNOWN,
            status_reason="anchor_not_located",
            candidate_labels=tuple(compatible_labels),
        )

    return OverallResult(
        status=FactStatus.UNKNOWN,
        status_reason="persian_counterpart_ambiguous",
        candidate_labels=tuple(compatible_labels),
    )
