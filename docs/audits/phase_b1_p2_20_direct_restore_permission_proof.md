# P2.20 — Direct Restore & Permission Proof

## 1. Executive Summary

This phase executes P-01 (Aiven Direct Restore Feasibility) and P-02 (Required Permissions for Restore) as isolated tests on the Aiven non-production instance. All four restore modes (A: basic, B: --no-owner, C: --no-acl, D: both) and one --single-transaction rollback test were executed. The test database was created, used, and dropped. Application data (14 tables in `public` schema) remains unchanged.

**P-01 result: PASS WITH CONDITIONS.** Direct `pg_restore` into an existing database on Aiven is feasible. The restore succeeds with `--no-owner --no-acl` (exit code 0). Without `--no-owner`, ownership assignment fails because the original role does not exist on Aiven (4 warnings, exit code 1). The data and schema are restored correctly in all cases.

**P-02 result: PASS WITH CONDITIONS.** avnadmin has sufficient privileges for direct restore (CREATE on database, CREATE on schema, USAGE on schema). Ownership transfer to avnadmin works when `--no-owner` is used. Without `--no-owner`, pg_restore attempts to assign ownership to the original role, which fails. ACL restoration without `--no-acl` was not fully testable because the archive had no explicit ACLs beyond default owner grants.

**--single-transaction rollback: PASS.** A controlled failure (duplicate schema) in a single-transaction restore was fully rolled back. Database state remained unchanged (1 table, 1 row before and after).

**Cleanup: PASS.** Test database dropped. No test objects remain. 14 application tables unchanged.

## 2. Environment Identity

| Attribute | Value |
|---|---|
| Host | pg-2f0e4f1c-newsbot-db.e.aivencloud.com |
| Port | 27362 |
| Database (application) | defaultdb |
| Test database | restore_test_db (created and dropped) |
| PostgreSQL version | 18.7 |
| Connected user (preflight) | audit_ro (read-only) |
| Connected user (test) | avnadmin |
| max_connections | 20 |
| max_prepared_transactions | 0 |
| avnadmin attributes | not superuser, CREATEDB, CREATEROLE, BYPASSRLS |
| Extensions | plpgsql only |
| Application tables | 14 in public schema |

Environment identity confirmed: instance matches P2.14/P2.15 description. User explicitly confirmed non-production status before test execution.

## 3. Test Preconditions

- Preflight connection count: 14 (below 20 limit).
- No application tables modified before test.
- Test database `restore_test_db` created via avnadmin on `defaultdb`.
- Local PostgreSQL 18.7 instance used for archive creation.
- Local pg_dump 18.7 and pg_restore 18.7 (version-matched to server).

## 4. Archive Contents

Created locally using `pg_dump -Fc` (custom format). Contents:

| Object | Name | Owner (in archive) |
|---|---|---|
| Schema | restore_test_schema | archive_owner |
| Table | restore_test_schema.test_table | archive_owner |
| Sequence | restore_test_schema.test_seq | archive_owner |
| Sequence | restore_test_schema.test_table_id_seq | archive_owner |
| Constraint | test_table_pkey | archive_owner |
| Data | 1 row: (id=1, name='test_row', value=42) | — |

Archive size: 4,180 bytes. No application data included. Owner `archive_owner` does not exist on Aiven (intentional, to test ownership behavior).

## 5. Commands Executed

### Test A — Basic restore (no --no-owner, no --no-acl)

```
pg_restore -h <host> -p 27362 -U avnadmin -d restore_test_db test_archive.dump
```

Exit code: 1 (warnings, not failure). Errors: 4 "role archive_owner does not exist" (ownership assignment). Schema, table, sequences, data, and constraint were restored. Ownership fell back to avnadmin.

### Test B — Restore with --no-owner

```
pg_restore --no-owner -h <host> -p 27362 -U avnadmin -d restore_test_db test_archive.dump
```

Exit code: 0 (no errors). All objects owned by avnadmin. Data intact (1 row).

### Test C — Restore with --no-acl

```
pg_restore --no-acl -h <host> -p 27362 -U avnadmin -d restore_test_db test_archive.dump
```

