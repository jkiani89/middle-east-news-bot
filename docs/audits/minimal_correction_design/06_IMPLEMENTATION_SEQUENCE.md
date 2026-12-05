# 06_IMPLEMENTATION_SEQUENCE

Scope: design only. No code changes. Priorities: P1 semantic translation/headline accuracy; P2 number checker correctness; P3 proper-name/Arabic-residue handling; P4 primary-model validation.

## P1 — Semantic translation and headline accuracy (first)

### Change 1: Prompt rule for «مصادر الهجمات»
- Files likely: `app/ai/summarizer.py` (`EDITORIAL_SYSTEM_PROMPT` rule 12.2).
- Functions: prompt text only.
- Behavior changed: model guidance for this phrase.
- Behavior preserved: all other translation rules; no code logic.
- Dependencies: none.
- Tests required: T-TR-01.
- Rollback: revert prompt text.
- Risk: low.
- Confidence: CONFIRMED evidence; LIKELY benefit.

### Change 2: Prompt rule for genre/attribution preservation
- Files likely: `app/ai/summarizer.py` (rules 3, 12, 12.1).
- Behavior changed: headline genre preservation.
- Behavior preserved: neutrality, attribution.
- Dependencies: Change 1 can be independent.
- Tests required: T-TR-02, T-TR-04.
- Rollback: revert prompt text.
- Risk: medium (headline length).
- Confidence: LIKELY.

### Change 3: Prompt rule for proper-name handling
- Files likely: `app/ai/summarizer.py` (rule 12.2).
- Behavior changed: org names with known Persian equivalents.
- Behavior preserved: proper nouns may remain transliterated; negative controls.
- Dependencies: none.
- Tests required: T-TR-03, T-PN-01..05.
- Rollback: revert prompt text.
- Risk: medium.
- Confidence: LIKELY.

### Change 4: Prompt rule for numeric precision
- Files likely: `app/ai/summarizer.py` (rule 12.1).
- Behavior changed: precision guidance.
- Behavior preserved: approximations allowed.
- Dependencies: none.
- Tests required: T-NUM-05, T-TR numeric cases.
- Rollback: revert prompt text.
- Risk: low.
- Confidence: LIKELY.

## P2 — Number checker correctness

### Change 5: Document aggregate scope and truncation contract
- Files likely: `app/ai/number_check.py` (docstrings), `docs/` (not reference docs).
- Behavior changed: none (documentation).
- Behavior preserved: all existing behavior.
- Dependencies: none.
- Tests required: existing suite.
- Rollback: revert docs.
- Risk: none.
- Confidence: CONFIRMED.

### Change 6: Add tolerance test and clarify 12984
- Files likely: `tests/test_number_check.py` (new test only).
- Behavior changed: none until code change approved.
- Dependencies: Change 5.
- Tests required: T-NUM-05.
- Rollback: remove test.
- Risk: low.
- Confidence: LIKELY.

### Change 7: Optional field-specific diagnostic metadata
- Files likely: `app/ai/number_check.py`, `app/processors/pipeline.py`.
- Behavior changed: add metadata only, no blocking change.
- Behavior preserved: blocking/status unchanged.
- Dependencies: Change 5.
- Tests required: existing + new.
- Rollback: revert.
- Risk: medium.
- Confidence: LIKELY.

## P3 — Proper-name and Arabic-residue handling

### Change 8: Expand allowlist via human-approved entries
- Files likely: `app/ai/persian_lint.py` (`ARABIC_ALLOWED_TOKENS`), `app/editorial/glossary.py` (canonicalization).
- Behavior changed: fewer false positives for approved names.
- Behavior preserved: blocking threshold unchanged; mode remains log.
- Dependencies: human approval of canonical forms.
- Tests required: T-PN-01..05, T-GUARD-01..04.
- Rollback: revert allowlist.
- Risk: medium (could hide real residue if over-expanded).
- Confidence: LIKELY.

### Change 9: Field-specific guard scoring (diagnostic first)
- Files likely: `app/ai/persian_lint.py`, `app/ai/summarizer.py`.
- Behavior changed: report per-field scores; no blocking change.
- Behavior preserved: global mode remains log.
- Dependencies: Change 8.
- Tests required: T-GUARD-03.
- Rollback: revert.
- Risk: medium.
- Confidence: LIKELY.

## P4 — Primary-model validation

### Change 10: Establish baseline metrics
- No code changes; measurement task.
- Dependencies: access to production data or representative sample.
- Tests: none.
- Confidence: UNKNOWN until data available.

## Ordering constraints

- P1 before P2/P3 (prompt changes are smallest and most targeted).
- P2 documentation before P2 code changes.
- P3 allowlist expansion only after human approval of canonical forms.
- P4 independent but informs thresholds.

## Do not bundle

- Do not combine prompt changes with number_checker code changes.
- Do not combine allowlist expansion with blocking threshold changes.