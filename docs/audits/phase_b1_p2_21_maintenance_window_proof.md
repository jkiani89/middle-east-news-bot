# P2.21 — Comprehensive Maintenance Window Proof (Read-Only)

## 1. Executive Summary

This phase is a read-only review of the full Option C (Maintenance Window Restore) proof plan. It assesses every proof item P-01 through P-13 against the evidence gathered in P2.18.1, P2.19, P2.20, and P2.20.1. No tests are executed, no environment is accessed, and no changes are made.

**P-01 (Aiven Direct Restore Feasibility): PASS WITH CONDITIONS** — direct `pg_restore` into an existing Aiven database succeeds with `--no-owner --no-acl` (exit code 0). Ownership assignment fails without `--no-owner` because the original role does not exist on Aiven.

**P-02 (Required Permissions for Restore): PASS WITH CONDITIONS** — avnadmin has CREATE on database, CREATE on schema, and USAGE on schema. ACL restoration was not fully tested because the archive contained no explicit ACLs.

**P-03 through P-10: UNVERIFIED** — no evidence exists for write cessation, drain, backup freshness/RPO, Outbox preservation, external publication history, duplicate publication prevention, restore timing, or validation procedure.

**P-11 (Transaction Rollback): PASS WITH CONDITIONS** — pre-first-change rollback proven (controlled failure on CREATE SCHEMA, state unchanged). Mid-restore transactional rollback remains UNVERIFIED.

**P-12 (Backup Restoration): UNVERIFIED** — not tested.

**P-13 (Post-Backup Data Recovery): UNVERIFIED** — not tested.

**Independent acceptance criteria (IC-1 to IC-4):** all UNVERIFIED.

**Candidate C: BLOCKED (unchanged). Option C: RECOMMENDED WITH CONDITIONS (unchanged).**

No new evidence upgrades any UNVERIFIED item to PASS. This report publishes the read-only assessment and a practical Test Matrix for items that still lack evidence. Execution of that matrix requires explicit user approval.

## 2. Baseline and Scope

### 2.1 Source documents reviewed

| Document | Branch / Commit | Role |
|---|---|---|
| `docs/audits/phase_b1_p2_18_maintenance_window_proof_plan.md` | `review/phase-b1-p2-18-maintenance-window-proof-plan` / `53ca432` | Proof plan P-01..P-13, IC-1..IC-4, rollback types |
| `docs/audits/phase_b1_p2_19_direct_restore_preflight.md` | `review/phase-b1-p2-19-direct-restore-preflight` / `a6068af` | Preflight evidence, proposed isolated test design |
| `docs/audits/phase_b1_p2_20_direct_restore_permission_proof.md` | `review/phase-b1-p2-20-direct-restore-proof` / `9e5c49e` | Executed P-01/P-02 tests, P2.20.1 clarifications |

### 2.2 Environment baseline (from P2.19/P2.20)

| Attribute | Value |
|---|---|
| Host | pg-2f0e4f1c-newsbot-db.e.aivencloud.com |
| Port | 27362 |
| Application database | defaultdb (14 tables in public schema) |
| Test database used | restore_test_db (created and dropped in P2.20) |
| PostgreSQL version | 18.7 |
| Connected user (preflight) | audit_ro (read-only) |
| Connected user (test) | avnadmin |
| max_connections | 20 |
| max_prepared_transactions | 0 |
| avnadmin attributes | not superuser, CREATEDB, CREATEROLE, BYPASSRLS |
| Extensions | plpgsql only |
| Local PostgreSQL | 18.7 at `/workspace/.../pg18/usr/lib/postgresql/18/bin/` |

### 2.3 Scope

In scope: read-only assessment of P-01..P-13; design of a practical Test Matrix for unverified items; definition of final acceptance criteria for Option C.

Out of scope: execution of any test; connection to Aiven or production; DDL/DML; role/ownership/ACL changes; worker or scheduler changes; application or migration changes; backup or restore-point changes; merge or deploy.

