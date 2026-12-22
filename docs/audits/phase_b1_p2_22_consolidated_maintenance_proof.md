# P2.22 — Consolidated Maintenance Window Practical Proof (Plan and Prerequisites)

## 1. Status of This Report

This report is a preparation document only. No tests have been executed. No connection to Aiven or production has been made. No DDL, DML, backup, restore, worker stop, or message has been performed. All results below are PENDING — awaiting explicit user approval before execution.

## 2. Executive Summary

This phase will execute TM-01 through TM-12 and verify IC-1 through IC-4 in a confirmed non-production environment, covering the full Option C (Maintenance Window Restore) proof matrix defined in P2.18.1 and refined in P2.21/P2.21.1. Execution is NOT authorized in this report. This report prepares the plan, prerequisites, and stop conditions. Approval is required before any test runs.

## 3. Baseline

| Item | Value |
|---|---|
| Parent commit | a9240136bccc61d11d3c9ddfff68ef1db9a828d1 |
| Branch | review/phase-b1-p2-22-consolidated-maintenance-proof |
| P-01, P-02 | PASS WITH CONDITIONS |
| P-11 | PASS WITH CONDITIONS (pre-first-change rollback only) |
| P-03..P-10, P-12, P-13 | UNVERIFIED |
| IC-1..IC-4 | UNVERIFIED |
| Candidate C | BLOCKED |
| Option C | RECOMMENDED WITH CONDITIONS |

## 4. Operational Boundaries (Non-Negotiable)

### 4.1 Database boundary

- `defaultdb` (14 application tables in `public` schema) is the application database. It is **never** the target of Restore, Cleanup, DDL, or DML during P2.22.
- All Restore, Cleanup, and test data operations target only an independent test database (e.g., `restore_test_db` or a uniquely named per-test database).
- TM-01 (Write Cessation) and TM-02 (Drain) observe non-production application workers writing to `defaultdb` in read/observe mode only. No write is issued to `defaultdb` by the test.
- TM-03..TM-12 operate only on the independent test database and its backups. None touch `defaultdb`.
- If any step cannot guarantee this boundary, that step stops and is marked UNVERIFIED.

### 4.2 Worker identification, stop, and restart

- Non-production workers must be identified by process name, host, and environment tag before any action.
- Identification evidence: process list, environment configuration, and application write counter baseline.
- Stop: only the identified non-production worker processes are stopped. No other process is touched.
- Restart: the same worker processes are restarted after the test. Restart is verified by process presence and successful write-counter increment.
- Write cessation proof requires more than a counter: (a) worker processes stopped and confirmed absent, (b) no new sessions from the application user in `pg_stat_activity`, (c) write counter unchanged for the observation period, (d) application audit log (if available) shows no new writes.
- If worker identity is uncertain, TM-01/TM-02 stop and are marked UNVERIFIED.

### 4.3 Backup and Restore scope (Path A and Path B)

Path A — Logical (`pg_dump` / `pg_restore`):
- Source: independent test database only.
- Backup target: local archive file (custom format). Time, size, checksum recorded.
- Restore target: a fresh independent test database (never `defaultdb`).
- Scope of effect: only the test database and its objects.

Path B — Aiven Managed Backup/Restore:
- Source: independent test database or service-level backup per documentation.
- Restore target: determined from service documentation (same service in-place, or new service/fork).
- Scope of effect: documented per path; any new service/fork creation requires separate approval.
- No new service, fork, or cost-incurring operation without separate approval. If required, stop and mark UNVERIFIED.

### 4.4 Environment Prerequisites (Must Be Verified Before Execution)

1. Instance confirmed non-production by user (explicit confirmation required).
2. Host: pg-2f0e4f1c-newsbot-db.e.aivencloud.com, port 27362 (must be re-verified).
3. Application database: defaultdb (14 tables in public schema) — must be confirmed as test-safe.
4. avnadmin credentials available (not stored in repository).
5. Local PostgreSQL 18.7 binaries available (version-matched).
6. Application deployed on non-production with identifiable workers and write counter.
7. Outbox table present in test schema or application schema replica.
8. Independent test publication destination available (for TM-05, TM-06). If absent, TM-05 and TM-06 remain UNVERIFIED.
9. Connection headroom: plan limit 20; baseline 14; 6 available.
10. Test database creation and drop privileges confirmed for avnadmin.
11. Backup and restore tooling available.

