"""Phase 19 / Step 3d — Overall Status Aggregation synthetic tests."""

from __future__ import annotations

from app.ai.absence_verification import AbsenceResult
from app.ai.candidate_linking import CandidateMatch
from app.ai.dimension_status import DimensionStatus
from app.ai.facts import Dimension, FactStatus, Span
from app.ai.overall_status import OverallResult, aggregate_status


def _cand(identity=()):
    return CandidateMatch(
        persian_span=Span(sentence_id=1, text_excerpt="x"),
        identity_anchors=tuple(identity),
        supporting_anchors=(),
        anchor_matches=(),
        match_type="identity" if identity else "search_hint",
        source_fact_id="F1",
    )


def _abs(verified=False, reason="anchor_not_located", complete=False):
    return AbsenceResult(verified=verified, reason=reason, search_complete=complete)


# ---------- full preservation ----------


def test_full_preservation():
    cand = _cand(identity=("e1",))
    sts = {Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL,
           Dimension.FIGURE: DimensionStatus.PRESENT_AND_EQUAL}
    res = aggregate_status(None, [cand], [sts], _abs(verified=False))
    assert res.status == FactStatus.PRESERVED


# ---------- full change ----------


def test_full_change():
    cand = _cand(identity=("e1",))
    sts = {Dimension.POLARITY: DimensionStatus.PRESENT_BUT_DIFFERENT}
    res = aggregate_status(None, [cand], [sts], _abs())
    assert res.status == FactStatus.CONTRADICTED


# ---------- partial preservation ----------


def test_partial_preservation():
    cand = _cand(identity=("e1",))
    sts = {Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL,
           Dimension.FIGURE: DimensionStatus.ABSENT}
    from app.ai.absence_verification import AbsenceResult
    dim_abs = {Dimension.FIGURE: AbsenceResult(
        verified=True, reason="absence_verified", dimension=Dimension.FIGURE,
        search_complete=True,
    )}
    res = aggregate_status(
        None, [cand], [sts], _abs(verified=True, complete=True),
        dimension_absences=dim_abs,
    )
    assert res.status == FactStatus.PARTIALLY_PRESERVED


# ---------- unknown / insufficient ----------


def test_unknown_insufficient():
    cand = _cand(identity=("e1",))
    sts = {Dimension.ENTITY: DimensionStatus.NOT_OBSERVABLE}
    res = aggregate_status(None, [cand], [sts], _abs())
    assert res.status == FactStatus.UNKNOWN


# ---------- verified absence ----------


def test_verified_absence():
    res = aggregate_status(None, [], [], _abs(verified=True, reason="absence_verified", complete=True))
    assert res.status == FactStatus.OMITTED


# ---------- unverified absence ----------


def test_unverified_absence():
    res = aggregate_status(None, [], [], _abs(verified=False, reason="search_incomplete", complete=False))
    assert res.status == FactStatus.UNKNOWN


# ---------- multiple candidates ----------


def test_multiple_candidates():
    c1 = _cand(identity=("e1",))
    c2 = _cand(identity=("e1",))
    sts1 = {Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL}
    sts2 = {Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL}
    res = aggregate_status(None, [c1, c2], [sts1, sts2], _abs())
    assert res.status == FactStatus.PRESERVED


# ---------- conflicting candidates ----------


def test_conflicting_candidates():
    c1 = _cand(identity=("e1",))
    c2 = _cand(identity=("e1",))
    sts1 = {Dimension.POLARITY: DimensionStatus.PRESENT_AND_EQUAL}
    sts2 = {Dimension.POLARITY: DimensionStatus.PRESENT_BUT_DIFFERENT}
    res = aggregate_status(None, [c1, c2], [sts1, sts2], _abs())
    # preserved + contradicted -> unknown (candidate disagreement)
    assert res.status == FactStatus.UNKNOWN


# ---------- mixed dimension statuses ----------


def test_mixed_dimensions():
    cand = _cand(identity=("e1",))
    sts = {Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL,
           Dimension.FIGURE: DimensionStatus.PRESENT_BUT_DIFFERENT}
    res = aggregate_status(None, [cand], [sts], _abs())
    assert res.status == FactStatus.CONTRADICTED


# ---------- candidate without verifiable dimension ----------


def test_candidate_without_verifiable():
    cand = _cand(identity=("e1",))
    # Use not_observable for all.
    sts2 = {Dimension.ENTITY: DimensionStatus.NOT_OBSERVABLE}
    res = aggregate_status(None, [cand], [sts2], _abs())
    assert res.status == FactStatus.UNKNOWN


# ---------- order independence ----------


