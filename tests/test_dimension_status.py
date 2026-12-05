"""Phase 19 / Step 3b — Dimension Status synthetic tests."""

from __future__ import annotations

from app.ai.dimension_status import (
    DimensionReport,
    DimensionStatus,
    all_verifiable_equal,
    assess_dimension,
    assess_dimensions,
    detect_conflict,
    is_partially_preserved,
    source_dimension_values,
)
from app.ai.facts import Dimension, Fact, Modality, Polarity


def test_full_preservation():
    st = assess_dimension(
        Dimension.POLARITY,
        source_present=True, persian_present=True,
        source_value=Polarity.POSITIVE, persian_value=Polarity.POSITIVE,
    )
    assert st == DimensionStatus.PRESENT_AND_EQUAL


def test_changed_dimension():
    st = assess_dimension(
        Dimension.POLARITY,
        source_present=True, persian_present=True,
        source_value=Polarity.POSITIVE, persian_value=Polarity.NEGATIVE,
    )
    assert st == DimensionStatus.PRESENT_BUT_DIFFERENT


def test_partial_preservation():
    statuses = assess_dimensions(
        {Dimension.ENTITY: ("e1",), Dimension.FIGURE: ("100",)},
        {Dimension.ENTITY: ("e1",)},  # figure absent
        absence_verified=True, search_complete=True,
    )
    assert statuses[Dimension.ENTITY] == DimensionStatus.PRESENT_AND_EQUAL
    assert statuses[Dimension.FIGURE] == DimensionStatus.ABSENT
    assert is_partially_preserved(statuses) is True


def test_insufficient_evidence():
    # absence not verified → not_observable, not absent
    st = assess_dimension(
        Dimension.FIGURE,
        source_present=True, persian_present=False,
        source_value="100", absence_verified=False, search_complete=False,
    )
    assert st == DimensionStatus.NOT_OBSERVABLE


def test_none_equals_none_not_preserved():
    st = assess_dimension(
        Dimension.ENTITY,
        source_present=True, persian_present=True,
        source_value=None, persian_value=None,
    )
    # both present keys but None values → not_observable (None==None is not preserved)
    assert st != DimensionStatus.PRESENT_AND_EQUAL
    assert st == DimensionStatus.NOT_OBSERVABLE


def test_none_both_absent():
    # keys absent on both sides
    statuses = assess_dimensions({}, {})
    assert statuses == {}


def test_unverifiable_dimension():
    st = assess_dimension(
        Dimension.EVENT,
        source_present=True, persian_present=True,
        source_value="attack", persian_value="attack",
    )
    assert st == DimensionStatus.NOT_OBSERVABLE


def test_multiple_candidates_independent():
    c1 = {Dimension.POLARITY: DimensionStatus.PRESENT_AND_EQUAL}
    c2 = {Dimension.POLARITY: DimensionStatus.PRESENT_AND_EQUAL}
    assert detect_conflict([c1, c2]) is False


def test_conflicting_candidates():
    c1 = {Dimension.POLARITY: DimensionStatus.PRESENT_AND_EQUAL}
    c2 = {Dimension.POLARITY: DimensionStatus.PRESENT_BUT_DIFFERENT}
    assert detect_conflict([c1, c2]) is True


def test_invalid_anchor_unverifiable():
    # entity anchor missing → not_observable for entity? entity is verifiable
    st = assess_dimension(
        Dimension.ENTITY,
        source_present=False, persian_present=False,
    )
    assert st == DimensionStatus.NOT_OBSERVABLE


def test_incomplete_input_no_crash():
    statuses = assess_dimensions({}, {}, absence_verified=False, search_complete=False)
    assert isinstance(statuses, dict)


def test_unknown_vs_changed():
    # changed requires both present; unknown/not_observable when absent
    st_changed = assess_dimension(
        Dimension.FIGURE, source_present=True, persian_present=True,
        source_value="5", persian_value="6",
    )
    st_unknown = assess_dimension(
        Dimension.FIGURE, source_present=True, persian_present=False,
        source_value="5", absence_verified=False, search_complete=False,
    )
    assert st_changed == DimensionStatus.PRESENT_BUT_DIFFERENT
    assert st_unknown == DimensionStatus.NOT_OBSERVABLE
    assert st_changed != st_unknown


def test_nonmatch_vs_proven_change():
    # proven change: both present, values differ
    st = assess_dimension(
        Dimension.MODALITY, source_present=True, persian_present=True,
        source_value=Modality.ASSERTED, persian_value=Modality.DENIED,
    )
    assert st == DimensionStatus.PRESENT_BUT_DIFFERENT
    # non-match/absent: source present, persian absent, not verified
    st2 = assess_dimension(
        Dimension.MODALITY, source_present=True, persian_present=False,
        source_value=Modality.ASSERTED, absence_verified=False, search_complete=False,
    )
    assert st2 == DimensionStatus.NOT_OBSERVABLE


def test_all_verifiable_equal():
    statuses = {
        Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL,
        Dimension.FIGURE: DimensionStatus.PRESENT_AND_EQUAL,
    }
    assert all_verifiable_equal(statuses) is True


def test_all_verifiable_equal_false_if_changed():
    statuses = {
        Dimension.ENTITY: DimensionStatus.PRESENT_AND_EQUAL,
        Dimension.FIGURE: DimensionStatus.PRESENT_BUT_DIFFERENT,
    }
    assert all_verifiable_equal(statuses) is False


