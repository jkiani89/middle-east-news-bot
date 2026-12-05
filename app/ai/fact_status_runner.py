"""Phase 19 — Fact Status Runner (STEP 3f).

Orchestrates 3a (candidate linking) → 3b (dimension status) → 3c (absence
verification) → 3d (overall aggregation) for one article. Pure-ish: no DB, no
network. Returns a JSON-serialisable dict for ``ai_payload["fact_status"]``.
"""

from __future__ import annotations

import logging
from typing import Any

from app.ai.absence_verification import verify_absence, verify_fact_absence
from app.ai.candidate_linking import candidate_correspondence, find_candidates
from app.ai.coverage_contract import (
    build_dimension_coverage,
    build_fact_coverage_report,
)
from app.ai.dimension_status import (
    assess_dimensions,
    detect_conflict,
    source_dimension_values,
)
from app.ai.fact_extractor import _modality, _polarity, extract_facts
from app.ai.facts import (
    VERIFIABLE_DIMENSIONS,
    Dimension,
    PersianTextScope,
    SearchCoverage,
    Span,
)
from app.ai.overall_status import aggregate_status
from app.editorial.glossary import Glossary, load_glossary

logger = logging.getLogger(__name__)

FACT_CAP = 50


def _split_persian_sentences(text: str) -> list[str]:
    if not text:
        return []
    parts = re_split(text)
    out = []
    for p in parts:
        s = " ".join(p.split())
        if s:
            out.append(s)
    return out


def re_split(text: str) -> list[str]:
    import re

    return re.split(r"(?<=[.!?؟!])\s+|\n+", text)


def _persian_spans(text: str) -> list[Span]:
    sents = _split_persian_sentences(text)
    return [Span(sentence_id=i, text_excerpt=s) for i, s in enumerate(sents, start=1)]


def _persian_values(span_text: str, candidate_identity: tuple[str, ...]) -> dict[Dimension, Any]:
    from app.ai.coverage_check import extract_numbers

    out: dict[Dimension, Any] = {}
    if candidate_identity:
        out[Dimension.ENTITY] = candidate_identity
    nums = []
    seen: set[float] = set()
    for value, _raw, _unit in extract_numbers(span_text):
        if value in seen:
            continue
        seen.add(value)
        if 1900 <= value <= 2100 and value == int(value):
            continue
        nums.append(value)
    if nums:
        out[Dimension.FIGURE] = tuple(nums)
    # dates via coverage regex
    import unicodedata

    from app.ai.coverage_check import _DATE_WORD_RE, _DATE_WORDS, _NUMERIC_DATE_RE

    dates: list[str] = []
    dseen: set[str] = set()
    norm = unicodedata.normalize("NFKC", span_text)
    for m in _DATE_WORD_RE.finditer(norm):
        label = _DATE_WORDS.get(m.group(0), m.group(0))
        if label not in dseen:
            dseen.add(label)
            dates.append(label)
    for m in _NUMERIC_DATE_RE.finditer(norm):
        label = m.group(1)
        if label not in dseen:
            dseen.add(label)
            dates.append(label)
    if dates:
        out[Dimension.DATE] = tuple(dates)
    pol = _polarity(span_text)
    if pol is not None and pol.value != "unknown":
        out[Dimension.POLARITY] = pol
    mod = _modality(span_text)
    if mod is not None and mod.value != "unknown":
        out[Dimension.MODALITY] = mod
    return out


