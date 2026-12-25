# P2.12.4 — Activation Safety & Data Loss Prevention

## 1. Git Baseline and Commit

- Repository: `jkiani89/middle-east-news-bot`
- Branch: `review/phase-b1-p2-12-4-activation-safety`
- Parent commit (verified before branch creation): `4ee46d7eed8f21007c6664e99fe9e202aeaefc71` (P2.12.3 report)
- Base HEAD verified: `4ee46d7eed8f21007c6664e99fe9e202aeaefc71` (matches required parent)
- Workspace status before work: untracked `b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch` (pre-existing, untouched)
- No tracked files modified during this phase except the report file.
- Only allowed file created: `docs/audits/phase_b1_p2_12_4_activation_safety.md`

## 2. Scope and Method

This phase analyzes the safety of Candidate C's Activation mechanism, focusing on data loss prevention, late writes, stale session interference, and ambiguous activation of a new generation. This is an architectural analysis based on documentation review. No operational proof or Migration is performed.

Method:
- Review of official PostgreSQL 18 documentation (pg_stat_activity, session states, prepared statements, cached plans, advisory locks, prepared transactions, locking, timeouts, connection draining).
- Review of official Aiven documentation (connection management, session limits, lock behavior, prepared transactions, backend management).
- Reference to prior reports P2.4 through P2.12.3 (Rename semantics, validator coverage, Aiven compatibility).
- No Aiven account or service was created. No connection to any Aiven or Production environment was made. No Schema, Role, Permission, or setting was changed.

## 3. Workstream A — Real Drain

### 3.1 pg_stat_activity and session states

PostgreSQL 18 `pg_stat_activity` has one row per server process. Key columns: `pid`, `usename`, `datname`, `application_name`, `backend_type`, `state`, `xact_start`, `query_start`, `state_change`, `wait_event_type`, `wait_event`, `query`, `backend_xid`, `backend_xmin`. [PostgreSQL 18 pg_stat_activity]

Documented `state` values: `active` (executing a query), `idle` (waiting for new command), `idle in transaction` (in a transaction, not executing), `idle in transaction (aborted)`, `fastpath function call`, `disabled` (tracking disabled), `starting` (backend startup). [PostgreSQL 18 pg_stat_activity]

Superusers and members of `pg_read_all_stats` can see all session information. Other users see session existence and general properties but not all details. [PostgreSQL 18 statistics]

### 3.2 Detecting active writes and transactions

- `state = 'active'` means a query is being executed. It does not mean the query is writing.
- `xact_start IS NOT NULL` means an active transaction exists (including idle-in-transaction). It does not mean the transaction has written data.
- `backend_xid` is the top-level transaction ID "if any." It is not a complete "transaction exists" test.
- There is no documented per-session "is writing" flag in `pg_stat_activity`.
- Query text inspection is only a heuristic: text can be truncated (default 1024 bytes, configurable via `track_activity_query_size`), and text alone does not establish whether a statement modifies data.

Finding: `pg_stat_activity` can identify active and idle-in-transaction sessions, but cannot reliably distinguish read-only from write transactions. Empty `pg_stat_activity` is necessary but not sufficient proof of complete drain.

### 3.3 Cancel vs terminate

- `pg_cancel_backend(pid)`: sends a cancellation signal for the current query. Does not disconnect the session.
- `pg_terminate_backend(pid [, timeout])`: terminates the session. With zero/omitted timeout, returns `true` only if the signal was sent (not if the process exited). With positive timeout in milliseconds, waits and reports whether termination occurred.
- By default restricted to superusers. Signaling requires membership in the role that owns the backend or `pg_signal_backend` privilege. Superuser backends can only be signaled by superusers. [PostgreSQL 18 server signaling functions]

### 3.4 Connection draining

Two documented mechanisms with different scope:
- Smart server shutdown (`pg_ctl stop -m smart` or SIGTERM): disallows new connections and waits for existing clients to disconnect. This is a server shutdown, not a live-session drain. [PostgreSQL 18 server shutdown]
- `ALTER DATABASE dbname ALLOW_CONNECTIONS false`: prevents new connections to that database. Does not terminate existing sessions. [PostgreSQL 18 ALTER DATABASE]

No single documented SQL command gracefully drains all existing connections while keeping the server online. To complete a database-level drain: block new connections, then wait for or terminate existing sessions separately.

