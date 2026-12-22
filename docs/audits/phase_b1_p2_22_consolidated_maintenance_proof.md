# P2.22 — Consolidated Maintenance Window Practical Proof

## 1. Executive Summary

This phase executed Path A (`pg_dump` / `pg_restore`) tests on a confirmed non-production Aiven instance. Path B (Aiven Managed) was not executed (forbidden). TM-01, TM-02, TM-03, TM-05, TM-06, TM-09, TM-10 (partial), and TM-11 could not be fully verified. TM-04, TM-07, TM-08, and TM-12 produced PASS results on synthetic data. TM-09 downgraded to UNVERIFIED after evidence review (P2.22.1): verbose execution proof of the first successful DDL was not captured. IC-1 is PASS WITH CONDITIONS (synthetic Outbox). IC-2, IC-3, and IC-4 remain UNVERIFIED.

**Candidate C: BLOCKED (unchanged). Option C: RECOMMENDED WITH CONDITIONS (unchanged).**

No production data was modified. All test databases were dropped. `defaultdb` remains at 14 tables. No Merge or Deploy performed.

## 2. Baseline and Environment

| Attribute | Value |
|---|---|
| Parent commit | a9240136bccc61d11d3c9ddfff68ef1db9a828d1 |
| Branch | review/phase-b1-p2-22-consolidated-maintenance-proof |
| Host | pg-2f0e4f1c-newsbot-db.e.aivencloud.com |
| Port | 27362 |
| PostgreSQL version | 18.7 |
| Connected user | avnadmin |
| Application database | defaultdb (14 tables in public schema — verified unchanged) |
| Test database used | p222_test_db (created and dropped) |
| Restore target | p222_restore_db (created and dropped) |
| Local PostgreSQL binaries | 18.7 at pg18/usr/lib/postgresql/18/bin/ |
| max_connections | 20 |
| max_prepared_transactions | 0 |

Environment identity verified before every operation: `SELECT current_database(), current_user, version()`.

## 3. Status of Proof Items

| ID | Title | Status | Key evidence |
|---|---|---|---|
| P-01 | Aiven Direct Restore Feasibility | PASS WITH CONDITIONS | Unchanged from P2.20 (exit 0 with --no-owner --no-acl) |
| P-02 | Required Permissions for Restore | PASS WITH CONDITIONS | Unchanged |
| P-03 | Complete Write Cessation | UNVERIFIED | No application workers available in test environment |
| P-04 | Drain Verification | UNVERIFIED | No application workers available; no drain performed |
| P-05 | Backup Freshness and RPO | UNVERIFIED | Backup taken with timestamps; RPO not measured (no drain) |
| P-06 | Outbox State Preservation | PASS WITH CONDITIONS | TM-04: synthetic Outbox preserved exactly (IC-1) |
| P-07 | External Publication History | UNVERIFIED | No safe test publication destination |
| P-08 | Duplicate Publication Prevention | UNVERIFIED | No safe test publication destination |
| P-09 | Restore Timing Measurement | PASS WITH CONDITIONS | TM-07: ~7 sec on synthetic 2-table dataset |
| P-10 | Validation Procedure | PASS WITH CONDITIONS | TM-08: row counts, checksums, constraints pass |
| P-11 | Rollback: Transaction-Level | PASS WITH CONDITIONS | Pre-first-change rollback proven (P2.20); mid-restore rollback UNVERIFIED (TM-09) |
| P-12 | Rollback: Backup Restoration | PARTIAL | Scenario (a): restore failure (exit 1) observed; post-failure state unchanged evidenced; mid-restore rollback NOT proven (TM-09 UNVERIFIED); subsequent restore from restorepoint_backup.dump succeeded. Scenarios (b)-(d) not executed. |
| P-13 | Rollback: Post-Backup Data Recovery | UNVERIFIED | No accessible PITR/WAL replay on Aiven |

### Independent acceptance criteria

| Criterion | Status |
|---|---|
| IC-1: Outbox state preserved | PASS WITH CONDITIONS (synthetic Outbox) |
| IC-2: External publication history consistent | UNVERIFIED |
| IC-3: No duplicate publication | UNVERIFIED |
| IC-4: No lost events | UNVERIFIED |

## 4. Test Matrix Results

### TM-01 — Write Cessation (P-03): UNVERIFIED

- **Reason:** No non-production application worker processes were available in the test environment to identify, stop, observe, or restart. Write counter and audit log verification could not be performed.
- **Evidence:** Process list inspection showed no application workers (only sandbox infrastructure processes).
- **Stop condition triggered:** Worker identity uncertain → test not executed.

### TM-02 — Drain Verification (P-04): UNVERIFIED

- **Reason:** Dependent on TM-01 (not executed). No application sessions to terminate. No drain performed.
- **Evidence:** None. max_prepared_transactions = 0 confirmed (no prepared transactions possible), but normal session drain not tested.

