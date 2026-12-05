"""Phase 19 / Step 3a — Candidate Linking synthetic tests."""

from __future__ import annotations

import pytest

from app.ai.candidate_linking import (
    CandidateLinkResult,
    InjectedForm,
    _format_number,
    _span_key,
    build_from_surface_persian,
    find_candidates,
    normalize,
    word_boundary_match,
)
from app.ai.facts import Fact, Span


def _fact(
    fact_id="F1",
    anchors=None,
    **kw,
) -> Fact:
    if anchors is None:
        anchors = {"entities": [{"glossary_id": "e1"}]}
    return Fact(fact_id=fact_id, record_id="R1", sentence_id=1, anchors=anchors, **kw)


def _span(sid=1, start=None, end=None, text="") -> Span:
    return Span(sentence_id=sid, start=start, end=end, text_excerpt=text)


# ---------- normalize ----------


def test_normalize_digits_and_letters():
    assert normalize("۳۵۰۰۰۰۰") == "3500000"
    assert normalize("٣٥٠٠٠٠٠") == "3500000"
    assert normalize("ي ك ى") == "ی ک ی"
    assert normalize("  a   b  ") == "a b"
    # ZWNJ preserved
    assert "\u200c" in normalize("سازمان\u200cملل")


def test_format_number():
    assert _format_number(3500000.0) == "3500000"
    assert _format_number(3.5) == "3.5"
    assert _format_number(-3.0) == "-3"
    assert _format_number(0.0) == "0"


def test_word_boundary():
    assert word_boundary_match("ملل", "سازمان ملل متحد") is True
    assert word_boundary_match("ملل", "مللی") is False
    assert word_boundary_match("3500000", "x35000000") is False


# ---------- successful candidate ----------


def test_successful_candidate():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="ولادیمیر پوتین در تهران")
    res = find_candidates(fact, [span])
    assert isinstance(res, CandidateLinkResult)
    assert len(res.candidates) == 1
    assert res.reason == "ok"
    c = res.candidates[0]
    assert c.identity_anchors == ("e1",)
    assert c.match_type == "identity"
    assert c.source_fact_id == "F1"


# ---------- no candidate ----------


def test_no_candidate():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="تهران بزرگ")
    res = find_candidates(fact, [span])
    assert res.candidates == ()
    assert res.reason == "no_match"


# ---------- multiple candidates ----------


def test_multiple_candidates():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    s1 = _span(sid=1, text="پوتین آمد")
    s2 = _span(sid=2, text="پوتین رفت")
    res = find_candidates(fact, [s1, s2])
    assert len(res.candidates) == 2


# ---------- conflict (two entities, one span) ----------


def test_conflict_two_entities_one_span():
    fact = _fact(anchors={"entities": [
        {"glossary_id": "e1", "surface_persian": "پوتین"},
        {"glossary_id": "e2", "surface_persian": "تهران"},
    ]})
    span = _span(text="پوتین در تهران")
    res = find_candidates(fact, [span])
    assert len(res.candidates) == 1
    c = res.candidates[0]
    assert set(c.identity_anchors) == {"e1", "e2"}


# ---------- incomplete anchor (no surface_persian, no injected) ----------


def test_incomplete_anchor_no_forms():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1"}]})  # no surface_persian
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span])
    # no forms → no candidate, no hint
    assert res.candidates == ()
    assert res.search_hints == ()
    assert res.reason == "no_match"


# ---------- invalid anchor (glossary_id None/empty) ----------


def test_invalid_anchor_skipped():
    fact = _fact(anchors={"entities": [
        {"glossary_id": None, "surface_persian": "پوتین"},
        {"glossary_id": "", "surface_persian": "تهران"},
        {"glossary_id": "e1", "surface_persian": "پوتین"},
    ]})
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span])
    assert len(res.candidates) == 1
    assert res.candidates[0].identity_anchors == ("e1",)


# ---------- None vs {} fallback ----------


def test_none_triggers_fallback():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span], injected_forms=None)
    assert len(res.candidates) == 1


def test_empty_tuple_no_fallback():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span], injected_forms=())
    assert res.candidates == ()
    assert res.search_hints == ()


# ---------- float normalization ----------


def test_float_integer_value_matches():
    fact = _fact(anchors={
        "entities": [],
        "figures": [{"value": 3500000.0, "unit": None, "raw": None}],
    })
    span = _span(text="تعداد ۳۵۰۰۰۰۰ نفر")
    res = find_candidates(fact, [span])
    assert res.candidates == ()
    assert len(res.search_hints) == 1
    assert res.reason == "hints_only"


