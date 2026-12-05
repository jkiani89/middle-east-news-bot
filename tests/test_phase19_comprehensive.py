"""Phase 19 / Step 3e — Comprehensive fixture integration tests (3a–3d)."""

from __future__ import annotations

from app.ai.absence_verification import verify_absence, verify_fact_absence
from app.ai.candidate_linking import InjectedForm, find_candidates
from app.ai.dimension_status import DimensionStatus, assess_dimensions, source_dimension_values
from app.ai.facts import (
    Dimension,
    Fact,
    FactStatus,
    Modality,
    Polarity,
    SearchCoverage,
    Span,
)
from app.ai.overall_status import aggregate_status


def _fact(fid="F1", anchors=None, polarity=Polarity.UNKNOWN, modality=Modality.UNKNOWN, attribution=None):
    if anchors is None:
        anchors = {"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]}
    return Fact(fact_id=fid, record_id="R1", sentence_id=1, anchors=anchors,
                polarity=polarity, modality=modality, attribution=attribution)


def _cov(complete=True, fields=("headline_fa",), sids=(1,)):
    return SearchCoverage(
        anchors_searched=("e1",), expected_anchors=("e1",), searched_anchors=("e1",),
        persian_fields_searched=tuple(fields), persian_sentence_ids_searched=tuple(sids),
        persian_sentences_searched=len(sids), complete_for_this_fact=complete,
    )


def _run(source_fact, spans, persian_values=None, absence_verified=False, search_complete=True,
         reference_indeterminate=False, injected=None):
    cands_res = find_candidates(source_fact, spans, injected_forms=injected)
    cands = list(cands_res.candidates)
    # per-candidate dimension statuses
    src_vals = source_dimension_values(source_fact)
    pv = persian_values or {}
    sts_list = []
    for _ in cands:
        sts = assess_dimensions(src_vals, pv, absence_verified=absence_verified,
                                search_complete=search_complete)
        sts_list.append(sts)
    # absence
    cov = _cov(complete=search_complete)
    abs_res = verify_fact_absence(cands, cov) if (not cands) else None
    if cands:
        # dimension-level absence for partial
        dim_abs = verify_absence(Dimension.FIGURE, cands, cov, dimension_searched=search_complete)
        absence_for_agg = _absence_from_dim(dim_abs, search_complete)
    else:
        absence_for_agg = abs_res
    agg = aggregate_status(source_fact, cands, sts_list, absence_for_agg,
                           reference_indeterminate=reference_indeterminate)
    return cands_res, sts_list, agg


def _absence_from_dim(da, search_complete):
    from app.ai.absence_verification import AbsenceResult
    return AbsenceResult(verified=da.verified, reason=da.reason, search_complete=da.search_complete)


# ---------- 1. fully preserved ----------


def test_scenario_1_fully_preserved():
    fact = _fact(polarity=Polarity.POSITIVE, modality=Modality.ASSERTED)
    spans = [Span(sentence_id=1, text_excerpt="پوتین در تهران")]
    pv = {Dimension.ENTITY: ("e1",), Dimension.POLARITY: Polarity.POSITIVE,
          Dimension.MODALITY: Modality.ASSERTED}
    cands_res, sts, agg = _run(fact, spans, persian_values=pv, search_complete=True)
    assert len(cands_res.candidates) == 1
    assert agg.status == FactStatus.PRESERVED


# ---------- 2. fully changed ----------


def test_scenario_2_fully_changed():
    fact = _fact(polarity=Polarity.POSITIVE)
    spans = [Span(sentence_id=1, text_excerpt="پوتین در تهران")]
    pv = {Dimension.ENTITY: ("e1",), Dimension.POLARITY: Polarity.NEGATIVE}
    cands_res, sts, agg = _run(fact, spans, persian_values=pv)
    assert agg.status == FactStatus.CONTRADICTED


# ---------- 3. partial preservation ----------


def test_scenario_3_partial():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}],
                  "figures": [{"value": 100.0, "raw": None}]})
    spans = [Span(sentence_id=1, text_excerpt="پوتین آمد")]
    src_vals = source_dimension_values(fact)
    pv = {Dimension.ENTITY: ("e1",)}  # figure absent
    cands_res = find_candidates(fact, spans)
    cands = list(cands_res.candidates)
    sts_list = [assess_dimensions(src_vals, pv, absence_verified=True, search_complete=True)]
    cov = _cov(complete=True)
    abs_res = verify_absence(Dimension.FIGURE, cands, cov, dimension_searched=True)
    from app.ai.absence_verification import AbsenceResult
    agg_abs = AbsenceResult(verified=abs_res.verified, reason=abs_res.reason, search_complete=abs_res.search_complete)
    dim_abs = {Dimension.FIGURE: AbsenceResult(
        verified=abs_res.verified, reason=abs_res.reason, dimension=Dimension.FIGURE,
        search_complete=abs_res.search_complete,
    )}
    agg = aggregate_status(fact, cands, sts_list, agg_abs, dimension_absences=dim_abs)
    assert agg.status == FactStatus.PARTIALLY_PRESERVED


