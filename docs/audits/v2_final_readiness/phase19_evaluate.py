"""Phase 19 — read-only evaluation harness (Step 4B).

Runs the deterministic fact-coverage measure over the frozen V2 records (Track 1
and Track 2) and, where available, the Phase 17 re-translations. Produces
``PHASE19_MEASURES.md``. No API call, no cost, no dataset modification.

All labels produced here are ``machine_proposal`` and are NOT ground truth.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from app.ai.candidate_linking import find_candidates
from app.ai.dimension_status import (
    assess_dimensions,
    source_dimension_values,
)
from app.ai.fact_extractor import extract_facts
from app.ai.facts import FactStatus
from app.ai.overall_status import aggregate_status
from app.editorial.glossary import load_glossary

ROOT = Path(__file__).resolve().parents[3]
V2_DIR = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
PHASE17 = ROOT / "docs" / "audits" / "v2_final_readiness" / "phase17_run" / "results.json"
OUT = ROOT / "docs" / "audits" / "v2_final_readiness" / "PHASE19_MEASURES.md"

GLOSSARY = load_glossary()


def _spans(text: str) -> list:
    from app.ai.facts import Span

    sentences = [s.strip() for s in text.replace("\n", " ").split(".") if s.strip()]
    # fallback: split on newlines too
    if len(sentences) <= 1:
        sentences = [s.strip() for s in text.split("\n") if s.strip()]
    out = []
    for i, s in enumerate(sentences, start=1):
        out.append(Span(sentence_id=i, text_excerpt=s))
    return out


def _persian_fact_map(persian_text: str, record_id: str):
    facts, _ = extract_facts(persian_text, record_id=record_id, source_scope="persian")
    by_sid = {}
    for f in facts:
        by_sid.setdefault(f.sentence_id, f)
    # also index by excerpt
    by_excerpt = {f.source_span.text_excerpt: f for f in facts if f.source_span}
    return facts, by_sid, by_excerpt


def _evaluate_record(record: dict) -> dict:
    src = record["source_ar"]
    src_text = (src.get("title") or "") + "\n" + (src.get("body") or "")
    tf = record.get("translation_fa") or {}
    persian_text = (tf.get("headline_fa") or "") + "\n" + (tf.get("summary_fa") or "")

    src_facts, _ = extract_facts(src_text, record_id=record["record_id"], source_scope="source")
    persian_facts, by_sid, by_excerpt = _persian_fact_map(persian_text, record["record_id"])
    persian_spans = _spans(persian_text)

    statuses = Counter()
    unknown_reasons = Counter()
    n_src = len(src_facts)
    for sf in src_facts:
        cands = find_candidates(sf, persian_spans).candidates
        if not cands:
            res = aggregate_status(sf, [], [], None)
            statuses[res.status.value] += 1
            unknown_reasons[res.status_reason] += 1
            continue
        # assess each candidate
        cand_statuses = []
        for cand in cands:
            pf = by_excerpt.get(cand.persian_span.text_excerpt)
            if pf is None:
                # try by sentence_id
                pf = by_sid.get(cand.persian_span.sentence_id)
            sv = source_dimension_values(sf)
            pv = source_dimension_values(pf) if pf is not None else {}
            sts = assess_dimensions(sv, pv, absence_verified=False, search_complete=False)
            cand_statuses.append(sts)
        res = aggregate_status(sf, cands, cand_statuses, None)
        statuses[res.status.value] += 1
        if res.status == FactStatus.UNKNOWN:
            unknown_reasons[res.status_reason] += 1

    return {
        "record_id": record["record_id"],
        "track": record.get("track", "?"),
        "variant": record.get("variant_type", "?"),
        "source_facts": n_src,
        "persian_facts": len(persian_facts),
        "statuses": dict(statuses),
    }


def main() -> None:
    records = []
    for track_file in ("TRACK1_DATASET.jsonl", "TRACK2_DATASET.jsonl"):
        path = V2_DIR / track_file
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            records.append(json.loads(line))

    per_record = [_evaluate_record(r) for r in records]

    # Phase 17 "after" re-translations
    phase17_results = []
    if PHASE17.exists():
        data = json.loads(PHASE17.read_text(encoding="utf-8"))
        # map record_id -> V2 source
        src_by_id = {r["record_id"]: r for r in records}
        for item in data.get("results", []):
            rid = item.get("record_id")
            src_rec = src_by_id.get(rid)
            if src_rec is None:
                continue
            after = item.get("after") or {}
            rec = dict(src_rec)
            rec["translation_fa"] = {
                "headline_fa": after.get("headline_fa", ""),
                "summary_fa": after.get("summary_fa", ""),
            }
            rec["record_id"] = rid + "-phase17-after"
            phase17_results.append(_evaluate_record(rec))

    # Aggregate
    total_status = Counter()
    for r in per_record + phase17_results:
        for k, v in r["statuses"].items():
            total_status[k] += v

    total_src_facts = sum(r["source_facts"] for r in per_record + phase17_results)

    # Write report
    lines = []
    lines.append("# Phase 19 — Measures (machine_proposal only)")
    lines.append("")
    lines.append("Generated by `phase19_evaluate.py` (read-only, no API).")
    lines.append("")
    lines.append("All labels here are `machine_proposal` and are NOT ground truth.")
    lines.append("No statistical-validity claim is made.")
    lines.append("")
    lines.append("## Scope")
    lines.append("")
    lines.append(f"- V2 records evaluated: {len(per_record)}")
    lines.append(f"- Phase 17 re-translations evaluated: {len(phase17_results)}")
    lines.append(f"- Total source facts extracted: {total_src_facts}")
    lines.append("")
    lines.append("## Aggregate status counts")
    lines.append("")
    lines.append("| status | count | share |")
    lines.append("|---|---:|---:|")
    for status in ("preserved", "partially_preserved", "omitted", "contradicted", "unsupported_addition", "unknown"):
        c = total_status.get(status, 0)
        share = (c / total_src_facts * 100) if total_src_facts else 0.0
        lines.append(f"| {status} | {c} | {share:.1f}% |")
    lines.append("")
    lines.append("## By track")
    lines.append("")
    for track in ("track1", "track2"):
        ts = Counter()
        n = 0
        for r in per_record:
            if r["track"] == track:
                n += r["source_facts"]
                for k, v in r["statuses"].items():
                    ts[k] += v
        if n == 0:
            continue
        lines.append(f"### {track}")
        lines.append("")
        lines.append("| status | count | share |")
        lines.append("|---|---:|---:|")
        for status in ("preserved", "partially_preserved", "omitted", "contradicted", "unsupported_addition", "unknown"):
            c = ts.get(status, 0)
            share = (c / n * 100) if n else 0.0
            lines.append(f"| {status} | {c} | {share:.1f}% |")
        lines.append(f"| total source facts | {n} | 100% |")
        lines.append("")

    if phase17_results:
        lines.append("## Phase 17 re-translations (after)")
        lines.append("")
        ts = Counter()
        n = 0
        for r in phase17_results:
            n += r["source_facts"]
            for k, v in r["statuses"].items():
                ts[k] += v
        lines.append("| status | count | share |")
        lines.append("|---|---:|---:|")
        for status in ("preserved", "partially_preserved", "omitted", "contradicted", "unsupported_addition", "unknown"):
            c = ts.get(status, 0)
            share = (c / n * 100) if n else 0.0
            lines.append(f"| {status} | {c} | {share:.1f}% |")
        lines.append(f"| total source facts | {n} | 100% |")
        lines.append("")

    lines.append("## Per-record (V2)")
    lines.append("")
    lines.append("| record_id | track | src facts | preserved | contradicted | unknown |")
    lines.append("|---|---|---:|---:|---:|---:|")
    for r in per_record:
        st = r["statuses"]
        lines.append(
            f"| {r['record_id']} | {r['track']} | {r['source_facts']} | "
            f"{st.get('preserved', 0)} | {st.get('contradicted', 0)} | {st.get('unknown', 0)} |"
        )
    lines.append("")
    lines.append("## Limitations")
    lines.append("")
    lines.append("- `omitted` is not claimed for body facts tested against summaries (scope insufficient -> unknown).")
    lines.append("- Verb/role/cause/tense/relations remain `unknown` in v1.")
    lines.append("- No human labels; all machine_proposal.")
    lines.append("- No API calls; no protected files modified.")
    lines.append("")

    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote {OUT}")
    print("Total source facts:", total_src_facts)
    print(dict(total_status))


if __name__ == "__main__":
    main()
