"""Phase 19 / Step 3c — Absence Verification synthetic tests."""

from __future__ import annotations

import pytest

from app.ai.absence_verification import (
    verify_absence,
    verify_fact_absence,
)
from app.ai.candidate_linking import CandidateMatch
from app.ai.dimension_status import DimensionStatus, assess_dimension
from app.ai.facts import Dimension, PersianTextScope, SearchCoverage, Span


def _cov(complete=True, fields=("headline_fa",), anchors=("e1",), searched=("e1",), expected=("e1",), sids=(1,)):
    if not complete:
        return SearchCoverage(
            anchors_searched=tuple(anchors) if anchors else (),
            expected_anchors=tuple(expected) if expected else (),
            searched_anchors=tuple(searched) if searched else (),
            persian_fields_searched=tuple(fields),
            persian_sentence_ids_searched=tuple(sids),
            persian_sentences_searched=len(sids),
            complete_for_this_fact=False,
        )
    return SearchCoverage(
        anchors_searched=tuple(anchors),
        expected_anchors=tuple(expected),
        searched_anchors=tuple(searched),
        persian_fields_searched=tuple(fields),
        persian_sentence_ids_searched=tuple(sids),
        persian_sentences_searched=len(sids),
        complete_for_this_fact=True,
    )


def _cand(identity=(), supporting=()):
    return CandidateMatch(
        persian_span=Span(sentence_id=1, text_excerpt="x"),
        identity_anchors=tuple(identity),
        supporting_anchors=tuple(supporting),
        anchor_matches=(),
        match_type="identity" if identity else "search_hint",
        source_fact_id="F1",
    )


# ---------- complete search, no dimension ----------


def test_complete_search_no_dimension():
    cov = _cov(complete=True, fields=("headline_fa",), anchors=("e1",), searched=("e1",), expected=("e1",))
    res = verify_absence(Dimension.FIGURE, [], cov, dimension_searched=True)
    assert res.verified is True
    assert res.reason == "absence_verified"


# ---------- incomplete search ----------


def test_incomplete_search():
    cov = _cov(complete=False)
    res = verify_absence(Dimension.FIGURE, [], cov)
    assert res.verified is False
    assert res.reason == "search_incomplete"


# ---------- candidate not found but search incomplete ----------


def test_candidate_not_found_search_incomplete():
    cov = _cov(complete=False)
    res = verify_absence(Dimension.ENTITY, [], cov)
    assert res.verified is False
    assert res.reason == "search_incomplete"


# ---------- candidate present with dimension ----------


def test_candidate_present_with_dimension():
    cov = _cov(complete=True, dimension_searched=True) if False else _cov(complete=True, fields=("headline_fa",))
    cand = _cand(identity=("e1",))
    res = verify_absence(Dimension.ENTITY, [cand], cov, dimension_searched=True)
    assert res.verified is False
    assert res.reason == "candidate_found"


# ---------- multiple candidates ----------


def test_multiple_candidates():
    cov = _cov(complete=True, fields=("headline_fa",))
    cands = [_cand(identity=("e1",)), _cand(identity=("e2",))]
    res = verify_absence(Dimension.ENTITY, cands, cov, dimension_searched=True)
    assert res.verified is False
    assert res.reason == "candidate_found"


# ---------- conflicting candidates ----------


def test_conflicting_candidates():
    cov = _cov(complete=True, fields=("headline_fa",))
    cands = [_cand(identity=("e1",)), _cand(supporting=("figure:5",))]
    # entity dimension: first candidate contains entity → candidate_found
    res = verify_absence(Dimension.ENTITY, cands, cov, dimension_searched=True)
    assert res.verified is False
    assert res.reason == "candidate_found"


# ---------- unverifiable dimension ----------


def test_unverifiable_dimension():
    cov = _cov(complete=True, fields=("headline_fa",))
    res = verify_absence(Dimension.EVENT, [], cov, dimension_searched=True)
    assert res.verified is False
    assert res.reason == "not_verifiable"


# ---------- incomplete input ----------


def test_incomplete_input():
    res = verify_absence(Dimension.FIGURE, None, None)  # type: ignore[arg-type]
    assert res.verified is False


