# P2.19 — Direct Restore & Permission Preflight

## 1. Executive Summary

This phase is a read-only preflight assessment. It gathers environment identity evidence from the Aiven instance, evaluates P-01 (Aiven Direct Restore Feasibility) and P-02 (Required Permissions for Restore), and proposes an isolated test design. No tests are executed, no objects are created, and no changes are made.

**Environment identity:** The connected instance matches the Aiven instance described in P2.14 and P2.15 (same hostname, same avnadmin attributes). However, the database contains 14 application tables in the `public` schema. Whether this instance is production or non-production cannot be definitively confirmed from the database alone. The actual test (creating a test database) must not proceed until the user explicitly confirms this is a non-production instance.

**P-01 and P-02 remain UNVERIFIED.** Preflight evidence shows that avnadmin has the necessary database-level and schema-level privileges for direct restore, but actual `pg_restore` execution into an existing database has not been tested. No Aiven capability or PostgreSQL feature is treated as proven without execution evidence.

## 2. Environment Identity Evidence

### Connection details (read-only, no secrets disclosed)
- Host: `pg-2f0e4f1c-newsbot-db.e.aivencloud.com`
- Port: 27362
- Database: `defaultdb`
- Connected user: `audit_ro` (read-only, no special privileges)
- SSL: required and active

### PostgreSQL version
- `PostgreSQL 18.7 on x86_64-pc-linux-gnu, compiled by gcc (GCC) 16.2.1, 64-bit`

### Instance attributes (from P2.14/P2.15, confirmed by preflight)
- `avnadmin` role: `rolsuper=false`, `rolcreatedb=true`, `rolcreaterole=true`, `rolcanlogin=true`, `rolbypassrls=true`
- `audit_ro` role: `rolsuper=false`, `rolcreatedb=false`, `rolcreaterole=false`, `rolcanlogin=true`, `rolbypassrls=false`
- `max_connections`: 20
- `max_prepared_transactions`: 0
- `ssl`: on
- Current connections: 14 (at time of preflight)

### Databases on instance
| Database | Purpose |
|---|---|
| `_aiven` | Aiven internal |
| `defaultdb` | Application database (contains 14 tables in `public` schema) |
| `template0` | PostgreSQL template |
| `template1` | PostgreSQL template |

### Extensions installed
- `plpgsql` only (no `aiven_extras`)

### Application objects
- 14 tables in `public` schema (application tables)

### Non-production confirmation
The instance matches the Aiven instance described in P2.14 and P2.15 (same hostname, same avnadmin attributes, same plan limits). Earlier phases treated this instance as non-production for testing purposes. However, the presence of 14 application tables in `defaultdb` means this database may contain production data. **Environment identity is UNVERIFIED as non-production.** The actual test must not proceed until the user explicitly confirms this is a non-production instance.

## 3. Read-Only Findings

### Privilege check for avnadmin (via has_privilege, connected as audit_ro)

| Privilege | Object | Result |
|---|---|---|
| CREATE | database `defaultdb` | TRUE |
| CONNECT | database `defaultdb` | TRUE |
| CREATE | schema `public` | TRUE |
| USAGE | schema `public` | TRUE |

### Role attributes for avnadmin
- Not a superuser (cannot bypass all permission checks).
- Has CREATEDB (can create databases).
- Has CREATEROLE (can create roles).
- Has BYPASSRLS (can bypass row-level security).
- Can login.

### Aiven-specific restrictions observed
- Only `plpgsql` extension installed; `aiven_extras` not installed.
- `max_connections` = 20 (small plan).
- `max_prepared_transactions` = 0 (2PC disabled by default).
- No superuser access (avnadmin is not superuser).
- Aiven documents Managed Restore/Fork (service-level) as a separate capability from direct `pg_restore`.

### pg_restore version
- Local `pg_restore` 18.7 (matches server version 18.7).
- Archive type: to be determined during test design (custom format recommended for `--single-transaction` testing).

## 4. P-01 Assessment — Aiven Direct Restore Feasibility