### 2.4 Status rule

Every item is UNVERIFIED unless executed in a non-production environment with raw evidence. A proof plan is not proof. Absence of evidence is not PASS. Local or non-production Aiven results are not generalized to production.

## 3. Status of Proof Items P-01 to P-13

| ID | Title | Status | Key evidence or limitation |
|---|---|---|---|
| P-01 | Aiven Direct Restore Feasibility | PASS WITH CONDITIONS | P2.20: exit 0 with `--no-owner --no-acl`; exit 1 without `--no-owner` (role missing) |
| P-02 | Required Permissions for Restore | PASS WITH CONDITIONS | P2.20: avnadmin has CREATE/USAGE; ACL restoration untested |
| P-03 | Complete Write Cessation (Application-Level) | UNVERIFIED | No worker stop or write counter evidence |
| P-04 | Drain Verification (Multi-Criteria) | UNVERIFIED | No session/transaction drain evidence |
| P-05 | Backup Freshness and Restore-Point Timing | UNVERIFIED | RPO not measured; restore-point backup not distinguished from safety backup in practice |
| P-06 | Outbox State Preservation | UNVERIFIED | No Outbox row comparison evidence |
| P-07 | External Publication History Consistency | UNVERIFIED | No external publication log comparison evidence |
| P-08 | Duplicate Publication Prevention | UNVERIFIED | No post-reopen observation evidence |
| P-09 | Restore Timing Measurement | UNVERIFIED | No representative dataset timing evidence |
| P-10 | Validation Procedure | UNVERIFIED | No validation query evidence |
| P-11 | Rollback: Transaction-Level | PASS WITH CONDITIONS | Pre-first-change rollback proven; mid-restore rollback UNVERIFIED |
| P-12 | Rollback: Backup Restoration | UNVERIFIED | No backup restoration scenario tested |
| P-13 | Rollback: Post-Backup Data Recovery | UNVERIFIED | No post-backup recovery evidence |

### Independent acceptance criteria (from P2.18.1 Section 6)

| Criterion | Status |
|---|---|
| IC-1: Outbox state preserved | UNVERIFIED |
| IC-2: External publication history consistent | UNVERIFIED |
| IC-3: No duplicate publication | UNVERIFIED |
| IC-4: No lost events | UNVERIFIED |

None of IC-1..IC-4 may be inferred from another. Each requires independent raw evidence.

## 4. Evidence and Limitations per Item

### P-01 — Aiven Direct Restore Feasibility

- **Status:** PASS WITH CONDITIONS.
- **Evidence:** P2.20 Test B and Test D completed with exit code 0 using `--no-owner --no-acl`. Schema, table, sequences, constraint, and data (1 row) were restored. Test A and Test C failed with exit code 1 due to missing role `archive_owner` (ownership assignment). Transaction rollback test failed on CREATE SCHEMA (pre-first-change) with full rollback.
- **Limitations:** Test independence for Tests A-D is UNVERIFIED (P2.20.1). Parallel restore (`-j`) is UNVERIFIED. Large objects, functions, triggers, and views are UNVERIFIED. The archive was minimal (1 schema, 1 table, 2 sequences, 1 constraint, 1 row).
- **Impact on architecture:** Direct restore is feasible on Aiven non-production with `--no-owner --no-acl`. This supports Option C in principle. It does not prove feasibility on a production-size dataset or with the full application schema.

### P-02 — Required Permissions for Restore

- **Status:** PASS WITH CONDITIONS.
- **Evidence:** P2.20 confirmed avnadmin has CREATE on database, CREATE on schema, USAGE on schema, CREATEDB, CREATEROLE. Ownership falls back to avnadmin with `--no-owner`.
- **Limitations:** ACL restoration was not tested because the archive had no explicit ACLs. Whether `--no-acl` can restore explicit ACLs is UNVERIFIED. Whether creating the original owner role on Aiven would enable ownership assignment without `--no-owner` is UNVERIFIED. Whether all object types (functions, triggers, views) restore correctly is UNVERIFIED.
- **Impact on architecture:** Basic permissions are sufficient for a minimal restore. Full permission requirements for the application schema remain unproven. `--no-acl` must not be accepted as a definitive restore command without ACL review.

