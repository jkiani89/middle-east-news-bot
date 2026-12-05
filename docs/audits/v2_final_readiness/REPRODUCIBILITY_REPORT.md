# Reproducibility Report — Dataset V2

## Protected File SHA-256 (verified unchanged)

| File | SHA-256 | Status |
|------|---------|--------|
| TRACK1_DATASET.jsonl | 11497cd359bd28928dcd74a815ad019f1eef631029433be9a84bf1d4461bec86 | UNCHANGED |
| TRACK2_DATASET.jsonl | 2adc3fe1c3fd2ca91505d2a6229f90be1a81c74a61cc8ba06f88798415fb93c9 | UNCHANGED |
| BLIND_REVIEW_PACKAGE_v2.json | a8a59c5e235aae3a9b0c43fc7ed11c41ec60340cde0af977c124c978bf0c832f | UNCHANGED |
| BUILD_REPORT.json | 9f67890808a15ad1738930b4328856161277a7bbd685f52dd164143dbed1b6af | UNCHANGED |
| audit_v1_integrity.py | 60c589354654bf6d005e07b5742e883f1d9cba301533387722f320290ffd9542 | UNCHANGED |
| validate_injection_v2.py | af92e8d6a01661c400bdacd514af7031a84a76ea4a6fbcf882f30fe5acb3f7f2 | UNCHANGED |
| build_datasets_v2.py | bb5956f589a06b9a6fb26c8c88d50720ce3995b4f63989eb0e0fc0c6fa | UNCHANGED |
| test_v2_modules.py | f85459948cca088a0febd4d40c6057f1ec27ffe78afcd9d7770a15915712abe8 | UNCHANGED |

## Confidential Files (hash only, not read)
- ANSWER_KEY_v2.json: c218dec983f425107ed3ee5b8dc9a7182d4ff8a69c4a787fc0ea6ec7e140b5dc
- BLIND_ID_MAPPING_v2.json: ac53fa9339c780d8c8a05764dda096e016fe7f6ccad05b031a205f9cba1b4fbf
- BUILD_REPORT_CONFIDENTIAL.json: 06d1c4ac75261f5910eecbe94fb1027784c8de13ad72617670d17d768c22776b

## Reproducibility Checks
- Validator (`validate_injection_v2.py`): identical output on repeated runs. PASS.
- v1 integrity (`audit_v1_integrity.py`): PASS.
- Tests (`test_v2_modules.py`): 55/55 PASS.

## No Modifications
- No dataset files modified during audit.
- No build re-run.
- No confidential files read.
- No external API calls.
- No commits or pushes.
"