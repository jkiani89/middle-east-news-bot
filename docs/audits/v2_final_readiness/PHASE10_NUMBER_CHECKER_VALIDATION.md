# Phase 10 — Number Checker Validation

## Objective
Investigate 4 reported false positives in `app/ai/number_check.py` without modifying any protected dataset file. Fix checker where possible, add regression tests, re-run full test suite.

## Four False Positives Investigated

### Case 1 — T1-4495 / T2-4495: "دو ساختمان" (two buildings)
- **Source Arabic:** بنايتين (dual form of "building").
- **Root cause:** "بنايتين" (and "بنايتان") were absent from `_ARABIC_DUAL_NOUNS_RAW`. The checker could not recognize the Arabic dual, so "دو" was classified `not_in_source` (blocking).
- **Fix:** Added "بنايتين", "بنايتان" to `_ARABIC_DUAL_NOUNS_RAW`.
- **Result after fix:** "دو" → `arabic_dual_possible` (unverifiable, non-blocking). Status changed from `mismatch` to `unverifiable`.
- **Test:** `test_phase10_dual_building_is_unverifiable_not_blocking` — PASS.

### Case 2 — T2-5702: "دو طرف" (both sides / two parties)
- **Source Arabic:** no dual form of "طرف" or "جانب" present. Source describes a bilateral meeting.
- **Root cause:** "دو طرف" is a linguistic construct (bilateral framing), not a factual count. The checker treated "دو" as the number 2 with no source grounding → `not_in_source`.
- **Fix:** Added `_BILATERAL_IDIOM_RE` consuming "دو طرف", "هر دو", "دو جانبه" on both sides without emitting a number (mirrors existing `_RATIO_IDIOM_RE` consumption pattern).
- **Result after fix:** "دو" consumed; status `clean`.
- **Test:** `test_phase10_bilateral_phrase_is_consumed` — PASS.

### Case 3 — T2-12697: "صد هزار" (100 thousand)
- **Source Arabic:** "100 ألف" (100 thousand).
- **Root cause:** Output side emitted "صد" as standalone 100 (via `_WORD_NUMBERS`); scale word "هزار" was in `alone_words` and skipped. Source side emitted 100 × 1000 = 100000 (digit + scale). Mismatch: 100 ≠ 100000.
- **Fix:** Added `_word_scale_idioms()` combining a Persian/Arabic word number immediately followed by a scale word (e.g. "صد هزار" → 100000), with consumed-span tracking. Skips `_AMBIGUOUS_ALONE` words to avoid double-counting with existing `_ambiguous_scaled_words` handler.
- **Result after fix:** "صد هزار" → 100000; matches source 100000. Status `clean`.
- **Test:** `test_phase10_word_scale_combination_matches` — PASS.

### Case 4 — T1-4495/T2-4495 (same as Case 1, counted in original 4)
- Covered by Case 1 fix. Both clean and perturbed variants now `unverifiable` (non-blocking).

## Summary of Outcomes
| Case | Record(s) | Before | After |
|------|-----------|--------|-------|
| 1 | T1-4495, T2-4495 | mismatch (blocking) | unverifiable (non-blocking) |
| 2 | T2-5702 | mismatch (blocking) | clean |
| 3 | T2-12697 | mismatch (blocking) | clean |

All 4 originally-flagged numbers are now non-blocking.

## Test Results
- `tests/test_number_check.py` + `tests/test_number_flag.py`: 118 passed (was 115; +3 regression tests).
- Full suite: number-related tests all pass. `test_restore_drill.py` failures are pre-existing (environment/PostgreSQL-dependent) and unrelated to this change.
- `ruff check app/ai/number_check.py`: All checks passed.
- Protected dataset SHA-256: unchanged (verified).

## Files Modified
- `app/ai/number_check.py` (3 fixes: dual nouns, bilateral idiom, word+scale combination).
- `tests/test_number_check.py` (+3 regression tests).

## Files NOT Modified (protected)
- TRACK1_DATASET.jsonl, TRACK2_DATASET.jsonl, BLIND_REVIEW_PACKAGE_v2.json, BUILD_REPORT.json, and all V2 tooling files. No dataset regeneration.
"