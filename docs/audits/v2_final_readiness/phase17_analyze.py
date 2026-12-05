"""Phase 17: mechanical checks over the re-translated records (no network).

For each record: which source figures/dates are absent from the new Persian text
(possible omission), which output figures are absent from the source (possible
fabrication). Output is a markdown table plus the raw texts for human reading; the
script deliberately does not judge meaning.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from app.ai.number_check import extract_numbers  # noqa: E402

V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
RUN = Path(__file__).resolve().parent / "phase17_run"


def values(text: str) -> set[float]:
    return {value for value, _, _ in extract_numbers(text)}


def main() -> int:
    records = {}
    for name in ("TRACK1_DATASET.jsonl", "TRACK2_DATASET.jsonl"):
        for line in (V2 / name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                records[record["record_id"]] = record

    payload = json.loads((RUN / "results.json").read_text(encoding="utf-8"))
    lines = ["# Phase 17 — mechanical number check (source vs new translation)", ""]
    lines.append("| record | source≠output (omitted) | output≠source (unexpected) |")
    lines.append("|---|---|---|")
    for row in payload["results"]:
        record = records[row["record_id"]]
        source = (record["source_ar"].get("title", "") + " " + record["source_ar"].get("body", ""))
        out_text = row.get("after", {}).get("headline_fa", "") + " " + row.get("after", {}).get("summary_fa", "")
        src, out = values(source), values(out_text)
        lines.append(
            f"| {row['record_id']} | {sorted(src - out)} | {sorted(out - src)} |"
        )
    lines.append("")
    for row in payload["results"]:
        record = records[row["record_id"]]
        lines += [
            f"## {row['record_id']} ({row['group']})",
            "",
            f"**source_ar.headline** — {record['source_ar'].get('title', '')}",
            "",
            row.get("after", {}).get("headline_fa", ""),
            "",
            row.get("after", {}).get("summary_fa", ""),
            "",
        ]
    (RUN / "analysis_input.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:16]))
    print(f"\nwrote {RUN / 'analysis_input.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