### 3.5 Timeout settings

- `statement_timeout`: aborts a statement exceeding the limit (from command arrival to completion). Zero disables. [PostgreSQL 18 client connection defaults]
- `idle_in_transaction_session_timeout`: terminates a session idle inside an open transaction. Prevents long-idle transactions from holding locks and delaying vacuum. [PostgreSQL 18 client connection defaults]
- `lock_timeout`: aborts a statement if lock acquisition exceeds the limit. Applies per lock attempt. [PostgreSQL 18 client connection defaults]
- A nonzero `statement_timeout` makes a `lock_timeout` of equal or greater duration largely ineffective (statement timeout fires first).
- Docs caution against setting these globally in `postgresql.conf` (affects all sessions).

### 3.6 Aiven connection management

- `max_connections` varies by plan: Developer 15, Free 20, Hobbyist 25, Startup/Business/Premium-4 100, -8 200, -16 400, -32 800, -64+ 1000. Aiven may reserve connections for management. Configurable from 25 to 60,000 with service restart. [Aiven connection limits]
- Aiven offers PgBouncer in session, transaction, and statement modes. Transaction pooling releases server connection after each transaction. Session pooling supports all PostgreSQL features. Pooling available on Startup plans or higher. [Aiven connection pooling]
- Aiven documents TCP keepalive defaults (180s idle, 6 probes, 10s interval) for detecting dead peers, not idle sessions. [Aiven idle connections]
- Aiven documents `idle_in_transaction_session_timeout` with 24-hour default in troubleshooting. PgBouncer `server_idle_timeout` defaults to 600s for idle pooled connections. [Aiven advanced parameters]
- No Aiven-documented connection-draining guarantee or procedure for maintenance/restarts. Aiven advises clients to reconnect and resolve DNS on connection (address can change during failover). [Aiven idle connections]
- Aiven does not terminate customer queries automatically. Manual termination via `pg_terminate_backend(pid)` or Console. Permission error possible; caller must be member of the role whose process is being terminated or have `pg_signal_backend`. [Aiven terminate long-running queries]
- Aiven exposes `deadlock_timeout` (default 1000ms), `max_locks_per_transaction`, and predicate-lock settings. No documented deviation from PostgreSQL lock semantics. [Aiven advanced parameters]

Finding: Drain on Aiven follows PostgreSQL semantics. No Aiven-specific draining mechanism exists. `pg_terminate_backend` is available but requires appropriate privileges (no superuser). Small plans have very few connections, constraining drain operations.

### 3.7 Workstream A verdict

| Item | Status |
|---|---|
| pg_stat_activity session identification | VERIFIED (PostgreSQL 18 docs) |
| Distinguish active vs idle vs idle-in-transaction | VERIFIED |
| Detect active writes specifically | NOT POSSIBLE via pg_stat_activity alone |
| pg_cancel_backend / pg_terminate_backend | VERIFIED |
| Connection draining (server-level) | VERIFIED (smart shutdown) |
| Connection draining (database-level, live) | NOT DOCUMENTED as single command |
| Timeout settings | VERIFIED |
| Aiven connection management | VERIFIED (with documented constraints) |
| Aiven draining mechanism | NOT DOCUMENTED (UNVERIFIED) |

Conclusion: Real drain cannot be guaranteed by emptying `pg_stat_activity` alone. A combination of blocking new connections, terminating or waiting for existing sessions, and application-level write cessation is required. The absence of an "is writing" flag means write detection must be application-level or use additional instrumentation.

## 4. Workstream B — Stale Sessions

### 4.1 Prepared statements

PostgreSQL `PREPARE` parses, analyzes, and rewrites the SQL at creation time. PostgreSQL re-analyzes and re-plans before use after relevant DDL changes. A table/schema rename is an `ALTER TABLE`/`ALTER SCHEMA` operation. [PostgreSQL 18 PREPARE, ALTER TABLE]

The docs do not spell out the exact post-rename result for a prepared statement. Because it is re-analyzed from query text, a statement using the old table/schema name would ordinarily be expected to fail unless that name resolves to another object. The docs do not explicitly state that prepared-statement relation references are stored by OID rather than name. [PostgreSQL 18 PREPARE, parser stage]

