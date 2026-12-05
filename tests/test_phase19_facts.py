"""Phase 19 / Step 4A — Synthetic fact validation and known-error cases.

Read-only tests over the frozen synthetic fixtures and hand-built facts.
No dataset, schema, fixture or protected file is modified.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.ai.absence_verification import verify_fact_absence
from app.ai.candidate_linking import find_candidates
from app.ai.dimension_status import DimensionStatus, assess_dimension
from app.ai.facts import (
    AnnotationOrigin,
    Dimension,
    EvidenceRecord,
    EvidenceStatus,
    Fact,
    FactStatus,
    Importance,
    Modality,
    PersianTextScope,
    Polarity,
    SearchCoverage,
    Span,
    validate_fact,
)
from app.ai.overall_status import aggregate_status

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "phase19"
FIXTURES = ("healthy", "omissions", "meaning_changes", "additions")


def _load(name: str) -> list[dict]:
    with (FIXTURE_DIR / f"{name}.json").open(encoding="utf-8") as fh:
        return json.load(fh)


def _make_fact(case: dict, fact: dict) -> Fact:
    # Build a minimal Fact from the fixture entry for schema validation only.
    ev = fact.get("evidence") or {}
    sc = ev.get("search_coverage")
    search_coverage = None
    if sc is not None:
        search_coverage = SearchCoverage(
            anchors_searched=tuple(sc.get("anchors_searched") or ()),
            expected_anchors=tuple(sc.get("expected_anchors") or ()),
            searched_anchors=tuple(sc.get("searched_anchors") or ()),
            persian_fields_searched=tuple(sc.get("persian_fields_searched") or ()),
            persian_sentence_ids_searched=tuple(sc.get("persian_sentence_ids_searched") or ()),
            persian_sentences_searched=sc.get("persian_sentences_searched", 0),
            complete_for_this_fact=sc.get("complete_for_this_fact", False),
            reason=sc.get("reason", ""),
        )
    evidence = None
    if ev:
        se = ev.get("source_evidence")
        pe = ev.get("persian_evidence")
        evidence = EvidenceRecord(
            source_evidence=(
                Span(
                    sentence_id=se["sentence_id"],
                    start=se.get("start"),
                    end=se.get("end"),
                    text_excerpt=se.get("text_excerpt", ""),
                )
                if se
                else None
            ),
            persian_evidence=(
                Span(
                    sentence_id=pe["sentence_id"],
                    start=pe.get("start"),
                    end=pe.get("end"),
                    text_excerpt=pe.get("text_excerpt", ""),
                )
                if pe
                else None
            ),
            persian_text_scope=PersianTextScope(ev.get("persian_text_scope", "summary")),
            evidence_status=EvidenceStatus(ev.get("evidence_status", "not_located")),
            search_coverage=search_coverage,
            matched_dimensions=tuple(
                Dimension(d) for d in (ev.get("matched_dimensions") or ())
            ),
            unverified_dimensions=tuple(
                Dimension(d) for d in (ev.get("unverified_dimensions") or ())
            ),
            status_reason=ev.get("status_reason", ""),
        )
    anchors = fact.get("anchors") or {}
    return Fact(
        fact_id=fact["fact_id"],
        record_id=fact["record_id"],
        sentence_id=fact["sentence_id"],
        anchors={
            "entities": anchors.get("entities") or [],
            "figures": anchors.get("figures") or [],
            "dates": anchors.get("dates") or [],
        },
        polarity=Polarity(fact.get("polarity", "unknown")),
        modality=Modality(fact.get("modality", "unknown")),
        attribution=fact.get("attribution"),
        event_type=fact.get("event_type", "unknown"),
        roles=fact.get("roles")
        or {
            "agent": None,
            "patient": None,
            "destination": None,
            "source": None,
            "cause": None,
        },
        importance=Importance(),
        annotation_origin=AnnotationOrigin(fact.get("annotation_origin", "machine_proposal")),
        confidence=fact.get("confidence", 0.0),
        source_span=(
            Span(
                sentence_id=fact["source_span"]["sentence_id"],
                start=fact["source_span"].get("start"),
                end=fact["source_span"].get("end"),
                text_excerpt=fact["source_span"].get("text_excerpt", ""),
            )
            if fact.get("source_span")
            else None
        ),
        status=FactStatus(fact.get("status", "unknown")),
        evidence=evidence,
        notes=tuple(fact.get("notes") or ()),
    )


@pytest.mark.parametrize("name", FIXTURES)
def test_all_fixture_facts_validate(name: str) -> None:
    cases = _load(name)
    for case in cases:
        for fact in case["facts"]:
            f = _make_fact(case, fact)
            errors = validate_fact(f)
            assert errors == [], f"{case['case_id']}/{fact['fact_id']}: {errors}"


@pytest.mark.parametrize("name", FIXTURES)
def test_expected_summary_matches_fixture_statuses(name: str) -> None:
    cases = _load(name)
    for case in cases:
        expected = case["expected_summary"]
        counts = dict.fromkeys(expected, 0)
        for fact in case["facts"]:
            counts[fact["status"]] = counts.get(fact["status"], 0) + 1
        for status, n in expected.items():
            assert counts.get(status, 0) == n, (
                f"{case['case_id']}: {status} expected {n}, got {counts.get(status, 0)}"
            )


def test_a002_no_identity_anchor_is_unknown() -> None:
    # A-002 has no identity (entity) anchor, so candidate linking cannot link it;
    # per plan it must come out unknown, not preserved.
    fact = Fact(
        fact_id="A-002-F1",
        record_id="A-002",
        sentence_id=1,
        anchors={"entities": [], "figures": [], "dates": ["2021"]},
        polarity=Polarity.POSITIVE,
    )
    spans = [Span(sentence_id=1, text_excerpt="به ادعای یک مقام دولتی، حمله در سال ۲۰۲۱ رخ داده است")]
    result = find_candidates(fact, spans)
    assert result.candidates == ()
    # With no candidate and no absence verification, aggregate_status -> unknown.
    agg = aggregate_status(fact, [], [], None)
    assert agg.status == FactStatus.UNKNOWN


def test_c004_verb_role_change_is_unknown() -> None:
    cases = _load("meaning_changes")
    case = next(c for c in cases if c["case_id"] == "C-004")
    fact = case["facts"][0]
    assert fact["status"] == "unknown"
    assert "event" in fact["evidence"]["unverified_dimensions"]
    assert "roles" in fact["evidence"]["unverified_dimensions"]


def test_b003_body_fact_vs_summary_is_unknown_with_scope_reason() -> None:
    cases = _load("omissions")
    case = next(c for c in cases if c["case_id"] == "B-003")
    fact = case["facts"][0]
    assert fact["status"] == "unknown"
    assert fact["evidence"]["status_reason"] == "persian_text_scope_insufficient"
    assert fact["evidence"]["search_coverage"]["complete_for_this_fact"] is False


def test_known_error_case_gharat_is_unknown() -> None:
    """The غارات (raids) meaning-change case must stay unknown in v1."""
    fact = Fact(
        fact_id="G-001-F1",
        record_id="G-001",
        sentence_id=1,
        anchors={"entities": [{"glossary_id": "org-x", "kind": "organization"}], "figures": [], "dates": []},
        polarity=Polarity.POSITIVE,
        status=FactStatus.UNKNOWN,
        evidence=EvidenceRecord(
            source_evidence=Span(sentence_id=1, text_excerpt="غارات على المواقع"),
            persian_evidence=Span(sentence_id=1, text_excerpt="غارت نیروها"),
            persian_text_scope=PersianTextScope.SUMMARY,
            evidence_status=EvidenceStatus.LOCATED,
            matched_dimensions=(Dimension.ENTITY,),
            unverified_dimensions=(
                Dimension.EVENT,
                Dimension.ROLES,
                Dimension.CAUSE,
                Dimension.TENSE_ORDER,
                Dimension.RELATIONS,
            ),
            status_reason="",
        ),
        notes=("غارات -> غارت: verb meaning not verifiable in v1",),
    )
    assert validate_fact(fact) == []
    assert fact.status == FactStatus.UNKNOWN
    assert Dimension.EVENT in fact.evidence.unverified_dimensions


def test_known_error_case_attack_vs_occupy_is_unknown() -> None:
    """حمله کردند / تصرف کردند: event meaning unverifiable -> unknown."""
    fact = Fact(
        fact_id="G-002-F1",
        record_id="G-002",
        sentence_id=1,
        anchors={"entities": [{"glossary_id": "forces", "kind": "organization"}], "figures": [], "dates": []},
        polarity=Polarity.POSITIVE,
        status=FactStatus.UNKNOWN,
        evidence=EvidenceRecord(
            source_evidence=Span(sentence_id=1, text_excerpt="نیروهای نظامی به مواضع حمله کردند"),
            persian_evidence=Span(sentence_id=1, text_excerpt="نیروهای نظامی مواضع را تصرف کردند"),
            persian_text_scope=PersianTextScope.SUMMARY,
            evidence_status=EvidenceStatus.LOCATED,
            matched_dimensions=(Dimension.ENTITY, Dimension.POLARITY),
            unverified_dimensions=(
                Dimension.EVENT,
                Dimension.ROLES,
                Dimension.CAUSE,
                Dimension.TENSE_ORDER,
                Dimension.RELATIONS,
            ),
            status_reason="",
        ),
        notes=("حمله کردند vs تصرف کردند",),
    )
    assert validate_fact(fact) == []
    assert fact.status == FactStatus.UNKNOWN


def test_reference_indeterminate_yields_unknown() -> None:
    fact = Fact(
        fact_id="G-003-F1",
        record_id="G-003",
        sentence_id=1,
        anchors={"entities": [{"glossary_id": "org-x", "kind": "organization"}], "figures": [], "dates": []},
    )
    span = Span(sentence_id=1, text_excerpt="x")
    cand = __import__("app.ai.candidate_linking", fromlist=["CandidateMatch"]).CandidateMatch(
        persian_span=span,
        identity_anchors=("org-x",),
        supporting_anchors=(),
        anchor_matches=(),
        match_type="identity",
        source_fact_id=fact.fact_id,
    )
    res = aggregate_status(fact, [cand], [{}], None, reference_indeterminate=True)
    assert res.status == FactStatus.UNKNOWN


def test_none_equals_none_is_not_observable() -> None:
    assert (
        assess_dimension(Dimension.ENTITY, source_present=True, persian_present=True,
                        source_value=None, persian_value=None)
        == DimensionStatus.NOT_OBSERVABLE
    )


def test_body_fact_vs_summary_absence_is_scope_insufficient() -> None:
    cov = SearchCoverage(
        anchors_searched=("org-x",),
        expected_anchors=("org-x",),
        searched_anchors=("org-x",),
        persian_fields_searched=("headline_fa", "summary_fa"),
        persian_sentence_ids_searched=(1,),
        persian_sentences_searched=1,
        complete_for_this_fact=True,
    )
    res = verify_fact_absence((), cov, persian_text_scope=PersianTextScope.SUMMARY, source_from_body=True)
    assert res.verified is False
    assert res.reason == "scope_insufficient"


def test_candidate_requires_identity_anchor() -> None:
    fact = Fact(
        fact_id="G-004-F1",
        record_id="G-004",
        sentence_id=1,
        anchors={"entities": [], "figures": [{"value": 5.0, "raw": "5"}], "dates": []},
    )
    spans = [Span(sentence_id=1, text_excerpt="پنج نفر بازداشت شدند")]
    result = find_candidates(fact, spans)
    assert result.candidates == ()
    assert result.reason in ("no_match", "hints_only", "no_persian_spans")
