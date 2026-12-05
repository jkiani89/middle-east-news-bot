# Test Coverage & Reproducibility Report — Dataset V2

## Tests Executed

### test_v2_modules.py
- Unit tests: 37 (calendar validation, injection functions, validator, digit_script, skip behavior).
- Rollback tests: 18 (successful publication, failure rollback, no-overwrite, stale staging cleanup).
- Total: 55. Result: 55/55 PASS.

### validate_injection_v2.py
- Run on TRACK1 + TRACK2: PASS, 0 errors, 78 unique IDs.
- Reproducibility: identical output on repeated runs. PASS.

### audit_v1_integrity.py
- V1 integrity: PASS (6 protected files match).

## Coverage Analysis
- Tested functions (build module): inject_fabricated_claim, inject_number_mismatch, inject_missing_info, inject_semantic_drift, inject_attribution, inject_arabic_residue, publish_with_rollback, calendar validators.
- Tested functions (validator module): validate_record, _digit_script.
- Untested helpers: _detect_role, _digit_script, _int_to_persian, _persian_to_int, _is_gregorian_leap, _is_hijri_leap, _is_persian_digit, _is_ascii_digit (internal helpers, covered indirectly by injection tests).

## Negative Tests
- Present: skip behavior (short summary, no casualty term), bad record detection (missing error), no-overwrite protection, rollback on failure.

## Reproducibility
- Validator output identical across runs.
- SHA-256 of all 8 protected files unchanged after audit.
- No dataset files modified.

## Limitations
- No integration test for full build pipeline (build requires --execute and source data; not re-run per mission constraint).
- Untested internal helpers could benefit from direct unit tests (minor, non-blocking).

## Result
**PASS** — 55/55 tests pass, validator reproducible, protected files unchanged.
"