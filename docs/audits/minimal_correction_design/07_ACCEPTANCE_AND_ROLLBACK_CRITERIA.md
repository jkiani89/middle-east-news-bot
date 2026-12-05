# 07_ACCEPTANCE_AND_ROLLBACK_CRITERIA

Scope: design only. No invented numerical targets without evidence.

## 1. Acceptance criteria (minimum)

- No regression in three legitimate Arabic-token negative controls («الجزیره», «الاهلی», «الهلال»).
- No false acceptance of known «مصادر الهجمات» semantic error (T-TR-01).
- No unsupported genre or attribution changes (T-TR-02).
- No unexplained number mismatches in new tests (T-NUM-01..09).
- No broad suppression of genuine number errors (prohibited changes respected).
- No increase in false blocking from Arabic residue guard (mode remains log unless separately approved).
- Every new behavior covered by regression tests.
- `arabic_residue_mode` remains `log` unless separately approved.
- No change to `BLOCKING_CODES` without approval and tests.

## 2. Measurement and baseline gaps

- Baseline false-positive rate for number checker: not available → must be established before threshold changes.
- Baseline false-positive rate for Arabic residue guard: not available → must be established.
- Primary-model validation: incomplete → separate gap.
- M1–M5 scores: not recovered → cannot set targets.
- 30 false positives list: not recovered → cannot write targeted tests.

## 3. Rollback strategies

- Prompt changes: revert prompt text; PROMPT_VERSION changes automatically.
- Test additions: remove tests; no production impact.
- Allowlist expansion: revert allowlist; canonicalization entries revert.
- Diagnostic metadata: revert code; no blocking impact.
- Any config change: requires separate approval and rollback plan.

## 4. Production deployment gate

- All new tests pass.
- Blind review of sample articles.
- No increase in false blocking.
- Human approval for any mode change (log → warn/block).
- No deployment without measurement baseline.