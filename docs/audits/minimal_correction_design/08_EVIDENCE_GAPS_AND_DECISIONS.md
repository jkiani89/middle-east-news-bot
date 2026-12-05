# 08_EVIDENCE_GAPS_AND_DECISIONS

Scope: design only.

## 1. Evidence gaps (UNKNOWN)

- M1–M5 scores not found in any local file.
- Exact list of 30 false-positive number cases not recovered.
- 12515 root cause insufficient (no DS-C block, no full source body).
- DB Production inaccessible (DATABASE_URL only in GitHub Secrets); per-record prompt versions and model usage unknown.
- Workflow-injected prompt version unknown.
- Primary-model validation incomplete.
- Baseline false-positive rates for number checker and Arabic residue guard not available.
- Deferred-to-daily-report ID list not recovered.
- 5 Telegram witness message IDs not recovered.

## 2. Decisions requiring human approval

- Any change to `arabic_residue_mode` (currently log).
- Any change to `number_check_mode` (currently log).
- Any change to `BLOCKING_CODES`.
- Expansion of `ARABIC_ALLOWED_TOKENS` with new proper nouns.
- Any canonicalization entry addition.
- Any model change.
- Any deployment or publish action.

## 3. Assumptions unverified

- Aggregate number-checking scope is assumed correct; not validated against field-specific requirements.
- 12984 mismatch assumed possibly tolerance-related; exact mechanism unverified.
- 12754 A and B assumed separate causes; shared cause UNKNOWN.
- Prompt rules assumed to influence model behavior; effect size unmeasured.
- Glossary entries assumed human-approved; review status unknown.

## 4. Final rule

This phase is design only. No code, prompt, config, DB, commit, or push. If evidence is insufficient, report the gap instead of guessing.