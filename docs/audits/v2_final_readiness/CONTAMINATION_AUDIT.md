# Contamination & Source Integrity Audit — Dataset V2

## Scope
Re-verify Phase 8 findings with independent evidence. Distinguish intentional injection, natural source content, pipeline defect, and unknown origin.

## Checks

### 1. 8-item fabricated sentence ("همچنین منابع مدعی شده‌اند که ۴۲ کشور...")
- Occurrences: 8, all in `fabricated_claim` perturbed records (T1-*-pert1-fabricated_claim).
- Origin: intentional injection via `inject_fabricated_claim()` (build_datasets_v2.py line ~114). Candidate ("۴۲ کشور", "امضای توافق تجارت دیجیتال", "۴۲") selected because entity tokens absent from source. Quantity "۴۲" also absent from source → support_status "unsupported".
- Classification: **Intentional Injection**. Not contamination.
- Evidence: 8 record IDs listed in phase4_findings.json.

### 2. Arabic yeh (U+064A) occurrences
- Total: 40 records contain Arabic yeh.
- 7 from `arabic_residue` injection (intentional: Persian "ی" → Arabic "ي").
- 33 from natural proper nouns in source text (الدوحة, etc.) — natural source content.
- Classification: **Intentional Injection + Natural Source Content**. Not contamination.

### 3. Repeated 4-grams
- "به گزارش الجزیره عربی،" ×20 — common attribution phrase from translations (natural).
- Fabricated sentence 4-grams ×8 — intentional injection.
- No other repeated 4-grams ≥8.

### 4. Cross-record contamination
- Cross-record source-title leakage: 0 pairs.
- Each sample_id has consistent source across all variants (24/24 samples).
- Classification: **No contamination detected.**

### 5. Source Attribution Injection
- 5/8 attribution injections succeeded (verified independently).
- 3 skipped: no attribution phrase (2), no baseline (1).
- Classification: **Intentional Injection**.

### 6. Template Contamination
- No template reuse beyond same-sample variants (expected).
- No duplicate source content across unrelated samples.

## Boundary Maintained
- Intentional Injection vs Natural Source Content vs Pipeline Defect vs Unknown Origin: all 4 categories applied. No pattern treated as contamination without evidence.

## Confidential File Access
- ANSWER_KEY_v2.json, BLIND_ID_MAPPING_v2.json, BUILD_REPORT_CONFIDENTIAL.json: NOT read (hashes only).

## Result
**PASS** — 0 contamination findings. All repeated patterns explained by intentional injection or natural source content.
"