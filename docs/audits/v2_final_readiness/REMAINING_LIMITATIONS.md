# Remaining Limitations — Dataset V2

## Category A — Fixed (none needed)
No independent fixes were required. All tooling (tests, validators, builders) passes.

## Category B — Requires Human Decision
1. **semantic_drift coverage = 0/8.** CASUALTY_PATTERNS (کشته, جان باخت, etc.) found no matches in any assigned summary. Options:
   - (a) Expand CASUALTY_PATTERNS with additional terms and rebuild (requires --execute + new build).
   - (b) Accept 0 coverage and note semantic_drift as untested in this dataset.
   - (c) Add source data with casualty-related content.
   Decision needed from experiment owner.

2. **Number-grounding false positives (4 records).** number_check flags "دو"/"صد" as not_in_source due to dual-form and scale-combination limitations. Options:
   - (a) Improve number_check.py to handle Arabic dual forms and compound scales (code change, risk to tests).
   - (b) Document as checker limitations and proceed.
   No dataset change needed either way.

3. **2 untranslated Arabic headlines** (T1-5827, T1-12252) and **2 parenthetical-gloss residues** (T1-2896, T1-10769). These are baseline translation quality observations. No dataset change; document for reviewers.

## Category C — Requires Dataset Change (blocked without rebuild)
1. **semantic_drift** would require rebuild to achieve coverage. Not attempted (protected files immutable).
2. **Baseline translation quality issues** (untranslated headlines, gloss residues) would require re-running the summarizer. Not attempted.

## Unverified Items
- Faithfulness to source (semantic equivalence): no reference translation available; LLM-only assessment not treated as proof.
- Full contradiction detection: no automated tool in scope.
- Translation quality score: no human reference.

## Out of Scope
- External API calls (none made).
- Dataset rebuild (not authorized).
- Confidential file access (not performed).
- Commit/push (not performed).
"