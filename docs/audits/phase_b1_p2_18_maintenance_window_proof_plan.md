# P2.18 — Maintenance Window Proof Plan

## 1. Executive Summary

This phase is a read-only design and planning document. It defines the proof plan required before any maintenance window restore can be considered for implementation. No tests are executed, no environments are accessed, and no changes are made.

**Key principle:** A proof plan is not proof. Every item that has not been tested is marked UNVERIFIED. No item in this plan may be treated as a verified result until it is executed in a non-production environment and documented with raw evidence.

**Recommended architecture (from P2.17):** Option C — Maintenance Window Restore, RECOMMENDED WITH CONDITIONS.

## 2. Evidence Baseline

All findings below are derived from reports P2.1–P2.17.1. No new testing or environment access was performed.

| Phase | Key Finding Relevant to This Proof Plan |
|---|---|
| P2.9 | Crash recovery (WAL) PASS; fencing application-dependent; prepared transactions persist |
| P2.12.3 | Aiven: no superuser; role mgmt UNVERIFIED; max_prepared_transactions=0; fork-based restore documented |
| P2.12.4 | Drain not guaranteed by pg_stat_activity alone; DROP not rollback-reversible |
| P2.13 | Drain PASS WITH CONDITIONS (app cooperation); fencing PASS WITH CONDITIONS (design unimplemented) |
| P2.14 | Aiven read-only: avnadmin CREATEROLE, createrole_self_grant=inherit,set, CREATE WITH GRANT OPTION, BYPASSRLS, max_connections=20 |
| P2.15 | Aiven mutating: CREATE ROLE + SET + INHERIT PASS; SET ROLE PASS; ALTER TABLE OWNER TO PASS; Cleanup CLEAN |
| P2.16 | Candidate C final decision: BLOCKED |
| P2.17 | Option C RECOMMENDED WITH CONDITIONS; Option B viable alternative; Option A blocked |
| P2.17.1 | Backup freshness clarified; RPO UNVERIFIED; duplicate publication requires Outbox verification; Aiven direct pg_restore UNVERIFIED; 2PC and SQL transformation scoped to relevant options |

## 3. Scope and Non-Goals

### In scope
- Design of a proof plan for Option C (Maintenance Window Restore).
- Identification of every proof item, its method, acceptance criteria, and current status.
- Definition of independent acceptance criteria for Outbox preservation and duplicate publication prevention.
- Clarification of three distinct rollback types.

### Out of scope (non-goals)
- Execution of any test or proof item.
- Connection to Aiven or Production.
- DDL, migration, or application code changes.
- Approval or authorization of implementation.
- Estimation of actual restore duration (requires measurement).
- Resolution of Candidate C blockers.

### Status rule
Every proof item below is currently UNVERIFIED unless explicitly marked otherwise. A proof plan is not proof. No item may be treated as verified until executed in a non-production environment with raw evidence documented.

## 4. Proof Plan Structure

Each proof item follows this structure:

| Field | Description |
|---|---|
| ID | Unique identifier (P-XX) |
| What to prove | The specific capability or condition |
| Method | How it would be tested (design only, not executed) |
| Acceptance criteria | Measurable condition for success |
| Current status | UNVERIFIED (default) or other status with evidence reference |
| Risk if not proven | Operational impact if this item fails |

## 5. Proof Items

### P-01 — Aiven Direct Restore Feasibility

| Field | Detail |
|---|---|
| What to prove | Whether `pg_restore` can execute directly into an existing database on the Aiven instance |
| Method | On a non-production Aiven instance: attempt `pg_restore` into an existing database; document required privileges, connection limits, and any errors |
| Acceptance criteria | `pg_restore` completes without permission errors; restored objects are owned by the restoring user; connection count stays within plan limits |
| Current status | UNVERIFIED |
| Risk if not proven | If direct restore is not possible, Option C cannot use in-place restore; must fall back to Managed Restore/Fork (Option B) or a different approach |

Note: Aiven Managed Restore/Fork (service-level) is a separate capability from direct `pg_restore`. Managed Restore/Fork is documented by Aiven. Direct `pg_restore` into an existing database requires `CREATE` privilege on the target database/schema, sufficient connection slots, and compatible ownership. These are UNVERIFIED.

