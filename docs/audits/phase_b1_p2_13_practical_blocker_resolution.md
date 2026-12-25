# P2.13 — Practical Blocker Resolution (Read-Only Feasibility & Evidence Assessment)

## 1. Executive Summary

This phase provides practical, defensible resolution paths for the three remaining Candidate C blockers: (1) connection drain and late-write prevention, (2) database-enforced fencing against stale workers, and (3) ownership transfer under Aiven constraints. Each blocker is assessed with a concrete execution sequence, explicit limitations, and an evidence-based verdict.

Key conclusions:
- **Drain:** Achievable without closing the entire database, but requires application-level write gating as the primary mechanism. Database-level admission control (`ALTER DATABASE ALLOW_CONNECTIONS false`) and session termination (`pg_terminate_backend`) are supporting tools. Drain cannot be confirmed by emptying `pg_stat_activity` alone. Status: **PASS WITH CONDITIONS**.
- **Fencing:** A concrete database-enforced design exists using a generation table with `SELECT ... FOR UPDATE` row locking, but it requires every write path to use the same protocol. It is not yet implemented or tested. Status: **PASS WITH CONDITIONS** (design sound, implementation unproven).
- **Ownership Transfer on Aiven:** The `restore_login → staging_owner → outbox_owner` chain is architecturally necessary but its feasibility on Aiven is unproven. Aiven does not document `SET ROLE`, role membership grants, `ALTER ... OWNER TO`, or `REASSIGN OWNED` for `avnadmin`. Status: **UNVERIFIED on Aiven**.

Candidate C remains **BLOCKED**. No single blocker is fully resolved; all three require either application cooperation, implementation effort, or Aiven-specific verification.

## 2. Git Baseline

- Repository: `jkiani89/middle-east-news-bot`
- Branch: `review/phase-b1-p2-13-practical-blocker-resolution`
- Parent commit (verified before branch creation): `fda8c1a6b7bb9eb97d4a0d55a73e8684da943327` (P2.12.4 final correction)
- Base HEAD verified: `fda8c1a6b7bb9eb97d4a0d55a73e8684da943327` (matches required parent)
- Workspace status before work: untracked `b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch` (pre-existing, untouched)
- No tracked files modified during this phase except the report file.
- Only allowed file created: `docs/audits/phase_b1_p2_13_practical_blocker_resolution.md`

## 3. Workstream A — Practical Connection Drain

### 3.1 Execution sequence

The drain must follow this ordered sequence. No step can be skipped.

**Step 1: Admission Block**
- `ALTER DATABASE <dbname> ALLOW_CONNECTIONS false;`
- Effect: rejects new connections to the database. Does not terminate existing sessions.
- Requirement: database owner or superuser. On Aiven, `avnadmin` owns the default database and can run this (ownership of the database is documented as an `avnadmin` capability). [Aiven DBA tasks]
- Limitation: applies to everyone, including the application's own connections and maintenance sessions. Manage the database from a different database or use a separate connection established before the block.
- On Aiven: no documented deviation from PostgreSQL behavior.

**Step 2: Write Cessation (Application-Level)**
- The application must stop issuing write operations. This is the primary drain mechanism.
- Application write gating: a flag or generation check that causes writers to stop or reject new writes.
- Connection pool: stop handing out new connections; close idle connections; wait for in-flight transactions to complete.
- This step cannot be enforced by the database alone. If the application does not cooperate, drain fails.

**Step 3: Session and Transaction Handling**
- Query `pg_stat_activity` for remaining sessions on the target database.
- For each remaining session:
  - `state = 'active'`: query is executing. Wait or cancel with `pg_cancel_backend(pid)`.
  - `state = 'idle in transaction'`: open transaction, no active query. Terminate with `pg_terminate_backend(pid)` or wait for `idle_in_transaction_session_timeout` to fire.
  - `state = 'idle'`: no open transaction. Can be terminated safely.
- `pg_terminate_backend(pid [, timeout])`: with positive timeout, waits for termination and returns `false` on timeout. Default (zero) only reports signal success. [PostgreSQL 18 server signaling functions]
- Privilege: `pg_terminate_backend` requires membership in the role that owns the backend or `pg_signal_backend` membership. Superuser backends can only be terminated by superusers. [PostgreSQL 18 server signaling functions]
- On Aiven: `avnadmin` is not a superuser. It can terminate backends owned by roles it is a member of. Backends owned by `postgres` or other unaffiliated roles cannot be terminated by `avnadmin`. [Aiven terminate long-running queries]

