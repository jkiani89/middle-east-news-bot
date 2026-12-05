"""Phase 14: measure the real size of a language-repair request (no API call).

Reads the frozen V2 records that actually trigger the repair (blocking Arabic residue
after the guards), rebuilds the exact prompt ``_build_language_repair_prompt`` would
send, and reports character and token estimates. Tokens are estimated, not counted:
no tokenizer is a new dependency, so the script reports chars and a conservative
chars-per-token band instead of inventing a precise number.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from app.ai.persian_lint import detect_arabic_residue  # noqa: E402
from app.ai.summarizer import NewsAnalysis, _build_language_repair_prompt  # noqa: E402

V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"


def load(path: Path) -> list[dict]:
    with open(path, encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def main() -> int:
    records = load(V2 / "TRACK1_DATASET.jsonl") + load(V2 / "TRACK2_DATASET.jsonl")
    triggering = 0
    rows = []
    for record in records:
        headline = record["translation_fa"].get("headline_fa", "")
        summary = record["translation_fa"].get("summary_fa", "")
        residue = detect_arabic_residue(headline, summary)
        if not residue["blocking"]:
            continue
        triggering += 1
        analysis = NewsAnalysis(
            is_relevant=True,
            event_title="x",
            headline_fa=headline,
            summary_fa=summary,
            countries=[],
            actors=[],
            importance=3,
        )
        prompt = _build_language_repair_prompt(
            analysis,
            residue,
            record["source_ar"].get("title", ""),
            record["source_ar"].get("body", ""),
        )
        rows.append(
            {
                "record_id": record["record_id"],
                "prompt_chars": len(prompt),
                "source_chars": len(record["source_ar"].get("body", "")),
                "draft_chars": len(headline) + len(summary),
            }
        )

    system_chars = len(__import__("app.ai.summarizer", fromlist=["x"]).EDITORIAL_SYSTEM_PROMPT)
    print(f"records that would trigger a repair: {triggering} / {len(records)}")
    print(f"system prompt chars (sent with every repair call): {system_chars}")
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    if rows:
        prompt_chars = [row["prompt_chars"] for row in rows]
        total = [row["prompt_chars"] + system_chars for row in rows]
        print(
            f"prompt chars min/avg/max: {min(prompt_chars)}/"
            f"{sum(prompt_chars) // len(prompt_chars)}/{max(prompt_chars)}"
        )
        print(f"input chars incl. system min/avg/max: {min(total)}/{sum(total)//len(total)}/{max(total)}")
        print("token band (chars/4 .. chars/2.5): "
              f"{min(total)//4}..{max(total)//2} per request (estimated)")
    output_chars = sum(row["draft_chars"] for row in rows) // max(1, len(rows))
    print(f"output estimate: <= draft chars per request (~{output_chars}), JSON adds ~80")
    return 0


if __name__ == "__main__":
    sys.exit(main())