def test_order_independence():
    c1 = _cand(identity=("e1",))
    c2 = _cand(identity=("e1",))
    sts1 = {Dimension.POLARITY: DimensionStatus.PRESENT_AND_EQUAL}
    sts2 = {Dimension.POLARITY: DimensionStatus.PRESENT_BUT_DIFFERENT}
    r1 = aggregate_status(None, [c1, c2], [sts1, sts2], _abs())
    r2 = aggregate_status(None, [c2, c1], [sts2, sts1], _abs())
    assert r1.status == r2.status


# ---------- None and empty input ----------


def test_none_empty_input():
    res = aggregate_status(None, None, None, None)
    assert res.status == FactStatus.UNKNOWN


def test_empty_candidates_list():
    res = aggregate_status(None, [], [], None)
    assert res.status == FactStatus.UNKNOWN


# ---------- unknown not converted to changed ----------


def test_unknown_not_changed():
    cand = _cand(identity=("e1",))
    sts = {Dimension.ENTITY: DimensionStatus.NOT_OBSERVABLE}
    res = aggregate_status(None, [cand], [sts], _abs())
    assert res.status != FactStatus.CONTRADICTED
    assert res.status == FactStatus.UNKNOWN


# ---------- non-match not proven change ----------


def test_nonmatch_not_proven_change():
    # no candidate at all → unknown, not contradicted
    res = aggregate_status(None, [], [], _abs(verified=False))
    assert res.status == FactStatus.UNKNOWN
    assert res.status != FactStatus.CONTRADICTED


# ---------- unknown not outvoted by preserved ----------


def test_unknown_not_outvoted():
    c1 = _cand(identity=("e1",))
    c2 = _cand(identity=("e1",))
    sts1 = {Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL}
    sts2 = {Dimension.ENTITY: DimensionStatus.NOT_OBSERVABLE}
    # sts2 label unknown, sts1 label preserved (entity present_and_equal) → unknown not outvoted
    res = aggregate_status(None, [c1, c2], [sts1, sts2], _abs())
    assert res.status == FactStatus.UNKNOWN


# ---------- reference indeterminate ----------


def test_reference_indeterminate():
    cand = _cand(identity=("e1",))
    sts = {Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL}
    res = aggregate_status(None, [cand], [sts], _abs(), reference_indeterminate=True)
    assert res.status == FactStatus.UNKNOWN


# ---------- preserved requires identity ----------


def test_preserved_requires_identity():
    cand = _cand(identity=())  # no identity
    sts = {Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL}
    res = aggregate_status(None, [cand], [sts], _abs())
    # candidate has no identity → treated as no candidate? candidates list non-empty but no identity
    # Our code checks has_identity from cands; if none → unknown
    assert res.status == FactStatus.UNKNOWN


# ---------- result dataclass ----------


def test_result_dataclass():
    res = OverallResult(status=FactStatus.UNKNOWN, status_reason="anchor_not_located")
    assert res.status == FactStatus.UNKNOWN
    assert res.candidate_labels == ()


# ---------- Step 6C regression tests (P2) ----------

def test_p2_extra_date_in_candidate_not_contradicted():
    # C1-like: date present_but_different with no preserved anchor -> not contradicted
    cand = _cand(identity=("e1",))
    sts = {Dimension.DATE: DimensionStatus.PRESENT_BUT_DIFFERENT}
    res = aggregate_status(None, [cand], [sts], _abs())
    assert res.status != FactStatus.CONTRADICTED
    assert res.status == FactStatus.UNKNOWN


def test_p2_unrelated_figure_not_contradicted():
    # C4-like: conflicting figure with no preserved anchor -> not contradicted
    cand = _cand(identity=("e1",))
    sts = {Dimension.FIGURE: DimensionStatus.PRESENT_BUT_DIFFERENT}
    res = aggregate_status(None, [cand], [sts], _abs())
    assert res.status != FactStatus.CONTRADICTED
    assert res.status == FactStatus.UNKNOWN


def test_p2_genuine_figure_contradiction_still_detected():
    # real 6 vs 7 with entity anchor preserved -> contradicted
    cand = _cand(identity=("e1",))
    sts = {Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL,
           Dimension.FIGURE: DimensionStatus.PRESENT_BUT_DIFFERENT}
    res = aggregate_status(None, [cand], [sts], _abs())
    assert res.status == FactStatus.CONTRADICTED


def test_p2_candidate_without_compatible_evidence_not_contradicted():
    cand = _cand(identity=("e1",))
    sts = {Dimension.ENTITY: DimensionStatus.NOT_OBSERVABLE,
           Dimension.FIGURE: DimensionStatus.PRESENT_BUT_DIFFERENT}
    res = aggregate_status(None, [cand], [sts], _abs())
    assert res.status != FactStatus.CONTRADICTED
    assert res.status == FactStatus.UNKNOWN