# ---------- 4. insufficient evidence ----------


def test_scenario_4_insufficient():
    fact = _fact()
    spans = [Span(sentence_id=1, text_excerpt="پوتین آمد")]
    pv = {Dimension.ENTITY: ("e1",)}
    cands_res, sts, agg = _run(fact, spans, persian_values=pv, search_complete=False)
    # entity present & equal → preserved (search completeness only gates absence)
    assert agg.status == FactStatus.PRESERVED


# ---------- 5. verified absence (omitted) ----------


def test_scenario_5_verified_absence():
    fact = _fact()
    # no persian spans → no candidates; absence verified via cov complete
    cov = _cov(complete=True)
    from app.ai.absence_verification import verify_fact_absence
    abs_res = verify_fact_absence([], cov)
    assert abs_res.verified is True
    agg = aggregate_status(fact, [], [], abs_res)
    assert agg.status == FactStatus.OMITTED


# ---------- 6. unverified absence ----------


def test_scenario_6_unverified_absence():
    fact = _fact()
    cov = _cov(complete=False)
    from app.ai.absence_verification import verify_fact_absence
    abs_res = verify_fact_absence([], cov)
    assert abs_res.verified is False
    agg = aggregate_status(fact, [], [], abs_res)
    assert agg.status == FactStatus.UNKNOWN


# ---------- 7. multiple aligned candidates ----------


def test_scenario_7_multiple_aligned():
    fact = _fact()
    spans = [Span(sentence_id=1, text_excerpt="پوتین آمد"), Span(sentence_id=2, text_excerpt="پوتین رفت")]
    pv = {Dimension.ENTITY: ("e1",)}
    cands_res, sts, agg = _run(fact, spans, persian_values=pv)
    assert len(cands_res.candidates) == 2
    assert agg.status == FactStatus.PRESERVED


# ---------- 8. conflicting candidates ----------


def test_scenario_8_conflicting():
    fact = _fact(polarity=Polarity.POSITIVE)
    spans = [Span(sentence_id=1, text_excerpt="پوتین آمد"), Span(sentence_id=2, text_excerpt="پوتین آمد")]
    # two candidates with different polarity assessments
    cands_res = find_candidates(fact, spans)
    cands = list(cands_res.candidates)
    src_vals = source_dimension_values(fact)
    sts1 = assess_dimensions(src_vals, {Dimension.ENTITY: ("e1",), Dimension.POLARITY: Polarity.POSITIVE},
                              absence_verified=False, search_complete=True)
    sts2 = assess_dimensions(src_vals, {Dimension.ENTITY: ("e1",), Dimension.POLARITY: Polarity.NEGATIVE},
                              absence_verified=False, search_complete=True)
    agg = aggregate_status(fact, cands, [sts1, sts2], None)
    # preserved + contradicted -> unknown (candidate disagreement)
    assert agg.status == FactStatus.UNKNOWN


# ---------- 9. valid + invalid candidate ----------


def test_scenario_9_valid_and_invalid():
    # invalid anchor skipped in candidate linking; only valid candidate remains
    fact = _fact(anchors={"entities": [
        {"glossary_id": None, "surface_persian": "پوتین"},
        {"glossary_id": "e1", "surface_persian": "پوتین"},
    ]})
    spans = [Span(sentence_id=1, text_excerpt="پوتین آمد")]
    pv = {Dimension.ENTITY: ("e1",)}
    cands_res, sts, agg = _run(fact, spans, persian_values=pv)
    assert len(cands_res.candidates) == 1
    assert cands_res.candidates[0].identity_anchors == ("e1",)


