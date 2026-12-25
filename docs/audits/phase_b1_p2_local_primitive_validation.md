# P2 — Local PostgreSQL Primitive Validation

## 1. Safety Statement

This report records an isolated local PostgreSQL proof-of-concept.
It is not production readiness.
It does not authorize implementation, migration, backup, restore, merge, commit, push, or deploy.

Baseline design: V9.3.
Baseline commit: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`.
PostgreSQL version tested: `PostgreSQL 18.7 (Ubuntu 18.7-1.pgdg24.04+5)`.

All tests ran on a disposable local cluster at `127.0.0.1:55433`.
No production, Aiven, GitHub, or B2 system was accessed.

## 2. Environment

- Data directory: `/tmp/scratchpad/p2pgdata` (deleted after evidence collection).
- Database: `p2test`.
- Authentication: local trust, loopback only.
- Test objects: `gate`, `protected_writes`, `anchor_counter`, `anchor_record`, `backup_ledger`, `object_store_model`.

## 3. Experiment 1 — Restore / Revocation Fencing

### 3.1 Primitive Tested

- Row-level locking with `SELECT ... FOR UPDATE`.
- Monotonic `fencing_token` and `version`.
- Time-bound lease with `lease_expiry`.
- Destination-side enforcement function `apply_restore()`.

### 3.2 Minimal Model

`gate` stores:
- `gate_state`: `open`, `held`, or `blocked`.
- `holder_id`.
- `lease_expiry`.
- `version`.
- `fencing_token`.

`apply_restore(backup_id, token, payload)`:
1. Locks the gate row.
2. Requires `gate_state = 'held'`.
3. Requires a non-expired lease.
4. Requires supplied token to equal current `fencing_token`.
5. Inserts into `protected_writes` only if all checks pass.

### 3.3 Procedures and Results

1. Restore holder acquired a lease.
   - Result: `fencing_token = 1`.
2. Revocation attempted while the lease was active.
   - The update waited on the row lock and timed out.
   - Result: timeout, exit code 124.
   - Gate remained `held` with token 1.
3. Revocation attempted after lease expiry.
   - Result: `fencing_token = 2`.
   - Gate became `blocked`.
4. Stale token 1 was supplied after revocation advanced the token.
   - Result: `ERROR: stale fencing token: supplied=1 current=2`.
5. Gate was set `held` with token 2, then token 1 was supplied.
   - Result: `ERROR: stale fencing token: supplied=1 current=2`.
6. A holder process was killed while holding a transaction.
   - The transaction rolled back.
   - The row lock was released.
   - After lease expiry, revocation acquired `fencing_token = 3`.
7. Protected writes after all adverse cases.
   - Result: `0` rows.

### 3.4 Classification

`PASS WITH CONDITIONS`

The destination-side function rejected the stale token under adverse conditions.
The condition is that every destination write path must use this enforcement transaction.
A process that bypasses the check or caches an old token cannot be stopped by the database alone.

## 4. Experiment 2 — Atomic Anchor Sequence

### 4.1 Primitive Tested

- One counter row per `backup_id`.
- Atomic increment with row locking.
- Anchor record insertion in the same transaction.
- Hash-chain linkage.
- Idempotency by `operation_id`.

### 4.2 Minimal Model

`anchor_counter` stores one `seq` per `backup_id`.
`anchor_record` stores:
- `backup_id`
- `anchor_seq`
- `operation_id` (unique per backup)
- `record_type`
- `previous_anchor_hash`
- `record_hash`
- ledger references

`allocate_anchor()`:
1. Returns the existing record if `operation_id` already exists.
2. Inserts a counter row if missing.
3. Increments `seq` with a row lock.
4. Reads the latest committed record hash.
5. Computes the new record hash.
6. Inserts the anchor record.
7. Returns the new sequence and hash.

All steps run in one transaction.

### 4.3 Procedures and Results

1. Concurrency test with 20 clients.
   - Successful clients: `20 / 20`.
   - Rows: `20`.
   - Minimum sequence: `1`.
   - Maximum sequence: `20`.
   - Distinct sequences: `20`.
   - Gaps: `0`.
2. Rollback test.
   - Before rollback: `20` rows, counter `20`.
   - Allocation ran, then `ROLLBACK`.
   - After rollback: `20` rows, counter `20`.
3. Process interruption test.
   - Before interruption: `21` rows, counter `21`.
   - Allocation started, then the client was killed.
   - After interruption: `21` rows, counter `21`.
4. Duplicate operation ID test.
   - First call allocated sequence `21`.
   - Second call with the same `operation_id` returned sequence `21` and the same hash.
   - Stored rows for that operation ID: `1`.
5. Hash-chain consistency test.
   - Broken links: `0`.
   - Total records: `21`.
   - Minimum sequence: `1`.
   - Maximum sequence: `21`.

### 4.4 Uniqueness, Monotonicity, and Gaps

- Uniqueness was enforced by the primary key on `(backup_id, anchor_seq)`.
- Monotonicity was enforced by the locked counter update.
- Gap-free behavior was observed for committed and rolled-back transactions.
- A PostgreSQL `SEQUENCE` was not used.
- PostgreSQL sequences can have gaps after rollback or crash.
- This prototype avoids that by updating a counter row in the same transaction as the record insert.

### 4.5 Classification

`PASS WITH CONDITIONS`

The required safety property was demonstrated for this isolated PostgreSQL model.
The condition is that production use still requires the same transactional primitive and crash-recovery validation.

## 5. Experiment 3 — Backup ID Atomic Uniqueness

### 5.1 Primitive Tested

- Primary key uniqueness on `backup_id`.
- Atomic reservation with conflict handling.
- Retry behavior by `operation_id`.
- Collision reporting.
- Conditional object creation in a local model.

### 5.2 Minimal Model

`backup_ledger` stores:
- `backup_id` (primary key)
- `operation_id` (unique)
- `status`

`reserve_backup(backup_id, operation_id)`:
1. Inserts the row.
2. On unique violation, reports whether the same operation already owns the ID or a different operation collides.

### 5.3 Procedures and Results

1. Concurrent reservation test with 20 clients.
   - Same `backup_id`.
   - Different `operation_id` values.
   - Result: `1` reserved, `19` collisions.
   - Ledger rows for that backup ID: `1`.
2. Retry test.
   - First call returned `reserved`.
   - Retry with the same `operation_id` returned `retry: already reserved by same operation`.
   - A different `operation_id` returned `collision`.
   - Ledger rows remained `1`.
3. Conditional object creation model.
   - First insert stored `hash-a`.
   - Second insert with the same object key inserted `0` rows.
   - Stored hash remained `hash-a`.

### 5.4 Object Storage Separation

The PostgreSQL test proves database uniqueness.
It does not prove Backblaze B2 or GitHub behavior.
Object storage behavior must be tested separately against the actual service APIs.

### 5.5 Classification

`PASS WITH CONDITIONS`

Database-level atomic uniqueness was demonstrated.
The condition is that the final ledger must use an equivalent primitive and the object storage path must be tested separately.

## 6. Final Classification

| Primitive | Classification |
|---|---|
| Restore / Revocation Serialization | `PASS WITH CONDITIONS` |
| Atomic Anchor Sequence | `PASS WITH CONDITIONS` |
| Backup ID Atomic Uniqueness | `PASS WITH CONDITIONS` |

## 7. Known Limitations

- All results come from one local PostgreSQL instance.
- No production or managed database was tested.
- No real B2 or GitHub write was performed.
- Object storage behavior remains unverified.
- The safety of restore writes depends on all write paths using the enforcement transaction.
- Anti-rollback detection still requires an independent witness.
- Free-tier limits were not measured in this experiment.

## 8. Cleanup

After evidence collection, the local PostgreSQL cluster was stopped.
The disposable data directory was removed.
Only this report remains.
No repository files were committed or pushed.
No production or external system was changed.
No secrets were requested or stored.