Finding: Prepared statements are re-analyzed and re-planned after relevant DDL changes. A prepared statement that explicitly references the old schema name may fail on re-execution if that name no longer resolves. A prepared statement using an unqualified name resolved via `search_path` depends on which objects are accessible under the current `search_path` after the rename. The exact outcome depends on qualified vs. unqualified references and `search_path` state; it cannot be stated categorically without a specific test.

### 4.2 Cached query plans

PostgreSQL invalidates cached plans when underlying objects change (DDL). A rename triggers plan invalidation. Subsequent execution re-plans. If the old name no longer exists, the re-plan fails. [PostgreSQL 18 PREPARE]

### 4.3 Advisory locks

- `pg_advisory_lock` is application-defined. PostgreSQL does not automatically connect it to a table or its rename. [PostgreSQL 18 explicit locking]
- Session-level advisory lock: persists until explicitly unlocked or the session ends. Rollback does not release it. Can outlive the transaction that performed a rename. [PostgreSQL 18 explicit locking]
- Transaction-level advisory lock: released at transaction end. No explicit unlock. [PostgreSQL 18 explicit locking]
- `ALTER TABLE` takes `ACCESS EXCLUSIVE` lock unless a subcommand specifies otherwise. [PostgreSQL 18 ALTER TABLE]

Finding: Advisory locks are not tied to schema/table identity. A session-level advisory lock acquired before rename persists after rename. If the application uses advisory locks as fencing tokens tied to a generation, the lock must be re-acquired or validated against the new generation after rename.

### 4.4 Prepared transactions (2PC)

`PREPARE TRANSACTION` detaches a transaction from its session for later `COMMIT PREPARED` or `ROLLBACK PREPARED`. The prepared transaction continues to hold its locks until resolved. This is distinct from SQL `PREPARE` for queries. [PostgreSQL 18 PREPARE TRANSACTION, two-phase]

Prepared transactions retain locks and can block rename (which needs `ACCESS EXCLUSIVE`). Any prepared transaction holding a lock on the target object must be resolved before rename can proceed.

### 4.5 Connection pooling

Prepared statements exist only for a database session. A statement prepared on one backend is not available on another. Pools that route work to different backends must prepare per session or use pool support. [PostgreSQL 18 PREPARE, protocol overview]

Session advisory locks have the same session lifetime. Returning a connection to a pool does not release a session-level advisory lock. Transaction-level advisory locks avoid this issue. [PostgreSQL 18 explicit locking]

### 4.6 Workstream B verdict

| Item | Status |
|---|---|
| Prepared statements after rename | May fail on re-execution (depends on qualified vs. unqualified references and search_path) |
| Cached plans after rename | Invalidated; re-plan required |
| Session-level advisory locks after rename | Persist (not tied to table identity) |
| Transaction-level advisory locks after rename | Released at transaction end |
| Prepared transactions (2PC) after rename | Hold locks; must resolve before rename |
| Connection pool prepared statements | Session-local; pool routing matters |

Conclusion: Stale sessions can retain prepared statements and advisory locks that reference the old schema. Prepared statements may fail on re-execution depending on explicit schema qualification, search_path, and which objects remain accessible after rename; neither universal failure nor silent redirection should be assumed. Session-level advisory locks persist and must be explicitly managed. Prepared transactions block rename until resolved. Connection pools must account for session-local state.

## 5. Workstream C — Fencing and Generation

### 5.1 Generation counter and fencing token

A generation counter increments on each activation. A fencing token is issued with each generation. Writers must include the token in every write. The database or application validates the token before accepting the write.

Two enforcement levels:
- Application-enforced: the application checks the token before writing. Requires all writers to cooperate. A non-cooperating writer (old worker, stale process) can bypass.
- Database-enforced: the database rejects writes with stale tokens. A trigger or constraint example alone does not establish race-free fencing; stale-token validation and the protected write must be serialized against generation changes within the same transactional protection boundary (e.g., locking the generation reference row before comparing the token). The exact atomic mechanism is not yet designed or proven.

Finding: Application-enforced fencing alone is insufficient for safety. Database-enforced fencing is needed to prevent non-cooperating writers from writing to the old generation. Both levels should be used together.

### 5.2 Preventing dual-write