### P-02 — Required Permissions for Restore

| Field | Detail |
|---|---|
| What to prove | Which privileges are needed and available for restore on Aiven |
| Method | Review Aiven documentation and test on non-production instance: check `CREATE` on database, `CREATE` on schema, `USAGE` on schema, role membership |
| Acceptance criteria | Documented list of required privileges; confirmation that avnadmin has them (or identification of missing ones) |
| Current status | UNVERIFIED |
| Risk if not proven | Restore may fail mid-operation due to missing privileges, causing partial restore and extended downtime |

### P-03 — Complete Write Cessation (Application-Level)

| Field | Detail |
|---|---|
| What to prove | All application write paths can be stopped reliably |
| Method | On non-production: stop all worker processes; verify no new writes occur by checking application write counter or audit log |
| Acceptance criteria | Zero new writes for a defined observation period (e.g., 60 seconds) after worker stop; application write counter unchanged |
| Current status | UNVERIFIED |
| Risk if not proven | If writes continue during restore, data loss or inconsistency occurs |

### P-04 — Drain Verification (Multi-Criteria)

| Field | Detail |
|---|---|
| What to prove | All database sessions and prepared transactions belonging to the restore operation are cleared before restore |
| Method | On non-production: after stopping workers, terminate only identified application sessions belonging to the restore operation (`pg_terminate_backend`), then verify: (a) `pg_stat_activity` shows no active/idle-in-transaction sessions for the application user within the scope of the restore operation, (b) `pg_prepared_xacts` is empty for transactions belonging to the restore operation, (c) application write counter unchanged |
| Acceptance criteria | All three criteria met simultaneously within the scoped operation; no active application sessions in scope; no prepared transactions in scope; write counter stable |
| Current status | UNVERIFIED (design exists from P2.13; not end-to-end tested) |
| Risk if not proven | If sessions remain, restore may block on locks or cause inconsistent state |

Note: `pg_prepared_xacts` must be empty only for transactions belonging to the restore operation, not globally. Administrative sessions, monitoring connections, and unrelated services must not be terminated. `pg_terminate_backend` must be used only on identified, authorized sessions in the test environment. The absence of active sessions alone does not prove complete drain; application-level write cessation and write counter stability are also required.

### P-05 — Backup Freshness and Restore-Point Timing

| Field | Detail |
|---|---|
| What to prove | The restore-point backup captures the correct state and the RPO is acceptable |
| Method | On non-production: execute the full sequence (stop writes → drain → take backup → restore → validate); measure time between backup point and service reopen; document RPO |
| Acceptance criteria | Backup taken after drain; RPO measured and documented; RPO deemed acceptable for the use case |
| Current status | UNVERIFIED (RPO explicitly UNVERIFIED per P2.17.1) |
| Risk if not proven | If RPO is unacceptable (too much data loss), the maintenance window approach may not be viable |

Note: The restore-point backup must be distinguished from any precautionary pre-operation backup. The sequence is: stop writes → drain → take restore-point backup → restore → validate → reopen. Data written after the restore-point backup is lost unless separately captured.

### P-06 — Outbox State Preservation

| Field | Detail |
|---|---|
| What to prove | Outbox state (pending events, published events, retry state, deduplication keys) is preserved by the restore |
| Method | On non-production: before restore, record Outbox state (row counts, event IDs, statuses); after restore, compare; verify no events are lost or duplicated |
| Acceptance criteria | Outbox state after restore matches the restore-point backup exactly; no pending events lost; no published events reverted to pending |
| Current status | UNVERIFIED |
| Risk if not proven | If Outbox state is lost or reverted, events may be re-published (duplicate publication) or lost (data loss) |

This is an independent acceptance criterion. It must not be inferred from worker stoppage alone.

### P-07 — External Publication History Consistency

| Field | Detail |
|---|---|
| What to prove | External publication history (what has already been published to downstream consumers) is consistent with the restored Outbox state |
| Method | On non-production: compare restored Outbox published-event records against external publication logs (e.g., Telegram message IDs, RSS feed entries); verify no mismatch |
| Acceptance criteria | Every event marked "published" in the restored Outbox has a corresponding external publication record; no published event is missing from the external record |
| Current status | UNVERIFIED |
| Risk if not proven | If mismatch exists, downstream consumers may receive duplicate messages or miss messages |