### P-03 — Complete Write Cessation (Application-Level)

- **Status:** UNVERIFIED.
- **Evidence:** None. No worker stop or write counter measurement has been performed.
- **Limitations:** Whether all application write paths can be stopped reliably is unknown. Whether write cessation can be verified by an application-level counter or audit log is unknown.
- **Impact on architecture:** Without proven write cessation, restore may overlap with writes, causing data loss or inconsistency. This is a blocking item for Option C implementation.

### P-04 — Drain Verification (Multi-Criteria)

- **Status:** UNVERIFIED.
- **Evidence:** None. No session termination or prepared transaction check has been performed.
- **Limitations:** Whether `pg_terminate_backend` works on Aiven for application sessions is unknown. Whether `pg_prepared_xacts` can be verified per-operation (not globally) is unknown. Whether multi-criteria verification (no active sessions in scope, no prepared transactions in scope, stable write counter) is reliable in practice is unknown. max_prepared_transactions = 0 means 2PC is disabled by default, but this does not prove drain behavior.
- **Impact on architecture:** Drain is a prerequisite for a consistent restore point. Without proven drain, the restore point may capture in-flight transactions.

### P-05 — Backup Freshness and Restore-Point Timing

- **Status:** UNVERIFIED.
- **Evidence:** None. No restore-point backup has been taken after drain in a test.
- **Limitations:** RPO is explicitly UNVERIFIED (P2.17.1). The distinction between a pre-operation safety backup and a restore-point backup has not been exercised. Whether the restore-point backup captures the correct state after drain is unknown. Data written after the restore-point backup is lost unless separately captured.
- **Impact on architecture:** RPO must be measured and deemed acceptable before Option C can be considered viable. An unacceptable RPO may rule out the maintenance window approach.

### P-06 — Outbox State Preservation

- **Status:** UNVERIFIED.
- **Evidence:** None. No Outbox row comparison before and after restore has been performed.
- **Limitations:** Whether Outbox rows (pending, published, retry, deduplication keys) survive restore is unknown. Whether any events are lost or reverted is unknown.
- **Impact on architecture:** If Outbox state is lost or reverted, events may be re-published (duplicate publication) or lost. This is an independent acceptance criterion (IC-1).

### P-07 — External Publication History Consistency

- **Status:** UNVERIFIED.
- **Evidence:** None. No comparison between restored Outbox published-event records and external publication logs has been performed.
- **Limitations:** Whether every published event in the restored Outbox has a corresponding external publication record is unknown. Whether mismatches exist is unknown.
- **Impact on architecture:** Mismatches cause duplicate or missing messages to downstream consumers. This is an independent acceptance criterion (IC-2).

### P-08 — Duplicate Publication Prevention

- **Status:** UNVERIFIED.
- **Evidence:** None. No post-reopen observation has been performed.
- **Limitations:** Whether stopping workers and restoring prevents duplicate publication is unknown. Whether re-enabled workers re-publish already-published events is unknown.
- **Impact on architecture:** Duplicate publication damages trust and may cause downstream processing errors. Stopping workers alone does not guarantee no duplicate publication. This is an independent acceptance criterion (IC-3).

### P-09 — Restore Timing Measurement

- **Status:** UNVERIFIED.
- **Evidence:** None. No restore timing on a representative dataset has been measured.
- **Limitations:** Restore duration is unknown. Whether the maintenance window can accommodate restore plus validation plus Outbox verification with margin is unknown. P2.20 archive was minimal (4,180 bytes); production-size timing is unknown.
- **Impact on architecture:** If restore takes longer than estimated, the maintenance window is insufficient, causing extended downtime.

### P-10 — Validation Procedure