Dual-write occurs when both old and new generations accept writes simultaneously. Prevention requires:
- A single coordinator that increments the generation atomically.
- All writers must observe the generation change before the new generation accepts writes.
- A grace period or drain phase where old generation stops accepting writes before new generation starts.

### 5.3 Old worker after generation bump

An old worker that does not observe the generation bump will continue writing with a stale token. If fencing is application-enforced only, the write succeeds. If database-enforced, the write is rejected (and the old worker must handle the rejection, e.g., by stopping or re-reading the generation).

### 5.4 Coordinator disconnect

If the coordinator disconnects or crashes during activation:
- The generation may be partially incremented (new generation created but not fully activated).
- Writers may be in an ambiguous state (some see new generation, some see old).
- Recovery requires: re-reading the current generation from a durable store, and ensuring only one generation is active.

### 5.5 Uncertain commit result

If the activation commit result is uncertain (network partition, timeout):
- The rename may or may not have committed.
- Writers cannot determine which generation is active.
- Resolution: re-query the database state (check if rename occurred) before proceeding. Do not assume commit succeeded or failed based on client-side timeout alone.

### 5.6 Workstream C verdict

| Item | Status |
|---|---|
| Generation counter + fencing token | CONCEPT VERIFIED (standard pattern) |
| Application-enforced protection | INSUFFICIENT alone |
| Database-enforced protection | REQUIRED for safety |
| Dual-write prevention | REQUIRES coordinator + drain phase |
| Old worker after generation bump | Rejected if DB-enforced; bypasses if app-only |
| Coordinator disconnect | Requires durable generation store + recovery |
| Uncertain commit result | Requires re-query before proceeding |

Conclusion: Fencing must be enforced at both application and database levels. Application-only fencing is a known anti-pattern for safety-critical activation. The database must reject stale-token writes independently of application cooperation.

## 6. Workstream D — Data Loss Analysis

### 6.1 Scenario table

| # | Scenario | Initial State | Failure Event | Effect on Data | Write Lost? | Recovery Possible? | Required Protection |
|---|---|---|---|---|---|---|---|
| D1 | Rename with active transaction | Transaction open on target table, rename issued | Rename blocks on ACCESS EXCLUSIVE lock; transaction continues | Rename waits; if transaction commits, rename proceeds; if transaction rolls back, rename proceeds | No (if rename waits) | Yes (rename proceeds after txn ends) | Drain before rename; lock_timeout to avoid indefinite wait |
| D2 | Write after incomplete drain | Some sessions not terminated; rename proceeds | Rename acquires lock; waiting sessions' writes block | Writes from unterminated sessions block on lock or fail | Possibly (if session terminated mid-write) | Partial (completed writes survive; in-flight writes may fail) | Terminate all sessions before rename; verify drain |
| D3 | Connection drop during activation | Activation in progress, client connection drops | Connection lost mid-transaction | Transaction rolls back (if not committed) or commits (if commit sent) | Depends on commit timing | If committed: yes (data survives); if not: write retried by client | Idempotent writes; client retry; transactional activation |
| D4 | Rollback during rename | Rename issued within transaction, then rollback | Transaction rolls back | Rename undone; schema/table name restored | No (rollback restores prior state) | Yes (automatic) | Transactional DDL (PostgreSQL supports rollback of ALTER) |
| D5 | Crash before/after commit | Crash during activation transaction | Server crash | If crash before commit: transaction rolls back on recovery. If crash after commit: committed. | No (crash before commit = rollback; crash after commit = committed) | Yes (PostgreSQL WAL recovery) | Transactional activation; WAL durability |
| D6 | Incomplete activation / uncertain commit | Activation commit result unknown (timeout, partition) | Client cannot determine if commit succeeded | Ambiguous state: generation may or may not be active | Possibly (if write was sent but result unknown) | Requires re-query of DB state before proceeding | Re-query DB state; do not assume; idempotent activation |
| D7 | DROP old generation before transfer confirmed | Old generation dropped prematurely | Data in old generation not yet transferred to new | Data loss after commit; not recoverable by transaction rollback | Yes (committed DROP is not rollback-reversible) | Conditional (backup/WAL Point-in-Time Recovery may restore pre-DROP state; requires separate restore effort, not in-place or immediate) | Confirm transfer before DROP; retention period; no auto-DROP; tested backup/WAL restore path |

### 6.2 Key findings