This is an independent acceptance criterion. It must not be inferred from Outbox state alone.

### P-08 — Duplicate Publication Prevention

| Field | Detail |
|---|---|
| What to prove | No duplicate publication occurs after restore |
| Method | On non-production: after restore and reopen, monitor for duplicate publications by comparing Outbox event IDs against external publication logs for a defined observation period |
| Acceptance criteria | Zero duplicate publications detected during the observation period; all published events match exactly once |
| Current status | UNVERIFIED |
| Risk if not proven | Duplicate publication damages trust and may cause downstream processing errors |

Note: Stopping workers alone does not guarantee no duplicate publication. Outbox state preservation (P-06) and external publication history consistency (P-07) are prerequisites.

### P-09 — Restore Timing Measurement

| Field | Detail |
|---|---|
| What to prove | How long restore takes on a representative dataset |
| Method | On non-production: execute `pg_restore` on a dataset representative of production size; measure elapsed time; document |
| Acceptance criteria | Restore duration measured and documented; maintenance window can accommodate it with margin |
| Current status | UNVERIFIED |
| Risk if not proven | If restore takes longer than estimated, the maintenance window is insufficient, causing extended downtime |

### P-10 — Validation Procedure

| Field | Detail |
|---|---|
| What to prove | Restored data is correct and complete |
| Method | On non-production: after restore, run validation queries (row counts, checksums, referential integrity, sample data comparison) |
| Acceptance criteria | All validation queries pass; row counts match restore-point backup; no integrity violations |
| Current status | UNVERIFIED |
| Risk if not proven | If validation is insufficient, corrupt or incomplete data may be served after reopen |

### P-11 — Rollback: Transaction-Level

| Field | Detail |
|---|---|
| What to prove | An in-progress restore transaction can be rolled back if it fails before commit |
| Method | On non-production: use `pg_restore --single-transaction` to wrap restore in one transaction; create a comparable initial state; execute the test restore; introduce a controlled failure; verify complete state rollback by comparing before and after states |
| Acceptance criteria | Transaction rollback succeeds; database state returns to pre-restore condition; no partial changes remain |
| Current status | UNVERIFIED (PostgreSQL transactional DDL supports this in principle, but not tested in this context) |
| Risk if not proven | If transaction rollback fails, partial restore state may persist, requiring backup restoration |

Note: PostgreSQL transactional DDL alone does not prove that all `pg_restore` operations can be rolled back uniformly. `pg_restore --single-transaction` is the testable method. Limitations of `--single-transaction`: (a) incompatibility with parallel jobs (`-j`); (b) commands or operations that execute outside a transaction may not be rolled back; (c) result depends on the archive type and the commands contained in it. The test must include: creating a comparable initial state, executing the test restore, introducing a controlled failure, and verifying complete state rollback.

### P-12 — Rollback: Backup Restoration

| Field | Detail |
|---|---|
| What to prove | If restore fails or validation fails, the previous state can be restored from backup |
| Method | On non-production: distinguish two backup types — (1) Pre-operation Safety Backup (precautionary, taken before starting the operation) and (2) Restore-point Backup (final, taken after write cessation and drain). Test four scenarios: (a) restore fails before completion — rollback point is the Restore-point Backup; (b) validation fails after restore — rollback point is the Pre-operation Safety Backup; (c) need to revert to Pre-operation Safety Backup — restore from that backup; (d) need to recover data created after Restore-point Backup — WAL/PITR or manual reconciliation may be required |
| Acceptance criteria | For each scenario: rollback point identified; data loss quantified (what may be lost); WAL/PITR or manual recovery requirement documented; rollback success verified with evidence |
| Current status | UNVERIFIED |
| Risk if not proven | If backup restoration fails, the system may be in an unrecoverable state, requiring extended recovery |