- **Status:** UNVERIFIED.
- **Evidence:** None. No validation queries have been run after a restore.
- **Limitations:** Whether row counts, checksums, and referential integrity checks are sufficient to detect corrupt or incomplete restores is unknown. Whether the validation procedure can be completed within the maintenance window is unknown.
- **Impact on architecture:** Without proven validation, corrupt or incomplete data may be served after reopen.

### P-11 — Rollback: Transaction-Level

- **Status:** PASS WITH CONDITIONS.
- **Evidence:** P2.20 transaction rollback test: `pg_restore --single-transaction` failed on CREATE SCHEMA (schema already exists). Transaction rolled back. State unchanged (1 table, 1 row before and after). Exit code 1.
- **Limitations:** The failure occurred before any new object was created (pre-first-change). Mid-restore transactional rollback (failure after at least one object created) is UNVERIFIED. Only table count and row count were compared; sequences, constraints, functions, triggers, and views were not verified. Test independence is UNVERIFIED (P2.20.1). `--single-transaction` is incompatible with parallel jobs (`-j`). Commands executing outside a transaction may not roll back.
- **Impact on architecture:** Transaction rollback works for pre-first-change failures. It does not prove rollback of a partially-applied restore. This is the fastest and safest rollback type but only works before commit.

### P-12 — Rollback: Backup Restoration

- **Status:** UNVERIFIED.
- **Evidence:** None. No backup restoration scenario has been tested.
- **Limitations:** Four scenarios are defined in P2.18.1 (restore fails before completion; validation fails after restore; revert to pre-operation safety backup; recover data created after restore-point backup). None have been exercised. Whether backup restoration succeeds on Aiven is unknown. Whether Aiven supports PITR/WAL replay is unknown and must not be assumed.
- **Impact on architecture:** If backup restoration fails, the system may be in an unrecoverable state. This is the fallback when transaction rollback is not available.

### P-13 — Rollback: Post-Backup Data Recovery

- **Status:** UNVERIFIED.
- **Evidence:** None. No post-backup data recovery has been tested.
- **Limitations:** Whether writes after the restore-point backup can be recovered (via WAL replay, PITR, or manual reconciliation) is unknown. Whether such recovery is available on Aiven is unknown and must not be assumed.
- **Impact on architecture:** If post-backup data is silently lost, the RPO is worse than documented. Post-backup recovery depends on WAL availability, which is UNVERIFIED on Aiven.

## 5. Test Matrix (Practical, Not Executed)

The following tests are designed for items that lack sufficient read-only evidence. None have been executed. Each requires explicit user approval and a confirmed non-production Aiven instance before execution. Test independence must be proven by per-test cleanup or recreation of the target.

### Test Paths (A and B) — Non-Interchangeable

Two independent restore paths must be tested separately. Results from one path must not be generalized to the other.

**Path A — Logical Backup/Restore (`pg_dump` / `pg_restore`)**
- Independent archive (custom format recommended).
- Restore into an independent test database.
- Record time, size, checksum, and validation results.
- Test `--single-transaction`, `--no-owner`, and `--no-acl` limitations.
- This path tests direct logical restore feasibility on Aiven.

**Path B — Aiven Managed Backup/Restore (service-level)**
- Managed Backup and Restore/Fork-based behavior.
- Determine whether restore occurs on the same service or creates a new service/fork.
- Verify against actual plan and service capabilities and documentation.
- No assumption about PITR, WAL replay, or in-place restore without evidence.
- If Path B is unavailable or untestable, mark UNVERIFIED (not PASS or FAIL).

### TM-01 — Write Cessation (P-03)

- **Prerequisites:** Application deployed on non-production; worker processes identifiable; application write counter or audit log available.
- **Environment:** Non-production Aiven instance; application instance.
- **Operations:** Stop all worker processes; observe application write counter for 60 seconds; record counter value before and after.
- **PASS:** Zero new writes for 60 seconds after worker stop; write counter unchanged.
- **FAIL:** Any new write detected during observation.
- **Evidence:** Worker stop timestamp; write counter before and after; observation period log.
- **Cleanup:** Restart workers after test.
- **Recovery on failure:** Restart workers; investigate write path.
- **Risk:** Low. Workers can be restarted. No database changes.