### What is known (from preflight evidence)
- avnadmin has CREATE on database and CREATE on public schema.
- avnadmin is not a superuser but has CREATEDB.
- The instance runs PostgreSQL 18.7.
- Local pg_restore 18.7 is available and version-matched.

### What is UNVERIFIED
- Whether `pg_restore` can execute directly into an existing database on this Aiven instance.
- Whether Aiven imposes additional restrictions on restore operations (e.g., no file system access, no large object support).
- Whether connection limits (20) are sufficient for restore operations (restore may require multiple connections).
- Whether ownership of restored objects will be compatible with the application user.
- Whether `pg_restore --single-transaction` works with the chosen archive type.

### Assessment
P-01 remains UNVERIFIED. Preflight evidence confirms that avnadmin has the necessary database-level and schema-level privileges for direct restore. However, actual `pg_restore` execution into an existing database has not been tested. Aiven may impose additional restrictions not visible from catalog queries.

## 5. P-02 Assessment — Required Permissions for Restore

### What is known (from preflight evidence)
- avnadmin has CREATE on database `defaultdb`.
- avnadmin has CREATE and USAGE on schema `public`.
- avnadmin has CREATEDB role attribute.
- avnadmin has CREATEROLE role attribute.
- avnadmin is not a superuser (rolsuper = false).

### What is UNVERIFIED
- Whether CREATE on database is sufficient for `pg_restore` into an existing database (may require additional privileges for specific object types).
- Whether `pg_restore` requires privileges beyond CREATE and USAGE (e.g., for sequences, functions, triggers).
- Whether ownership of restored objects defaults to the restoring user (avnadmin) or retains original ownership.
- Whether `--no-owner` is required and what its implications are for ownership transfer.
- Whether `--no-acl` is required and what its implications are for ACL restoration.

### Assessment
P-02 remains UNVERIFIED. Preflight evidence confirms that avnadmin has basic restore-related privileges. However, the complete set of required permissions for all object types in a restore operation has not been tested. Success of restore with `--no-owner` and `--no-acl` does not prove that ownership transfer or ACL restoration would work without those flags.

## 6. Proposed Isolated Test

### Purpose
Test whether direct `pg_restore` into an existing database on Aiven is feasible with current permissions, without touching application data.

### Test design (not executed)

#### 6.1 Test database creation
- Create a separate test database (e.g., `restore_test_db`) using avnadmin's CREATEDB privilege.
- Do not use `defaultdb` or any application database.
- Test database must be droppable after the test.

#### 6.2 Test archive creation
- Create a minimal test archive using `pg_dump` from a local PostgreSQL instance (not from Aiven).
- Archive contents: one schema, one table, one sequence, one sample row of non-production data.
- Use custom format (`-Fc`) for `--single-transaction` testing.
- Archive must not contain any application data or production information.

#### 6.3 Restore execution
- Connect as avnadmin to the test database.
- Execute `pg_restore` with the following options:
  - `--single-transaction` (to test transactional rollback).
  - `--no-owner` (analyze separately).
  - `--no-acl` (analyze separately).
- Record all output, errors, and timing.

#### 6.4 Permission verification
- After restore, verify:
  - Table exists and is readable.
  - Sequence exists and is usable.
  - Object ownership is as expected (avnadmin or original owner).
  - No permission errors occurred.

#### 6.5 Connection control
- Monitor connection count during restore.
- Ensure total connections stay within plan limit (20).
- Terminate test connections if count exceeds safe threshold.

#### 6.6 Result recording
- Record success or failure with full error output.
- Document which objects restored successfully and which failed.
- Document any Aiven-specific errors or restrictions encountered.

#### 6.7 Cleanup
- Drop the test database after verification.
- Verify no test objects remain.
- Confirm application databases are untouched.

### Separate analysis of --no-owner and --no-acl
- `--no-owner`: Skips ownership assignment. Success with this flag does not prove that ownership transfer works without it. The test should be run both with and without `--no-owner` to determine if ownership assignment is possible.
- `--no-acl`: Skips ACL restoration. Success with this flag does not prove that ACL restoration works without it. The test should be run both with and without `--no-acl`.