def test_all_verifiable_equal_false_if_none_observed():
    statuses = {Dimension.ENTITY: DimensionStatus.NOT_OBSERVABLE}
    assert all_verifiable_equal(statuses) is False


def test_source_dimension_values():
    fact = Fact(
        fact_id="F1", record_id="R1", sentence_id=1,
        anchors={"entities": [{"glossary_id": "e1"}], "figures": [{"value": 5}], "dates": ["2021"]},
        polarity=Polarity.POSITIVE, modality=Modality.ASSERTED, attribution="src",
    )
    vals = source_dimension_values(fact)
    assert Dimension.ENTITY in vals
    assert Dimension.FIGURE in vals
    assert Dimension.DATE in vals
    assert vals[Dimension.POLARITY] == Polarity.POSITIVE
    assert vals[Dimension.MODALITY] == Modality.ASSERTED
    assert vals[Dimension.ATTRIBUTION] == "src"


def test_partial_preservation_requires_verified_absence():
    # absent without verification → not_observable → not partial
    statuses = assess_dimensions(
        {Dimension.ENTITY: ("e1",), Dimension.FIGURE: ("100",)},
        {Dimension.ENTITY: ("e1",)},
        absence_verified=False, search_complete=False,
    )
    assert statuses[Dimension.FIGURE] == DimensionStatus.NOT_OBSERVABLE
    assert is_partially_preserved(statuses) is False


def test_partial_preservation_requires_present_equal():
    statuses = {
        Dimension.ENTITY: DimensionStatus.PRESENT_BUT_DIFFERENT,
        Dimension.FIGURE: DimensionStatus.ABSENT,
    }
    assert is_partially_preserved(statuses) is False


def test_tuple_equality_order_irrelevant():
    st = assess_dimension(
        Dimension.ENTITY,
        source_present=True, persian_present=True,
        source_value=("a", "b"), persian_value=("b", "a"),
    )
    assert st == DimensionStatus.PRESENT_AND_EQUAL


def test_addition_signal():
    # source absent, persian present → present_but_different
    st = assess_dimension(
        Dimension.ENTITY,
        source_present=False, persian_present=True,
        persian_value=("x",),
    )
    assert st == DimensionStatus.PRESENT_BUT_DIFFERENT


def test_absent_with_verification():
    st = assess_dimension(
        Dimension.FIGURE,
        source_present=True, persian_present=False,
        source_value="100", absence_verified=True, search_complete=True,
    )
    assert st == DimensionStatus.ABSENT


def test_report_dataclass():
    r = DimensionReport(
        dimension=Dimension.FIGURE, status=DimensionStatus.ABSENT,
        source_present=True, persian_present=False,
    )
    assert r.status == DimensionStatus.ABSENT


# ---------- Step 6C regression tests (P0/P1) ----------

def test_polarity_source_unknown_not_contradicted():
    # P0: source did not assert polarity (unknown) -> not_observable
    st = assess_dimension(
        Dimension.POLARITY,
        source_present=False, persian_present=True,
        persian_value=Polarity.NEGATIVE,
    )
    assert st == DimensionStatus.NOT_OBSERVABLE


def test_modality_source_unknown_not_contradicted():
    st = assess_dimension(
        Dimension.MODALITY,
        source_present=False, persian_present=True,
        persian_value=Modality.ALLEGED,
    )
    assert st == DimensionStatus.NOT_OBSERVABLE


def test_entity_subset_not_mismatch():
    # P1a: extra Persian entities do not cause mismatch
    st = assess_dimension(
        Dimension.ENTITY,
        source_present=True, persian_present=True,
        source_value=("e1",), persian_value=("e1", "e2"),
    )
    assert st == DimensionStatus.PRESENT_AND_EQUAL


def test_entity_partial_missing_not_contradicted():
    st = assess_dimension(
        Dimension.ENTITY,
        source_present=True, persian_present=True,
        source_value=("e1", "e2"), persian_value=("e1",),
        absence_verified=True, search_complete=True,
    )
    assert st == DimensionStatus.ABSENT


def test_figure_subset_equal():
    st = assess_dimension(
        Dimension.FIGURE,
        source_present=True, persian_present=True,
        source_value=(6,), persian_value=(6, 4),
    )
    assert st == DimensionStatus.PRESENT_AND_EQUAL


def test_figure_conflict_contradicted():
    st = assess_dimension(
        Dimension.FIGURE,
        source_present=True, persian_present=True,
        source_value=(6,), persian_value=(7,),
    )
    assert st == DimensionStatus.PRESENT_BUT_DIFFERENT


def test_figure_partial_omission_unverified():
    st = assess_dimension(
        Dimension.FIGURE,
        source_present=True, persian_present=True,
        source_value=(6, 4), persian_value=(6,),
        absence_verified=False, search_complete=False,
    )
    assert st == DimensionStatus.NOT_OBSERVABLE


def test_polarity_genuine_contradiction_still_detected():
    # genuine contradiction must still be flagged
    st = assess_dimension(
        Dimension.POLARITY,
        source_present=True, persian_present=True,
        source_value=Polarity.POSITIVE, persian_value=Polarity.NEGATIVE,
    )
    assert st == DimensionStatus.PRESENT_BUT_DIFFERENT