### TM-02 — Drain Verification (P-04)

- **Prerequisites:** TM-01 passed; application user identified; `pg_terminate_backend` available to avnadmin.
- **Environment:** Non-production Aiven instance; test database.
- **Operations:** After worker stop, identify application sessions in `pg_stat_activity`; terminate only those sessions with `pg_terminate_backend`; verify prepared transactions belonging to the restore operation; verify write counter stable.

  Prepared transaction identification (must be scoped, not global):
  - Identify by restore-operation-specific identifier (GID) if used, plus database, owner, and operation time window.
  - `pg_prepared_xacts` being empty globally is NOT sufficient evidence.
  - Absence of a GID alone does NOT prove the operation is complete or safe.
  - Unrelated prepared transactions, service-management transactions, and monitoring transactions must NOT be touched.
  - `pg_terminate_backend` may be used only on explicitly identified application sessions belonging to the test.
  - If the identity or relationship of any transaction to the restore operation is uncertain, the result is UNVERIFIED and the operation stops.

  Note: `max_prepared_transactions = 0` in the reviewed environment means prepared transactions cannot be created. This does not remove the need to verify normal (non-prepared) transaction drain. Normal active/idle-in-transaction sessions must still be checked.

- **PASS:** All criteria met simultaneously: no active/idle-in-transaction sessions for the application user in scope; no prepared transactions in scope (identified per the rules above); write counter unchanged.
- **FAIL:** Any criterion not met; or administrative/monitoring sessions terminated; or any transaction identity uncertain.
- **Evidence:** `pg_stat_activity` snapshot before and after; `pg_prepared_xacts` snapshot with identification criteria; write counter values; list of terminated session IDs; identification method documented.
- **Cleanup:** Restart workers; verify connections re-established.
- **Recovery on failure:** Investigate session termination errors; do not proceed to restore.
- **Risk:** Medium. Terminating wrong sessions could disrupt monitoring. Scope must be limited to application sessions.

### TM-03 — Backup Freshness and RPO (P-05)

- **Prerequisites:** TM-01 and TM-02 passed; backup tooling available; restore-point backup procedure defined.
- **Environment:** Non-production Aiven instance; test database.
- **Operations:** Run both paths independently:
  - Path A: Stop writes; drain; take pre-operation safety backup and restore-point backup using `pg_dump`; restore into independent test database using `pg_restore`; record time, size, checksum; measure RPO.
  - Path B: Use Aiven Managed Backup/Restore per service documentation; determine whether restore creates a new service/fork or restores in place; record capabilities and limitations.
  Do not generalize Path A results to Path B or vice versa.
- **PASS:** Restore-point backup taken after drain; RPO measured and documented; RPO deemed acceptable.
- **FAIL:** Backup taken before drain; RPO unacceptable; backup fails.
- **Evidence:** Backup timestamps; RPO measurement; backup file metadata; checksums.
- **Cleanup:** Drop test database; verify application database unchanged.
- **Recovery on failure:** Restore from pre-operation safety backup.
- **Risk:** Medium. Backup operations consume connections and storage.

### TM-04 — Outbox State Preservation (P-06)

- **Prerequisites:** Test database with Outbox table (or application schema replica); restore-point backup available.
- **Environment:** Non-production Aiven instance; test database.
- **Operations:** Before restore, record Outbox state (row counts by status, event IDs, retry state, deduplication keys); execute restore from restore-point backup; after restore, compare state.
- **PASS:** Outbox state after restore matches restore-point backup exactly; no pending events lost; no published events reverted to pending.
- **FAIL:** Any mismatch in row counts, event IDs, statuses, or deduplication keys.
- **Evidence:** Pre-restore Outbox snapshot; post-restore Outbox snapshot; diff output.
- **Cleanup:** Drop test database.
- **Recovery on failure:** Restore from pre-operation safety backup.
- **Risk:** Low. Test database only.

