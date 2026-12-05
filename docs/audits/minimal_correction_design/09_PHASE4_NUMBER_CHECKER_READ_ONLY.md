# 09 — Phase 4: Number Checker (READ-ONLY investigation)

**Phase:** 4 (READ-ONLY)
**Scope:** investigate `app/ai/number_check.py` without modifying source, config, prompt, DB, or production. No API calls.
**Baseline:** `tests/test_number_check.py` = 104 passed (unchanged).
**Date:** 2026-12-05

## 1. What the checker can and cannot do (CONFIRMED from code)

- Entry: `check_numbers(headline, summary, source_title, source_body, mode)` via `safe_check_numbers`.
- Source text = `title + body[:MODEL_BODY_CHAR_LIMIT=16000]` (same truncation as the prompt).
- Output text = `headline + summary`.
- **Aggregate**, not field-specific: one source number set vs. all output numbers.
- Only output numbers are checked against the source. Omission (a source number absent from the output) is **not** reported by this module; it is measured separately by `app/ai/coverage_check.py`.
- Blocking codes: `{"not_in_source", "scale_mismatch"}`. Informational: `jalali_calendar`, `unverifiable`, `arabic_dual_possible`, `scale_converted`, `ambiguous_unit`, `ambiguous_separator`, `word_number_source`.
- Status: `clean` / `mismatch` (if any blocking) / `unverifiable` (only informational) / `skipped` (mode off) / `error`.

## 2. Three cases, observed (READ-ONLY experiments)

### 2.1 — ID 12834: source «60» → output «ده‌ها»

Input reproduced:
- source: `مقتل 60 شخصا بغارات لجيش ميانمار`
- output headline: `کشته شدن ده‌ها نفر در حملات هوایی ارتش میانمار`

Result of `check_numbers`: `status=clean`, `numbers_checked=0`, no unmatched. **Confirmed by code.**

Interpretation:
- The output token «ده‌ها» carries no numeric value (magnitude idiom, consumed, no figure). The checker has nothing to verify on the output side, so it reports clean.
- This is an **omission**, not a fabrication. The number checker is not designed to catch omission by construction.
- **Already handled elsewhere:** `coverage_check` reports `required=["60"]`, `missing=["60"]`, `omission_risk=1.0` for this case (verified).
- Classification: **lack of evidence on the number-checker side; measured by coverage_check.** No change needed in `number_check.py`.

### 2.2 — ID 12697: source «1.4 مليون … 200 ألف خيمة» → output «۱.۴ میلیون آواره … خیمه‌های فرسوده»

Input reproduced:
- source: `1.4 مليون يعيشون في 200 ألف خيمة مهترئة`
- output headline: `زندگی ۱.۴ میلیون آواره غزه در خیمه‌های فرسوده`

Result of `check_numbers`: `status=clean`, `matched=1`, `scale_converted=1`. **Confirmed by code.**

Interpretation:
- The numeric value 1.4M matches the source 1.4M. The mismatch is **semantic**: people vs. tents (the 200k tents figure is dropped/repurposed). This is a unit/role mismatch, outside the numeric-value scope of the checker by design.
- Classification: **real semantic error, but not a number-checker error.** Number checker correctly reports clean. Requires semantic/coverage review, not a checker change.

### 2.3 — ID 12984: source «۱۰۴.۱ میلیارد دلار» → output «۱۰۴ میلیارد دلار»

Input reproduced:
- source: `139.3 تریلیون وون (معادل ۱۰۴.۱ میلیارد دلار)`
- output headline: `افزایش هزینه‌های تحقیق و توسعه کره جنوبی به ۱۰۴ میلیارد دلار`

Result of `check_numbers`: `status=mismatch`, `blocking=True`, unmatched value `104000000000` (104 billion), `reason_code=scale_mismatch`. **Confirmed by code.**

Mechanism (previously marked UNKNOWN; now verified):
- `_extract` on source yields `[104100000000.0]` for «104.1 میلیارد» with flag `scaled` (scale word میلیارد → ×1e9).
- `_extract` on output yields `[104000000000.0]` for «104 میلیارد» with flag `scaled`.
- Matching compares exact scaled values: `104000000000.0` is not in `source_scaled` (`{104100000000.0}`), nor in `source_plain`/`source_words`.
- `dual_token` is None (value is not 2, source not Arabic-dual context).
- `_is_unverifiable` is False (no unparsed unit in source).
- Value 104000000000 is not in Jalali range.
- Flag `scaled` is present → reason code = `scale_mismatch`.
- **No tolerance exists in the code.** The docs (e.g. `NUMBER_STATUS_CODE_TRACE.md`, `02_NUMBER_CHECKER_REDESIGN.md`) claim a "1% tolerance for values >100" in a `match_number` function. **That function does not exist** in `app/ai/number_check.py` (verified by grep across the repo). The claim is aspirational/misleading and must be corrected in documentation.