### --single-transaction limitations
- Incompatible with parallel jobs (`-j`).
- Commands or operations that execute outside a transaction may not be rolled back.
- Result depends on the archive type and the commands contained in it.
- The test must use a custom-format archive and document all commands in the archive.

## 7. Required Permissions

### Confirmed (from preflight)
- CREATE on database `defaultdb` (avnadmin): TRUE.
- CREATE on schema `public` (avnadmin): TRUE.
- USAGE on schema `public` (avnadmin): TRUE.
- CONNECT on database `defaultdb` (avnadmin): TRUE.
- CREATEDB role attribute (avnadmin): TRUE.
- CREATEROLE role attribute (avnadmin): TRUE.

### Not confirmed (requires test execution)
- CREATE on a new database (test database creation).
- CREATE on a new schema within the test database.
- Ownership assignment of restored objects.
- ACL restoration of restored objects.
- Sequence creation and ownership.
- Function/procedure creation (if included in test archive).
- Trigger creation (if included in test archive).

### Permission gaps
- avnadmin is not a superuser; some operations may require superuser privileges not available on Aiven.
- `aiven_extras` extension is not installed; some Aiven-specific helper functions may not be available.
- No file system access (Aiven managed service); `pg_restore` must use network connection only.

## 8. Stop Conditions

The test must stop immediately if any of the following occurs:

1. **Environment identity uncertain:** If the instance cannot be confirmed as non-production, do not create any test database or object.
2. **Permission denied:** If `pg_restore` encounters a permission error that cannot be resolved with available privileges, stop and document the error.
3. **Connection limit reached:** If connection count approaches the plan limit (20), stop to avoid disrupting existing connections.
4. **Application object touched:** If any application table, schema, or object is modified or dropped, stop immediately and assess damage.
5. **Unexpected error:** If `pg_restore` produces an error not related to permissions (e.g., version mismatch, archive corruption), stop and document.
6. **Cleanup failure:** If test objects cannot be dropped after the test, stop and escalate.

## 9. Cleanup Plan

### Cleanup steps (after test execution)
1. Drop the test database (`DROP DATABASE restore_test_db`).
2. Verify no test objects remain in `defaultdb` or any other database.
3. Verify application tables in `public` schema are unchanged (row counts, checksums).
4. Document cleanup completion with evidence.

### Cleanup verification
- Query `pg_database` to confirm test database is gone.
- Query `pg_tables` in `defaultdb` to confirm no test tables remain.
- Compare application table row counts before and after test.

### If cleanup fails
- Document the failure and remaining objects.
- Do not proceed with further testing until cleanup is resolved.
- Escalate to user for manual cleanup.

## 10. Final Decision

### P-01: UNVERIFIED
Preflight evidence confirms that avnadmin has the necessary database-level and schema-level privileges. However, actual `pg_restore` execution into an existing database has not been tested. Aiven may impose additional restrictions not visible from catalog queries.

### P-02: UNVERIFIED
Preflight evidence confirms that avnadmin has basic restore-related privileges (CREATE on database, CREATE on schema, USAGE on schema). However, the complete set of required permissions for all object types has not been tested. Success with `--no-owner` and `--no-acl` does not prove that ownership transfer or ACL restoration works.

### Recommendation
The proposed isolated test (Section 6) should be executed on a confirmed non-production instance before P-01 and P-02 can be upgraded from UNVERIFIED. The test requires user approval and explicit confirmation that the target instance is non-production.

### Status
- P-01: UNVERIFIED (preflight evidence gathered; execution pending)
- P-02: UNVERIFIED (preflight evidence gathered; execution pending)
- Candidate C: BLOCKED (unchanged)
- Option C: RECOMMENDED WITH CONDITIONS (unchanged)

## 11. Publication

Only `docs/audits/phase_b1_p2_19_direct_restore_preflight.md` is committed on branch `review/phase-b1-p2-19-direct-restore-preflight`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
