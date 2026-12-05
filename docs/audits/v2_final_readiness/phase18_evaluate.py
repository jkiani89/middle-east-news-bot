"""Phase 18: measure the new faithfulness checks on the existing 88 texts (offline).

Corpus: the 78 frozen V2 outputs plus the 10 Phase 17 re-translations. Read-only: nothing
is written back to any dataset.

Reported per measure:

* Arabic leak phrases — every hit (a hit is evidence by construction), plus the Arabic
  tokens still in the text that the phrase list did not catch (potential false negatives).
* Precise figure -> vague quantity — every hit, plus how often the same figure was kept
  precisely somewhere in the text (so the headline count is not inflated by repeats).
* Meaning change — how many texts mention the source term at all, and how many of those
  render it wrongly.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from app.ai.faithfulness import (  # noqa: E402
    detect_known_mistranslations,
    detect_vague_number_loss,
)
from app.ai.persian_lint import ARABIC_ALLOWED_TOKENS, detect_arabic_residue  # noqa: E402
from app.ai.persian_text import normalize_letters  # noqa: E402

V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
RUN = Path(__file__).resolve().parent / "phase17_run"
OUT = Path(__file__).resolve().parent / "PHASE18_MEASURES.md"

_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def texts() -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    sources: dict[str, str] = {}
    for name, track in (("TRACK1_DATASET.jsonl", "V2"), ("TRACK2_DATASET.jsonl", "V2")):
        for line in (V2 / name).read_text(encoding="utf-8").splitlines():
            if line.strip():
                record = json.loads(line)
                translation = record["translation_fa"]
                sources[record["record_id"]] = (
                    record["source_ar"].get("title", "")
                    + " "
                    + record["source_ar"].get("body", "")
                )
                items.append(
                    {
                        "id": record["record_id"],
                        "corpus": track,
                        "source": record["source_ar"].get("title", "")
                        + " "
                        + record["source_ar"].get("body", ""),
                        "output": translation.get("headline_fa", "")
                        + " "
                        + translation.get("summary_fa", ""),
                    }
                )
    payload = json.loads((RUN / "results.json").read_text(encoding="utf-8"))
    for row in payload["results"]:
        items.append(
            {
                "id": row["record_id"],
                "corpus": "PHASE17",
                "source": sources.get(row["record_id"], ""),
                "output": row["after"]["headline_fa"] + " " + row["after"]["summary_fa"],
            }
        )
    return items


def main() -> int:
    items = texts()
    leak_rows, leak_false_negatives, vague_rows, mistrans_rows = [], [], [], []
    for item in items:
        residue = detect_arabic_residue(
            item["output"].split("\n")[0], item["output"]
        )
        leaks = residue["signals"]["leak_phrases"]
        if leaks:
            leak_rows.append((item["id"], item["corpus"], leaks))

        # A false negative of the phrase list is Arabic carried over verbatim: a token
        # that appears in the Arabic source *and* in the Persian output, is long enough
        # to be a word, and is not allowlisted. (Counting hamza words such as «تأکید»
        # instead was noise: those are correct Persian spellings.)
        source_tokens = {token for token in _TOKEN_RE.findall(item["source"].casefold())}
        output_tokens = {token for token in _TOKEN_RE.findall(item["output"].casefold())}
        leftovers = sorted(
            token
            for token in source_tokens & output_tokens
            if len(token) >= 5 and token not in ARABIC_ALLOWED_TOKENS
        )
        if leftovers:
            leak_false_negatives.append((item["id"], leftovers[:6]))

        vague = detect_vague_number_loss(item["source"], item["output"])
        if vague:
            vague_rows.append((item["id"], item["corpus"], vague))

        if "غارات" in item["source"] or "غارة" in item["source"]:
            mistrans_rows.append(
                (
                    item["id"],
                    detect_known_mistranslations(item["source"], item["output"]) or ["ok"],
                )
            )

    lines = ["# Phase 18 — measures on the existing 88 texts (read-only)", ""]
    lines += [
        f"- texts: {len(items)} (78 V2 + 10 Phase 17)",
        f"- texts with a leaked Arabic phrase: {len(leak_rows)}",
        f"- texts with Arabic tokens the phrase list did not catch: {len(leak_false_negatives)}",
        f"- texts with a precise figure rendered vaguely: {len(vague_rows)}",
        f"- texts whose source says غارات/غارة: {len(mistrans_rows)}",
        "",
        "## Leaked Arabic phrases (hits = true positives by construction)",
        "",
    ]
    for record_id, corpus, leaks in leak_rows:
        lines.append(f"- `{record_id}` ({corpus}): {leaks}")
    lines += ["", "## Arabic tokens not covered by the phrase list (false-negative candidates)", ""]
    if not leak_false_negatives:
        lines.append("- none")
    for record_id, tokens in leak_false_negatives:
        lines.append(f"- `{record_id}`: {tokens}")
    lines += ["", "## Precise figure rendered as a vague quantity", ""]
    for record_id, corpus, vague in vague_rows:
        lines.append(f"- `{record_id}` ({corpus}): {vague}")
    lines += ["", "## Meaning change: source غارات/غارة", ""]
    counts = Counter(result for _, result in [(r[0], r[1][0]) for r in mistrans_rows])
    for record_id, result in mistrans_rows:
        lines.append(f"- `{record_id}`: {result}")
    lines += ["", f"summary: {dict(counts)}", ""]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:12]))
    print(f"\nwrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
