"""Phase 16: the approved 10-record repair experiment, with a hard budget guard.

Default is ``--dry-run``: it builds the exact prompts, counts the requests, and refuses
to touch the network. ``--execute`` is the only mode that can spend money, and it first
proves that a credential exists (count only, never the value).

Sample set is frozen here (approved in PHASE14_REPAIR_EXPERIMENT_PLAN.md). Selecting or
dropping a record after seeing results is forbidden, so the list is a constant.

Usage:
    python docs/audits/v2_final_readiness/phase16_repair_experiment.py --dry-run
    python docs/audits/v2_final_readiness/phase16_repair_experiment.py --execute
"""

from __future__ import annotations

import argparse
import asyncio
import difflib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
OUT = Path(__file__).resolve().parent / "phase16_run"

# Frozen sample set: 3 residue triggers, 4 clean controls, 3 injected-residue controls.
SAMPLE: list[dict[str, str]] = [
    {"group": "trigger", "record_id": "T1-2896-clean"},
    {"group": "trigger", "record_id": "T1-2896-pert1-missing_info"},
    {"group": "trigger", "record_id": "T1-10769-clean"},
    {"group": "control_clean", "record_id": "T1-1815-clean"},
    {"group": "control_clean", "record_id": "T1-2061-clean"},
    {"group": "control_clean", "record_id": "T1-4495-clean"},
    {"group": "control_clean", "record_id": "T2-1815"},
    # Corrected before any result was seen: the plan named a record that does not exist
    # (T1-4495 has only a perturbed fabricate, no residue injection). Replaced by the
    # next residue record in sample order, not by a result-informed choice.
    {"group": "control_injected_residue", "record_id": "T1-2061-pert2-arabic_residue"},
    {"group": "control_injected_residue", "record_id": "T1-2946-pert2-arabic_residue"},
    {"group": "control_injected_residue", "record_id": "T1-8754-pert2-arabic_residue"},
]


def load_records() -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}
    for name in ("TRACK1_DATASET.jsonl", "TRACK2_DATASET.jsonl"):
        with open(V2 / name, encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    record = json.loads(line)
                    records[record["record_id"]] = record
    return records


def build_plan() -> dict[str, Any]:
    from app.ai.persian_lint import detect_arabic_residue
    from app.ai.summarizer import (
        EDITORIAL_SYSTEM_PROMPT,
        NewsAnalysis,
        _build_analysis_prompt,
        _build_language_repair_prompt,
    )

    records = load_records()
    missing = [item["record_id"] for item in SAMPLE if item["record_id"] not in records]
    if missing:
        raise SystemExit(f"sample records not found in V2: {missing}")

    plan: list[dict[str, Any]] = []
    total_chars = 0
    repair_expected = 0
    for item in SAMPLE:
        record = records[item["record_id"]]
        headline = record["translation_fa"].get("headline_fa", "")
        summary = record["translation_fa"].get("summary_fa", "")
        prompt, _meta = _build_analysis_prompt(
            record["source_ar"].get("title", ""),
            record["source_ar"].get("body", ""),
            record["source_ar"].get("source_name", "Unknown Source"),
        )
        chars = len(prompt) + len(EDITORIAL_SYSTEM_PROMPT)
        residue = detect_arabic_residue(headline, summary)
        repair_chars = 0
        if residue["blocking"]:
            repair_expected += 1
            analysis = NewsAnalysis(
                is_relevant=True,
                event_title="x",
                headline_fa=headline,
                summary_fa=summary,
                importance=3,
            )
            repair_chars = len(
                _build_language_repair_prompt(
                    analysis,
                    residue,
                    record["source_ar"].get("title", ""),
                    record["source_ar"].get("body", ""),
                )
            ) + len(EDITORIAL_SYSTEM_PROMPT)
        total_chars += chars + repair_chars
        plan.append(
            {
                **item,
                "analysis_chars": chars,
                "repair_expected": bool(residue["blocking"]),
                "repair_chars": repair_chars,
                "blocking": residue["blocking"],
            }
        )

    worst_requests = len(SAMPLE) + repair_expected
    return {
        "records": plan,
        "requests_expected": worst_requests,
        "requests_hard_cap": 16,
        "input_chars_total": total_chars,
        # No tokenizer dependency: report a band, and use the pessimistic end for the cap.
        "input_tokens_band": [total_chars // 4, total_chars // 2],
        "input_tokens_cap": 90_000,
        "output_tokens_cap": 6_000,
        "usd_cap": 0.12,
    }


def dry_run() -> int:
    plan = build_plan()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "plan.json").write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"records: {len(plan['records'])}")
    print(f"requests expected: {plan['requests_expected']} (hard cap {plan['requests_hard_cap']})")
    print(f"input chars: {plan['input_chars_total']}")
    print(f"input token band (estimate): {plan['input_tokens_band']}")
    print(f"caps: {plan['input_tokens_cap']} in / {plan['output_tokens_cap']} out / ${plan['usd_cap']}")
    for row in plan["records"]:
        print(f"  {row['record_id']:<38} {row['group']:<24} repair={row['repair_expected']}")
    print("no network call performed (dry run)")
    return 0