# ---------- 10. unverifiable dimension ----------


def test_scenario_10_unverifiable():
    fact = _fact()
    spans = [Span(sentence_id=1, text_excerpt="پوتین آمد")]
    pv = {Dimension.ENTITY: ("e1",)}
    cands_res, sts, agg = _run(fact, spans, persian_values=pv)
    # event dimension unverifiable → not_observable; but entity preserved → preserved
    assert Dimension.EVENT not in sts[0] or sts[0].get(Dimension.EVENT) == DimensionStatus.NOT_OBSERVABLE
    assert agg.status == FactStatus.PRESERVED


# ---------- 11. different search coverage per dimension ----------


def test_scenario_11_per_dim_coverage():
    cov = _cov(complete=True)
    # entity dimension complete
    r1 = verify_absence(Dimension.ENTITY, [], cov, dimension_searched=True)
    assert r1.verified is True
    # figure dimension incomplete
    r2 = verify_absence(Dimension.FIGURE, [], cov, dimension_searched=False)
    assert r2.verified is False
    assert r2.reason == "search_incomplete"


# ---------- 12. None and empty input ----------


def test_scenario_12_none_empty():
    fact = _fact()
    cands_res = find_candidates(fact, [])
    assert cands_res.reason == "no_persian_spans"
    agg = aggregate_status(fact, [], [], None)
    assert agg.status == FactStatus.UNKNOWN
    # None injected_forms
    cands_res2 = find_candidates(fact, [Span(sentence_id=1, text_excerpt="پوتین آمد")], injected_forms=None)
    assert len(cands_res2.candidates) == 1


# ---------- 13. order independence ----------


def test_scenario_13_order_independence():
    fact = _fact(polarity=Polarity.POSITIVE)
    s1 = Span(sentence_id=1, text_excerpt="پوتین آمد")
    s2 = Span(sentence_id=2, text_excerpt="پوتین رفت")
    pv = {Dimension.ENTITY: ("e1",), Dimension.POLARITY: Polarity.POSITIVE}
    r1 = _run(fact, [s1, s2], persian_values=pv)
    r2 = _run(fact, [s2, s1], persian_values=pv)
    assert r1[2].status == r2[2].status


# ---------- 14. no candidate not proven change ----------


def test_scenario_14_no_candidate_not_change():
    fact = _fact(polarity=Polarity.POSITIVE)
    spans = [Span(sentence_id=1, text_excerpt="تهران بزرگ")]  # no entity match
    cands_res = find_candidates(fact, spans)
    assert cands_res.candidates == ()
    agg = aggregate_status(fact, [], [], None)
    assert agg.status == FactStatus.UNKNOWN
    assert agg.status != FactStatus.CONTRADICTED


# ---------- 15. unknown not converted ----------


def test_scenario_15_unknown_not_converted():
    fact = _fact()
    spans = [Span(sentence_id=1, text_excerpt="پوتین آمد")]
    pv = {}
    cands_res, sts, agg = _run(fact, spans, persian_values=pv, search_complete=False)
    # no verifiable dim present → unknown
    assert agg.status == FactStatus.UNKNOWN
    assert agg.status not in (FactStatus.CONTRADICTED, FactStatus.OMITTED, FactStatus.PRESERVED)


# ---------- extra: injected forms provenance chain ----------


def test_injected_forms_chain():
    forms = (InjectedForm(glossary_id="e1", text="پوتین", source="variants_fa"),)
    fact = _fact(anchors={"entities": [{"glossary_id": "e1"}]})
    spans = [Span(sentence_id=1, text_excerpt="پوتین آمد")]
    cands_res = find_candidates(fact, spans, injected_forms=forms)
    assert len(cands_res.candidates) == 1
    am = cands_res.candidates[0].anchor_matches[0]
    assert am.form_source == "variants_fa"


# ---------- extra: conflict detection ----------


def test_conflict_detection_chain():
    c1 = {Dimension.POLARITY: DimensionStatus.PRESENT_AND_EQUAL}
    c2 = {Dimension.POLARITY: DimensionStatus.PRESENT_BUT_DIFFERENT}
    from app.ai.dimension_status import detect_conflict
    assert detect_conflict([c1, c2]) is True