### TM-05 — External Publication History Consistency (P-07)

- **Prerequisites:** TM-04 passed; external publication log available (e.g., Telegram message IDs, RSS feed entries). Production destination is explicitly out of scope.
- **Environment:** Non-production Aiven instance; test database; external log store. Use only an independent test destination and test identifiers.
- **Operations:** Compare restored Outbox published-event records against external publication logs; verify every published event has a corresponding external record. No messages to production Telegram or any public/real channel. Use test IDs and independent publication history. If no safe test destination exists, TM-05 and TM-06 are not executed and remain UNVERIFIED.
- **PASS:** Every published event in restored Outbox has a matching external publication record; no published event missing from external record. Measured without side effects on real users.
- **FAIL:** Any mismatch between Outbox published records and external logs.
- **Evidence:** Outbox published-event list; external publication log; comparison report.
- **Cleanup:** None (read-only comparison).
- **Recovery on failure:** Investigate publication log gaps.
- **Risk:** Low. Read-only comparison.

### TM-06 — Duplicate Publication Prevention (P-08)

- **Prerequisites:** TM-04 and TM-05 passed; workers stopped and restored; observation period defined (e.g., 5 minutes). Production destination is explicitly out of scope.
- **Environment:** Non-production Aiven instance; application instance. Use only an independent test destination and test identifiers.
- **Operations:** After restore and reopen, re-enable workers; monitor for duplicate publications by comparing Outbox event IDs against external publication logs for the observation period. No messages to production Telegram or any public/real channel. The test must have no side effects on real users. Duplicate and lost publication criteria must be measured separately.
- **PASS:** Zero duplicate publications detected during observation; all published events match exactly once. Duplicate and lost publication measured as separate criteria.
- **FAIL:** Any duplicate publication detected.
- **Evidence:** Worker reopen timestamp; observation period log; duplicate detection report.
- **Cleanup:** Stop workers if duplicates detected.
- **Recovery on failure:** Stop workers; investigate Outbox state; restore from backup.
- **Risk:** Medium. Duplicate publications may reach downstream consumers in non-production.

### TM-07 — Restore Timing (P-09)

- **Prerequisites:** Test database with representative dataset (production-like row counts); pg_restore available.
- **Environment:** Non-production Aiven instance; test database.
- **Operations:** Execute `pg_restore` on representative dataset; measure elapsed time; document. Run both basic and `--single-transaction` modes.
- **PASS:** Restore duration measured and documented; maintenance window can accommodate with margin.
- **FAIL:** Restore exceeds available window; restore fails.
- **Evidence:** Timing log; archive size; row counts; connection count during restore.
- **Cleanup:** Drop test database.
- **Recovery on failure:** Drop test database; investigate errors.
- **Risk:** Medium. Restore consumes connections and time.

### TM-08 — Validation Procedure (P-10)

- **Prerequisites:** TM-07 passed; validation queries defined (row counts, checksums, referential integrity).
- **Environment:** Non-production Aiven instance; test database.
- **Operations:** After restore, run validation queries; compare row counts against restore-point backup; check referential integrity; sample data comparison.
- **PASS:** All validation queries pass; row counts match; no integrity violations.
- **FAIL:** Any validation query fails or mismatch detected.
- **Evidence:** Validation query output; row count comparison; checksum comparison.
- **Cleanup:** Drop test database.
- **Recovery on failure:** Restore from pre-operation safety backup.
- **Risk:** Low. Test database only.

### TM-09 — Mid-Restore Transactional Rollback (P-11 clarification)

