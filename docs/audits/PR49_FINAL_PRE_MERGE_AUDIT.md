# PR #49 Final Pre-Merge Audit

Read-only audit. No code, tests, commits, pushes, merges, or deploys were performed.

## 1. PR and Git Status

- Repository: jkiani89/middle-east-news-bot
- PR: https://github.com/jkiani89/middle-east-news-bot/pull/49
- Base: main
- Base SHA: 15d29ef63a2c27ea82d9d9b17e22a81afbf3e9c4
- Head: audit/evidence-telegraph-ledger
- Head SHA: 1c2700c1033bcd437b3b015b7ca68aeb11b2eeb1
- State: open
- Draft: false
- Mergeable: false
- Mergeable state: dirty
- Commits: 32
- Changed files: 50
- Additions: 13748
- Deletions: 198

## 2. Mergeability

The branch is NOT mergeable as-is. A merge conflict exists in:
- .github/workflows/validate-telegraph-readback.yml

The conflict is about APPROVED_VALIDATION_SHA and an `if-no-files-found` value (`warning` vs `warn`). This must be resolved before merge.

## 3. CI and Tests

- GitHub check runs for head commit: 0 (none have run).
- No CI evidence exists for this PR.
- Local evidence (previous runs): 1721 passed, 97 skipped, 12 warnings, excluding test_publication_ledger_admin.py.
- test_publication_ledger_admin.py requires a local PostgreSQL on 127.0.0.1:5432 and was not run.
- Last targeted suites passed: queue_drain_predicate 22, slot_bulletin 18, daily_report 15, scheduler_contracts 16, telegraph_report 40, audit_live_parts_mocked 17.

## 4. Queue Drain

Verified in app/reports/queue_drain.py:
- evaluate_queue_drain blocks only on pending_collected, pending_failed_retryable, in_flight_live, in_flight_stale.
- evaluate_queue_drain_for_session is fail-closed (returns complete=False with eval_error on exception).
- wait_for_queue_drain is bounded (default 300s max, 30s poll).
- collect_queue_drain_inputs collects counts from the database.
- No report_included or report_inclusion_verified references remain in app code.
- Queue drain proves queue state only.

Metadata in app/scheduler/jobs.py and app/reports/daily_report.py:
- queue_drain_complete and queue_drain_reason are recorded.
- Parked recoverable/terminal counts are recorded.
- No eligible_omitted or report_inclusion_verified metadata is recorded.

Formatters in app/reports/telegraph_report.py:
- format_admin_report and format_public_channel_report mark incomplete when queue_drain_complete is False.
- No unverified-inclusion warning remains (queue state only).

Legacy path in app/reports/daily_report.py:
- generate_and_save_daily_report re-fetches report items after the drain wait.

Limitations:
- Fencing uses a captured claimed_at token checked before Telegraph, before Telegram, and before mark_slot_published. This reduces but does not eliminate the TOCTOU race (documented).
- force=True skips claim and fencing entirely.
- Queue drain does not prove that every eligible article is in the final report.

## 5. Publication Safety

- A migration adds the publication_operations table (alembic/versions/e3f4a5b6c7d8_add_publication_operations.py). This is a schema change requiring review and approval.
- Publication ledger code and tests are included.
- No changes to app/config adoption or readback flags were found in the diff.
- Content hash V1/V2 and readback modules are present; compatibility was not independently executed in this audit.

## 6. Operational Protection

- Gate: CLOSED (no change found).
- Adoption: OFF (no change found).
- Readback flag: False (no change found).
- No production writes, Telegram sends, or Telegraph writes were performed by this audit.
- No new paid service was added by this audit.

## 7. Remaining Limitations

- PR is not mergeable (conflict in .github/workflows/validate-telegraph-readback.yml).
- No CI has run on the PR.
- publication_ledger_admin tests require local PostgreSQL and were not run.
- Fencing TOCTOU remains (documented, not eliminated).
- force=True bypasses claim and fencing.
- Queue drain proves queue state only, not report membership.

## 8. Final Verdict

BLOCKED

Reasons:
1. Merge conflict in .github/workflows/validate-telegraph-readback.yml.
2. No CI has run.
3. A schema migration is included and needs explicit review/approval.

Recommendation: Do not merge until the conflict is resolved, CI runs green, and the migration is reviewed and approved. Merge decision remains with the project owner.
