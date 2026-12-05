# 02_NUMBER_CHECKER_REDESIGN

Scope: design only. Evidence labels: CONFIRMED / LIKELY / UNKNOWN.

## 1. Actual current implementation (CONFIRMED from code)

- File: `app/ai/number_check.py`.
- Entry: `check_numbers(headline, summary, source_title, source_body, mode="log")` called by `app/processors/pipeline.py` via `safe_check_numbers`.
- Source text: `f"{source_title or ''}\n{source_body[:MODEL_BODY_CHAR_LIMIT]}"` (title + truncated body).
- Output text: `f"{headline or ''}\n{summary or ''}"`.
- Comparison is **aggregate**, not field-specific: all source numbers form one set; all output numbers are checked against that set.
- Source extraction uses `_extract(..., source_side=True)`; output extraction uses `_extract(..., source_side=False)`.
- `MODEL_BODY_CHAR_LIMIT = 16000` is shared with `app/ai/summarizer.py::_build_analysis_prompt` (`body[:MODEL_BODY_CHAR_LIMIT]`).
- `BLOCKING_CODES = {"not_in_source", "scale_mismatch"}`.
- Status: clean / mismatch (if any blocking) / unverifiable (only informational findings) / skipped (mode off) / error (exception).
- `mode` defaults to `log` (`app/config.py::number_check_mode`), so mismatches are recorded but do not block unless mode=flag.

### Field-to-field mapping table (CONFIRMED)

| Output field | Compared against | Current behavior |
|---|---|---|
| headline_fa | source_title + source_body (truncated) | Aggregate; no field isolation. |
| summary_fa | source_title + source_body (truncated) | Aggregate; no field isolation. |
| source_title | (source side) | Included in source number set. |
| source_body | (source side) | Included but truncated at 16000 chars. |
| event_title_fa | Not checked | Not passed to checker. |
| headline alone vs source title alone | Not performed | Not supported. |
| summary alone vs source body alone | Not performed | Not supported. |

### Truncation impact (CONFIRMED)

- `test_number_only_present_after_prompt_truncation_is_not_grounded` verifies that a number only after 16000 chars yields mismatch/blocking.
- Therefore source-body tail numbers can create false `not_in_source`/`scale_mismatch` if the model legitimately used a number from the tail, but that number was not in the text the model saw (because prompt also truncates at 16000). This is arguably correct contract behavior, but field-specific and tail handling should be explicit.

### All callers (CONFIRMED)

- Production: `app/processors/pipeline.py` (one call per article).
- Tests: `tests/test_number_check.py`, `tests/test_number_flag.py`, `tests/test_pipeline.py`.
- Audit scripts: `docs/audits/v2_final_readiness/audit_phase3_semantic.py` (calls `check_numbers`).
- Other extractors: `app/ai/faithfulness.py`, `app/ai/coverage_check.py` import `extract_numbers` (different scope, not the grounding checker).

---

## 2. Intended contract (proposed, not implemented)

The checker should verify that every number in Persian output is grounded in the exact text the model saw. Because the model only sees `title + body[:16000]`, the checker must use the same source text. This contract is already mostly implemented.

### Recommended scope (minimal)

- Keep aggregate source set (title + truncated body) for the current production contract.
- Do **not** introduce field-specific comparison in the first correction unless tests show a concrete benefit.
- Rationale: the model may legitimately move a number from source title to Persian summary or vice versa; strict field isolation would create false mismatches. Aggregate checking matches "grounded in the text the model saw."

### What must be made explicit

1. Document that checker scope is aggregate by design.
2. Document that truncation is intentional and shared with prompt.
3. Add tests for tail numbers and cross-field movement (see 05).

---

## 3. True-positive examples (CONFIRMED from DS-A)

### 12834 — "60" vs «ده‌ها»

- Source (rss_summary): "مقتل 60 شخصا بغارات لجيش ميانمار..." (60 killed).
- Persian headline: "کشته شدن ده‌ها نفر در حملات هوایی ارتش میانمار" (tens killed).
- Difference changes factual meaning (60 vs unspecified tens).
- Ideal checker result: mismatch / not_in_source (number 60 absent from output? Actually output has no number; 60 in source not in output. Checker only checks output numbers against source, so this would be clean because output has no number. The defect is omission, not fabrication.)
- Test: input where output omits a specific number present in source should be detectable by a separate coverage check, not number_check. Number_checker alone cannot catch omission.
- Label: CONFIRMED evidence; interpretation LIKELY.

### 12697 — "1.4M" vs «ده‌ها هزار چادر»