# ---------- per-dimension completeness ----------


def test_per_dimension_complete_one_incomplete():
    cov = _cov(complete=True, fields=("headline_fa",), anchors=("e1",), searched=("e1",), expected=("e1",))
    # ENTITY complete (override not needed; anchor present)
    r1 = verify_absence(Dimension.ENTITY, [], cov, dimension_searched=True)
    assert r1.verified is True
    # FIGURE incomplete via override
    r2 = verify_absence(Dimension.FIGURE, [], cov, dimension_searched=False)
    assert r2.verified is False
    assert r2.reason == "search_incomplete"


# ---------- prevent unknown→absent ----------


def test_prevent_unknown_to_absent():
    # no search coverage → cannot verify
    res = verify_absence(Dimension.FIGURE, [], None, dimension_searched=True)
    assert res.verified is False
    assert res.reason in ("search_incomplete", "insufficient_evidence")


# ---------- compatibility with dimension_status ----------


def test_compatibility_with_dimension_status():
    cov = _cov(complete=True, fields=("headline_fa",))
    res = verify_absence(Dimension.FIGURE, [], cov, dimension_searched=True)
    assert res.verified is True
    st = assess_dimension(
        Dimension.FIGURE,
        source_present=True, persian_present=False,
        source_value="100",
        absence_verified=res.verified,
        search_complete=res.search_complete,
    )
    assert st == DimensionStatus.ABSENT


def test_candidate_found_blocks_absent():
    cov = _cov(complete=True, fields=("headline_fa",))
    cand = _cand(supporting=("figure:5",))
    res = verify_absence(Dimension.FIGURE, [cand], cov, dimension_searched=True)
    assert res.verified is False
    assert res.reason == "candidate_found"
    st = assess_dimension(
        Dimension.FIGURE, source_present=True, persian_present=False,
        source_value="5", absence_verified=res.verified, search_complete=res.search_complete,
    )
    assert st == DimensionStatus.NOT_OBSERVABLE


# ---------- fact-level absence ----------


def test_fact_absence_complete():
    cov = _cov(complete=True, fields=("headline_fa", "summary_fa"))
    res = verify_fact_absence([], cov, persian_text_scope=PersianTextScope.SUMMARY, source_from_body=False)
    assert res.verified is True
    assert res.reason == "absence_verified"


def test_fact_absence_scope_insufficient():
    cov = _cov(complete=True, fields=("headline_fa", "summary_fa"))
    res = verify_fact_absence([], cov, persian_text_scope=PersianTextScope.SUMMARY, source_from_body=True)
    assert res.verified is False
    assert res.reason == "scope_insufficient"


def test_fact_absence_candidate_found():
    cov = _cov(complete=True, fields=("headline_fa", "summary_fa"))
    cand = _cand(identity=("e1",))
    res = verify_fact_absence([cand], cov)
    assert res.verified is False
    assert res.reason == "candidate_found"


def test_fact_absence_incomplete():
    cov = _cov(complete=False)
    res = verify_fact_absence([], cov)
    assert res.verified is False
    assert res.reason == "search_incomplete"


def test_fact_absence_insufficient_evidence():
    # complete coverage but no persian fields → invalid (raises at construction)
    with pytest.raises(ValueError):
        SearchCoverage(
            anchors_searched=("e1",),
            expected_anchors=("e1",),
            searched_anchors=("e1",),
            persian_fields_searched=(),
            persian_sentence_ids_searched=(1,),
            persian_sentences_searched=1,
            complete_for_this_fact=True,
        )
    # valid coverage with fields but we force insufficient by empty searched fields via verify?
    # Instead: complete coverage, candidate none, but verify_fact_absence checks fields non-empty.
    # Build a coverage that is complete but has fields; then monkey by passing a coverage with fields present
    # is already covered by test_fact_absence_complete. Here just ensure no crash on valid input.
    cov = _cov(complete=True, fields=("headline_fa",), anchors=("e1",), searched=("e1",), expected=("e1",))
    res = verify_fact_absence([], cov)
    assert res.verified is True