- **Prerequisites:** Test database with initial state (schema + table + data); custom-format archive available.
- **Environment:** Non-production Aiven instance; test database.
- **Operations:** Create initial state (schema, table, 1 row); execute `pg_restore --single-transaction` with an archive that creates at least one additional object successfully before a controlled failure (e.g., duplicate constraint or data conflict mid-restore); verify rollback removes all partially-created objects.
- **PASS:** Failure occurs after at least one object created; transaction rolls back; state returns to pre-restore condition; no partial objects remain.
- **FAIL:** Partial objects remain after rollback; or failure occurs before first change (not a mid-restore test).
- **Evidence:** Pre-restore object inventory; mid-restore failure point; post-rollback object inventory; comparison.
- **Cleanup:** Drop test database.
- **Recovery on failure:** Drop test database; re-create.
- **Risk:** Low. Test database only.

### TM-10 — Backup Restoration (P-12)

- **Prerequisites:** Pre-operation safety backup and restore-point backup available; test database. Both Path A (logical) and Path B (Aiven managed) must be tested independently.
- **Note:** Scenarios apply to each path separately. Path A results must not be generalized to Path B or vice versa. If a path is unavailable, mark UNVERIFIED.
- **Environment:** Non-production Aiven instance; test database.
- **Operations:** Execute four scenarios: (a) restore fails before completion — restore from restore-point backup; (b) validation fails after restore — restore from pre-operation safety backup; (c) revert to pre-operation safety backup; (d) attempt recovery of post-restore-point writes. Document rollback point, data loss, and recovery method for each.
- **PASS:** For each scenario: rollback point identified; data loss quantified; rollback success verified with evidence.
- **FAIL:** Any scenario cannot be completed; backup restoration fails.
- **Evidence:** Scenario log; backup restoration output; before/after state comparison.
- **Cleanup:** Drop test database.
- **Recovery on failure:** Escalate; manual recovery.
- **Risk:** Medium. Backup restoration consumes time and connections.

### TM-11 — Post-Backup Data Recovery (P-13)

- **Prerequisites:** TM-03 passed; writes after restore point simulated; WAL/PITR availability investigated.
- **Environment:** Non-production Aiven instance; test database.
- **Operations:** Simulate writes after restore-point backup; attempt recovery via available method (WAL replay, PITR, or manual reconciliation); document result.
- **PASS:** Post-backup writes recovered (documented method) or explicitly acknowledged as lost with RPO documented.
- **FAIL:** Silent data loss; recovery method unknown.
- **Evidence:** Write simulation log; recovery attempt output; RPO documentation.
- **Cleanup:** Drop test database.
- **Recovery on failure:** Document loss; escalate.
- **Risk:** Medium. May reveal total data loss capability.

### TM-12 — Test Independence Verification (P2.20.1 clarification)

- **Prerequisites:** Any of TM-01..TM-11; test database.
- **Environment:** Non-production Aiven instance; test database.
- **Operations:** For each test in TM-01..TM-11, document per-test database state before restore, per-test cleanup or recreation, and verify the result is independently evaluable. Re-run at least one test on a freshly created database to prove independence.
- **PASS:** Per-test state documented; cleanup verified; independent re-run produces consistent result.
- **FAIL:** Any test result depends on prior test state; cleanup fails.
- **Evidence:** Per-test state snapshot; cleanup verification; independent re-run output.
- **Cleanup:** Drop all test databases.
- **Recovery on failure:** Investigate test coupling.
- **Risk:** Low. Test database only.

## 6. Prerequisites and Risks for Practical Execution

### 6.1 Prerequisites

1. Explicit user approval for practical test execution.
2. Confirmed non-production Aiven instance (environment identity verified).
3. avnadmin credentials available (not stored in repository).
4. Local PostgreSQL 18.7 binaries available (version-matched).
5. Application deployed on non-production with identifiable workers and write counter.
6. Outbox table present in test schema (or application schema replica).
7. External publication log accessible for comparison.
8. Sufficient connection headroom (plan limit 20; current 14; 6 available).
9. Test database creation and drop privileges confirmed for avnadmin.
10. Backup and restore tooling available.

