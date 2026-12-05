"""Phase 16: offline omission audit over the frozen V2 output (no network, no DB).

Runs the production ``check_coverage`` on every record and aggregates by news cluster.
Two questions:

1. On the clean translations, how much of the source's definite detail (figures, dates,
   glossary actors/places, policy terms) survived? This is the baseline omission level.
2. Does the same measurement move when a sentence was deliberately deleted? That tests
   the instrument, not the translation: an injected omission must be detectable.

Writes ``docs/audits/v2_final_readiness/PHASE16_COVERAGE_AUDIT.md`` and a JSON beside it.
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from app.ai.coverage_check import check_coverage  # noqa: E402

V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
OUT = Path(__file__).resolve().parent / "PHASE16_COVERAGE_AUDIT.md"


def load(name: str) -> list[dict]:
    with open(V2 / name, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def main() -> int:
    records = load("TRACK1_DATASET.jsonl") + load("TRACK2_DATASET.jsonl")
    rows = []
    for record in records:
        report = check_coverage(
            headline=record["translation_fa"].get("headline_fa", ""),
            summary=record["translation_fa"].get("summary_fa", ""),
            source_title=record["source_ar"].get("title", ""),
            source_body=record["source_ar"].get("body", ""),
        )
        rows.append({"record": record, "report": report})

    by_sample: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        by_sample[row["record"]["sample_id"]].append(row)

    def coverage_of(row: dict) -> float | None:
        return row["report"]["overall"]["coverage"]

    clean = [row for row in rows if row["record"].get("variant_type") in {"clean", "real"}]
    missing = [row for row in rows if any(
        error.get("type") == "missing_info" for error in row["record"].get("injected_errors") or []
    )]
    full = [row for row in rows if row["report"]["source_completeness"] == "full_body"]
    short = [row for row in rows if row["report"]["source_completeness"] != "full_body"]

    def mean(values: list[float]) -> float | None:
        return round(statistics.fmean(values), 4) if values else None

    clean_cov = [c for c in (coverage_of(r) for r in clean) if c is not None]
    missing_cov = [c for c in (coverage_of(r) for r in missing) if c is not None]
    perturbed = [
        row
        for row in rows
        if row["record"].get("variant_type") == "perturbed"
        and not any(error.get("type") == "missing_info" for error in row["record"].get("injected_errors") or [])
    ]
    perturbed_cov = [c for c in (coverage_of(r) for r in perturbed) if c is not None]
    short_risk = [
        row["report"]["short_source"]["omission_risk"]
        for row in short
        if row["report"].get("short_source", {}).get("omission_risk") is not None
    ]

    per_cluster = {
        sample: mean([c for c in (coverage_of(r) for r in members) if c is not None])
        for sample, members in sorted(by_sample.items())
    }

    # Sensitivity test of the instrument itself: within one news, does the deliberately
    # shortened record score lower than its clean parent? If not, coverage cannot be used
    # to prove that an injected omission was detected.
    paired: list[dict] = []
    for sample, members in sorted(by_sample.items()):
        clean_row = next((r for r in members if r["record"].get("variant_type") == "clean"), None)
        missing_row = next(
            (
                r
                for r in members
                if any(
                    error.get("type") == "missing_info"
                    for error in r["record"].get("injected_errors") or []
                )
            ),
            None,
        )
        if not clean_row or not missing_row:
            continue
        clean_score = coverage_of(clean_row)
        missing_score = coverage_of(missing_row)
        paired.append(
            {
                "sample": sample,
                "clean": clean_score,
                "missing_info": missing_score,
                "delta": (
                    round(missing_score - clean_score, 4)
                    if clean_score is not None and missing_score is not None
                    else None
                ),
            }
        )
    scored = [row for row in paired if row["delta"] is not None]
    sensitivity = {
        "pairs": len(paired),
        "scored_pairs": len(scored),
        "unscoreable": len(paired) - len(scored),
        "drops": sum(1 for row in scored if row["delta"] < 0),
        "unchanged": sum(1 for row in scored if row["delta"] == 0),
        "rises": sum(1 for row in scored if row["delta"] > 0),
        "mean_delta": round(statistics.fmean(row["delta"] for row in scored), 4) if scored else None,
    }

    payload = {
        "records": len(rows),
        "full_body": len(full),
        "short_body": len(short),
        "mean_clean_coverage": mean(clean_cov),
        "mean_clean_plus_other_injections": mean(perturbed_cov),
        "mean_missing_info_coverage": mean(missing_cov),
        "median_short_source_omission_risk": (
            round(statistics.median(short_risk), 4) if short_risk else None
        ),
        "per_cluster_coverage": per_cluster,
        "missing_info_paired": paired,
        "instrument_sensitivity": sensitivity,
        "per_record": [
            {
                "record_id": row["record"]["record_id"],
                "sample_id": row["record"]["sample_id"],
                "variant": row["record"].get("variant_type", "real"),
                "completeness": row["report"]["source_completeness"],
                "overall": row["report"]["overall"],
                "missing": {
                    name: item["missing"]
                    for name, item in row["report"]["categories"].items()
                    if item.get("missing")
                },
                "short_source": row["report"].get("short_source"),
            }
            for row in rows
        ],
    }
    (OUT.with_suffix(".json")).write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    lines = [
        "# Phase 16 — Offline omission audit (frozen V2, read-only)",
        "",
        "Production `check_coverage` over all 78 records. Definite facts only (figures,",
        "dates, glossary actors/places, high-confidence policy terms). This measures the",
        "*instrument* and the baseline omission level; it cannot prove a summary complete.",
        "",
        "| Measure | Value |",
        "|---|---|",
        f"| records | {payload['records']} |",
        f"| full_body / short_body | {payload['full_body']} / {payload['short_body']} |",
        f"| mean coverage, clean + Track2 | {payload['mean_clean_coverage']} |",
        f"| mean coverage, perturbed (non-omission) | {payload['mean_clean_plus_other_injections']} |",
        f"| mean coverage, injected omission | {payload['mean_missing_info_coverage']} |",
        f"| median short-source omission risk | {payload['median_short_source_omission_risk']} |",
        "",
        "## Per-cluster coverage (all arms of one news)",
        "",
        "| sample | mean coverage |",
        "|---|---|",
    ]
    for sample, value in per_cluster.items():
        lines.append(f"| {sample} | {value} |")
    lines += [
        "",
        "## Does the instrument detect an injected omission?",
        "",
        "Within one news, the deliberately shortened record vs its clean parent:",
        "",
        f"- pairs: {sensitivity['pairs']} (scored {sensitivity['scored_pairs']}, "
        f"unscoreable {sensitivity['unscoreable']})",
        f"- coverage dropped: {sensitivity['drops']}, unchanged: {sensitivity['unchanged']}, "
        f"rose: {sensitivity['rises']}, mean delta: {sensitivity['mean_delta']}",
        "",
        "| sample | clean | missing_info | delta |",
        "|---|---|---|---|",
    ]
    for row in paired:
        lines.append(f"| {row['sample']} | {row['clean']} | {row['missing_info']} | {row['delta']} |")
    lines += [
        "",
        "### Interpretation limits (read before quoting any number above)",
        "",
        "1. A coverage ratio is *selectivity*, not omission: a two-paragraph summary cannot",
        "   carry every figure of a 2 850-character article, so a low ratio is expected and",
        "   is not proof that meaning was lost.",
        "2. It is also an **insensitive** detector of a deleted sentence: the injected",
        "   deletion usually removes prose that holds none of the measured facts (figures,",
        "   dates, glossary entities), so the score often does not move. A negative result",
        "   here means \"this instrument cannot see it\", never \"the omission is harmless\".",
        "3. Entity coverage depends on the glossary; a correctly translated name that is",
        "   not in the glossary is not measured at all.",
        "",
        "## Records with missing definite facts",
        "",
    ]
    any_missing = False
    for row in payload["per_record"]:
        if row["missing"]:
            any_missing = True
            lines.append(f"- `{row['record_id']}` ({row['variant']}): `{json.dumps(row['missing'], ensure_ascii=False)}`")
    if not any_missing:
        lines.append("- none")
    lines.append("")
    OUT.write_text("\n".join(lines), encoding="utf-8")

    print(
        json.dumps(
            {
                k: v
                for k, v in payload.items()
                if k not in {"per_cluster_coverage", "per_record", "missing_info_paired"}
            },
            indent=2,
        )
    )
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