### TM-03 — Backup Freshness and RPO (P-05): UNVERIFIED

- **Reason:** RPO requires write cessation and drain (TM-01/TM-02) which are UNVERIFIED. Restore-point backup was taken but not after a verified drain.
- **Evidence (backup taken, RPO not measured):**
  - Safety backup: `safety_backup.dump`, 6376 bytes, SHA-256 `24ae676ed3fb6f23234c8dc84be45f86449461ac75c51decb2aa57b038ae2a41`, start 2026-12-22T15:12:29Z, end 2026-12-22T15:12:42Z, exit 0.
  - Restore-point backup: `restorepoint_backup.dump`, 6376 bytes, SHA-256 `193a41a1e2061512203d0ef99d2e236b58ba0792ea9de994b2cd3526b58d1d9e`, start 2026-12-22T15:12:46Z, end 2026-12-22T15:12:59Z, exit 0.
  - Format: custom (`-Fc`). Database: p222_test_db (2 tables, 2+2 rows).
- **RPO:** Not measured. UNVERIFIED.

### TM-04 — Outbox State Preservation (P-06): PASS WITH CONDITIONS

- **Prerequisites:** Test database with Outbox table; restore-point backup available. Met.
- **Operations:** Pre-restore Outbox snapshot recorded; restore from restore-point backup; post-restore comparison.
- **PASS criteria met:** Outbox state after restore matches restore-point backup exactly. No pending events lost. No published events reverted to pending.
- **Evidence:**
  - Pre-restore: 2 rows (id 1 pending, id 2 published), event IDs `7f4f1e22-...` and `a2153b46-...`.
  - Post-restore: identical (2 rows, same event IDs, statuses, payloads).
  - Restore command: `pg_restore --no-owner --no-acl -d p222_restore_db restorepoint_backup.dump`, exit 0, start 2026-12-22T15:13:11Z, end 2026-12-22T15:13:18Z.
- **Limitation:** Synthetic Outbox table, not the application's real Outbox. Real application Outbox preservation remains UNVERIFIED.

### TM-05 — External Publication History Consistency (P-07): UNVERIFIED

- **Reason:** No safe, independent test publication destination available. Production Telegram/public channels are out of scope. Test could not be executed without side effects on real users.
- **Stop condition triggered:** No safe test destination → UNVERIFIED (not executed).

### TM-06 — Duplicate Publication Prevention (P-08): UNVERIFIED

- **Reason:** Same as TM-05. No safe test publication destination. Duplicate and lost publication criteria could not be measured.
- **Stop condition triggered:** No safe test destination → UNVERIFIED (not executed).

### TM-07 — Restore Timing (P-09): PASS WITH CONDITIONS

- **Operations:** `pg_restore` on synthetic dataset (2 tables, 4 rows total).
- **Evidence:**
  - Restore 1: exit 0, 2026-12-22T15:13:11Z → 15:13:18Z (~7 sec).
  - Independent re-run (TM-12): exit 0, 2026-12-22T15:15:09Z → 15:15:16Z (~7 sec).
- **Limitation:** Dataset is minimal (not production-size). Production restore timing remains UNVERIFIED. `--single-transaction` timing not separately measured on a large dataset.

### TM-08 — Validation Procedure (P-10): PASS WITH CONDITIONS

- **Operations:** After restore, row counts compared, checksums compared, referential integrity checked.
- **Evidence:**
  - Row counts: main_table 2, outbox 2 (match source).
  - Checksum (md5 of outbox rows): source `f9552f14c6ad023bc1f58bd1bcc1a298` = restored `f9552f14c6ad023bc1f58bd1bcc1a298`.
  - Constraints present: 7 constraints on outbox (PK, unique event_id, check status, not-nulls).
- **Limitation:** Synthetic data only. Validation on production-size dataset with all object types remains UNVERIFIED.

### TM-09 — Mid-Restore Transactional Rollback (P-11): UNVERIFIED

- **Prerequisites:** Test database with initial state; custom-format archive. Met.
- **Operations:** Target `p222_rollback_db` contained `zzz_existing_tbl` (1 row). Source archive contained `aaa_new_tbl` (new) and `zzz_existing_tbl` (conflict). `pg_restore --single-transaction --no-owner --no-acl` executed.
- **Evidence:**
  - Restore exit code: 1.
  - Error: `ERROR: relation "zzz_existing_tbl" already exists` (failure after `aaa_new_tbl` DDL would have executed first per TOC order).
  - Post-rollback inventory: only `zzz_existing_tbl` (public schema). `aaa_new_tbl` count = 0.
  - Row count in `zzz_existing_tbl`: 1 (unchanged).
  - Start: 2026-12-22T15:14:07Z, end: 2026-12-22T15:14:12Z.