Exit code: 1 (warnings). Errors: 4 "role archive_owner does not exist" (ownership assignment, same as Test A). --no-acl skips ACL restoration but does not skip ownership assignment. Ownership fell back to avnadmin.

### Test D — Restore with --no-owner and --no-acl

```
pg_restore --no-owner --no-acl -h <host> -p 27362 -U avnadmin -d restore_test_db test_archive.dump
```

Exit code: 0 (no errors). All objects owned by avnadmin. ACL: only avnadmin (no additional grants). Data intact (1 row).

### Transaction rollback test — --single-transaction

```
pg_restore --single-transaction --no-owner --no-acl -h <host> -p 27362 -U avnadmin -d restore_test_db test_archive.dump
```

Exit code: 1. Error: "schema restore_test_schema already exists" (CREATE SCHEMA failed). Transaction rolled back. State unchanged: 1 table, 1 row (before and after).

## 6. P-01 Results — Aiven Direct Restore Feasibility

| Criterion | Result | Evidence |
|---|---|---|
| pg_restore executes into existing database | PASS | Test B and Test D completed with exit code 0 |
| Schema restored | PASS | restore_test_schema present after restore |
| Table restored | PASS | test_table present with correct columns |
| Sequence restored | PASS | test_seq and test_table_id_seq present |
| Constraint restored | PASS | test_table_pkey present |
| Data restored | PASS | 1 row (id=1, name='test_row', value=42) |
| No permission errors (with --no-owner) | PASS | Exit code 0, no stderr output |
| Ownership assignment (without --no-owner) | FAIL | 4 "role archive_owner does not exist" errors |
| Single-transaction rollback | PASS | State unchanged after controlled failure |

**P-01: PASS WITH CONDITIONS.** Direct `pg_restore` into an existing database on Aiven is feasible. The restore succeeds with `--no-owner --no-acl` (exit code 0). Without `--no-owner`, ownership assignment fails because the original role does not exist on Aiven. The data and schema are restored correctly in all cases. The `--single-transaction` option works and provides transactional rollback.

## 7. P-02 Results — Required Permissions for Restore

### Privilege verification (avnadmin on Aiven)

| Privilege | Object | Result (preflight) |
|---|---|---|
| CREATE | database defaultdb | TRUE |
| CONNECT | database defaultdb | TRUE |
| CREATE | schema public | TRUE |
| USAGE | schema public | TRUE |
| CREATEDB | role attribute | TRUE |
| CREATEROLE | role attribute | TRUE |

### Ownership matrix

| Test | --no-owner | Owner after restore | Exit code |
|---|---|---|---|
| A (basic) | No | avnadmin (fallback) | 1 (warnings) |
| B (--no-owner) | Yes | avnadmin | 0 |
| C (--no-acl) | No | avnadmin (fallback) | 1 (warnings) |
| D (both) | Yes | avnadmin | 0 |

### ACL matrix

| Test | --no-acl | ACL after restore |
|---|---|---|
| A (basic) | No | avnadmin only (no additional grants in archive) |
| B (--no-owner) | No | avnadmin only |
| C (--no-acl) | Yes | avnadmin only |
| D (both) | Yes | avnadmin only |

Note: The test archive did not contain explicit ACLs beyond default owner grants. Therefore, ACL restoration capability was not fully tested. The `--no-acl` flag's effect on explicit ACLs remains UNVERIFIED.

**P-02: PASS WITH CONDITIONS.** avnadmin has sufficient privileges for direct restore (CREATE on database, CREATE on schema, USAGE on schema). Ownership transfer to avnadmin works when `--no-owner` is used. Without `--no-owner`, pg_restore attempts to assign ownership to the original role, which fails because that role does not exist on Aiven. This is expected PostgreSQL behavior, not an Aiven restriction. ACL restoration was not fully tested because the archive contained no explicit ACLs.

## 8. Transaction Rollback Result

| Metric | Before restore | After failed restore |
|---|---|---|
| Table count | 1 | 1 |
| Row count | 1 | 1 |