Note: For each scenario, the following must be specified: (1) what the rollback point is, (2) what data may be lost, (3) whether WAL/PITR or manual recovery is required, (4) what evidence is needed to confirm rollback success. No Aiven capability or PITR availability should be assumed without evidence. All items remain UNVERIFIED.

### P-13 — Rollback: Post-Backup Data Recovery

| Field | Detail |
|---|---|
| What to prove | Data written after the restore-point backup can be recovered if restore fails |
| Method | On non-production: simulate scenario where writes occur after backup point; verify whether those writes can be recovered (via WAL replay, PITR, or manual reconciliation) |
| Acceptance criteria | Post-backup writes are either recoverable (documented method) or explicitly acknowledged as lost (RPO documented) |
| Current status | UNVERIFIED |
| Risk if not proven | If post-backup data is silently lost, the RPO is worse than documented |

### Rollback Type Summary

Two backup types must be distinguished:
- **Pre-operation Safety Backup:** precautionary backup taken before starting the operation.
- **Restore-point Backup:** final backup taken after write cessation and drain (the restore source).

| Rollback Type | When It Applies | Method | Data Loss Risk |
|---|---|---|---|
| Transaction rollback | Restore fails before commit | PostgreSQL transactional DDL rollback (`pg_restore --single-transaction`) | None (transaction never committed) |
| Backup restoration (pre-operation) | Restore or validation fails after commit; need to revert to pre-operation state | Restore from Pre-operation Safety Backup | RPO gap (writes between pre-operation backup and failure) |
| Backup restoration (restore-point) | Restore fails before completion; need to retry from restore point | Restore from Restore-point Backup | RPO gap (writes after restore point) |
| Post-backup data recovery | Need to recover writes after Restore-point Backup | WAL replay, PITR, or manual reconciliation | Depends on method availability; may be total loss; UNVERIFIED whether available on Aiven |

These rollback types are distinct and must not be confused. Transaction rollback is the fastest and safest but only works before commit. Backup restoration requires a valid backup and extends downtime. Post-backup data recovery depends on WAL availability and may not be possible. WAL/PITR availability on Aiven is UNVERIFIED and must not be assumed.

## 6. Outbox and Duplicate Publication — Independent Acceptance Criteria

The following are independent acceptance criteria. None may be inferred from another. Each must be verified separately.

| Criterion | Description | Independent? |
|---|---|---|
| IC-1: Outbox state preserved | Outbox rows (pending, published, retry, dedup) match restore-point backup exactly | Yes — must be verified independently |
| IC-2: External publication history consistent | Every published event in restored Outbox has a corresponding external publication record | Yes — must be verified independently |
| IC-3: No duplicate publication | Zero duplicate publications detected after reopen during observation period | Yes — must be verified independently |
| IC-4: No lost events | No pending events from before restore point are missing after restore | Yes — must be verified independently |

**Rule:** Passing IC-1 does not imply IC-2, IC-3, or IC-4. Each must be independently verified with raw evidence.

## 7. Aiven Direct Restore Feasibility — Detailed Assessment

### What is known (from P2.14, P2.15)
- avnadmin has CREATEROLE, CREATEDB, BYPASSRLS.
- avnadmin is a member of pg_database_owner.
- max_connections = 20 (small plan).
- max_prepared_transactions = 0 (2PC disabled by default).
- Aiven documents Managed Restore/Fork (service-level, creates new service).

### What is UNVERIFIED
- Whether `pg_restore` can execute directly into an existing database on this Aiven instance.
- Required privileges for direct restore (CREATE on database, CREATE on schema, USAGE).
- Whether connection limits (20) are sufficient for restore operations.
- Whether ownership of restored objects will be compatible with the application user.
- Whether Aiven imposes additional restrictions on restore operations (e.g., no superuser, no file system access).

### Design requirement
Before Option C can be implemented, P-01 (Aiven Direct Restore Feasibility) and P-02 (Required Permissions) must be executed and documented with raw evidence. Until then, direct restore on Aiven is UNVERIFIED.

## 8. Drain Proof Plan — Detailed

### Drain sequence (design only, not executed)