### 6.2 Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Environment is actually production | Data loss, downtime | Require explicit user confirmation; use separate test database only |
| Connection limit exhausted | Restore blocked, existing connections disrupted | Monitor connection count; stop if approaching 20 |
| Test objects not cleaned up | Test artifacts remain | Per-test cleanup verification; escalate on failure |
| Duplicate publications in non-production | Downstream noise | Use test-only external endpoints; monitor observation period |
| Backup restoration fails | Unrecoverable state | Test on isolated database; keep pre-operation safety backup |
| Aiven imposes undocumented restrictions | Restore fails mid-operation | Document all errors; stop on unexpected errors |
| Test independence not proven | Results unreliable | Per-test cleanup/recreation; independent re-run |

### 6.3 Stop conditions (must halt immediately)

1. Environment identity uncertain.
2. Permission denied that cannot be resolved.
3. Connection count approaches plan limit (20).
4. Any application object touched.
5. Unexpected error (version mismatch, archive corruption).
6. Cleanup fails.
7. Duplicate publication detected in production endpoint.

## 7. Final Acceptance Criteria for Option C

Option C (Maintenance Window Restore) may be considered for implementation only when all of the following are proven on a non-production instance with raw evidence:

1. **P-01 + P-02:** Aiven direct restore feasible and permissions sufficient. (P-01: PASS WITH CONDITIONS; P-02: PASS WITH CONDITIONS — ACL and ownership without `--no-owner` remain UNVERIFIED.)
2. **P-03 + P-04:** Write cessation and drain can be completed reliably.
3. **P-05:** RPO measured and acceptable.
4. **P-06 + P-07 + P-08:** Outbox preservation, external publication history consistency, and duplicate publication prevention verified independently (IC-1, IC-2, IC-3, IC-4).
5. **P-09 + P-10:** Restore timing and validation procedure proven.
6. **P-11 + P-12 + P-13:** All three rollback types understood; transaction rollback and backup restoration tested; post-backup recovery documented.
7. **Test independence:** Proven for all executed tests.
8. **ACL review:** Explicit ACL restoration tested or explicitly excluded with documented rationale.

Until all criteria are met, Option C remains RECOMMENDED WITH CONDITIONS and is not approved for implementation.

## 8. Remaining UNVERIFIED Items

| ID | Item | Status |
|---|---|---|
| P-03 | Complete write cessation | UNVERIFIED |
| P-04 | Drain verification | UNVERIFIED |
| P-05 | Backup freshness and RPO | UNVERIFIED |
| P-06 | Outbox state preservation | UNVERIFIED |
| P-07 | External publication history consistency | UNVERIFIED |
| P-08 | Duplicate publication prevention | UNVERIFIED |
| P-09 | Restore timing measurement | UNVERIFIED |
| P-10 | Validation procedure | UNVERIFIED |
| P-12 | Backup restoration | UNVERIFIED |
| P-13 | Post-backup data recovery | UNVERIFIED |
| IC-1..IC-4 | Independent acceptance criteria | UNVERIFIED |
| P-11 (mid-restore) | Mid-restore transactional rollback | UNVERIFIED |
| P-01 (ACL) | Explicit ACL restoration | UNVERIFIED |
| P-01 (ownership) | Ownership without `--no-owner` | UNVERIFIED |
| Test independence | Per-test independence | UNVERIFIED |

## 9. Architecture Result and Next Step

- **Candidate C:** BLOCKED (unchanged).
- **Option C:** RECOMMENDED WITH CONDITIONS (unchanged).
- **V9.3, V8.4, Outbox, Phase A:** untouched.

No new evidence upgrades any UNVERIFIED item. P-01 and P-11 remain PASS WITH CONDITIONS with stated limitations. This report provides the read-only assessment and a practical Test Matrix. Execution of the Test Matrix requires explicit user approval. This phase stops here and awaits authorization for practical testing.

## 10. Publication

Only `docs/audits/phase_b1_p2_21_maintenance_window_proof.md` is committed on branch `review/phase-b1-p2-21-maintenance-window-proof`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