def run_fact_status(
    *,
    record_id: str,
    title: str,
    body: str,
    headline: str,
    summary: str,
    glossary: Glossary | None = None,
) -> dict[str, Any]:
    if glossary is None:
        glossary = load_glossary()

    # Persian spans per scope
    headline_spans = _persian_spans(headline or "")
    summary_spans = _persian_spans(summary or "")
    combined_spans = headline_spans + summary_spans

    # Extract facts per source scope
    title_facts, title_report = extract_facts(
        title or "", record_id=record_id, source_scope="title", glossary=glossary
    )
    body_facts, body_report = extract_facts(
        body or "", record_id=record_id, source_scope="body", glossary=glossary
    )

    all_facts = list(title_facts) + list(body_facts)
    # cap overall (already per-scope capped, but enforce combined cap)
    truncated_combined = False
    if len(all_facts) > FACT_CAP:
        truncated_combined = True
        all_facts = all_facts[:FACT_CAP]

    fact_results: list[dict[str, Any]] = []

    for fact in all_facts:
        source_scope = "title" if fact in title_facts else "body"
        # determine persian scope + spans
        if source_scope == "title":
            persian_scope = "headline"
            spans = headline_spans
        else:
            persian_scope = "headline+summary"
            spans = combined_spans

        try:
            cand_res = find_candidates(fact, spans)
        except Exception as exc:  # noqa: BLE001
            logger.exception("candidate linking failed: %s", exc)
            fact_results.append(
                {"fact_id": fact.fact_id, "source_scope": source_scope, "status": "error", "error": str(exc)[:200]}
            )
            continue

        candidates = list(cand_res.candidates)
        src_vals = source_dimension_values(fact)

        # per-candidate dimension statuses + correspondence + persian values
        sts_list: list[dict] = []
        pv_list: list[dict] = []
        corrs: list = []
        for cand in candidates:
            pv = _persian_values(cand.persian_span.text_excerpt, cand.identity_anchors)
            pv_list.append(pv)
            sts = assess_dimensions(src_vals, pv, absence_verified=False, search_complete=True)
            sts_list.append(sts)
            corrs.append(candidate_correspondence(fact, cand, src_vals, pv))
        conflict = detect_conflict(sts_list) if sts_list else False

        # absence
        # build a SearchCoverage for fact-level absence
        sentence_ids = tuple(s.sentence_id for s in spans)
        fields = ("headline_fa",) if persian_scope == "headline" else ("headline_fa", "summary_fa")
        src_from_body = source_scope == "body"
        anchors = tuple(
            e.get("glossary_id")
            for e in (fact.anchors.get("entities") or [])
            if isinstance(e, dict) and e.get("glossary_id")
        )
        if not anchors:
            anchors = tuple(
                str(f.get("raw") or f.get("value"))
                for f in (fact.anchors.get("figures") or [])
                if isinstance(f, dict)
            )
        if not anchors:
            anchors = tuple(str(d) for d in (fact.anchors.get("dates") or []))
        anchors_tuple = anchors
        if persian_scope == "headline":
            pts = PersianTextScope.HEADLINE
        else:
            # body fact absence requires searching BOTH headline and summary;
            # FULL_TEXT is the only scope that passes the body-fact scope check.
            pts = PersianTextScope.FULL_TEXT
        cov = SearchCoverage(
            anchors_searched=anchors_tuple,
            expected_anchors=anchors_tuple,
            searched_anchors=anchors_tuple,
            persian_fields_searched=fields,
            persian_sentence_ids_searched=sentence_ids,
            persian_sentences_searched=len(sentence_ids),
            complete_for_this_fact=len(sentence_ids) > 0 and len(anchors_tuple) > 0,
        )

        # fact-level absence only if no candidates
        if not candidates:
            # scope check: body fact vs headline-only
            abs_res = verify_fact_absence(
                candidates,
                cov,
                persian_text_scope=pts,
                source_from_body=src_from_body,
            )
        else:
            abs_res = None

        # per-dimension absence for omitted? fact-level abs_res used for aggregation
        # dimension_searched flags per dimension
        dim_coverage_list = []
        for dim in (Dimension.ENTITY, Dimension.FIGURE, Dimension.DATE, Dimension.POLARITY, Dimension.MODALITY, Dimension.ATTRIBUTION):
            # searched if persian scope covers it (all verifiable searchable in both scopes)
            searched = True
            complete = len(sentence_ids) > 0
            dc = build_dimension_coverage(
                dimension=dim,
                searched=searched,
                complete=complete and len(anchors_tuple) > 0,
                fields=fields,
                sentence_ids=sentence_ids,
                anchors_expected=anchors_tuple,
                anchors_searched=anchors_tuple,
                reason="complete" if (complete and len(anchors_tuple) > 0) else "scope_insufficient",
            )
            dim_coverage_list.append(dc)

        # if candidates present, absence not applicable at fact level; use unverified absence
        if candidates:
            absence_for_agg = verify_fact_absence(
                candidates, cov, persian_text_scope=pts, source_from_body=src_from_body
            )
            dimension_absences = {}
            for dim in VERIFIABLE_DIMENSIONS:
                dimension_absences[dim] = verify_absence(
                    dim,
                    candidates,
                    cov,
                    dimension_searched=True,
                    verifiable=True,
                )
        else:
            absence_for_agg = abs_res
            dimension_absences = None

        try:
            agg = aggregate_status(
                fact,
                candidates,
                sts_list,
                absence_for_agg,
                reference_indeterminate=False,
                candidate_correspondences=corrs,
                candidate_persian_values=pv_list,
                dimension_absences=dimension_absences,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("aggregation failed: %s", exc)
            fact_results.append(
                {"fact_id": fact.fact_id, "source_scope": source_scope, "status": "error", "error": str(exc)[:200]}
            )
            continue

        fact_results.append(
            {
                "fact_id": fact.fact_id,
                "source_scope": source_scope,
                "persian_scope": persian_scope,
                "status": agg.status.value,
                "status_reason": agg.status_reason,
                "candidate_labels": list(agg.candidate_labels),
                "candidates_count": len(candidates),
                "search_hints": cand_res.reason,
                "conflict": conflict,
            }
        )

    # coverage report (combined, body-level scope)
    cov_report = build_fact_coverage_report(
        source_scope="title+body",
        persian_scope="headline+summary",
        dimensions=dim_coverage_list if dim_coverage_list else [],
        truncated=truncated_combined or title_report.truncated or body_report.truncated,
        cap=FACT_CAP,
    )

    return {
        "enabled": True,
        "facts": fact_results,
        "facts_extracted": len(all_facts),
        "facts_truncated": (title_report.facts_truncated + body_report.facts_truncated + (len(title_facts) + len(body_facts) - FACT_CAP if truncated_combined else 0)),
        "truncated": truncated_combined or title_report.truncated or body_report.truncated,
        "title_report": {
            "sentences_total": title_report.sentences_total,
            "facts_extracted": title_report.facts_extracted,
            "facts_truncated": title_report.facts_truncated,
            "truncated": title_report.truncated,
            "skipped_reasons": list(title_report.skipped_reasons),
        },
        "body_report": {
            "sentences_total": body_report.sentences_total,
            "facts_extracted": body_report.facts_extracted,
            "facts_truncated": body_report.facts_truncated,
            "truncated": body_report.truncated,
            "skipped_reasons": list(body_report.skipped_reasons),
        },
        "coverage": cov_report.to_dict(),
        "conflict_detected": any(fr.get("conflict") for fr in fact_results),
    }