1. **Application write cessation:** Stop all worker processes. Verify no new writes via application write counter.
2. **Session termination:** Terminate only identified application sessions belonging to the restore operation using `pg_terminate_backend`. Administrative sessions, monitoring connections, and unrelated services must not be terminated.
3. **Prepared transaction check:** Verify `pg_prepared_xacts` is empty for transactions belonging to the restore operation (not globally).
4. **Multi-criteria verification:** Confirm all three criteria (no active application sessions in scope, no prepared transactions in scope, stable write counter) simultaneously. The absence of active sessions alone does not prove complete drain.
5. **Drain complete:** Only after all criteria are met.

### What is UNVERIFIED
- Whether all application write paths can be stopped (P-03).
- Whether session termination works without errors on Aiven (P-04).
- Whether multi-criteria verification is reliable in practice (P-04).
- Whether drain can be completed within an acceptable time window (no evidence).

### Design requirement
P-03 and P-04 must be executed on a non-production instance before Option C can be considered implementable.

## 9. Restore Timing and Validation Plan — Detailed

### Restore sequence (design only, not executed)

1. **Drain complete** (P-03, P-04 verified).
2. **Take restore-point backup** (P-05).
3. **Execute restore** (`pg_restore` or equivalent; P-01, P-02 verified).
4. **Measure restore duration** (P-09).
5. **Run validation queries** (P-10: row counts, checksums, integrity).
6. **Verify Outbox state** (P-06).
7. **Verify external publication history** (P-07).
8. **Reopen service** (re-enable connections, restart workers).
9. **Monitor for duplicates** (P-08, observation period).

### What is UNVERIFIED
- Restore duration (P-09).
- Validation procedure effectiveness (P-10).
- Whether the full sequence can be completed within a maintenance window (no evidence).

## 10. Acceptance Criteria Summary

| ID | Criterion | Status | Independent? |
|---|---|---|---|
| P-01 | Aiven direct restore feasible | UNVERIFIED | No |
| P-02 | Required permissions documented | UNVERIFIED | No |
| P-03 | Complete write cessation | UNVERIFIED | No |
| P-04 | Drain verification (multi-criteria) | UNVERIFIED | No |
| P-05 | Backup freshness and RPO | UNVERIFIED | No |
| P-06 | Outbox state preserved | UNVERIFIED | Yes (IC-1) |
| P-07 | External publication history consistent | UNVERIFIED | Yes (IC-2) |
| P-08 | No duplicate publication | UNVERIFIED | Yes (IC-3) |
| P-09 | Restore timing measured | UNVERIFIED | No |
| P-10 | Validation procedure effective | UNVERIFIED | No |
| P-11 | Transaction rollback works | UNVERIFIED | No |
| P-12 | Backup restoration works | UNVERIFIED | No |
| P-13 | Post-backup data recovery | UNVERIFIED | No |

**Rule:** All items are UNVERIFIED. No item may be treated as verified until executed with raw evidence. The four independent criteria (IC-1 through IC-4) must each be verified separately.

## 11. Minimum Proof Required Before Implementation

Before Option C can be considered for implementation, the following must be proven on a non-production instance:

1. **P-01 + P-02:** Aiven direct restore is feasible and permissions are sufficient.
2. **P-03 + P-04:** Drain can be completed reliably.
3. **P-05:** RPO is measured and acceptable.
4. **P-06 + P-07 + P-08:** Outbox preservation and duplicate publication prevention are verified (independent criteria).
5. **P-09 + P-10:** Restore timing and validation are proven.
6. **P-11 + P-12 + P-13:** All three rollback types are understood and at least transaction rollback and backup restoration are tested.

Until all of these are proven, Option C remains RECOMMENDED WITH CONDITIONS and is not approved for implementation.

## 12. Explicit Non-Goals

This phase does not:
- Execute any test or proof item.
- Connect to Aiven or Production.
- Change any application code, schema, role, or setting.
- Approve or authorize implementation.
- Provide a downtime estimate.
- Resolve Candidate C blockers.
- Modify V9.3, V8.4, Outbox, or Phase A.

## 13. Publication

Only `docs/audits/phase_b1_p2_18_maintenance_window_proof_plan.md` is committed on branch `review/phase-b1-p2-18-maintenance-window-proof-plan`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
