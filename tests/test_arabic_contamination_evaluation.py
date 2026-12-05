"""Phase A (RC-A): measurement of the source-overlap signal — no gate activation.

This test is report-only by design: it calls ``detect_arabic_residue(..., source_text=...)``
which computes ``source_overlap_tokens`` / ``source_overlap_phrases`` but does NOT change
``blocking``. The pipeline is therefore completely unaffected; only the measurement is
performed here.

Acceptance for this phase (see ARABIC_CONTAMINATION_AUDIT.md):
* False Positive Rate on the clean set must be 0.
* Recall on the leak set must be >= 0.8.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.ai.persian_lint import detect_arabic_residue

FIXTURE = Path(__file__).parent / "fixtures" / "arabic_contamination" / "evaluation_set.json"


def _load() -> list[dict]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["entries"]


def test_phase_a_source_overlap_measurement(capsys: pytest.CaptureFixture[str]) -> None:
    entries = _load()
    tp = fp = tn = fn = 0
    ambiguous: list[str] = []
    for entry in entries:
        result = detect_arabic_residue(
            "خبر کوتاه درباره رویداد منطقه",
            entry["persian"],
            source_text=entry["source"],
        )
        overlap = bool(result["signals"]["source_overlap_tokens"] or result["signals"]["source_overlap_phrases"])
        expected_leak = entry["expected"] == "leak"
        if expected_leak and overlap:
            tp += 1
        elif expected_leak and not overlap:
            fn += 1
        elif (not expected_leak) and overlap:
            fp += 1
        else:
            tn += 1
        if overlap and not expected_leak:
            ambiguous.append(f"{entry['id']}: {result['signals']['source_overlap_tokens']} / {result['signals']['source_overlap_phrases']}")

    total = len(entries)
    leaks = sum(1 for e in entries if e["expected"] == "leak")
    cleans = total - leaks
    fpr = fp / cleans if cleans else 0.0
    fnr = fn / leaks if leaks else 0.0
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0

    print("\n=== RC-A Phase A measurement (source-overlap, report-only) ===")
    print(f"entries={total} leaks={leaks} cleans={cleans}")
    print(f"TP={tp} FP={fp} TN={tn} FN={fn}")
    print(f"precision={precision:.3f} recall={recall:.3f} FPR={fpr:.3f} FNR={fnr:.3f}")
    if ambiguous:
        print("FALSE POSITIVES:")
        for item in ambiguous:
            print(f"  - {item}")
    else:
        print("FALSE POSITIVES: none")
    missed = [e["id"] for e in entries if e["expected"] == "leak" and not (
        detect_arabic_residue("خبر کوتاه درباره رویداد منطقه", e["persian"], source_text=e["source"])["signals"]["source_overlap_tokens"]
        or detect_arabic_residue("خبر کوتاه درباره رویداد منطقه", e["persian"], source_text=e["source"])["signals"]["source_overlap_phrases"]
    )]
    if missed:
        print("FALSE NEGATIVES:")
        for m in missed:
            print(f"  - {m}")
    else:
        print("FALSE NEGATIVES: none")

    assert fpr == 0.0, f"False Positive Rate must be 0, got {fpr} ({ambiguous})"
    assert recall >= 0.8, f"Recall must be >= 0.8, got {recall}"