- Source: "1.4 مليون يعيشون في 200 ألف خيمة مهترئة" (1.4 million people in 200k tents).
- Persian headline: "زندگی ۱.۴ میلیون آواره غزه در خیمه‌های فرسوده..." (1.4M refugees in tents).
- Output number 1.4M matches source 1.4M. The mismatch is semantic: people vs tents. Number_checker cannot detect unit/role mismatch; it only checks numeric value.
- Ideal checker result: clean for number value; semantic coverage is outside number_checker scope.
- Test: number value match should pass; separate coverage/semantic test needed.
- Label: CONFIRMED.

### 12984 — "104" vs "104.1"

- Source: "139.3 تریلیون وون (معادل ۱۰۴.۱ میلیارد دلار)".
- Persian headline: "افزایش هزینه‌های تحقیق و توسعه کره جنوبی به ۱۰۴ میلیارد دلار...".
- Output 104 vs source 104.1. Difference 0.1 (0.096%). هیچ tolerance در کد وجود ندارد (match_number وجود ندارد؛ تطبیق exact است)، بنابراین scale_mismatch گزارش می‌شود. (سابقه: مستندات قبلی ادعا می‌کردند tolerance 1% برای >100 وجود دارد؛ در کد تأیید نشد — Phase 4 READ-ONLY.)
- Mechanism verified (Phase 4 READ-ONLY): `_extract` source → 104100000000.0 (scaled, میلیارد); output → 104000000000.0 (scaled); exact mismatch → scale_mismatch (blocking). dual_token=None, unverifiable=False, not Jalali. No tolerance code exists. Classification: rounding/truncation (policy decision, T-NUM-05).
- Ideal checker result: if 104 is within 1% of 104.1, should be clean (or documented rounding). If not, mismatch.
- Test: synthetic input "104.1 میلیارد" source, "104 میلیارد" output → scale_mismatch (blocking) تحت رفتار فعلی (exact). اگر Option A در آینده پذیرفته شود، باید به `rounded` (غیر-blocking) تبدیل شود؛ تا آن زمان exact می‌ماند.
- Label: LIKELY.

---

## 4. Known extraction weaknesses (Code-derived + Observed)

| Weakness | Current behavior | Expected | Minimal change | Regression risk | Tests |
|---|---|---|---|---|---|
| Arabic scale "79 ألفاً" (tanween) | `_ARABIC_PLURALS` includes «الفا» (Phase 3 C-5) to handle tanween fold. | Parse 79000. | Already handled; verify with test. | Low. | Test 79 ألفاً source -> 79 هزار output. |
| Persian written numbers | `_WORD_NUMBERS` includes Persian spelled numbers. | Match spelled-out. | Already handled. | Low. | Existing tests. |
| Arabic written numbers | `_WORD_NUMBERS` includes Arabic. | Match. | Already handled. | Low. | Existing tests. |
| Thousands/millions/billions | Scale words and short units. | Normalize scale. | Already handled. | Ambiguous "m" kept both readings. | Existing tests. |
| Approximate «ده‌ها» | Output token «ده‌ها» has no number; source number may be absent from output. | No false mismatch from output side. | Current behavior okay. | None. | Test output «ده‌ها» with source 60 -> clean (no output number). |
| Units/measurement | `_NEXT_WORD_RE` captures following word as unit. | Unit-aware matching. | Current. | Could miss complex units. | Add tests. |
| Decimal rounding | هیچ tolerance در کد وجود ندارد (exact). | مستندشده به‌عنوان tolerance (نادرست). | No change unless approved. | Widening tolerance could hide real errors. | Test 104 vs 104.1 (scale_mismatch). |
| Descriptive multipliers | Not explicitly handled. | UNKNOWN. | Need evidence. | UNKNOWN. | Collect examples. |

---

## 5. Prohibited changes (explicit)

- Do not disable mismatch detection.
- Do not broadly allow all number differences.
- Do not suppress `not_in_source`.
- Do not suppress `scale_mismatch`.
- Do not convert every mismatch to `unverifiable`.
- Any exception must be narrow, testable, evidence-backed.

---

## 6. Proposed minimal design (not implemented)

P1 (first correction): Add documentation + tests only? The user asked design. Implementation sequence later.
- Keep checker aggregate.
- Add field-specific diagnostic metadata (optional) without changing blocking.
- Add explicit test for 12984 tolerance.
- Add tests for truncation tail (already exists).
- No change to `BLOCKING_CODES` without approval.

### Files likely affected (future, not now)

- `app/ai/number_check.py` (documentation/tests only in first pass).
- `tests/test_number_check.py` (new tests).
- `app/processors/pipeline.py` (only if scope changes; not recommended first).

### Rollback

- Revert test additions; no production behavior change.