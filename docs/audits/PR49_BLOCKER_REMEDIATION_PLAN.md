# PR #49 Blocker Remediation Plan (Read-Only)

No code, tests, migrations, commits, pushes, merges, or deploys were performed.

## Blocker 1 — Workflow Merge Conflict

File: .github/workflows/validate-telegraph-readback.yml

Evidence:
- The file does not exist at the merge base, so both main and PR head added it independently.
- Main uses APPROVED_VALIDATION_SHA e813928a718f3bc52f9d1cc31ac358b4b169d674.
- PR head uses APPROVED_VALIDATION_SHA 84f362618e22db50dbb30d9e77c83747bf679d69.
- e813 is an ancestor of 84f3; 84f3 is the later commit ("Fix probe identifier to V3 and v2 hashes in evidence").
- Main uses if-no-files-found: warning. PR head uses if-no-files-found: warn.
- GitHub upload-artifact accepts ignore, warn, error; "warning" is not a valid value.

Root cause:
- Parallel addition of the same workflow on both branches with two small divergences.

Risk level: Low.

Minimum safe remediation:
- Use PR head values: APPROVED_VALIDATION_SHA = 84f362618e22db50dbb30d9e77c83747bf679d69 and if-no-files-found = warn.
- Keep all single-run protections unchanged (concurrency group, run_attempt check, confirmation input, SHA format check, checkout verification, secret scoping).

Validation required:
- YAML lint and workflow syntax check.
- Confirm 84f3 commit exists and is reachable from main after merge.
- Confirm approved SHA matches the probe script version intended.

Remaining uncertainty:
- Whether 84f3 is the intended final probe SHA for production validation; owner must confirm.

## Blocker 2 — Schema Migration

Migration: alembic/versions/e3f4a5b6c7d8_add_publication_operations.py
- Revision: e3f4a5b6c7d8
- Parent: a8b9c0d1e2f3 (add_summary_event_id_index), present on both branches.
- Only new file added; no historical migration changed; no duplicate revisions; single head.

Evidence:
- Migration creates a new table publication_operations with indexes and check constraints.
- No existing table is altered; no data backfill.
- Downgrade drops the table and indexes.

Risk level: Medium (schema change, but additive and isolated).

Minimum safe remediation:
- Review migration SQL and constraints.
- Run alembic upgrade head on a disposable test database.
- Run downgrade and re-upgrade to confirm reversibility.
- Run test_publication_operations_migration.py and related tests.

Validation required:
- Local or CI test database (PostgreSQL 18 preferred).
- alembic upgrade head
- alembic downgrade -1 then upgrade head
- Publication ledger tests.

Remaining uncertainty:
- Aiven Free PostgreSQL compatibility (storage/limits) not verified here.
- Whether the table should be created in production before adoption; owner decision.

## Blocker 3 — CI

Evidence:
- PR head commit has 0 check runs.
- ci.yml triggers on pull_request to master/main and push to master/main.
- No workflow runs with event pull_request appear in recent history.
- Actions are active for scheduled/dispatched runs.
- Likely cause: PR created via API without triggering pull_request event, or Actions permission/setting for PRs.

Risk level: Medium (no automated evidence).

Minimum safe remediation:
- Resolve the workflow conflict first (Blocker 1).
- Push a trivial commit to the PR branch or re-open the PR to trigger pull_request CI.
- Alternatively run the test suite locally against a PostgreSQL 18 test instance.
- Do not dispatch side-effecting workflows (validate-telegraph-readback) without owner approval.

Validation required:
- Green CI on lint, docs, and test jobs.
- alembic upgrade head succeeds in CI.
- All publication ledger tests pass in CI.

Remaining uncertainty:
- Exact reason CI did not trigger; cannot be confirmed from read-only API data.

## Final Verdict

READY_FOR_OWNER_REVIEW

The plan is complete. Remediation actions require explicit owner approval. No changes were made.
