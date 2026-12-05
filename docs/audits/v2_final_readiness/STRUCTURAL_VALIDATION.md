# Structural Validation Report — Dataset V2

## Scope
Comprehensive structural validation of `TRACK1_DATASET.jsonl`, `TRACK2_DATASET.jsonl`, and `BLIND_REVIEW_PACKAGE_v2.json`.

## Checks Performed

1. JSON validity and schema — PASS (all lines parse).
2. Total record counts — 78 (23 clean + 31 perturbed + 24 Track2).
3. Track1/Track2 distribution — 54 Track1 (23 clean, 31 perturbed), 24 Track2.
4. Error-type distribution — fabricated_claim 8, missing_info 8, arabic_residue 7, number_mismatch 3, attribution 5, semantic_drift 0.
5. Unique record IDs — 78/78 unique.
6. Unique blind IDs — 78/78 unique.
7. Required fields — all present (track-aware: Track1 requires `injected_error_type` for perturbed; Track2 requires null gt flag).
8. No empty titles/summaries — 0 empty.
9. Encoding (UTF-8) — all valid; no replacement chars.
10. Unicode normalization (NFC) — no non-NFC fields.
11. ZWNJ (U+200C) — 611 occurrences (normal Persian usage).
12. Arabic yeh (U+064A) — 99 occurrences (7 injected residue + 92 natural proper nouns).
13. Exact duplicate summaries — 0.
14. Duplicate source (title+body) — 23 distinct sources, each reused across variants (expected).
15. Near-duplicate titles — 39 pairs (expected: same sample reused across variants).
16. Structural relationships — all 31 perturbed have clean counterpart.
17. Track2 constraints — gt flag null, injected_errors empty, track=="track2" for all 24.
18. Blind package — 78 items, no forbidden keys, count matches records.
19. Field contradictions — 0 (perturbed injected_errors type matches injected_error_type; clean has empty errors and False gt flag).

## Evidence
- Script: `docs/audits/v2_final_readiness/audit_phase1_structural.py`
- Findings: `docs/audits/v2_final_readiness/phase1_findings.json`
- Validator: `validate_injection_v2.py` → PASS, 0 errors, 78 unique IDs.

## Result
**PASS** — 0 failures across all structural checks.
"