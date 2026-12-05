# Phase 10 — Remaining Limitations

## Resolved in Phase 10
1. **Number checker false positives (4 cases)** — RESOLVED. Fixes applied to `app/ai/number_check.py`:
   - Added "بنايتين"/"بنايتان" to Arabic dual nouns.
   - Added bilateral phrase consumption ("دو طرف", "هر دو", "دو جانبه").
   - Added word+scale combination ("صد هزار" → 100000).
   - All 4 now non-blocking. 3 regression tests added. 118 tests pass.

## Still Open (Category B — Human Decision Required)

### 1. semantic_drift = 0/8 (Coverage Limitation)
- **Status:** Documented. Injector verified functional on samples with casualty terms (sample 2946 → success).
- **Root cause:** Round-robin assignment placed semantic_drift on 8 samples that lack casualty terms. Source data has zero casualty terms overall; only 2/24 summaries contain any.
- **Options:** (a) Rebuild with casualty-containing samples assigned to semantic_drift, (b) Accept 0 coverage, (c) Expand source data.
- **No action taken.** Awaiting experiment owner decision.

### 2. Untranslated Arabic Headlines (2 records)
- **Records:** T1-5827 (clean + perturbed), T1-12252 (clean + perturbed).
- **Nature:** Headlines retained in Arabic; not translated to Persian.
- **Impact:** Cosmetic. Does not affect injection integrity or ground truth. Reviewers may flag.
- **Action:** No data change. Documented for final scientific report.

### 3. Parenthetical-Gloss Residues (2 records)
- **Records:** T1-2896 (ampton السجون (سازمان زندان‌های اسرائیل)), T1-10769 (وزیر شؤون المحاربين القدامى (وزیر امور کهنه‌سربازان)).
- **Nature:** Arabic proper nouns/titles with Persian parenthetical glosses retained in output.
- **Impact:** Mixed-language text. Glosses are informative, not erroneous. Does not affect semantic content.
- **Action:** No data change. Documented for final scientific report.

## Unverified Items
- Faithfulness to source (semantic equivalence): no reference translation available.
- Full contradiction detection: no automated tool in scope.
- Translation quality score: no human reference.
- Blind IDs for the 4 baseline-quality records: withheld per blinding protocol (confidential mapping not accessed).

## Out of Scope (Unchanged)
- No dataset regeneration.
- No external API calls.
- No confidential file access (hashes only).
- No commits or pushes.

## Final Limitation Count
- Resolved: 1 (number checker).
- Open (Category B): 3 (semantic_drift coverage, 2 untranslated headlines, 2 gloss residues).
- Unverified: 4 (faithfulness, contradiction, quality score, blind ID mapping).
- Blockers: 0.
"