def test_float_decimal_value():
    fact = _fact(anchors={
        "entities": [],
        "figures": [{"value": 3.5, "unit": "میلیون", "raw": None}],
    })
    span = _span(text="حدود 3.5 میلیون")
    res = find_candidates(fact, [span])
    assert len(res.search_hints) == 1


def test_float_negative_value():
    fact = _fact(anchors={
        "entities": [],
        "figures": [{"value": -3.0, "raw": None}],
    })
    span = _span(text="دمای -3 درجه")
    res = find_candidates(fact, [span])
    assert len(res.search_hints) == 1


# ---------- ZWNJ normalization ----------


def test_zwnj_preserved_no_match():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "سازمان ملل"}]})
    span = _span(text="سازمان\u200cملل")  # ZWNJ version
    res = find_candidates(fact, [span])
    # ZWNJ preserved → no match
    assert res.candidates == ()


def test_zwnj_consistent_match():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "سازمان\u200cملل"}]})
    span = _span(text="سازمان\u200cملل متحد")
    res = find_candidates(fact, [span])
    assert len(res.candidates) == 1


# ---------- duplicate spans ----------


def test_duplicate_spans_merge():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    s1 = _span(sid=1, start=0, end=10, text="پوتین آمد")
    s2 = _span(sid=1, start=0, end=10, text="پوتین آمد")
    res = find_candidates(fact, [s1, s2])
    assert len(res.candidates) == 1


def test_duplicate_spans_none_offsets_different_text():
    a = _span(sid=5, start=None, end=None, text="پوتین آمد")
    b = _span(sid=5, start=None, end=None, text="تهران بزرگ")
    assert _span_key(a) != _span_key(b)


def test_duplicate_spans_none_offsets_same_text():
    a = _span(sid=5, start=None, end=None, text="پوتین آمد")
    b = _span(sid=5, start=None, end=None, text="پوتین آمد")
    assert _span_key(a) == _span_key(b)


# ---------- out of contract ----------


def test_out_of_contract_raises():
    with pytest.raises((TypeError, AttributeError)):
        find_candidates("not a fact", [_span(text="x")])  # type: ignore[arg-type]


def test_out_of_contract_span_raises():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    with pytest.raises(TypeError):
        find_candidates(fact, ["not a span"])  # type: ignore[list-item]


# ---------- source_fact_id invalid/duplicate ----------


def test_source_fact_id_from_fact_id():
    fact = _fact(fact_id="FACT-42", anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span])
    assert res.candidates[0].source_fact_id == "FACT-42"


def test_empty_fact_id():
    fact = _fact(fact_id="", anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span])
    assert res.candidates[0].source_fact_id == ""


# ---------- search coverage independent ----------


def test_search_coverage_not_touched():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="پوتین آمد")
    before = fact.evidence
    find_candidates(fact, [span])
    assert fact.evidence is before
    assert fact.fact_id == "F1"


# ---------- partially_preserved detectability ----------


def test_candidate_identity_enables_partial():
    # candidate exists → identity located; partially_preserved is downstream (3d)
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span])
    assert len(res.candidates) == 1
    # no None==None trick: identity_anchors non-empty
    assert res.candidates[0].identity_anchors != ()


# ---------- injected form provenance ----------


def test_injected_form_provenance():
    forms = (InjectedForm(glossary_id="e1", text="پوتین", source="variants_fa"),)
    fact = _fact(anchors={"entities": [{"glossary_id": "e1"}]})
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span], injected_forms=forms)
    assert len(res.candidates) == 1
    am = res.candidates[0].anchor_matches[0]
    assert am.form_source == "variants_fa"
    assert am.persian_form == "پوتین"


# ---------- figure/date search hint ----------


def test_figure_hint_without_identity():
    fact = _fact(anchors={
        "entities": [],
        "figures": [{"value": 1200.0, "raw": None}],
    })
    span = _span(text="۱۲۰۰ زخمی")
    res = find_candidates(fact, [span])
    assert res.candidates == ()
    assert len(res.search_hints) == 1
    assert res.reason == "hints_only"


def test_date_hint():
    fact = _fact(anchors={"entities": [], "dates": ["2021"]})
    span = _span(text="در سال 2021")
    res = find_candidates(fact, [span])
    assert len(res.search_hints) == 1


# ---------- no persian spans ----------


def test_no_persian_spans():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    res = find_candidates(fact, [])
    assert res.reason == "no_persian_spans"


# ---------- empty span text skipped ----------


def test_empty_span_text_skipped():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="")
    res = find_candidates(fact, [span])
    assert res.candidates == ()
    assert res.reason == "no_match"


