"""Phase 17: replay the one record whose repair was discarded, against the fixed code.

Two requests at most (analysis + repair), inside the remaining budget. The key is read
into this process only and never printed.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from phase17_execute import DEFAULT_ENV, read_gemini_key

V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
RECORD = "T1-10769-clean"


def main() -> int:
    key = read_gemini_key(DEFAULT_ENV)
    print(f"gemini key found: {key is not None}")
    if key is None:
        return 2
    os.environ["GEMINI_API_KEY"] = key

    from gemini_rotator import GeminiAPIRotator, RotatorConfig
    from gemini_rotator.adapters import MemoryAdapter

    from app.ai.experiment_guard import ExperimentGuard, GuardedGeminiProvider
    from app.ai.summarizer import analyze_article

    record = None
    for line in (V2 / "TRACK1_DATASET.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            candidate = json.loads(line)
            if candidate["record_id"] == RECORD:
                record = candidate
                break
    assert record is not None

    guard = ExperimentGuard(max_requests=4, max_input_tokens=30_000, max_output_tokens=2_000, max_usd=0.02)
    provider = GuardedGeminiProvider(
        rotator=GeminiAPIRotator(keys=[key], config=RotatorConfig(max_retries=1), db=MemoryAdapter()),
        guard=guard,
    )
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
    finally:
        provider.close()

    meta = analysis.prompt_meta.get("language_repair")
    print(json.dumps({"language_repair": meta, "guard": guard.summary()}, indent=2, ensure_ascii=False))
    print("headline:", analysis.headline_fa)
    print("summary:", analysis.summary_fa)
    return 0


if __name__ == "__main__":
    sys.exit(main())