- PostgreSQL DDL is transactional. `ALTER ... RENAME` can be rolled back. This protects against partial activation (D4, D5).
- The biggest risk is D7: dropping the old generation before confirming all writes have transferred. A committed DROP is not reversible by transaction rollback, but backup/WAL Point-in-Time Recovery may restore pre-DROP state (with separate restore effort, not an in-place or immediate recovery).
- D6 (uncertain commit) requires re-querying database state, not assuming success or failure.
- D2 (incomplete drain) can cause in-flight writes to fail or block. Drain must be verified, not assumed.

Finding: The primary data loss risk is premature DROP (D7) and incomplete drain (D2). Transactional DDL protects against crash/rollback scenarios. Idempotent writes and re-query-on-uncertainty protect against network failures.

## 7. Workstream E — Ownership Chain

### 7.1 Model from P2.3 design

The design involves three roles:
- `restore_login`: performs restore operations (pg_restore into staging schema).
- `staging_owner`: owns the staging schema and restored objects.
- `outbox_owner`: owns the final outbox objects after activation.

### 7.2 Ownership questions

1. Who owns the staging schema? Likely `staging_owner` or `restore_login`. Must be explicitly defined.
2. Who owns restored objects? By default, `pg_restore` attempts to restore original ownership using `ALTER OWNER` or `SET SESSION AUTHORIZATION`. With `--no-owner`, ownership-restore commands are omitted and the user running `pg_restore` (typically `restore_login`) becomes the owner of created objects. This directly affects the `restore_login → staging_owner → outbox_owner` chain: without `--no-owner`, restored objects retain their original owners; with `--no-owner`, `restore_login` owns them and must transfer ownership to `staging_owner`/`outbox_owner`.
3. How does activation transfer ownership to `outbox_owner`? Via `REASSIGN OWNED` or `ALTER ... OWNER TO` for each object.
4. Does activation login need superuser? `ALTER ... OWNER TO` requires being the current owner or a superuser. `REASSIGN OWNED` requires privileges for corresponding ownership changes.

### 7.3 REASSIGN OWNED vs ALTER ... OWNER TO

- `REASSIGN OWNED BY old_role TO new_role`: reassigns ownership of **all** objects owned by `old_role` in the current database, plus shared objects such as databases and tablespaces. It is not scoped to a single schema (e.g., staging). Requires being a superuser or having the privileges to perform the corresponding ownership changes. [PostgreSQL 18 REASSIGN OWNED]
- `ALTER ... OWNER TO new_owner`: changes ownership of a specific object. Requires being the current owner or a superuser, and being able to `SET ROLE` to `new_owner`.

Difference: `REASSIGN OWNED` is bulk (all objects of a role across the database and shared objects). `ALTER OWNER TO` is per-object. Both require sufficient privileges. For `ALTER TABLE ... OWNER TO`, the executing role must be able to `SET ROLE` to the new owning role, and the new owning role must have `CREATE` privilege on the target table's schema. [PostgreSQL 18 ALTER TABLE] Neither is documented as available to `avnadmin` on Aiven for arbitrary role pairs.

### 7.4 Aiven constraints (from P2.12.3)

- No superuser access. `avnadmin` can create roles and manage GRANT/REVOKE. [Aiven DBA tasks]
- `SET ROLE` and role membership management are not documented for `avnadmin`. [Aiven DBA tasks, P2.12.3]
- Ownership transfer via `REASSIGN OWNED` or `ALTER OWNER TO` is not documented as an `avnadmin` capability. [P2.12.3]
- `aiven_extras` provides superuser-like functions for specific operations (e.g., claiming `public` schema ownership). [Aiven DBA tasks]

Finding: The ownership chain `restore_login → staging_owner → outbox_owner` cannot be assumed to work on Aiven without verification. The transfer mechanism (`REASSIGN OWNED` or `ALTER OWNER TO`) requires privileges that `avnadmin` may not have. This is UNVERIFIED on Aiven.

### 7.5 Workstream E verdict

| Item | Status |
|---|---|
| Staging schema/object ownership defined | MUST BE EXPLICITLY DEFINED |
| restore_login privileges | Must include CREATE on staging schema, USAGE on target DB |
| Activation login ownership transfer | Requires REASSIGN OWNED or ALTER OWNER TO |
| REASSIGN OWNED availability on Aiven | UNVERIFIED |
| ALTER OWNER TO availability on Aiven | UNVERIFIED |
| Transfer without superuser | UNVERIFIED on Aiven |
| Aiven constraints on ownership | DOCUMENTED (no superuser; SET ROLE undocumented) |