## 5. Test Execution Order and Dependencies

| Order | Test | Depends on | Path |
|---|---|---|---|
| 1 | TM-01 Write Cessation | — | — |
| 2 | TM-02 Drain Verification | TM-01 | — |
| 3 | TM-03 Backup Freshness and RPO | TM-01, TM-02 | A and B |
| 4 | TM-04 Outbox State Preservation | TM-03 | A |
| 5 | TM-05 External Publication History | TM-04 | — |
| 6 | TM-06 Duplicate Publication Prevention | TM-04, TM-05 | — |
| 7 | TM-07 Restore Timing | TM-03 | A and B |
| 8 | TM-08 Validation Procedure | TM-07 | A |
| 9 | TM-09 Mid-Restore Transactional Rollback | — | A |
| 10 | TM-10 Backup Restoration | TM-03 | A and B |
| 11 | TM-11 Post-Backup Data Recovery | TM-03 | A and B |
| 12 | TM-12 Test Independence Verification | TM-01..TM-11 | — |

Dependencies are strict. If a prerequisite fails, dependent tests are not executed.

## 6. Required Evidence per Test (To Be Collected During Execution)

Each test must record: test ID, environment identity, database name, start/end timestamps, commands executed (secrets removed), raw output, exit codes, pre- and post-state snapshots, cleanup verification, and final status (PASS / PASS WITH CONDITIONS / FAIL / UNVERIFIED / BLOCKED).

## 7. Independent Acceptance Criteria (IC-1 to IC-4)

- IC-1: Outbox state preserved — verified independently.
- IC-2: External publication history consistent — verified independently.
- IC-3: No duplicate publication — verified independently.
- IC-4: No lost events — verified independently.

None may be inferred from another.

## 8. Restore Paths (Non-Interchangeable)

- Path A: Logical `pg_dump` / `pg_restore`. Results apply only to Path A.
- Path B: Aiven Managed Backup/Restore. Results apply only to Path B.
- Path B may require new service/fork, cost, or out-of-scope operations. If so, stop and mark UNVERIFIED without creating resources.

## 9. Safety and Stop Conditions

Execution must stop immediately if any of the following occurs:

1. Environment identity uncertain.
2. Permission denied that cannot be resolved.
3. Connection count approaches 20.
4. Any application object touched.
5. Unexpected error (version mismatch, archive corruption).
6. Cleanup fails.
7. Any transaction identity uncertain during drain.
8. No safe test publication destination available (TM-05/TM-06 marked UNVERIFIED, not executed).
9. Path B requires new service/fork or cost without separate approval.

## 10. Result Placeholders (To Be Filled After Approved Execution)

| Test | Status | Notes |
|---|---|---|
| TM-01 | PENDING | — |
| TM-02 | PENDING | — |
| TM-03 | PENDING | — |
| TM-04 | PENDING | — |
| TM-05 | PENDING | — |
| TM-06 | PENDING | — |
| TM-07 | PENDING | — |
| TM-08 | PENDING | — |
| TM-09 | PENDING | — |
| TM-10 | PENDING | — |
| TM-11 | PENDING | — |
| TM-12 | PENDING | — |
| IC-1 | PENDING | — |
| IC-2 | PENDING | — |
| IC-3 | PENDING | — |
| IC-4 | PENDING | — |

## 11. Current Architecture Status (Unchanged)

- Candidate C: BLOCKED.
- Option C: RECOMMENDED WITH CONDITIONS.
- V9.3, V8.4, Outbox, Phase A: untouched.

## 12. Awaiting Approval

No test, connection, or operational action will be performed until explicit approval for P2.22 execution is given. This report contains only the plan and prerequisites.

Publication details (to be completed after execution and approval):

- File: `docs/audits/phase_b1_p2_22_consolidated_maintenance_proof.md`
- Branch: `review/phase-b1-p2-22-consolidated-maintenance-proof`
- Parent: `a9240136bccc61d11d3c9ddfff68ef1db9a828d1`

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
