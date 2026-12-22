# P2.1 — Restore Destination Fencing Enforcement Validation

## 1. Safety Statement

This report records an isolated local PostgreSQL proof-of-concept.
It is not production readiness.
It does not authorize implementation, migration, backup, restore, merge, commit, push, or deploy.

Baseline design: V9.3.
Baseline commit: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`.
P2 report commit: `a7328cd3836b425f6b6d5e62b53cb2c0a45b8005`.
PostgreSQL version tested: `PostgreSQL 18.7 (Ubuntu 18.7-1.pgdg24.04+5)`.

All tests ran on a disposable local cluster at `127.0.0.1:55434`.
No production, Aiven, GitHub, or B2 system was accessed.
No actual backup or restore was performed.

## 2. Intended Restore Path From V8.4/V9.3

The intended Outbox restore path is Path B:

- `pg_restore` with a filtered Outbox-only TOC.
- `--single-transaction --exit-on-error`
- `--role=outbox_owner`
- `--clean --if-exists`
- No `--no-owner` and no `--no-privileges`

Therefore the restore login must be able to `SET ROLE outbox_owner`.
The restore operation then executes DDL and DML directly as `outbox_owner`.

V9.3 requires a restore gate, lease, and fencing token.
The gate is a separate coordination record.
The actual restore transaction does not automatically acquire that gate lock.

## 3. Test Environment

- Data directory: `/tmp/scratchpad/p21pgdata` (deleted after evidence collection).
- Database: `p21test`.
- Roles:
  - `outbox_owner` (NOLOGIN)
  - `outbox_restore_executor` (NOLOGIN)
  - `outbox_restore_login` (LOGIN)
  - `outbox_worker` (LOGIN)
- Membership:
  - `outbox_restore_login` is a member of `outbox_owner` with `INHERIT TRUE, SET TRUE`
  - `outbox_worker` is not a member of `outbox_owner`
- Schema: `outbox`
- Tables:
  - `outbox.protected_data`
  - `outbox.gate`
- `PUBLIC` had CONNECT, schema USAGE, and table privileges revoked.

## 4. Direct Write Bypass Test

### 4.1 Command

```sql
SET ROLE outbox_owner;
INSERT INTO outbox.protected_data(id,value) VALUES (1,'direct insert') RETURNING id,value;
UPDATE outbox.protected_data SET value='direct update' WHERE id=1 RETURNING id,value;
DELETE FROM outbox.protected_data WHERE id=1 RETURNING id;
CREATE TABLE outbox.bypass_ddl (id int);
ALTER TABLE outbox.bypass_ddl ADD COLUMN note text;
DROP TABLE outbox.bypass_ddl;
```

### 4.2 Result

All statements succeeded:

```text
SET
 id |     value
----+---------------
  1 | direct insert
(1 row)

INSERT 0 1
 id |     value
----+---------------
  1 | direct update
(1 row)

UPDATE 1
 id
----
  1
(1 row)

DELETE 1
CREATE TABLE
ALTER TABLE
DROP TABLE
```

### 4.3 Bypass While Gate Was Blocked

The gate row had `gate_state = blocked` and `fencing_token = 7`.

```sql
SET ROLE outbox_owner;
INSERT INTO outbox.protected_data(id,value)
VALUES (999,'bypass while blocked')
RETURNING id,value;
```

Result:

```text
SET
 id  |        value
-----+----------------------
 999 | bypass while blocked
(1 row)

INSERT 0 1
```

The write succeeded although the gate was blocked.

### 4.4 Worker Role

Direct worker access was denied:

```text
ERROR:  permission denied for schema outbox
```

`SET ROLE outbox_owner` as worker was also denied:

```text
ERROR:  permission denied to set role "outbox_owner"
```

This confirms that the restore login, not the runtime worker, is the bypass-capable role.

## 5. Protected Transaction and Concurrent Revocation

### 5.1 Procedure

1. Gate was set to `held` with an active lease and `fencing_token = 6`.
2. A restore-holder transaction acquired the gate row with `FOR UPDATE` and slept.
3. Revocation was attempted while the lease was active.
4. The holder process was killed.
5. The lease was expired.
6. Revocation was attempted again.

### 5.2 Results

Revocation while the lease was active:

```text
 fencing_token
---------------
(0 rows)

UPDATE 0
```

Revocation after lease expiry:

```text
 fencing_token
---------------
             7
(1 row)

UPDATE 1
```

This shows that the lease condition can block revocation while active.
It does not show that pg_restore acquires or holds that lock.

## 6. Process Termination

The holder transaction was killed while it held the row lock.
After termination:

- The transaction rolled back.
- The row lock was released.
- After lease expiry, revocation acquired `fencing_token = 7`.

This demonstrates connection-loss recovery for a transaction that actually holds the lock.

## 7. Enforcement Boundary

The enforcement boundary is the gate row only when a transaction explicitly locks it.

Facts established by this experiment:

1. `outbox_restore_login` can `SET ROLE outbox_owner`.
2. As `outbox_owner`, it can execute direct INSERT, UPDATE, DELETE, CREATE, ALTER, and DROP.
3. These direct operations do not consult `outbox.gate`.
4. A write succeeded while the gate was `blocked`.
5. The row lock protects only transactions that acquire it.
6. The intended restore path uses `pg_restore`, which executes DDL/DML directly and does not acquire the application gate lock in the current design.

Therefore the gate is a preflight and authorization control.
It is not a runtime enforcement mechanism for the actual restore execution path.

## 8. Failure Modes

- A stale restore holder can write directly if it retains `outbox_owner` privileges.
- A restore transaction can bypass the gate by not locking the gate row.
- A process can continue after lease expiry if it does not re-check the gate.
- `pg_restore` cannot be protected by a row lock unless it is wrapped in a transaction that first locks the gate. The current design does not define such a wrapper.
- The function-level `apply_restore()` pattern from P2 protects only writes routed through that function. It does not protect `pg_restore`.

## 9. Final Classification

`BLOCKED`

The actual intended restore path uses direct DDL/DML through `pg_restore`.
The restore role has the privileges needed for those operations.
The gate does not enforce those operations at the database boundary.
A stale or unauthorized write can bypass the gate.

## 10. Conditions That Would Be Required For Any Future Re-evaluation

These are not implemented and are not authorized by this report:

1. A restore execution wrapper that acquires the gate lock before any restore DDL/DML.
2. Removal or restriction of direct table DDL/DML privileges from the restore path.
3. A verified mechanism that forces `pg_restore` to run under that wrapper.
4. Evidence that a stale holder cannot execute direct writes after lease expiry or token advancement.
5. Aiven/non-Production validation of role provisioning and `SET ROLE` behavior.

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