The `--single-transaction` restore failed on `CREATE SCHEMA` (schema already exists). The entire transaction was rolled back. No partial changes remained. State was identical before and after.

**Result: PASS.** Transactional rollback works with `--single-transaction` on Aiven. The archive type (custom format) is compatible with `--single-transaction`.

## 9. Connection Usage

| Metric | Value |
|---|---|
| Preflight connection count | 14 |
| During restore (peak) | 15 (estimated, restore uses 1 connection) |
| Plan limit | 20 |
| Headroom | 5 connections |

No connection limit issues encountered. Restore completed without exhausting connections.

## 10. Cleanup Evidence

| Step | Result |
|---|---|
| Test connections closed | Yes |
| Test database dropped | Yes (DROP DATABASE succeeded) |
| Test database in pg_database | No (0 rows) |
| Test objects in defaultdb | None |
| Application tables in public schema | 14 (unchanged) |
| Test objects remaining | None |

Cleanup completed successfully. Application database integrity verified: 14 tables unchanged.

## 11. Application Database Integrity

| Check | Before test | After test | Status |
|---|---|---|---|
| Application tables in public schema | 14 | 14 | Unchanged |
| defaultdb exists | Yes | Yes | Unchanged |
| No test objects in defaultdb | Yes | Yes | Unchanged |

## 12. Limitations and Remaining UNVERIFIED Items

1. **ACL restoration:** The test archive contained no explicit ACLs. Whether `pg_restore` without `--no-acl` can restore explicit ACLs on Aiven is UNVERIFIED. The `--no-acl` flag's effect on explicit ACLs was not tested.

2. **Ownership transfer without --no-owner:** Restoring without `--no-owner` fails when the original role does not exist. Whether creating the role on Aiven first would enable ownership assignment is UNVERIFIED (not tested, and role creation was out of scope).

3. **Parallel restore (-j):** Not tested. `--single-transaction` is incompatible with parallel jobs. Whether parallel restore works on Aiven is UNVERIFIED.

4. **Large objects:** Not tested. Whether Aiven supports large object restore is UNVERIFIED.

5. **Functions, triggers, views:** Not included in the test archive. Whether these object types restore correctly on Aiven is UNVERIFIED.

6. **max_prepared_transactions = 0:** 2PC is disabled by default. Whether any restore scenario requires 2PC is UNVERIFIED.

7. **Aiven Managed Restore/Fork:** Not tested. This is a separate capability from direct `pg_restore`.

## 13. Final Decision

### P-01: PASS WITH CONDITIONS
Direct `pg_restore` into an existing database on Aiven is feasible. The restore succeeds with `--no-owner --no-acl` (exit code 0). Without `--no-owner`, ownership assignment fails because the original role does not exist on Aiven. The data and schema are restored correctly in all cases. The `--single-transaction` option works and provides transactional rollback.

Conditions:
- Use `--no-owner` to avoid ownership assignment failure (original role may not exist on Aiven).
- Use `--no-acl` if ACL restoration is not needed or if explicit ACLs are not present.
- `--single-transaction` is compatible with custom-format archives and provides rollback on failure.

### P-02: PASS WITH CONDITIONS
avnadmin has sufficient privileges for direct restore (CREATE on database, CREATE on schema, USAGE on schema). Ownership transfer to avnadmin works when `--no-owner` is used. Without `--no-owner`, pg_restore attempts to assign ownership to the original role, which fails because that role does not exist on Aiven.

Conditions:
- Create the original owner role on Aiven before restore if ownership preservation is required.
- Or use `--no-owner` and manually assign ownership post-restore.
- ACL restoration without `--no-acl` requires the original ACL grantees to exist on Aiven.

### Architecture status (unchanged)
- Candidate C: BLOCKED.
- Option C: RECOMMENDED WITH CONDITIONS.
- V9.3, V8.4, Outbox, Phase A: untouched.

## 14. Publication

Only `docs/audits/phase_b1_p2_20_direct_restore_permission_proof.md` is committed on branch `review/phase-b1-p2-20-direct-restore-proof`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