# ---------- build_from_surface_persian ----------


def test_build_from_surface_persian():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    forms = build_from_surface_persian(fact)
    assert len(forms) == 1
    assert forms[0].source == "surface_persian"


# ---------- provenance exact form ----------


def test_provenance_exact_form():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span])
    am = res.candidates[0].anchor_matches[0]
    assert am.anchor_key == "e1"
    assert am.anchor_kind == "identity"
    assert am.persian_form == "پوتین"


# ---------- short glossary_id valid ----------


def test_short_glossary_id_valid():
    fact = _fact(anchors={"entities": [{"glossary_id": "x", "surface_persian": "پوتین"}]})
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span])
    assert len(res.candidates) == 1


# ---------- short text form ignored ----------


def test_short_text_form_ignored():
    forms = (InjectedForm(glossary_id="e1", text="پ", source="canonical_fa"),)
    fact = _fact(anchors={"entities": [{"glossary_id": "e1"}]})
    span = _span(text="پوتین آمد")
    res = find_candidates(fact, [span], injected_forms=forms)
    assert res.candidates == ()


# ---------- word boundary partial ----------


def test_word_boundary_partial():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "ملل"}]})
    span = _span(text="مللی شدن")
    res = find_candidates(fact, [span])
    assert res.candidates == ()


# ---------- multiword name ----------


def test_multiword_name():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "سازمان ملل متحد"}]})
    span = _span(text="سازمان ملل متحد بیانیه داد")
    res = find_candidates(fact, [span])
    assert len(res.candidates) == 1


# ---------- persian digits match ----------


def test_persian_digits_match():
    fact = _fact(anchors={
        "entities": [],
        "figures": [{"value": 3500000.0, "raw": None}],
    })
    span = _span(text="۳۵۰۰۰۰۰ نفر")
    res = find_candidates(fact, [span])
    assert len(res.search_hints) == 1


# ---------- no mutation ----------


def test_no_mutation():
    fact = _fact(anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    span = _span(text="پوتین آمد")
    anchors_before = [dict(e) for e in fact.anchors["entities"]]
    find_candidates(fact, [span])
    assert [dict(e) for e in fact.anchors["entities"]] == anchors_before
    assert fact.fact_id == "F1"


# ---------- invalid fact_id duplicate? just source_fact_id repeated ----------


def test_duplicate_source_fact_id_across_calls():
    fact = _fact(fact_id="F1", anchors={"entities": [{"glossary_id": "e1", "surface_persian": "پوتین"}]})
    r1 = find_candidates(fact, [_span(text="پوتین آمد")])
    r2 = find_candidates(fact, [_span(text="پوتین رفت")])
    assert r1.candidates[0].source_fact_id == r2.candidates[0].source_fact_id == "F1"


# ---------- figure raw ----------


def test_figure_raw_hint():
    fact = _fact(anchors={"entities": [], "figures": [{"raw": "۱۲۰۰"}]})
    span = _span(text="۱۲۰۰ زخمی")
    res = find_candidates(fact, [span])
    assert len(res.search_hints) == 1


# ---------- figure value+unit combined ----------


def test_figure_value_unit_combined():
    fact = _fact(anchors={"entities": [], "figures": [{"value": 3.5, "unit": "میلیون", "raw": None}]})
    span = _span(text="3.5 میلیون")
    res = find_candidates(fact, [span])
    assert len(res.search_hints) == 1


# ---------- date hint without identity ----------


def test_date_hint_without_identity():
    fact = _fact(anchors={"entities": [], "dates": ["2021"]})
    span = _span(text="در سال 2021")
    res = find_candidates(fact, [span])
    assert res.candidates == ()
    assert len(res.search_hints) == 1
    assert res.reason == "hints_only"


# ---------- reason distinguishes ----------


def test_reason_hints_only_vs_no_match():
        fact = _fact(anchors={"entities": [], "figures": [{"value": 12.0, "raw": None}]})
        # no match at all
        r1 = find_candidates(fact, [_span(text="هیچ")])
        assert r1.reason == "no_match"
        # hint present
        r2 = find_candidates(fact, [_span(text="12 نفر")])
        assert r2.reason == "hints_only"


# ---------- search hint candidate distinction ----------


def test_hint_not_candidate():
    fact = _fact(anchors={"entities": [], "figures": [{"value": 12.0, "raw": None}]})
    res = find_candidates(fact, [_span(text="12 نفر")])
    assert res.candidates == ()
    assert len(res.search_hints) == 1
    assert res.search_hints[0].match_type == "search_hint"