Classification: **rounding/truncation by the model** (104.1 → 104), not fabrication. The magnitude and scale are correct; only 0.1 billion (100 million USD) of precision is lost. Whether this should block is a policy decision, not a detection bug.

## 3. Correction of a documentation error

Several audit docs state that a 1% tolerance for values >100 already exists. It does not. Current matching is **exact** (value equality after scaling). Any change to introduce tolerance must be implemented and tested; it cannot be assumed to exist.

## 4. Proposed minimal fix (NOT implemented — specification only)

**Goal:** distinguish rounding from real error without making the checker lenient, per the user's constraint: "هدف این نیست که Checker را آسان‌گیر کنیم."

Option A (recommended, minimal):
- Add a new informational reason code `rounded` (non-blocking, like `jalali_calendar`).
- When an output number with a scale flag does not exactly match any source scaled value, but is within a small relative tolerance (e.g. 1%) of one source scaled value of the **same scale word**, classify it as `rounded` instead of `scale_mismatch`.
- `scale_mismatch` (blocking) remains for differences beyond the tolerance.
- Status becomes `unverifiable` (informational only) for rounding-only articles, so they stop polluting mismatch statistics while the discrepancy is still recorded.
- `BLOCKING_CODES` unchanged.

Option B (no code change):
- Keep exact matching; document that 12984 is a rounding case that the checker intentionally flags as `scale_mismatch`. Acceptance gate T-NUM-05 already allows "clean (within 1% tolerance) OR documented mismatch".

**Recommendation:** Option B is the safer first step for Phase 4 (READ-ONLY). Option A should only be implemented after:
1. A frozen evaluation set quantifying how many real mismatches fall within 1% (to ensure tolerance does not hide genuine errors).
2. Approval of the tolerance threshold and its direction (relative vs. absolute).
3. New tests (see §5).

**Important:** do not widen tolerance to cover `not_in_source` cases, and do not convert `scale_mismatch` to `unverifiable` globally. Any tolerance must be narrow, same-scale, and recorded.

## 5. Proposed test additions (specification; not added yet)

- `test_rounding_within_tolerance_is_rounded_not_blocking` (if Option A implemented): source «104.1 میلیارد», output «104 میلیارد» → status `unverifiable` or `clean` per chosen policy, `blocking=False`, reason code `rounded`.
- `test_rounding_beyond_tolerance_still_blocks`: source «104.1 میلیارد», output «100 میلیارد» → `scale_mismatch`, blocking.
- `test_rounding_requires_same_scale`: source «104.1 میلیون», output «104 میلیارد» → still `scale_mismatch` (different scale, no tolerance).
- `test_12834_omission_measured_by_coverage_not_number_check`: number_check clean; coverage_check reports 60 missing (already covered by existing coverage tests).
- `test_12697_number_value_clean_semantic_out_of_scope`: number_check clean (already effectively covered).
- Documentation test: remove/correct the "1% tolerance already exists" claims in `NUMBER_STATUS_CODE_TRACE.md` and `02_NUMBER_CHECKER_REDESIGN.md`.

## 6. What is NOT in scope of Phase 4

- No change to `BLOCKING_CODES`.
- No change to truncation (`MODEL_BODY_CHAR_LIMIT`).
- No field-specific comparison (aggregate by design).
- No Persian Guard, glossary, config, DB, workflow, API, commit/push.
- No live model validation (deferred to Phase 6, requires API access).

## 7. Evidence summary

| ID | Issue | Checker result | Root cause | Category |
|---|---|---|---|---|
| 12834 | 60 → «ده‌ها» | clean (no output number) | omission, not fabrication | lack of evidence in number_check; measured by coverage_check |
| 12697 | 1.4M people vs tents | clean (value matches) | semantic unit/role mismatch | outside number_check scope |
| 12984 | 104 vs 104.1 | scale_mismatch (blocking) | exact scaled-value mismatch, no tolerance exists | rounding (policy decision) |

## 8. Next move

1. User decides Option A vs Option B for 12984.
2. If Option A: implement tolerance + new `rounded` code + tests in a separate, focused change (Phase 4-B), keeping `BLOCKING_CODES` unchanged.
3. Correct the misleading "1% tolerance already exists" documentation claims.
4. Live model validation (Phase 6) remains blocked on API access; not required for Phase 4.