- **Missing evidence (P2.22.1 review):**
  - No verbose `pg_restore` output (`-v`) was captured. The actual execution order and confirmation that `aaa_new_tbl` CREATE succeeded before the failure on `zzz_existing_tbl` are not evidenced. TOC order from `pg_restore -l` alone is insufficient proof of execution order.
  - No intermediate state snapshot showing `aaa_new_tbl` existed before rollback.
- **Conclusion:** UNVERIFIED. The post-rollback state shows `aaa_new_tbl` absent and `zzz_existing_tbl` unchanged, but this does not prove the first DDL succeeded and was rolled back. It is equally consistent with the first DDL never executing. Existing evidence is insufficient for PASS.

### TM-10 — Backup Restoration (P-12): PARTIAL (not full PASS)

- **Scenario (a) — restore fails before completion, then restore from restore-point backup:**
  - Proven (failure): `pg_restore --single-transaction` on `p222_rollback_db` failed with exit code 1 (`ERROR: relation "zzz_existing_tbl" already exists`).
  - Proven (post-failure state): inventory shows only `zzz_existing_tbl` (1 row); `aaa_new_tbl` absent. Count of objects unchanged from pre-test state.
  - NOT proven: mid-restore rollback of a successfully created object (TM-09 is UNVERIFIED). The evidence shows the failure and the final state, but not that a prior DDL succeeded and was rolled back.
  - Proven (recovery restore): subsequent `pg_restore --no-owner --no-acl` from `restorepoint_backup.dump` into `p222_scenario_a_db` succeeded (exit 0), resulting in test_schema tables present.
- **Scenarios (b)-(d):** Not executed (validation-fail rollback, revert to safety backup, post-restore-point write recovery). Only partial evidence for (a).
- **Result:** PARTIAL. Full TM-10 requires all four scenarios. P-12 remains PARTIAL until (b)-(d) are executed and (a) mid-rollback is proven.

### TM-11 — Post-Backup Data Recovery (P-13): UNVERIFIED

- **Operations:** Investigated WAL/PITR availability on Aiven.
- **Evidence:**
  - `archive_mode = on`, `wal_level = logical`, `max_replication_slots = 20`, `max_wal_senders = 20`.
  - Replication slots: 0 (none configured).
  - Available extensions: `pg_walinspect` only. No PITR/recovery extension accessible.
- **Conclusion:** No accessible WAL replay or PITR method for Path A logical restore on this Aiven instance. Post-backup data recovery remains UNVERIFIED. (Service-level PITR is Path B, not executed.)

### TM-12 — Test Independence Verification: PASS

- **Operations:** Each test used a freshly created database (p222_test_db, p222_restore_db, p222_rollback_db, p222_scenario_a_db, p222_indep_db). All test databases dropped after use.
- **Evidence:** Independent re-run of restore on `p222_indep_db` (fresh) produced exit 0 and 2 outbox rows, consistent with prior runs. Cleanup verified: no `p222%` databases remain. `defaultdb` table count = 14 (unchanged).
- **Conclusion:** Test independence proven for executed tests.

## 5. Cleanup Verification

| Item | Result |
|---|---|
| Test databases dropped | p222_test_db, p222_restore_db, p222_src_db, p222_rollback_db, p222_scenario_a_db, p222_indep_db — all dropped |
| Remaining p222% databases | none |
| defaultdb table count | 14 (unchanged) |
| Backup files | stored in /tmp (not committed) |

## 6. IC Criteria Assessment

- **IC-1 (Outbox state preserved):** PASS WITH CONDITIONS — proven on synthetic Outbox (TM-04). Real application Outbox remains UNVERIFIED.
- **IC-2 (External publication history consistent):** UNVERIFIED — no safe test publication destination.
- **IC-3 (No duplicate publication):** UNVERIFIED — no safe test publication destination.
- **IC-4 (No lost events):** UNVERIFIED — depends on IC-2/IC-3 and TM-11 (UNVERIFIED).

## 7. Architecture Result and Next Step

- **Candidate C:** BLOCKED (unchanged). Fencing, drain, validator gaps, rollback-reversible DROP, and Aiven ownership remain unproven.
- **Option C:** RECOMMENDED WITH CONDITIONS (unchanged). Path A feasibility strengthened (restore, validation proven on synthetic data), but write cessation, drain, RPO, publication safety, mid-restore rollback evidence (UNVERIFIED), and Path B remain unproven.
- **V9.3, V8.4, Outbox, Phase A:** untouched.
- **defaultdb:** unchanged (14 tables).

Remaining work for full Option C approval: TM-01, TM-02, TM-03 (RPO), TM-05, TM-06, TM-10 (scenarios b-d), TM-11, and IC-2..IC-4. These require application workers, a safe test publication destination, and (for Path B) separate approval.

## 8. Publication

Only `docs/audits/phase_b1_p2_22_consolidated_maintenance_proof.md` is committed on branch `review/phase-b1-p2-22-consolidated-maintenance-proof`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
