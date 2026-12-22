# P2.17 — Alternative Restore Architecture Assessment

## 1. Executive Summary

This phase evaluates three alternative restore and cutover architectures for the Trust Anchor / Backup Ledger system. Candidate C (Option A) remains BLOCKED with multiple unproven essential conditions. Option B (Separate Database/Service Restore) and Option C (Maintenance Window Restore) are assessed as alternatives.

**Final decision: RECOMMENDED WITH CONDITIONS — Option C (Maintenance Window Restore).**

Option C has the lowest implementation effort, avoids the unproven fencing and ownership-transfer complexity of Candidate C, and relies on standard PostgreSQL restore procedures. Its main condition is verified drain (application-level write cessation + session termination). Option B is a viable alternative if downtime must be minimized, but adds cutover coordination complexity that is unproven. Option A should not be pursued in its current form.

## 2. Evidence Baseline

All findings below are derived from reports P2.1–P2.16. No new testing or environment access was performed.

| Phase | Key Finding Relevant to This Assessment |
|---|---|
| P2.9 | Crash recovery (WAL) PASS; fencing application-dependent; prepared transactions persist |
| P2.10 | SQL transformation PASS WITH CONDITIONS (naive sed works, false positives/negatives) |
| P2.11 | Dependency migration PASS WITH CONDITIONS (OID-based auto, text-based break) |
| P2.12 | Validator BLOCKED (incomplete coverage for dynamic SQL, constructed names) |
| P2.12.3 | Aiven: no superuser; role mgmt UNVERIFIED; max_prepared_transactions=0; fork-based restore |
| P2.12.4 | Drain not guaranteed by pg_stat_activity alone; DB fencing required; DROP not rollback-reversible |
| P2.13 | Drain PASS WITH CONDITIONS (app cooperation); fencing PASS WITH CONDITIONS (design unimplemented); ownership UNVERIFIED |
| P2.14 | Aiven read-only: avnadmin CREATEROLE, createrole_self_grant=inherit,set, CREATE WITH GRANT OPTION, BYPASSRLS |
| P2.15 | Aiven mutating: CREATE ROLE + SET + INHERIT PASS; SET ROLE PASS; ALTER TABLE OWNER TO PASS; Cleanup CLEAN |
| P2.16 | Candidate C final decision: BLOCKED |

## 3. Option A Assessment — Candidate C (Staging Restore & Activation)

### Description
In-place staging schema restore via `pg_restore`, then atomic rename (`ALTER SCHEMA RENAME`) with generation bump and database-enforced fencing. Three roles (`restore_login`, `staging_owner`, `outbox_owner`) with ownership transfer.

### Remaining blockers (from P2.16)
1. Database-enforced fencing designed but not implemented or tested.
2. Drain not end-to-end proven.
3. Validator coverage gaps (dynamic SQL, constructed names).
4. Premature DROP not rollback-reversible; no confirmed transfer gate.
5. Aiven ownership partially unproven (ALTER SCHEMA OWNER TO, REASSIGN OWNED, full chain not tested).
6. Application dependency for fencing and drain.

### Assessment
Option A has the highest implementation effort and the most unproven components. The fencing mechanism requires revoking direct write privileges on all protected tables and routing all writes through a fenced interface — a significant application change. The ownership transfer chain requires unproven Aiven capabilities. The validator's coverage gaps mean unresolved dependencies could cause unsafe activation.

Option A is not recommended for pursuit in its current form. The design elements (generation table, fencing, multi-criteria drain) may be reused in a future, more constrained implementation if the fundamental blockers are resolved.

## 4. Option B Assessment — Separate Database / Service Restore

### Description
Restore into a separate database or Aiven service (fork), validate independently, then perform a controlled cutover by updating the connection string to point to the new service.

### Evaluation