**Step 4: Prepared Transaction Resolution**
- Check `pg_prepared_xacts` for any prepared (2PC) transactions.
- Resolve each with `COMMIT PREPARED` or `ROLLBACK PREPARED`.
- Prepared transactions hold locks and block rename (which needs `ACCESS EXCLUSIVE`). They must be resolved before proceeding.
- On Aiven: `pg.max_prepared_transactions` defaults to 0 (disabled). If enabled, requires service restart to change. [Aiven advanced parameters]

**Step 5: Drain Verification**
- Drain is complete when ALL of the following hold:
  1. `pg_stat_activity` shows no sessions in `active` or `idle in transaction` state on the target database (except the drain coordinator's own session).
  2. No prepared transactions remain in `pg_prepared_xacts`.
  3. Application write counter confirms zero writes issued since write cessation.
  4. No connection pool holds uncommitted transactions.
- `pg_stat_activity` alone is insufficient: it has no "is writing" flag. An idle-in-transaction session may hold uncommitted writes. An active query may be read-only. [PostgreSQL 18 pg_stat_activity]
- Table-level counters (`n_tup_ins`, `n_tup_upd`, `n_tup_del` in `pg_stat_user_tables`) show accumulated writes but are cumulative, not per-session, and may lag. [PostgreSQL 18 monitoring stats]

**Step 6: Activation Eligibility**
- Only after Steps 1-5 are verified, proceed to activation (rename).
- If any step fails or times out, abort activation and re-enable connections (`ALLOW_CONNECTIONS true`).

### 3.2 Timeout and failure handling

- `lock_timeout`: prevents indefinite wait for `ACCESS EXCLUSIVE` lock during rename. If a session holds a lock and does not release, the rename aborts after the timeout. [PostgreSQL 18 client connection defaults]
- `idle_in_transaction_session_timeout`: terminates sessions idle inside open transactions. Acts as a safeguard, not a drain control. Terminating aborts the open transaction. [PostgreSQL 18 client connection defaults]
- `statement_timeout`: aborts statements exceeding the limit. A nonzero value makes `lock_timeout` of equal or greater duration largely ineffective. [PostgreSQL 18 client connection defaults]
- Coordinator failure: if the coordinator crashes during drain, the database remains in admission-blocked state. Recovery requires re-enabling connections and re-running the drain sequence. The generation counter must be re-read from durable storage.
- Network partition: if the coordinator cannot reach the database, it cannot verify drain. Re-query database state before proceeding. Do not assume success or failure.

### 3.3 Aiven-specific constraints

| Constraint | Impact on Drain |
|---|---|
| No superuser access | `pg_terminate_backend` limited to roles `avnadmin` is a member of |
| Small plans (15-25 connections) | Fewer sessions to drain but also fewer available connections for drain coordination |
| No documented draining mechanism | Must rely on PostgreSQL-level tools |
| `pg_signal_backend` membership | Required for `avnadmin` to terminate non-superuser backends not owned by its roles |
| Connection pooling (PgBouncer) | Transaction pooling releases server connections after each transaction; session pooling retains them. Pool mode affects which sessions appear in `pg_stat_activity` |

### 3.4 Workstream A verdict

| Item | Status |
|---|---|
| Admission block (ALLOW_CONNECTIONS false) | VERIFIED (PostgreSQL 18 docs) |
| Application-level write cessation | REQUIRED (not database-enforceable alone) |
| pg_terminate_backend | VERIFIED (with privilege constraints) |
| pg_cancel_backend | VERIFIED |
| Drain verification (multi-criteria) | DESIGNED (not yet implemented) |
| Prepared transaction resolution | VERIFIED (PostgreSQL 18 docs) |
| Timeout handling | VERIFIED (PostgreSQL 18 docs) |
| Aiven termination privileges | VERIFIED (with constraints) |
| Aiven draining mechanism | NOT DOCUMENTED (UNVERIFIED) |

Conclusion: Drain is achievable without closing the entire database, but requires application cooperation. Database-level tools (admission block, session termination, timeouts) are supporting, not sufficient. The multi-criteria verification (sessions + prepared xacts + application write counter + pool state) is the correct approach. Status: **PASS WITH CONDITIONS**.

## 4. Workstream B — Database-Enforced Fencing

### 4.1 Design

**Generation table:**
```sql
CREATE TABLE generation_fence (
    id int PRIMARY KEY CHECK (id = 1),
    current_generation bigint NOT NULL,
    current_token uuid NOT NULL
);
```
Single row, id = 1. All generations and tokens stored here.

**Write path (fenced):**
```sql
BEGIN;
-- 1. Lock the generation row
SELECT current_generation, current_token
FROM generation_fence WHERE id = 1 FOR UPDATE;

-- 2. Compare presented token with current token
-- (application passes the token it holds)
-- If mismatch: ROLLBACK, reject write

-- 3. Perform the protected write
INSERT INTO target_table (...) VALUES (...);

COMMIT;
```

**Generation bump (activation):**
```sql
BEGIN;
SELECT current_generation, current_token
FROM generation_fence WHERE id = 1 FOR UPDATE;

-- Increment generation, issue new token
UPDATE generation_fence
SET current_generation = current_generation + 1,
    current_token = gen_random_uuid()
WHERE id = 1;

-- Perform rename (ALTER SCHEMA/TABLE)
ALTER SCHEMA old_name RENAME TO new_name;

COMMIT;
```

### 4.2 Key properties

- **Atomic validation + write:** The `SELECT ... FOR UPDATE` acquires a row lock on the generation row. The token comparison and the write happen in the same transaction. The lock is held until commit. No concurrent transaction can change the generation while the write is in progress.
- **Generation change serialization:** Any transaction that bumps the generation must also `SELECT ... FOR UPDATE` the same row. It blocks until all in-flight fenced writes commit or roll back. This prevents a generation bump from racing with a write.
- **All write paths must use the protocol:** Every INSERT, UPDATE, DELETE, and function-based write to a protected table must go through the fenced path. A direct write that skips the generation check bypasses fencing entirely.
- **Role-based bypass prevention:** Write access to protected tables must be restricted to roles that can only write through the fenced function/procedure. Direct table write privileges (INSERT/UPDATE/DELETE) must be revoked from application roles. If any role retains direct write access, fencing is bypassable.
- **Non-cooperating writers:** An old worker that does not call the fenced write path (e.g., uses a cached prepared statement that writes directly) bypasses fencing. Database-level revocation of direct write privileges mitigates this, but only if the old worker uses a role without direct write access.

### 4.3 Race analysis

| Scenario | Without row lock | With `SELECT ... FOR UPDATE` |
|---|---|---|
| Write + concurrent generation bump | Write may use stale token (race) | Generation bump blocks until write commits |
| Two concurrent writes | Both can proceed (no fencing issue) | Both serialize on generation row lock (contention) |
| Write with stale token | Succeeds (no check) | Rejected (token mismatch) |
| Generation bump with in-flight write | Proceeds (race) | Blocks until write commits |

### 4.4 Limitations and costs

- **Lock contention:** Every fenced write acquires a lock on the single generation row. Under high write throughput, this becomes a bottleneck. The generation row is a single point of contention.
- **All paths must comply:** Any write path that bypasses the fenced function (direct SQL, ad-hoc queries, migration scripts, admin tools) breaks fencing. Enforcement requires revoking direct write privileges and routing all writes through the fenced interface.
- **SERIALIZABLE alternative:** Using `SERIALIZABLE` isolation for all writes and generation changes can detect conflicts, but requires retry logic for serialization failures. This avoids the single-row lock bottleneck but adds application complexity. [PostgreSQL 18 transaction isolation]
- **RLS policies:** Row-level security policies can check the token, but RLS expressions that read the generation row create race conditions (PostgreSQL warns about this). RLS alone is not sufficient for race-free fencing. [PostgreSQL 18 row security policies]
- **Triggers:** A trigger can centralize validation, but must use the same locking protocol (`SELECT ... FOR UPDATE` on the generation row) to be race-free. A trigger that merely compares the token without locking is racy.
- **Advisory locks:** PostgreSQL explicitly states advisory locks are not enforced by the system. They coordinate cooperating transactions but do not prevent non-cooperating writers. [PostgreSQL 18 advisory locks]

### 4.5 Failure scenarios

| Scenario | Behavior | Recovery |
|---|---|---|
| Coordinator disconnect during generation bump | If generation update and schema rename are in the same transaction and same database, both commit or both roll back; the commit result may be unknown to the coordinator. Recovery must re-read generation and schema state from the database. This guarantee holds only within that single transaction boundary. | Re-query generation table and schema state; do not assume |
| Uncertain commit result (timeout, partition) | Client cannot determine if commit succeeded | Re-query database state before proceeding; do not retry blindly |
| Old worker with cached prepared statement | If prepared statement writes directly (bypassing fenced path), fencing is bypassed | Revoke direct write privileges; ensure all writes go through fenced interface |
| Role with direct table write access | Bypasses fencing entirely | Revoke INSERT/UPDATE/DELETE from application roles; grant only EXECUTE on fenced functions |

### 4.6 Workstream B verdict

| Item | Status |
|---|---|
| Generation table + token storage | DESIGNED (not implemented) |
| `SELECT ... FOR UPDATE` row locking | VERIFIED (PostgreSQL 18 docs) |
| Atomic validation + write in same transaction | VERIFIED (PostgreSQL 18 docs) |
| Generation change serialization | VERIFIED (row lock blocks concurrent changes) |
| All write paths covered | REQUIRES ENFORCEMENT (revoke direct writes) |
| Role-based bypass prevention | REQUIRES PRIVILEGE MANAGEMENT |
| RLS as fencing | INSUFFICIENT (race condition warning) |
| Triggers as fencing | SUFFICIENT ONLY WITH ROW LOCK |
| Advisory locks as fencing | INSUFFICIENT (not system-enforced) |
| SERIALIZABLE isolation alternative | VERIFIED (with retry requirement) |
| Lock contention cost | IDENTIFIED (single row bottleneck) |
| Coordinator disconnect recovery | REQUIRES RE-QUERY |
| Uncertain commit recovery | REQUIRES RE-QUERY |

Conclusion: A database-enforced fencing design exists and is sound, using `SELECT ... FOR UPDATE` on a generation row within the same transaction as the write. However, it requires (a) implementation and testing, (b) revocation of direct write privileges on all protected tables, and (c) all write paths to use the fenced interface. RLS, triggers without row locks, and advisory locks are insufficient alone. Status: **PASS WITH CONDITIONS** (design verified; implementation unproven).

## 5. Workstream C — Aiven Ownership Transfer

### 5.1 Ownership model

Candidate C involves three roles with distinct responsibilities:

| Role | Responsibility | Owns |
|---|---|---|
| `restore_login` | Executes `pg_restore` into staging schema | Initially owns restored objects (depends on `--no-owner`) |
| `staging_owner` | Owns staging schema and restored objects during validation | Staging schema + restored tables/functions |
| `outbox_owner` | Owns final outbox objects after activation | Outbox schema + final tables/functions |

### 5.2 Ownership transfer mechanics

**pg_restore behavior:**
- Default: `pg_restore` attempts to restore original ownership using `ALTER OWNER` or `SET SESSION AUTHORIZATION`. If the original owner role does not exist on the target, this fails.
- With `--no-owner`: ownership-restore commands are omitted. The user running `pg_restore` (typically `restore_login`) becomes the owner of all created objects. [PostgreSQL 18 pg_restore]
- Aiven migration guide recommends `--no-owner` when restoring ownership for roles that do not exist on the Aiven service, and says to create the ownership hierarchy after migration. [Aiven migrate with pg_dump/pg_restore]

**Transfer options:**

1. **`REASSIGN OWNED BY old_role TO new_role`**: Reassigns ownership of all objects owned by `old_role` in the current database, plus shared objects (databases, tablespaces). Not scoped to a single schema. Requires privileges for corresponding ownership changes. [PostgreSQL 18 REASSIGN OWNED]
   - Risk: Affects more than the staging schema. Can transfer ownership of objects not intended for transfer.
   - On Aiven: Not documented as an `avnadmin` capability.

2. **`ALTER ... OWNER TO new_owner` (per-object)**: Changes ownership of a specific object. Requires:
   - The executing role must be the current owner (or inherit ownership privileges) and must be able to `SET ROLE` to the new owning role.
   - For `ALTER TABLE ... OWNER TO`: the new owning role must have `CREATE` privilege on the schema containing the table. [PostgreSQL 18 ALTER TABLE, DDL privileges]
   - For `ALTER SCHEMA ... OWNER TO`: the new owning role must have `CREATE` privilege on the database. [PostgreSQL 18 ALTER SCHEMA, DDL privileges]
   - On Aiven: Not documented as an `avnadmin` capability.

**SET ROLE requirement:**
- `SET ROLE new_owner` requires a membership path with the `SET` option. [PostgreSQL 18 SET ROLE]
- `GRANT new_owner TO executing_role` must include the `SET` option (default true). [PostgreSQL 18 GRANT]
- On Aiven: `SET ROLE` and role membership grants are not documented for `avnadmin`. [Aiven DBA tasks]

### 5.3 Aiven capability categorization

**DOCUMENTED capabilities (Aiven official docs):**
- `avnadmin` can create/drop users and roles. [Aiven DBA tasks]
- `avnadmin` can manage permissions with GRANT/REVOKE. [Aiven DBA tasks]
- `avnadmin` can manage extensions (curated set). [Aiven supported extensions]
- `aiven_extras.claim_public_schema_ownership()` for claiming the `public` schema. [Aiven claim public schema ownership]
- `aiven_extras` provides superuser-like functions for specific operations: `session_replication_role`, `pg_create_subscription`, `pg_create_publication`, `dblink_record_execute`, `explain_statement`, `set_pgaudit_parameter`, etc. [Aiven aiven-extras GitHub]
- `pg_dump`/`pg_restore` recommended with `--no-owner` for role mismatches. [Aiven migrate with pg_dump/pg_restore]

**VERIFIED through existing read-only evidence:**
- No Aiven environment was created or connected to in this phase. No read-only verification was performed.
- Existing evidence from P2.12.3 (documentation review) confirms: no superuser access, role creation supported, GRANT/REVOKE documented, `public` schema ownership via `aiven_extras`.

**UNVERIFIED capabilities:**
- `SET ROLE` to arbitrary roles on Aiven.
- Role-to-role membership grants (`GRANT role_a TO role_b`) on Aiven.
- `ALTER ... OWNER TO` for arbitrary role pairs on Aiven.
- `REASSIGN OWNED` on Aiven.
- Whether `avnadmin` can transfer ownership between non-superuser roles it has created.
- Whether `aiven_extras` provides any ownership-transfer function beyond `claim_public_schema_ownership`.

### 5.4 Practical ownership transfer design for Aiven

Given the constraints, the recommended approach is:

1. **Use `--no-owner` in `pg_restore`**: All restored objects are owned by `restore_login`. This avoids dependency on original owners existing on Aiven.
2. **Create ownership hierarchy explicitly**: After restore, use `ALTER SCHEMA ... OWNER TO staging_owner` and `ALTER TABLE ... OWNER TO staging_owner` for each object. This requires `restore_login` to be able to `SET ROLE` to `staging_owner` (or `avnadmin` to perform the transfer if `restore_login` lacks the privilege).
3. **Avoid `REASSIGN OWNED`**: Its scope (all objects in the database + shared objects) is too broad and risky. Per-object `ALTER OWNER TO` is safer but more labor-intensive.
4. **Activation transfer**: `ALTER ... OWNER TO outbox_owner` for each staging object. Same privilege requirements apply.
5. **If `SET ROLE` is unavailable on Aiven**: The ownership transfer must be performed by a role that has the necessary privileges. `avnadmin` may be able to do this if it owns the objects or has superuser-like capabilities via `aiven_extras`. This is UNVERIFIED.

### 5.5 Workstream C verdict

| Item | Status |
|---|---|
| restore_login → staging_owner → outbox_owner model | DESIGNED |
| pg_restore default ownership behavior | VERIFIED (PostgreSQL 18 docs) |
| pg_restore --no-owner behavior | VERIFIED (PostgreSQL 18 docs) |
| REASSIGN OWNED scope (DB + shared objects) | VERIFIED (PostgreSQL 18 docs) |
| ALTER OWNER TO privileges (SET ROLE + CREATE) | VERIFIED (PostgreSQL 18 docs) |
| SET ROLE availability on Aiven | UNVERIFIED |
| Role membership grants on Aiven | UNVERIFIED |
| ALTER OWNER TO on Aiven | UNVERIFIED |
| REASSIGN OWNED on Aiven | UNVERIFIED |
| aiven_extras ownership-transfer functions | NOT AVAILABLE (only claim_public_schema_ownership documented) |
| Aiven migration guide (--no-owner recommendation) | VERIFIED (Aiven docs) |
| Practical design (--no-owner + per-object ALTER) | DESIGNED (feasibility on Aiven unproven) |

Conclusion: The ownership transfer model is architecturally sound and a practical design exists (`--no-owner` + per-object `ALTER OWNER TO`). However, the critical Aiven-specific capabilities (`SET ROLE`, `ALTER OWNER TO`, `REASSIGN OWNED`) are not documented for `avnadmin` and have not been verified. The design depends on these capabilities. Status: **UNVERIFIED on Aiven**.

## 6. Consolidated Feasibility Matrix

| Blocker | Resolution Status | Key Condition / Limitation |
|---|---|---|
| Connection Drain | PASS WITH CONDITIONS | Requires application-level write gating; database tools are supporting. Multi-criteria verification needed. |
| Database-Enforced Fencing | PASS WITH CONDITIONS | Design sound (`SELECT ... FOR UPDATE`); requires implementation, privilege revocation, and all write paths using fenced interface. |
| Ownership Transfer on Aiven | UNVERIFIED | Critical Aiven capabilities (`SET ROLE`, `ALTER OWNER TO`) not documented. Practical design exists but feasibility unproven. |

| Capability | Documented (PostgreSQL) | Documented (Aiven) | Verified (Read-Only) | Unverified |
|---|---|---|---|---|
| Admission block (ALLOW_CONNECTIONS) | Yes | No deviation stated | N/A (not tested) | Aiven-specific behavior |
| pg_terminate_backend | Yes | Permission constraints documented | N/A | Effectiveness on Aiven roles |
| Drain verification (multi-criteria) | Yes (components) | No | N/A | End-to-end drain sequence |
| SELECT ... FOR UPDATE row locking | Yes | No deviation stated | N/A | Aiven-specific behavior |
| Generation table + token | Designed | N/A | N/A | Not implemented |
| REASSIGN OWNED | Yes | No | N/A | Aiven availability |
| ALTER OWNER TO | Yes | No | N/A | Aiven availability |
| SET ROLE / membership | Yes | No | N/A | Aiven availability |
| --no-owner in pg_restore | Yes | Recommended by Aiven | N/A | N/A (standard tool) |

## 7. Remaining Blockers

1. **Aiven role management is the critical gap.** `SET ROLE`, role membership grants, `ALTER OWNER TO`, and `REASSIGN OWNED` are not documented for `avnadmin`. Without these, the ownership transfer chain cannot be confirmed to work on Aiven. This is the single biggest unresolved blocker.
2. **Drain requires application cooperation.** The database cannot enforce write cessation alone. If the application does not implement write gating, drain fails. This is an architectural dependency, not a technical impossibility.
3. **Fencing requires implementation and privilege management.** The design is sound but unimplemented. All write paths must use the fenced interface and direct write privileges must be revoked. This is an implementation effort, not a feasibility question.
4. **No Aiven environment was available for verification.** All Aiven findings are documentation-based. Read-only verification on a non-production Aiven instance would significantly reduce uncertainty.

## 8. Minimum Next Proof Required

To resolve the remaining blockers, the following proofs are needed (each requires separate authorization):

| Proof | What is needed | Minimum authorization |
|---|---|---|
| Aiven role management | A non-production Aiven PostgreSQL 18 instance with `avnadmin` access. Read-only queries to verify role capabilities (e.g., `SET ROLE` test, membership grant test). | Aiven account + non-production service (no production connection). |
| Aiven ownership transfer | Same instance. Test `ALTER ... OWNER TO` between two non-superuser roles created by `avnadmin`. | Aiven account + non-production service + explicit authorization to create test roles (still read-only in the sense of no production impact, but role creation is a change). |
| Drain end-to-end | A non-production PostgreSQL 18 instance (local or Aiven). Execute the full drain sequence (admission block → write cessation → session termination → verification). | Test database + authorization to terminate sessions. |
| Fencing implementation | A test database. Implement the generation table + fenced write function. Test token validation, generation bump, and concurrent write rejection. | Test database + authorization to create schema objects. |

Note: The user's stated restriction ("اجرای آزمایش تغییردهنده حتی در محیط Non-Production نیز خارج از محدوده است") means that even read-only role-management tests on Aiven require explicit separate authorization. This phase did not perform any such tests.

## 9. Overall Decision

Candidate C remains **BLOCKED**.

P2.13 provides practical, defensible resolution paths for all three blockers:
- Drain: achievable with application cooperation and multi-criteria verification.
- Fencing: design sound, requires implementation and privilege management.
- Ownership transfer: practical design exists, but Aiven-specific capabilities are unverified.

The single biggest unresolved blocker is Aiven role management (`SET ROLE`, membership grants, `ALTER OWNER TO`). Without verification that these work for `avnadmin`, the ownership transfer chain cannot be confirmed. This requires a non-production Aiven instance and explicit authorization for testing.

No single blocker is fully resolved. All three require either application cooperation, implementation effort, or Aiven-specific verification. Candidate C cannot advance until at least the Aiven role management question is answered.

## 10. Sources and Limitations

### Principal references

PostgreSQL 18:
- pg_stat_activity: https://www.postgresql.org/docs/18/monitoring-stats.html#MONITORING-PG-STAT-ACTIVITY-VIEW
- Server signaling functions: https://www.postgresql.org/docs/18/functions-admin.html#FUNCTIONS-ADMIN-SIGNAL
- ALTER DATABASE: https://www.postgresql.org/docs/18/sql-alterdatabase.html
- ALTER TABLE: https://www.postgresql.org/docs/18/sql-altertable.html
- Client connection defaults: https://www.postgresql.org/docs/18/runtime-config-client.html#RUNTIME-CONFIG-CLIENT-STATEMENT
- Explicit locking (row locks, advisory locks): https://www.postgresql.org/docs/18/explicit-locking.html
- Row security policies: https://www.postgresql.org/docs/18/ddl-rowsecurity.html
- CREATE POLICY: https://www.postgresql.org/docs/18/sql-createpolicy.html
- Trigger definition: https://www.postgresql.org/docs/18/trigger-definition.html
- Transaction isolation: https://www.postgresql.org/docs/18/transaction-iso.html
- Data consistency (serializable): https://www.postgresql.org/docs/18/applevel-consistency.html
- REASSIGN OWNED: https://www.postgresql.org/docs/18/sql-reassign-owned.html
- SET ROLE: https://www.postgresql.org/docs/18/sql-set-role.html
- GRANT: https://www.postgresql.org/docs/18/sql-grant.html
- pg_restore: https://www.postgresql.org/docs/18/app-pgrestore.html
- Transactions: https://www.postgresql.org/docs/18/tutorial-transactions.html
- Server shutdown: https://www.postgresql.org/docs/18/server-shutdown.html

Aiven:
- DBA-type tasks: https://aiven.io/docs/products/postgresql/concepts/dba-tasks-pg
- Manage service users: https://aiven.io/docs/products/postgresql/howto/manage-service-users
- Claim public schema ownership: https://aiven.io/docs/products/postgresql/howto/claim-public-schema-ownership
- Connection limits: https://aiven.io/docs/products/postgresql/reference/pg-connection-limits
- Connection pooling: https://aiven.io/docs/products/postgresql/concepts/pg-connection-pooling
- Manage pooling: https://aiven.io/docs/products/postgresql/howto/manage-pool
- Idle connections: https://aiven.io/docs/products/postgresql/reference/idle-connections
- Advanced parameters: https://aiven.io/docs/products/postgresql/reference/advanced-params
- Terminate long-running queries: https://aiven.io/docs/products/postgresql/howto/pg-long-running-queries
- Restore from backup: https://aiven.io/docs/products/postgresql/howto/restore-backup
- Migrate with pg_dump/pg_restore: https://aiven.io/docs/products/postgresql/howto/migrate-pg-dump-restore
- aiven-extras repository: https://github.com/aiven/aiven-extras

### Limitations

1. No Aiven account or service was created. All Aiven findings are documentation-based.
2. No read-only verification was performed on any Aiven instance.
3. Drain, fencing, and ownership transfer designs are architectural proposals, not implemented or tested.
4. All PostgreSQL behavior on Aiven is inferred from PostgreSQL documentation, not Aiven-verified.
5. No performance or load testing was performed.
6. The fencing design has not been tested for race conditions under concurrent load.

## 11. Publication

Only `docs/audits/phase_b1_p2_13_practical_blocker_resolution.md` is committed on branch `review/phase-b1-p2-13-practical-blocker-resolution`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
EOF
echo "written"