Conclusion: The ownership chain is architecturally necessary but its feasibility on Aiven is unproven. The design must specify who owns what at each stage, and the transfer mechanism must be verified on a real Aiven instance or via Aiven support.

## 8. Workstream F — Aiven Restore vs pg_restore

### 8.1 Two distinct operations

1. **Aiven Managed Backup Restore:** Aiven restores a managed backup by creating a new service (fork). The original service remains unchanged. In-place restore to an existing service is not supported. [Aiven restore from backup]

2. **PostgreSQL `pg_restore`:** A client tool that restores a custom-format archive into a target database. It can restore into specific schemas, tables, or the entire database. It operates on a live database connection. It is not a service-level operation. [PostgreSQL pg_restore]

### 8.2 Impact on Candidate C

- Candidate C's staging process uses `pg_restore` to load a backup into a staging schema within the target database. This is a client-level operation on a live database.
- Aiven's fork-based restore is a service-level operation that creates a new service. It does not affect `pg_restore`'s ability to operate on a live database.
- The Aiven limitation (no in-place service restore) only blocks architectures that depend on restoring a managed backup into an existing service. It does not block `pg_restore` into a staging schema.

Finding: Aiven's fork-based managed restore is NOT a blocker for Candidate C's `pg_restore`-based staging. These are different operations at different levels (service vs client). Conflating them would incorrectly classify `pg_restore` as unsupported.

### 8.3 Workstream F verdict

| Item | Status |
|---|---|
| Aiven managed restore (fork-based) | VERIFIED (creates new service) |
| In-place managed restore | NOT SUPPORTED |
| pg_restore into staging schema | NOT AFFECTED by Aiven managed restore limitation |
| Conflation risk | MITIGATED (operations are distinct) |

Conclusion: The Aiven managed restore limitation does not block Candidate C's staging process. `pg_restore` operates on a live database and is independent of Aiven's service-level fork-based restore.

## 9. Acceptance Criteria Responses

### AC1: Is real drain before Rename guaranteed?

No. `pg_stat_activity` can identify active and idle-in-transaction sessions but has no "is writing" flag. Drain requires: blocking new connections (`ALTER DATABASE ALLOW_CONNECTIONS false`), terminating or waiting for existing sessions (`pg_terminate_backend`), and application-level write cessation. Aiven has no documented draining mechanism. Status: **BLOCKED** (cannot be guaranteed by database introspection alone).

### AC2: What is old session behavior after Rename?

Prepared statements are re-analyzed after relevant DDL; those with explicitly qualified old schema names may fail on re-execution, while unqualified references resolved via `search_path` depend on accessible objects after rename. Cached plans are invalidated. Session-level advisory locks persist (not tied to table identity). Prepared transactions (2PC) hold locks and must be resolved before rename. Connection pools must account for session-local state. Status: **PASS WITH CONDITIONS** (behavior is documented but exact prepared-statement outcome depends on reference style and requires specific testing).

### AC3: How is write to old generation and dual-write prevented?

Requires database-enforced fencing (reject stale tokens at DB level), not just application-enforced. Dual-write prevention requires a single coordinator, atomic generation increment, and a drain phase. Application-only fencing is insufficient. Status: **PASS WITH CONDITIONS** (pattern is standard but requires DB-level enforcement).

### AC4: Where are the main data loss points?

Primary risks: (1) incomplete drain causing in-flight write failure (D2), (2) premature DROP of old generation before transfer confirmed (D7, not rollback-reversible; may be PITR-recoverable with separate restore effort), (3) uncertain commit result requiring re-query (D6). Transactional DDL protects against crash/rollback. Status: **PASS WITH CONDITIONS** (risks identified and mitigations defined).

### AC5: How is staging ownership transferred to outbox_owner?

Via `REASSIGN OWNED` or `ALTER ... OWNER TO` per object. Requires sufficient privileges. Feasibility on Aiven is unproven (no superuser, SET ROLE undocumented). Status: **UNVERIFIED on Aiven**.

### AC6: Which capabilities are documented on Aiven vs UNVERIFIED?