| Criterion | Status | Notes |
|---|---|---|
| Data Loss Prevention | PASS WITH CONDITIONS | New writes during restore window must be reconciled; cutover must be atomic (single connection string switch) |
| Duplicate Publication Prevention | PASS WITH CONDITIONS | Requires full drain of old service before cutover; old service must stop accepting writes |
| Rollback | PASS WITH CONDITIONS | Revert connection string to old service; but writes on new service during rollback window must be reconciled |
| Crash Recovery | PASS WITH CONDITIONS | Aiven fork-based restore creates new service; cutover state must be tracked externally |
| Aiven Compatibility | PASS WITH CONDITIONS | Aiven supports fork-based restore (creates new service); connection string change is application-level; service-level rename is fork-based (documented) |
| Application Changes | MODERATE | Connection string update; application must handle reconnection to new service; DNS/endpoint change |
| Operational Complexity | MODERATE-HIGH | Service provisioning, validation, cutover coordination, connection string management |
| Expected Downtime | MODERATE | Cutover window + DNS propagation + connection pool reconnection |
| Evidence Quality | MODERATE | Aiven fork-based restore documented; cutover procedure not tested |
| Implementation Effort | MODERATE | Less than Option A; no fencing code needed; but service provisioning and cutover automation needed |

### Key considerations
- Leverages Aiven's native fork-based restore model (creates new service). This aligns with Aiven's documented capabilities.
- Avoids in-place schema rename complexity and ownership transfer chain.
- Connection string change is the cutover mechanism: application must reconnect to new service.
- New writes during restore window: if the old service continues serving, writes must be captured and replayed or the old service must be drained before cutover.
- Rollback: revert connection string, but writes on new service during the rollback window create a reconciliation problem.

### Risks
- Cutover coordination: ensuring all application instances switch to new service simultaneously.
- Connection pool reconnection: pools may hold stale connections to old service.
- Data reconciliation: if old service received writes during restore, those writes must be merged into new service before cutover.

## 5. Option C Assessment — Maintenance Window Restore

### Description
Stop all workers (controlled drain), restore into the target database, validate, then reopen service. No concurrent writes during restore. Simplest approach.

### Evaluation

| Criterion | Status | Notes |
|---|---|---|
| Data Loss Prevention | PASS WITH CONDITIONS | If all writes stopped before restore and drain verified; no concurrent writes during restore window |
| Duplicate Publication Prevention | PASS | No concurrent writes if all workers stopped; no fencing needed |
| Rollback | PASS WITH CONDITIONS | Restore from backup if validation fails; but downtime extends; backup must be current |
| Crash Recovery | PASS WITH CONDITIONS | If crash during restore, rollback restore transaction; long window increases exposure |
| Aiven Compatibility | PASS WITH CONDITIONS | Aiven supports pg_restore into live DB; backup/restore documented; in-place service restore not available (fork only) but pg_restore operates on live DB |
| Application Changes | LOW | No fencing code; no ownership transfer chain; just stop/start workers |
| Operational Complexity | LOW-MODERATE | Drain + restore + validate + reopen; standard PostgreSQL procedures |
| Expected Downtime | HIGH | Maintenance window; duration depends on restore size and validation time |
| Evidence Quality | MODERATE | Drain procedure designed but not end-to-end tested; restore procedure standard |
| Implementation Effort | LOW | Minimal code changes; operational procedure documentation |

### Key considerations
- No fencing code required: all workers stopped, no concurrent writes.
- No ownership transfer chain: restore runs as avnadmin, objects owned by avnadmin.
- Drain is simpler: stop workers, terminate sessions, verify pg_stat_activity is empty (with prepared transaction check).
- Restore is standard: `pg_restore` into target database/schema.
- Validation: query restored data, compare counts/checksums.
- Reopen: re-enable connections, restart workers.

### Risks
- Drain verification: must confirm no active sessions or prepared transactions. `pg_stat_activity` alone is insufficient (no "is writing" flag), but with all workers stopped and sessions terminated, the check is more reliable.
- Downtime: users experience service unavailability during the maintenance window.
- Long restore: if restore takes hours, the maintenance window must accommodate.
- Rollback: if restore fails, revert to previous state (backup) — extends downtime.

## 6. Comparative Decision Matrix

| Criterion | Option A (Candidate C) | Option B (Separate Service) | Option C (Maintenance Window) |
|---|---|---|---|
| Data Loss Prevention | PASS WITH CONDITIONS | PASS WITH CONDITIONS | PASS WITH CONDITIONS |
| Duplicate Publication Prevention | PASS WITH CONDITIONS | PASS WITH CONDITIONS | PASS |
| Rollback | PASS WITH CONDITIONS | PASS WITH CONDITIONS | PASS WITH CONDITIONS |
| Crash Recovery | PASS | PASS WITH CONDITIONS | PASS WITH CONDITIONS |
| Aiven Compatibility | PASS WITH CONDITIONS | PASS WITH CONDITIONS | PASS WITH CONDITIONS |
| Application Changes | HIGH | MODERATE | LOW |
| Operational Complexity | HIGH | MODERATE-HIGH | LOW-MODERATE |
| Expected Downtime | LOW (if drain works) | MODERATE | HIGH |
| Evidence Quality | MODERATE | MODERATE | MODERATE |
| Implementation Effort | HIGH | MODERATE | LOW |