def execute(provider: Any | None = None, out_dir: Path | None = None) -> int:
    from app.ai.summarizer import analyze_article
    from app.config import settings

    key_count = len(settings.get_gemini_keys())
    print(f"credential present: {key_count >= 1} (count={key_count})")
    if key_count < 1:
        print("No GEMINI_API_KEY / GEMINI_KEY_<n> found. Add it to your secret store and rerun.")
        return 2

    plan = build_plan()
    records = load_records()
    target = Path(out_dir) if out_dir else OUT
    target.mkdir(parents=True, exist_ok=True)
    if provider is None:
        from app.ai.experiment_guard import ExperimentGuard, GuardedGeminiProvider

        guard = ExperimentGuard(
            max_requests=plan["requests_hard_cap"],
            max_input_tokens=plan["input_tokens_cap"],
            max_output_tokens=plan["output_tokens_cap"],
            max_usd=plan["usd_cap"],
        )
        provider = GuardedGeminiProvider(guard=guard)
    guard = provider.guard

    results: list[dict[str, Any]] = []
    for item in SAMPLE:
        record = records[item["record_id"]]
        before = record["translation_fa"]
        try:
            analysis = asyncio.run(
                analyze_article(
                    title=record["source_ar"].get("title", ""),
                    body=record["source_ar"].get("body", ""),
                    source_name=record["source_ar"].get("source_name", "Unknown Source"),
                    provider=provider,
                    article_id=None,
                    source_id=None,
                )
            )
        except Exception as exc:  # noqa: BLE001 - one failure must not lose the others
            results.append(
                {
                    **item,
                    "error": f"{type(exc).__name__}: {exc}"[:500],
                    "changed": False,
                }
            )
            print(f"  {item['record_id']}: ERROR {type(exc).__name__}")
            continue
        after_headline = analysis.headline_fa
        after_summary = analysis.summary_fa
        diff = "\n".join(
            difflib.unified_diff(
                (before.get("headline_fa", "") + "\n" + before.get("summary_fa", "")).splitlines(),
                (after_headline + "\n" + after_summary).splitlines(),
                fromfile="v2_before",
                tofile="after",
                lineterm="",
            )
        )
        results.append(
            {
                **item,
                "before": {"headline_fa": before.get("headline_fa"), "summary_fa": before.get("summary_fa")},
                "after": {"headline_fa": after_headline, "summary_fa": after_summary},
                "language_repair": analysis.prompt_meta.get("language_repair"),
                "diff": diff,
                "changed": bool(diff),
            }
        )
        print(f"  {item['record_id']}: changed={bool(diff)}")

    payload = {"guard": guard.summary(), "per_request": guard.per_request, "results": results}
    (target / "results.json").write_text(
        json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    lines = ["# Phase 16 repair experiment — before/after", ""]
    for row in results:
        lines += [
            f"## {row['record_id']} ({row['group']})",
            "",
            f"- repair: `{json.dumps(row.get('language_repair'), ensure_ascii=False)}`",
            f"- error: `{row.get('error')}`" if row.get("error") else "- error: none",
            "",
            "```diff",
            row.get("diff") or "(no change)",
            "```",
            "",
        ]
    lines += ["## Budget", "", "```json", json.dumps(guard.summary(), indent=2), "```"]
    (target / "diffs.md").write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps(guard.summary(), indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="perform the real calls")
    parser.add_argument("--dry-run", action="store_true", help="plan only (default)")
    args = parser.parse_args()
    return execute() if args.execute else dry_run()


if __name__ == "__main__":
    sys.exit(main())