Documented: role creation, GRANT/REVOKE (avnadmin-owned objects), max_prepared_transactions (configurable with restart), connection limits, PgBouncer pooling, TCP keepalive, idle_in_transaction_session_timeout, pg_terminate_backend (with privilege constraints), PostgreSQL 18 availability, fork-based restore, curated extensions.

UNVERIFIED: SET ROLE, role membership management, REASSIGN OWNED, ALTER OWNER TO, connection draining, transaction/lock behavior (inferred from PG docs), atomic rename (inferred).

Status: **PASS WITH CONDITIONS** (documentation gaps identified).

### AC7: Does Candidate C architecture need redesign?

Partially. The architecture's reliance on role separation and ownership transfer is not proven on Aiven. The fencing and drain mechanisms need database-level enforcement, not just application-level. The DROP sequence needs a confirmed transfer gate. The pg_restore staging process is not affected by Aiven's fork-based restore limitation.

Status: **PASS WITH CONDITIONS** (specific gaps identified; no full redesign required, but Aiven-specific verification needed).

## 10. Overall Decision

Candidate C remains BLOCKED.

P2.12.4 identifies the following real blockers:
1. **Drain cannot be guaranteed by database introspection alone.** Application-level write cessation and verified session termination are required. No Aiven-specific draining mechanism exists.
2. **Database-enforced fencing is required.** Application-only fencing is insufficient for safety-critical activation.
3. **Premature DROP is not rollback-reversible.** A committed DROP cannot be undone by transaction rollback; backup/WAL Point-in-Time Recovery may restore pre-DROP state with separate restore effort. The old generation must not be dropped until transfer is confirmed.
4. **Ownership transfer on Aiven is unverified.** Role separation and `REASSIGN OWNED`/`ALTER OWNER TO` require privileges that `avnadmin` may not have.

Non-blocking findings:
- Transactional DDL protects against crash/rollback scenarios.
- `pg_restore` staging is not affected by Aiven's fork-based restore limitation.
- Stale session behavior is predictable and manageable.
- Prepared transactions require explicit configuration on Aiven (default 0, restart needed).

Next recommended focus: verify role management and ownership transfer on a non-production Aiven instance (if an account is available), or proceed to hidden dependency coverage (dynamic SQL, runtime-constructed names) if Aiven verification is deferred.

## 11. Limitations and Unproven Items

1. No Aiven account or service was created. Aiven findings are documentation-based only.
2. Transaction, locking, and atomicity behavior on Aiven is inferred from PostgreSQL documentation, not Aiven-verified.
3. Fencing and generation mechanisms are analyzed as architectural patterns, not implemented or tested.
4. Data loss scenarios are analyzed theoretically; no operational testing was performed.
5. Ownership chain feasibility on Aiven is UNVERIFIED.
6. No performance or load testing was performed.

## 12. Cleanup

No disposable environment was created in this phase. No clusters, databases, or files outside the repository were created. Pre-existing untracked files (`b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch`) were not touched.

## 13. Sources

Principal official references (URLs and titles):

PostgreSQL 18:
- pg_stat_activity view: https://www.postgresql.org/docs/18/monitoring-stats.html#MONITORING-PG-STAT-ACTIVITY-VIEW ("PostgreSQL 18 — pg_stat_activity")
- Server signaling functions (pg_cancel_backend, pg_terminate_backend): https://www.postgresql.org/docs/18/functions-admin.html#FUNCTIONS-ADMIN-SIGNAL ("PostgreSQL 18 — Server Signaling Functions")
- Server shutdown: https://www.postgresql.org/docs/18/server-shutdown.html ("PostgreSQL 18 — Server Shutdown")
- ALTER DATABASE: https://www.postgresql.org/docs/18/sql-alterdatabase.html ("PostgreSQL 18 — ALTER DATABASE")
- ALTER TABLE: https://www.postgresql.org/docs/18/sql-altertable.html ("PostgreSQL 18 — ALTER TABLE")
- Client connection defaults (statement_timeout, idle_in_transaction_session_timeout, lock_timeout): https://www.postgresql.org/docs/18/runtime-config-client.html#RUNTIME-CONFIG-CLIENT-STATEMENT ("PostgreSQL 18 — Client Connection Defaults")
- PREPARE: https://www.postgresql.org/docs/18/sql-prepare.html ("PostgreSQL 18 — PREPARE")
- PREPARE TRANSACTION: https://www.postgresql.org/docs/18/sql-prepare-transaction.html ("PostgreSQL 18 — PREPARE TRANSACTION")
- Two-phase transactions: https://www.postgresql.org/docs/18/two-phase.html ("PostgreSQL 18 — Two-Phase Transactions")
- Explicit locking / advisory locks: https://www.postgresql.org/docs/18/explicit-locking.html ("PostgreSQL 18 — Explicit Locking")
- REASSIGN OWNED: https://www.postgresql.org/docs/18/sql-reassign-owned.html ("PostgreSQL 18 — REASSIGN OWNED")
- pg_restore: https://www.postgresql.org/docs/18/app-pgrestore.html ("PostgreSQL 18 — pg_restore")
- Parser stage: https://www.postgresql.org/docs/18/parser-stage.html ("PostgreSQL 18 — Parser Stage")
- Protocol overview: https://www.postgresql.org/docs/18/protocol-overview.html ("PostgreSQL 18 — Protocol Overview")
- Transactions: https://www.postgresql.org/docs/18/tutorial-transactions.html ("PostgreSQL 18 — Transactions")