### Summary
- **Option A** has the best downtime profile but the highest complexity and most unproven components. It should not be pursued until fencing, drain, and ownership are proven.
- **Option B** balances downtime and complexity but adds cutover coordination and data reconciliation challenges. It leverages Aiven's native fork-based restore.
- **Option C** has the highest downtime but the lowest complexity and fewest unproven components. It avoids fencing, ownership transfer, and cutover coordination entirely.

## 7. Unresolved Risks

1. **Drain verification (all options):** `pg_stat_activity` has no "is writing" flag. Even with workers stopped, idle-in-transaction sessions may hold uncommitted writes. Multi-criteria verification (sessions + prepared xacts + application write counter) is required.

2. **Aiven connection limits (all options):** Small plans (20 connections) constrain drain coordination and restore operations.

3. **max_prepared_transactions = 0 (all options):** Prepared transactions disabled by default. If any option requires 2PC, a service restart is needed.

4. **Backup currency (Option C):** The maintenance window restore depends on a current backup. If the backup is stale, data loss occurs for writes between backup and restore.

5. **Cutover coordination (Option B):** Ensuring all application instances switch to the new service simultaneously is unproven and complex.

6. **SQL transformation (all options):** If restore requires schema/table rename, the SQL transformation challenges from P2.10/P2.11 apply (text-based references break).

## 8. Recommended Architecture

**RECOMMENDED WITH CONDITIONS — Option C (Maintenance Window Restore)**

Option C is the most practical alternative because:
1. It has the lowest implementation effort (no fencing code, no ownership transfer chain, no cutover coordination).
2. It avoids all unproven Aiven capabilities (SET ROLE, ALTER OWNER TO, REASSIGN OWNED).
3. It relies on standard PostgreSQL restore procedures (pg_restore, transactional DDL).
4. It eliminates the duplicate publication risk entirely (no concurrent writes).
5. The main condition (verified drain) is simpler than Candidate C's multi-component drain because no fencing or generation management is needed.

**Conditions for implementation:**
1. Drain procedure must be verified end-to-end on a non-production instance (stop workers → terminate sessions → verify empty pg_stat_activity + no prepared xacts).
2. Backup freshness must be guaranteed (backup taken immediately before maintenance window, or WAL-based PITR used).
3. Rollback procedure must be documented and tested (restore from previous backup if validation fails).
4. Maintenance window duration must be estimated from actual restore timing on a representative dataset.
5. SQL transformation (if rename required) must follow P2.10/P2.11 recommendations (dump + sed with verification, or in-place rename with text fixup).

**Option B** is a viable alternative if downtime must be minimized and the cutover coordination challenge is acceptable. It should be evaluated separately if Option C's downtime is unacceptable.

**Option A** should not be pursued until fencing, drain, and ownership are independently proven. The design elements (generation table, multi-criteria drain) may be reused in a future implementation.

## 9. Minimum Proof Required Before Implementation

| Proof | What is needed | For which option |
|---|---|---|
| End-to-end drain | Stop workers → terminate sessions → verify empty pg_stat_activity + no prepared xacts | Option C (primary), Option A, Option B |
| Restore timing | Measure pg_restore duration on representative dataset | Option C, Option B |
| Rollback test | Restore from backup, validate, then rollback to previous state | Option C, Option B |
| Connection string cutover | Test application reconnection to new service after connection string change | Option B only |
| SQL transformation | Verify dump + sed or in-place rename on test schema | All options (if rename required) |

## 10. Explicit Non-Goals

This phase does not:
- Approve or authorize implementation of any option.
- Test or execute any restore procedure.
- Change any application code, schema, role, or setting.
- Merge or deploy any changes.
- Resolve the underlying Candidate C blockers.
- Provide a downtime estimate (requires actual restore timing measurement).

## 11. Publication

Only `docs/audits/phase_b1_p2_17_alternative_restore_architecture.md` is committed on branch `review/phase-b1-p2-17-alternative-restore`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
