# P2.2 — Protected Restore Execution Architecture Feasibility

## 1. Safety Statement

This report records an isolated local PostgreSQL proof-of-concept.
It is not production readiness.
It does not authorize implementation, migration, backup, restore, merge, commit, push, or deploy.

Baseline design: V9.3.
Baseline commit: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`.
P2 commit: `a7328cd3836b425f6b6d5e62b53cb2c0a45b8005`.
P2.1 commit: `6075b423b08596f34c93327ef3d765e25ed0cd12`.
PostgreSQL version tested: `PostgreSQL 18.7 (Ubuntu 18.7-1.pgdg24.04+5)`.

All tests ran on a disposable local cluster at `127.0.0.1:55435`.
No production, Aiven, GitHub, or B2 system was accessed.
A synthetic fixture was used.
No application code was changed.
V9.3, V8.4, Outbox, and Phase A remain unchanged.

## 2. Candidate A — Single Protected Database Transaction

### 2.1 Execution Architecture

1. Connect as the restore login.
2. Begin one transaction.
3. Lock the coordination gate row with `FOR UPDATE`.
4. Validate gate state, lease expiry, and fencing token.
5. `SET ROLE outbox_owner`.
6. Execute the generated Outbox restore SQL.
7. Keep the gate lock until commit or rollback.
8. On any error, stop and roll back.

The restore SQL was generated with:

```text
pg_restore --clean --if-exists --file=<sql> <dump>
```

The transaction was executed with either an explicit `BEGIN`/`COMMIT` wrapper or `psql --single-transaction`.

### 2.2 Evidence

- `pg_restore --file` without `--clean`: 185 lines of SQL.
- `pg_restore --file` with `--clean --if-exists`: 195 lines of SQL.
- The generated SQL included:
  - `DROP` statements
  - `CREATE SCHEMA`, tables, sequences, functions, triggers, indexes
  - `COPY` data
  - `ALTER OWNER`
  - constraints
  - ACL grants
- Protected transaction with explicit `BEGIN`/`COMMIT`: exit code 0.
- Protected transaction with `psql --single-transaction`: exit code 0.
- Restored row count: 2 rows in `outbox.protected_data`.
- Concurrent revocation while the protected transaction held the lock: timed out, exit code 124.
- Connection termination during the protected transaction: transaction rolled back; gate remained `held` with token 3.
- Injected SQL error during restore: exit code 3; row count remained 2; no partial restore.
- Direct write outside the protected session while the gate was blocked: succeeded.

### 2.3 Assessment

Candidate A can execute the filtered Outbox restore in one protected transaction.
The gate lock is held for the full critical section.
Concurrent revocation waits.
Errors roll back.
Connection loss rolls back.

However, the restore role retains direct DDL and DML privileges.
A second session can bypass the gate.
Therefore Candidate A protects only processes that use the protected transaction.
It does not make bypass impossible.

### 2.4 Candidate A Classification

`FEASIBLE WITH CONDITIONS`

The execution mechanism works.
The condition is that all restore writes must occur through the protected transaction and direct owner access must be prevented.

## 3. Candidate B — Restricted Restore Executor

### 3.1 Required Privileges

The restore operation requires:

- connect to the target database
- `CREATE` on the target database
- `SET ROLE outbox_owner`
- ownership-equivalent privileges for schema, tables, sequences, functions, triggers, indexes, constraints, and ACLs
- `--clean --if-exists` drop and recreate privileges

### 3.2 Findings

- The restore login was a member of `outbox_owner` with `SET TRUE`.
- Without that membership, `pg_restore --role=outbox_owner` cannot establish the required owner context.
- Without owner context, ownership transfer and ACL restoration fail.
- A role with these privileges can open another session and write directly.
- Direct write by the restore login succeeded while the gate was blocked.

### 3.3 Candidate B Classification

`BLOCKED`

The restore role must retain high privileges.
Those privileges allow direct writes outside the protected transaction.
The database boundary cannot distinguish a restore write from a bypass write.

## 4. Candidate C — Alternative Restore Architecture

### 4.1 Investigated Options

Possible alternatives include:

- restoring into a staging schema, validating it, then swapping schemas in one protected transaction
- retaining the protected transaction but removing direct owner access
- using a restore orchestrator outside PostgreSQL

### 4.2 Findings

- Staging schema swap was not implemented or tested in this experiment.
- Removing direct owner access blocks the current restore path, as shown in Candidate B.
- An external orchestrator is outside the database trust boundary and was not tested.
- No alternative was demonstrated to preserve atomic restore, ownership, ACLs, fail-closed recovery, and revocation safety at the same time.

### 4.3 Candidate C Classification

`NOT TESTED`

No alternative architecture was demonstrated.

## 5. Direct Bypass Analysis

A restore login session executed:

```sql
SET ROLE outbox_owner;
INSERT INTO outbox.protected_data(id,value) VALUES (999,'bypass') RETURNING id,value;
```

Result:

```text
SET
 id  | value
-----+-------
 999 | bypass
(1 row)

INSERT 0 1
```

The gate was `blocked` during this write.
The write succeeded.

This proves that the gate does not enforce the actual restore write path.

## 6. Concurrent Revocation Analysis

While the protected transaction held the gate lock:

- Revocation timed out.
- Exit code: 124.
- No revocation row was written.

After connection termination:

- The protected transaction rolled back.
- The gate remained `held` with token 3.

After lease expiry:

- Revocation acquired token 4.

## 7. Crash and Connection-Loss Analysis

- Killing the protected session rolled back all restore DDL and DML.
- The gate row remained unchanged.
- No partial restore remained.
- This part of Candidate A is safe.

## 8. Ownership and ACL Preservation

The generated restore SQL preserved:

- schema owner
- table owner
- sequence owner
- function owner
- trigger
- index
- constraints
- worker ACL grants

The protected transaction executed these statements successfully.

## 9. Known Limitations

- The fixture was synthetic.
- Only one PostgreSQL instance was tested.
- Aiven role provisioning was not tested.
- Staging schema swap was not tested.
- External orchestrators were not tested.
- The gate was stored in a separate coordination schema, not in the restored Outbox schema.
- Candidate A does not prevent direct writes by the restore role.
- Candidate B cannot satisfy the required restore privileges.
- Candidate C remains untested.

## 10. Final Classification

Overall classification: `BLOCKED`

Candidate A demonstrates a working protected transaction.
Candidate B shows that the required privileges cannot be restricted enough.
Candidate C was not demonstrated.
The actual restore role can still bypass the gate through direct DDL or DML.

## 11. Cleanup

After evidence collection, the local PostgreSQL cluster was stopped.
The disposable data directory was removed.
Only this report remains.
No repository files were committed or pushed.
No production or external system was changed.
No secrets were requested or stored.
No actual backup or restore was performed.
No application code was changed.
V9.3, V8.4, Outbox, and Phase A remain unchanged.