Aiven:
- DBA-type tasks / privileges: https://aiven.io/docs/products/postgresql/concepts/dba-tasks-pg ("Aiven — DBA-type tasks and privileges")
- Manage service users: https://aiven.io/docs/products/postgresql/howto/manage-service-users ("Aiven — Manage service users")
- Claim public schema ownership: https://aiven.io/docs/products/postgresql/howto/claim-public-schema-ownership ("Aiven — Claim public schema ownership")
- Connection limits by plan: https://aiven.io/docs/products/postgresql/reference/pg-connection-limits ("Aiven — Connection limits by plan")
- Connection pooling: https://aiven.io/docs/products/postgresql/concepts/pg-connection-pooling ("Aiven — Connection pooling")
- Manage connection pooling: https://aiven.io/docs/products/postgresql/howto/manage-pool ("Aiven — Manage connection pooling")
- Idle connections / keep-alive: https://aiven.io/docs/products/postgresql/reference/idle-connections ("Aiven — Idle connections")
- Advanced parameters (max_prepared_transactions, idle_in_transaction_session_timeout, deadlock_timeout, max_locks_per_transaction): https://aiven.io/docs/products/postgresql/reference/advanced-params ("Aiven — Advanced parameters")
- Out-of-shared-memory troubleshooting: https://aiven.io/docs/products/postgresql/troubleshooting/troubleshooting-fatal-out-of-shared-mem ("Aiven — Out of shared memory")
- Terminate long-running queries: https://aiven.io/docs/products/postgresql/howto/pg-long-running-queries ("Aiven — Terminate long-running queries")
- Restore from backup: https://aiven.io/docs/products/postgresql/howto/restore-backup ("Aiven — Restore from backup")
- Service rename: https://aiven.io/docs/products/postgresql/howto/rename-service ("Aiven — Rename service")
- Version lifecycle: https://aiven.io/docs/products/postgresql/reference/version-lifecycle ("Aiven — Version lifecycle")
- Supported extensions: https://aiven.io/docs/products/postgresql/reference/list-of-extensions ("Aiven — Supported extensions")
- Per-version extension list: https://aiven.io/docs/products/postgresql/reference/list-of-extensions-for-each-version ("Aiven — Extensions per version")
- Backups: https://aiven.io/docs/products/postgresql/concepts/pg-backups ("Aiven — Backups")
- Migration with pg_dump/pg_restore: https://aiven.io/docs/products/postgresql/howto/migrate-pg-dump-restore ("Aiven — Migrate with pg_dump/pg_restore")
- Manual backups: https://aiven.io/docs/products/postgresql/howto/create-manual-backups ("Aiven — Manual backups")

Note: PostgreSQL-documented behavior is cited from official PostgreSQL 18 documentation. Aiven-specific behavior is cited from official Aiven documentation. Items marked UNVERIFIED are not documented by either source and were not tested.

## 14. Publication

Only `docs/audits/phase_b1_p2_12_4_activation_safety.md` is committed on branch `review/phase-b1-p2-12-4-activation-safety`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
EOF
echo "written"