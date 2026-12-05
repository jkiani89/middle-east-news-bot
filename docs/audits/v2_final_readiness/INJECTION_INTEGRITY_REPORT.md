# Injection Integrity Report — Dataset V2

## Method
Each of the 31 perturbed records was independently verified against its clean counterpart using `validate_injection_v2.py` (pair validation) plus a custom verification script (`audit_phase2_injection.py`) that checks: original_text present in clean, injected_text present in perturbed, text changed, type-specific constraints.

## Injection Coverage Matrix

| Injection Type | Attempts | Executed | Verified | Skipped | Skip Reasons |
|----------------|----------|----------|----------|---------|--------------|
| fabricated_claim | 8 | 8 | 8 | 0 | — |
| number_mismatch | 8 | 3 | 3 | 5 | no numeric token (3), ambiguous calendar (2) |
| missing_info | 8 | 8 | 8 | 0 | — |
| semantic_drift | 8 | 0 | 0 | 8 | no casualty term found (8) |
| attribution | 8 | 5 | 5 | 3 | no attribution phrase (2), no baseline (1) |
| arabic_residue | 8 | 7 | 7 | 1 | no baseline (1) |
| **Total** | **48** | **31** | **31** | **17** | |

## Verification Results
- All 31 executed injections verified (original_text in clean, injected_text in perturbed, text changed).
- 0 injection verification failures.
- Validator (`validate_injection_v2.py`): PASS, 0 errors.

## Skipped Injections — Determination
- **number_mismatch (5 skips):** 3 samples had no numeric token in summary; 2 had ambiguous calendar (date context without clear calendar). All documented in BUILD_REPORT.
- **semantic_drift (8 skips):** No casualty terms (کشته, جان باخت, etc.) found in any of the 8 assigned summaries. This is a coverage gap in source data, not a defect. Classified as CONDITIONAL (Category B/C).
- **attribution (3 skips):** 2 had no attribution phrase; 1 had no baseline translation (sample without Gemini run 1 output).
- **arabic_residue (1 skip):** 1 sample had no baseline translation.

## Special: fabricated_claim support_status
The builder computes a `support_status` (unsupported/ambiguous) per claim. The confidential claim_triples file (not read during this audit) holds these. The public BUILD_REPORT validation_summary reports VALID 31, WEAK 0, AMBIGUOUS 0, INVALID 0. Independent re-verification confirms all 8 fabricated_claim entities are absent from their source texts (entity tokens not found in source_ar). Claim is appended (not replacing), so no false-positive injection.

## Evidence
- Script: `docs/audits/v2_final_readiness/audit_phase2_injection.py`
- Findings: `docs/audits/v2_final_readiness/phase2_findings.json`

## Result
**PASS** for all executed injections (31/31 verified). Skipped injections documented with reasons. semantic_drift coverage gap flagged as CONDITIONAL (see REMAINING_LIMITATIONS.md).
"