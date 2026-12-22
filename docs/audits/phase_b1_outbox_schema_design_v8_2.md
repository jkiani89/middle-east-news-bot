# Phase B-1 — Telegram Outbox Design V8.2 (Gate Lock, Ledger, UUID Epoch, Incident Semantics, Backup/Restore Integrity)

Status: Design revision — supersedes V8.1 for architecture review only; NOT implementation authorization
Repository: jkiani89/middle-east-news-bot
Branch: phase-a-atomic-article-claim
HEAD expected and observed at B-1H.2 start: f45e6ac625ae96e28e18d4e9c9ede9545b73eddb
Parent: 488a62c120949ab1dcaf7b74f84f85a12c6847cb
Baseline documents: docs/audits/phase_b1_outbox_schema_design_v8.md and docs/audits/phase_b1_outbox_schema_design_v8_1.md
Review date: 2026-12-22
Scope: Design only. No code, SQL, migration, database or Aiven connection, Telegram send, backup, restore, prune, secret change, package change, commit, push, PR, merge, or deploy.

Evidence classes used in this document: VERIFIED IN CODE, VERIFIED IN DOCUMENTATION, VERIFIED LOCALLY, VERIFIED ON AIVEN, INFERRED, UNVERIFIED.

- VERIFIED IN CODE means the cited repository file at the baseline shows it. It does not prove a secret value or a running identity.
- VERIFIED IN DOCUMENTATION means a repository document or a cited official PostgreSQL/GitHub/Aiven page states it.
- VERIFIED LOCALLY was not used for new runtime tests in this phase; no database connection, SQL, backup, restore, or test was run. The only local observations are Git status, file existence, and SHA-256 of the untracked patch.
- VERIFIED ON AIVEN is used only for cited B-1D historical read-only facts. No Aiven connection was made in this phase.
- No exactly-once guarantee for Telegram delivery is claimed.

---

## 1. Executive Summary

V8.2 makes five bounded architecture corrections to V8.1. It does not change the V7/V8 security boundary, single-database Outbox model, retry contract, or B-1C scope.

1. **Gate Lock and send race.** `start_part_attempt` and `close_delivery_gate` use the same singleton gate row with an explicit row-lock protocol. `start_part_attempt` locks the gate row first with `FOR SHARE`, re-reads `is_open` and the current epoch inside that same transaction, then locks Delivery/Part and inserts the Part-Attempt. `close_delivery_gate` locks the same row with `FOR UPDATE` (the UPDATE itself) and increments `gate_generation`. The linearization point of close is the commit of that gate update; after it, no new send authorization can commit. A previously committed authorization is not cancelled by closing the gate; it is treated as an in-flight authorization and handled by the Restore Quiescence Protocol, not by a claim that "no HTTP is running".
2. **Restore Incident Ledger.** The ledger is a provider-independent append-only, tamper-evident event log outside the Production DB and independent of the database backup lifecycle. A simple hash chain is not sufficient. A separate Trust Anchor (checkpoint) in an independent store with separate credentials/authority is required. Write must be confirmed by read-back before any destructive restore; if the ledger or anchor is unavailable or unverifiable, restore does not start and gates stay closed. Local runner storage is only a temporary buffer.
3. **Publication Epoch without collision.** Numeric `publication_epoch` is replaced by a non-repeatable `publication_epoch_id UUID`. A new UUID is generated with a cryptographically secure generator, recorded in the ledger and checkpointed before it is applied to the restored DB while the gate is closed. Retry uses the same recorded UUID; no second UUID is generated. Ordering is taken from ledger history, not UUID comparison. Epoch fencing complements quiescence; it does not cancel an already-authorized HTTP request.
4. **Resolved / Unresolved semantics.** Three concepts are separated: incident operational status, per-candidate reconciliation status, and per-candidate publication eligibility. `resolved` has a testable definition. `blocked` remains while any candidate is unresolved. `quarantined` is an explicit owner decision to never republish an ambiguous candidate; it is not proof of "not sent" and does not erase the ambiguity. Owner risk acceptance cannot convert unknown into known or make an incident `resolved`. Incidents may be operationally resolved while a quarantined candidate remains permanently ineligible.
5. **Backup manifest and restore error handling.** Every restorable backup has an independent manifest with backup ID, metadata, file size, SHA-256, completion state, and tool/schema metadata. The manifest is stored outside the backup file and outside the DB. A backup becomes restorable only after dump validation, hash, upload/read-back verification, manifest persistence, and ledger registration all succeed. Restore preflight verifies manifest, hash, size, archive readability, `pg_restore --list`, DB/version match, ledger/anchor validity, gates closed, and recorded quiescence before starting. Restore uses `--single-transaction` (which implies `--exit-on-error`; PostgreSQL 18 `pg_restore` docs, https://www.postgresql.org/docs/18/app-pgrestore.html) for the in-place path without `--jobs` or `--create`; any failure rolls back or is treated as failed/unverified and cannot lead to gate reopen. The current script gaps are recorded as VERIFIED IN CODE; no script is changed here.

Fixed design decisions (not reopened):

- DB Gate alone cannot cancel an already-authorized HTTP request.
- Restore does not start without a valid independent ledger and trust anchor.
- A new non-repeatable UUID epoch is required after restore; numeric `greatest(...) + 1` is not used.
- Owner risk acceptance does not turn ambiguity into fact.
- Backup without a valid independent manifest and verifiable SHA-256 is not a restorable backup.
- Incomplete or unverified restore never permits gate reopen.

Final status: **PARTIAL — OPEN DECISIONS** (external provider/Aiven facts remain UNVERIFIED; architecture and minimum requirements are defined).

---

## 2. Baseline and Scope

### 2.1 Baseline record (VERIFIED LOCALLY)

Recorded before creating this file:

| Item | Observed |
|---|---|
| Branch | `phase-a-atomic-article-claim` |
| HEAD | `f45e6ac625ae96e28e18d4e9c9ede9545b73eddb` |
| HEAD parent | `488a62c120949ab1dcaf7b74f84f85a12c6847cb` |
| Tracked modified files | none (`git diff --name-only` empty) |
| Staged files | none (`git diff --cached --name-only` empty) |
| Untracked files before this document | `phase_a_evidence.patch` |
| `phase_a_evidence.patch` SHA-256 | `f33464e6c9184377d82f9442f63640e4cffd08f585cd15f9709ad63031ca1c3c` |
| V8 file | present: `docs/audits/phase_b1_outbox_schema_design_v8.md` (72614 bytes) |
| V8.1 file | present: `docs/audits/phase_b1_outbox_schema_design_v8_1.md` (142642 bytes) |

HEAD matches the required baseline. No Git state adjustment was made. `phase_a_evidence.patch` was not touched.

### 2.2 Files inspected for evidence

- V8 and V8.1 (full baseline documents).
- `scripts/backup.sh`, `scripts/restore.sh`, `scripts/restore_drill.sh`, `scripts/prune_backups.sh`, `scripts/migrate_with_backup.sh`, `scripts/resolve_backup_storage.sh`.
- `.github/workflows/backup.yml`, `.github/workflows/restore-drill.yml`, `.github/workflows/cron.yml`, `.github/workflows/daily_card_test.yml`.
- `docs/BACKUP_RESTORE.md`, `docs/DEPLOYMENT.md`.
- Telegram paths: `app/telegram/publisher.py`, `app/notifications/alerts.py`, `app/processors/pipeline.py`, `app/scheduler/jobs.py`, `scripts/run_once.py`, `scripts/dev_only/send_daily_card.py`, `scripts/dev_only/send_test_alert.py`.

Observed current code facts relevant to this revision:

- `scripts/backup.sh` uses `pg_dump -Fc`, checks non-empty output, validates with `pg_restore --list`, uploads via `rclone copy`, verifies remote byte size, and deletes the local temp file. It does **not** compute or store SHA-256, and it does **not** create or register a manifest. VERIFIED IN CODE.
- `scripts/restore.sh` uses `pg_restore -d "$SYNC_DB_URL" --clean --if-exists < "$TMP_PATH"` with `set -euo pipefail`. It does not pass `--exit-on-error` or `--single-transaction`, does not verify a manifest/hash, does not close a DB gate, and deletes the temp file after restore. VERIFIED IN CODE.
- `scripts/restore_drill.sh` uses `--no-owner --no-privileges --exit-on-error` on a throwaway local DB and checks only `public` tables. VERIFIED IN CODE.
- `scripts/prune_backups.sh` is manual (`--yes` required); no workflow invokes it. VERIFIED IN CODE.
- `backup.yml` and `cron.yml` use `secrets.DATABASE_URL`; no dedicated backup secret and no `environment:` block exist. Actual secret role is UNVERIFIED. VERIFIED IN CODE for names only.
- All current Telegram send paths are legacy and do not read `OUTBOX_PUBLISH_ENABLED`; no publication fence exists in code. VERIFIED IN CODE.

### 2.3 Scope (B-1C, unchanged)

Inside Outbox: Immediate public; Immediate `admin_preview`; Daily Report channel; Daily Report `admin_summary`; Scheduled slot channel; Slot admin report; Scheduled Daily Card; Flag Alert after stable batch identity.

Outside Outbox (unchanged): Admin Operational Alerts; Dev/Test Alerts; Test/manual Daily Card scripts; Telegraph creation; News collection; AI analysis. These paths remain out of Outbox scope but must be stopped during an incident by the shared external fence or explicit disablement; they do not become Outbox Deliveries.

### 2.4 Preserved constraints

- Single database; no 2PC, no `PREPARE TRANSACTION`, no `COMMIT PREPARED`, no `ROLLBACK PREPARED`, no `max_prepared_transactions`, no second PostgreSQL service or Restore DB.
- Function-only runtime: `outbox_worker` has no direct SELECT/INSERT/UPDATE/DELETE on Outbox tables; backup uses a separate read-only identity.
- `unknown` is never automatically retried; ambiguous outcome fails closed.
- No data from `original_text` or `ai_payload` is deleted by this design (retention rules unchanged; design only).
- No paid service, trial, plan change, or new permanent external service.
- No exactly-once claim.
- No modification of V8/V8.1 or any existing file; this file is the only new artifact.

---

## 3. Relationship to V8 and V8.1

V8.2 keeps V8.1 decisions unless one of the five defects requires a change:

| V8.1 element | V8.2 status | Change |
|---|---|---|
| Single DB, no 2PC, B-1C scope, retry contract, function-only roles | KEEP | None |
| V8.1 Restore Incident model, external ledger requirement, state machine, 10-case matrix | KEEP + strengthen | Ledger durability/trust anchor made mandatory; candidate statuses and incident semantics clarified; matrix re-expressed with new statuses |
| Gate close/open, `is_open`, generation fields | KEEP + extend | Exact lock protocol, lock order, linearization point; `publication_epoch` replaced by UUID `publication_epoch_id`; `gate_generation` stays bigint for transition ordering/audit |
| `claim_delivery`, `start_part_attempt`, `record_part_result`, `mark_expired_delivery_unknown` boundaries | KEEP + clarify | `start` locks gate row first; result recording independent of gate/epoch; claim also gate-first; lock order defined for all functions |
| External gate `OUTBOX_PUBLISH_ENABLED`, quiescence, active-run limitation | KEEP | Runbook ordering tightened: ledger secured + quiescence confirmed before destructive restore; Gate Close never claims no in-flight HTTP |
| `synchronous_commit=on` for all Outbox boundary functions | KEEP | Gate row locks do not change durability rule; all state-changing functions remain MUST on |
| Backup identity UNVERIFIED, dedicated backup/restore roles, backup reader/writer separation | KEEP | Restore preflight requires manifest/hash; backup manifest independent |
| V8.1 `publication_epoch bigint`, `greatest(restored, last_known)+1`, OD-14 epoch rule | SUPERSEDED | UUID epoch; no numeric comparison; ledger history for ordering |
| V8.1 `resolved` allowed with "explicit unresolved-acknowledged block", owner acceptance ambiguity | CORRECTED | `blocked` while any unresolved candidate; `quarantined` is a candidate decision, not fact; risk acceptance cannot resolve |
| V8.1 Backup protocol (no manifest/hash) | CORRECTED | Independent manifest + SHA-256 + read-back + ledger registration; restore preflight and single-transaction/exit-on-error |
| V8.1 `pg_restore` behavior relied on script defaults | CORRECTED | Explicit `--single-transaction` (implies `--exit-on-error`), no `-j`, no `-C`; failure handling and rollback/verification rules |
| V8.1 retention/capacity thresholds | KEEP | Not changed here; owner decisions remain (OD-3/OD-12 etc.); no threshold redesign in this bounded revision |

V8.2 does not claim any Aiven, B2, GitHub, or live database behavior beyond cited code/docs. All provider-specific capabilities remain UNVERIFIED until independent evidence exists.

---

## 4. List of the Five Defects

| ID | Defect in V8.1 | Consequence | V8.2 correction section |
|---|---|---|---|
| D-1 | No shared gate row lock protocol or precise linearization point between `start_part_attempt` and `close_delivery_gate`; gate close could be treated as cancelling HTTP or could race with start commit. | A worker could commit a new start after close linearization, or operators could assume closed gate stopped in-flight HTTP. | §5, §6, §7, §8 |
| D-2 | Ledger location/durability/trust not mandatory; hash chain alone cannot detect full rewrite by a writer; local runner storage was mentioned as candidate; failure behavior incomplete. | An attacker or operator could rewrite events and recompute hashes; crash could lose evidence; restore could proceed without reliable ledger. | §9, §10, §11, §14 |
| D-3 | `publication_epoch bigint` with `greatest(restored_epoch, last_known_epoch)+1` assumes trusted `last_known_epoch`; restore can roll back numeric counter; UUID was only an owner option. | Epoch collision or re-use; old worker/epoch could be accepted after restore; retry could create conflicting epochs. | §12, §13 |
| D-4 | Incident `resolved` could coexist with ambiguous candidates or owner risk acceptance; no separate candidate status/publication eligibility; quarantine semantics incomplete. | Operational "resolved" could reopen publication while a candidate was still unknown; history could misreport ambiguity as not-sent. | §14, §15, §16 |
| D-5 | Backup has no independent manifest/SHA-256; restore script lacks `--exit-on-error`/`--single-transaction`; no preflight manifest/hash/list/db-version check; partial restore acceptance and crash behavior unspecified. | Corrupt or wrong backup could be restored; partial restore could be reported successful; unverified restore could lead to gate reopen. | §17–§23 |

---

## 5. Gate Lock Protocol

### 5.1 Gate row and shared objects

Singleton table `outbox.telegram_delivery_gate` (id fixed `CHECK (id = 1)`), V8.1 fields retained with epoch changed:

| Column | Type | Rule |
|---|---|---|
| `id` | smallint PK | always 1 |
| `is_open` | boolean not null default false | fresh provisioning false; restored true not trusted |
| `publication_epoch_id` | uuid null | UUID of current publication period (null while never opened; non-null once epoch applied) |
| `gate_generation` | bigint not null default 0 | increments on every close/open transition or force-close; audit/fencing order |
| `active_incident_id` | text null | incident currently closing the gate |
| `closed_reason` / `closed_at` / `closed_by` | text/timestamptz/text | close evidence |
| `opened_at` / `opened_by` | timestamptz/text | open evidence |
| `open_approval_event_hash` | text null | hash of ledger approval event |
| `epoch_applied_event_hash` | text null | hash of ledger event that recorded `publication_epoch_id` |

Every send-authorizing function uses this same row; no copy, cache, or process-local flag replaces the DB row read inside the transaction.

### 5.2 Canonical lock order

All Outbox functions adhere to this order. A function that does not need the gate MUST NOT lock the gate; a function that needs both gate and a Delivery MUST lock gate first. This prevents cycles between gate and Delivery locks.

1. `outbox.telegram_delivery_gate` row id=1 (mode depends on function below).
2. `outbox.telegram_deliveries` target row (by id, or eligible row with `FOR UPDATE SKIP LOCKED` for claim).
3. `outbox.telegram_delivery_parts` rows for that Delivery in ascending `part_index` (or specific part row after Delivery).
4. `outbox.telegram_delivery_attempts` rows in ascending id, if applicable.
5. `outbox.telegram_delivery_part_attempts` target row(s) in ascending id.
6. `outbox.telegram_delivery_recoveries`, tombstones, archive rows as needed in ascending id/key.

Per-function lock modes and order:

| Function | Gate row lock | Other locks after gate | Notes |
|---|---|---|---|
| `create_delivery` | `FOR SHARE` on gate; verify open + current epoch | Delivery/tombstone/key uniqueness check/insert | Gate first even though it is not sending yet; prevents create during close. Returns current `publication_epoch_id`. |
| `claim_delivery` | `FOR SHARE`; verify open + current epoch | Candidate Delivery `FOR UPDATE SKIP LOCKED`; increment `lease_generation`; issue lease token | Gate first; never claims while closed; lease stores epoch UUID. |
| `start_part_attempt` | `FOR SHARE`; re-read open + current epoch **after acquiring lock** | Delivery `FOR UPDATE`; Part `FOR UPDATE`; check no existing started Part-Attempt; insert Part-Attempt | Critical linearization function (§6). |
| `close_delivery_gate` / `force_close_delivery_gate` | `UPDATE`/`FOR UPDATE` on gate row; waits for active `FOR SHARE` holders to finish | None | No Delivery locks; therefore never forms a cycle. |
| `open_delivery_gate` | `FOR UPDATE`; verify approval/epoch; increment `gate_generation`; set open | None (epoch already applied while closed) | No send starts until commit. |
| `set_publication_epoch_id` (new, operator-only) | `FOR UPDATE`; require `is_open=false` | None | Applies ledger-recorded UUID while closed; increments `gate_generation`? It is a gate state change, so yes increment generation; does not open. |
| `record_part_result` | **No gate lock** | Delivery `FOR UPDATE`; Part `FOR UPDATE`; Part-Attempt `FOR UPDATE` | Must record in-flight result while closed; does not authorize a new send. |
| `finalize_delivery` | No gate lock | Delivery `FOR UPDATE`; Parts in order; Attempt rows | Only settles existing state. |
| `mark_expired_delivery_unknown` | No gate lock | Bounded batch of Deliveries/Attempts in ascending id with `FOR UPDATE SKIP LOCKED` | Settles expired state. |
| `recover_delivery` | If it creates a replacement Delivery: `FOR SHARE` on gate **first**; otherwise no gate lock | Delivery/Recovery/Decision rows | Recording a decision while closed is allowed; replacement send requires gate open + new Delivery. If gate and delivery both needed, gate first. |
| `purge_part_image_bytes` | If it reads gate? No gate lock required; it is terminal maintenance | Delivery/Part in ascending id | Must not run on unknown/open incident; no gate cycle. |
| Archive/prune functions | No gate lock; operator-only | Batch rows in ascending id | Never touch gate; no cycle. |

### 5.3 Exact `start_part_attempt` transaction

1. `BEGIN; SET LOCAL synchronous_commit = on; SET LOCAL lock_timeout = '5s'; SET LOCAL statement_timeout = '<bounded>';` (lock timeout proposal; implementation chooses value ≤ request timeout).
2. `SELECT is_open, publication_epoch_id, gate_generation, active_incident_id FROM outbox.telegram_delivery_gate WHERE id = 1 FOR SHARE;`
3. If row missing or `is_open=false` or `publication_epoch_id` is null: raise `DeliveryGateClosed`/`GateNotProvisioned`; rollback.
4. Lock Delivery `FOR UPDATE` and verify exists, lease token hash matches, `lease_expires_at` not expired, `claimed_epoch_id = publication_epoch_id`, Delivery/Part status allows start, no other started Part-Attempt for the Part.
5. Lock Part `FOR UPDATE`; verify photo bytes present if required; validate payload/manifest per V7.
6. Insert Part-Attempt with new server-generated `part_attempt_id` (UUID), `started_epoch_id = publication_epoch_id`, `started_at`, result token/hash, state `started`; update Part to `sending` as V7 requires.
7. `COMMIT`. Only after confirmed commit may the worker issue the HTTP request. The commit is the **authorization point**; the returned token is bound to this Part-Attempt and epoch.
8. The HTTP call runs outside any transaction; no lock is held during network I/O.

A worker MUST NOT use an earlier gate read, cached flag, or environment value as authorization. It MUST call this function and receive a confirmed commit for this Part. If commit confirmation is lost (connection error during COMMIT), the worker MUST NOT send HTTP: it queries the Part-Attempt by the unique request/attempt key. If the row exists, the worker was authorized, but because its own commit acknowledgment was uncertain it MUST fail closed and not send; it records/reports uncertainty and the lease expiry path marks `unknown` if nothing else settles it. If the row does not exist and rollback is confirmed, retry is safe (still no authorization). If existence is unknown, no send.

### 5.4 Exact `close_delivery_gate` transaction

1. `BEGIN; SET LOCAL synchronous_commit = on; SET LOCAL lock_timeout = '<bounded>';`
2. `SELECT ... FROM outbox.telegram_delivery_gate WHERE id = 1 FOR UPDATE;` (or equivalent `UPDATE`).
3. Wait if a `start_part_attempt` holds `FOR SHARE`; once they commit/rollback, acquire row lock.
4. Set `is_open=false`, increment `gate_generation = gate_generation + 1`, set `active_incident_id`, `closed_reason`, `closed_at`, `closed_by`; do not change `publication_epoch_id` (old epoch becomes invalid for new starts because gate is closed; after reopen it will be replaced by a new UUID).
5. `COMMIT`. This commit is the **linearization point** for blocking new send authorizations. Return generation.
6. Must be idempotent: if already closed for the same incident, either no-op with evidence or increment only on actual state transition; define implementation to increment `gate_generation` on open→closed transition and on force-close when a restored row was open. Repeated close calls return the same state and do not error. `force_close_delivery_gate` always usable after restore, even if row says open, and must also handle row-absent provisioning separately.

### 5.5 Deadlock, timeout, retry

- Lock order above makes deadlock between gate and Delivery/Part functions impossible by construction. Remaining deadlock risk is batch ordering or external code locking rows out of order; batch functions order by ascending id.
- `lock_timeout` is bounded: if close waits behind a start transaction, it times out and retries; a timed-out close MUST be retried by operator/script until confirmed commit. The gate remains open only if close did not commit; restore MUST NOT start while close is unconfirmed. External gate and quiescence still block; do not restore until close is confirmed or DB inaccessible and quiescence proves no worker.
- If `start_part_attempt` lock timeout or deadlock occurs before commit: transaction rolls back, no authorization, no HTTP. Safe to retry later (still subject to gate open).
- Never auto-retry a transaction whose commit result is unknown. Query the unique part-attempt/request key; fail closed as in §5.3.
- `statement_timeout` must allow bounded insert/lock wait; no network inside transaction.
- Connection pool connection loss during transaction causes server rollback; worker must verify state by query before any send.

---

## 6. Linearization Point and HTTP Authorization Boundary

### 6.1 Definitions

- **Authorization point for a Part send:** confirmed `COMMIT` of `start_part_attempt` that inserted the `started` Part-Attempt bound to the current `publication_epoch_id` and lease.
- **Gate close linearization point:** confirmed `COMMIT` of `close_delivery_gate` / `force_close_delivery_gate` updating the singleton gate row to `is_open=false` with a new `gate_generation`.
- **In-flight (already authorized) send:** a Part-Attempt that committed `started` at or before the gate close linearization point and whose HTTP request may be started, running, timed out, or awaiting result recording.

### 6.2 Ordering guarantees

- Both start and close lock the same gate row. If `start` acquires `FOR SHARE` first, `close` waits; `start` commits authorization before close commits. The send is already authorized; close does not magically revoke it. If `close` acquires the row update first, `start` waits and then observes `is_open=false`: no authorization commits.
- Therefore, after the gate close linearization point, no new `start_part_attempt` can commit an authorization. Existing already-committed Part-Attempts are not new authorizations; they are in-flight obligations that must be drained/resolved before restore.
- The Gate Close protocol MUST NOT claim "there is no HTTP in progress". It only proves "no new authorization will commit after this point". Quiescence proves no process still holds or can start an authorized HTTP request (or records the unavoidable residual as `unknown`).
- After reopen, a new UUID epoch is required. `start_part_attempt` requires `claimed_epoch_id = current publication_epoch_id` and current gate open. A worker holding a pre-close lease/old UUID fails this check even after reopen. A worker with an already-started Part-Attempt can still call `record_part_result` (see §6.3).
- Two workers on the same Part: both must obtain gate `FOR SHARE` (compatible with each other), then compete on Delivery/Part row locks; unique constraint on `(attempt_id, part_id)`/one-start rule allows one Part-Attempt; the loser observes state/lease mismatch and rejects. No HTTP for loser.

### 6.3 Authorization for result recording vs new send

| Operation | Gate open required? | Current epoch match required? | Authorization basis | Allowed after close/reopen? |
|---|---|---|---|---|
| `create_delivery` | Yes | Current epoch captured | Gate `FOR SHARE` in TX | No while closed |
| `claim_delivery` | Yes | Current epoch captured | Gate `FOR SHARE` + Delivery lock | No while closed |
| `start_part_attempt` (new send) | Yes | Yes (`claimed_epoch_id = current`, gate open) | Gate `FOR SHARE` + lock + commit | No while closed; old epoch rejected after reopen |
| `record_part_result` (existing HTTP result) | No | No | Matching `part_attempt_id`/token in `started` state; current lease validity rules | Yes, even closed/epoch changed, if lease/token still valid and state started |
| `finalize_delivery` | No | No | All Parts sent/terminal | Yes |
| `mark_expired_delivery_unknown` | No | No | Expired lease/started attempt | Yes |
| `recover_delivery` record decision | No | No | Operator role + evidence | Yes (replacement Delivery creation still requires gate open) |

If `record_part_result` arrives after the lease expired or was re-claimed, the stale result is rejected and expiry settles the Part as `unknown` (V7 rule). The reason is not the epoch; it is lease/attempt validity. A gate close or epoch change alone MUST NOT make a valid in-flight result impossible to record.

---

## 7. Race/Crash Scenario Matrix

| # | Scenario | Gate/transaction behavior | HTTP/result behavior | Final state / operator action |
|---|---|---|---|---|
| 1 | Worker stops before acquiring gate lock | No lock held; transaction rolls back/never starts | No HTTP | No Part-Attempt; nothing sent; safe |
| 2 | Worker acquires `FOR SHARE` then stops before Part-Attempt commit | Connection loss causes rollback; lock released | No HTTP (worker never got commit) | No authorization; close proceeds; safe |
| 3 | Worker commits Part-Attempt then stops before HTTP | Part-Attempt `started` exists, authorization committed | HTTP never started (assuming worker truly stopped) | Quiescence sees started attempt; lease expiry → `unknown`; no auto resend; operator may reconcile |
| 4 | Worker gets HTTP timeout after request started | Part-Attempt `started`; no gate lock held during HTTP | Timeout is ambiguous | `record_part_result` → `unknown` (if token valid); else expiry → `unknown`; no retry |
| 5 | Operator closes gate concurrently with start | If start locks gate first, close waits and commits after start; send authorized pre-close. If close locks first, start waits, sees closed, rejects | Start may send HTTP after close commit because authorization already committed; that is expected and handled by quiescence, not by gate | Operator must identify started Part-Attempt and wait/record; gate close does not claim zero HTTP |
| 6 | Worker re-activated after gate reopen with old lease/epoch | New gate open has new UUID `publication_epoch_id`; start compares old `claimed_epoch_id` to current UUID and rejects; old lease token also invalid if claim generation changed | No HTTP for old authorization | Old worker fenced; result recording only for any already-started Part-Attempt under its old lease rules; no new send |
| 7 | HTTP result returns after gate closed | `record_part_result` does not lock/check gate; still requires matching started Part-Attempt/token | Result recorded: sent/failed/unknown as classified | Outcome preserved; no new send; gate stays closed for incident |
| 8 | Two workers attempt same Part concurrently | Both may hold gate `FOR SHARE`; Delivery/Part row locks serialize; one inserts started Part-Attempt; second sees existing attempt/lease mismatch and rejects | Only winner may send HTTP | No duplicate; loser no HTTP; state consistent |
| 9 | Close times out waiting on an active start transaction | Close retries; remains uncommitted, so old gate open state persists temporarily; external gate and quiescence still in force | Start that holds share will commit/rollback; retry close obtains lock | Do not start restore until close confirmed OR DB unreachable and quiescence evidence proves no sender; record outcome |
| 10 | Start transaction commit acknowledgment lost | Worker must not send HTTP; queries Part-Attempt by unique request key | If row exists: no send by this uncertain worker; lease expiry → unknown unless another confirmed result exists. If row absent after confirmed rollback: retry safe | Fail closed; no duplicate |
| 11 | Power/OS failure after start commit with `synchronous_commit=on` | Commit durable | HTTP may or may not have started; ambiguous | Lease expiry → `unknown`; no resend |
| 12 | Restore begins while an already-authorized worker still exists | Gate close blocks new starts but does not stop old HTTP; restore must wait for quiescence evidence | Worker stopped/killed may leave ambiguous HTTP | If quiescence not proven, restore is delayed/blocked; incident records candidates; no reopen until reconciled |
| 13 | Close commits then process crashes before external state recorded | Gate closed/generation persisted; external gate still disabled; incident ledger write may be missing | No new authorization; started attempts remain | On restart, operator reads DB gate closed + appends event; no reopen without full protocol |

---

## 8. Restore Quiescence Protocol

Quiescence is mandatory before destructive restore and is independent of gate close. Lease expiry alone is not proof that a worker stopped; a process with an already-authorized request is not cancelled by lease expiry.

### 8.1 Required sequence (order matters)

1. **Close external gate for new jobs** (`OUTBOX_PUBLISH_ENABLED` disabled/unset; disable manual dispatch triggers/workflows that can send). Record actor/time and check availability of ledger first; if ledger unavailable, external/DB gates remain closed and restore is blocked.
2. **Stop all related workflows and active runners** (`cron.yml`, `daily_card_test.yml`, manual/local publisher processes). Use GitHub run cancellation/disable or wait; record run IDs. Remember `cancel-in-progress: false` existing concurrency does not stop active runs.
3. **Prevent new runs on all legacy paths** (disable workflow(s), block manual dispatch, stop local scripts; out-of-scope Telegram paths stopped via shared fence or explicit disable; record).
4. **Close DB gate** (`close_delivery_gate`/`force_close_delivery_gate`) with `synchronous_commit=on`, confirmed commit. If DB unavailable, skip action but record inaccessible; proceed only with external gate/quiescence; after restore gate must be force-closed/provisioned before runners.
5. **Identify all Part-Attempts that received start authorization** from DB if reachable (status `started`, started epoch, lease info), pre-restore logs/ledger, and operator notes. If DB not reachable, record gap and collect from external evidence.
6. **Wait for completion or resolution of in-flight requests**: wait at least request timeout + lease duration after last sender stopped; require HTTP/result recording or expiry `unknown`; never send test messages to check.
7. **Confirm no worker/process with send authorization remains**: process list/CI run list/runner stopped; DB no unexpired lease held by a live confirmed process (lease expiry alone is not sufficient if a process may wake; a live process with an in-flight HTTP is not negated by gate close). If cannot prove, record residual and keep incident blocked; restore is not allowed.
8. **Record quiescence evidence in Incident Ledger** (write + read-back + checkpoint): the required order: ledger must be durable and anchored before restore. Store run IDs, cancellation/exit times, gate generation/close evidence, started attempt inventory, wait duration, residual unknown, operator identity, timestamp.
9. **Only after all preflight + ledger + quiescence succeed: start destructive restore** (see §19–§22).

### 8.2 What each mechanism does/does not prove

| Mechanism | Proves | Does not prove |
|---|---|---|
| External switch off | New jobs that check it see disabled | Already-running job; path not checking switch |
| Runner quiescence/cancel | Runner jobs ended/accepted cancel | A request maybe already accepted by Telegram; immediate cleanup; local manual process |
| Process termination | No further HTTP from that process | An HTTP already sent may have been received; result may never arrive |
| DB gate close | No new `create/claim/start` commit after linearization | Cancellation of already-authorized HTTP; legacy direct publishers |
| Lease expiry | Stale lease cannot authorize; state moves to `unknown` | Actual process death; Telegram did not receive message |
| Gate close + quiescence + ledger evidence | No new authorization and no live sender remains | An already-sent ambiguous message; must still be reconciled as unknown/quarantined |

If a worker might reactivate after temporary pause, either its process is truly terminated/verified or a valid fencing mechanism exists in its send path (DB gate/epoch check at start transaction). For legacy direct paths there is no DB fencing; only process/workflow stop and shared external fence apply.

---

## 9. Incident Ledger Architecture

### 9.1 Role and independence

The Incident Ledger is the authoritative record of a Restore Incident. It MUST be:

- outside the Production database and not restorable/overwritten by `pg_restore`;
- independent of the database backup lifecycle and prune policy;
- accessible after loss of the GitHub runner and after DB restore;
- writable only by an incident-writer identity, readable by incident-reader/verifier identities, with no shared all-powerful credential;
- structured as append-only events with tamper evidence and an independent Trust Anchor (§10);
- persistent across process crashes: no acknowledged event may exist only on a runner filesystem or in memory.

Local runner/operator machine storage is only a temporary buffer. It is never the authoritative ledger and cannot satisfy restore preflight.

### 9.2 Provider-independent interface

| Operation | Contract |
|---|---|
| `append(event)` | Writes one immutable event with unique `event_id`/`incident_id`/`seq` and returns durable acknowledgement only after read-back/verification. Retry with same `event_id` and identical canonical payload is idempotent (returns existing); same `event_id` with different payload/hash is a conflict and blocks the incident. |
| `get(incident_id, event_id/seq)` | Returns exact canonical bytes/JSON and hash; never returns a rewritten variant silently. |
| `list(incident_id)` | Returns ordered events with sequence numbers; detects gaps, duplicates, out-of-order entries, missing events. |
| `checkpoint(incident_id, seq, chain_hash)` | Writes/corroborates a checkpoint into the separate Trust Anchor with a different identity/credential from the event writer. |
| `read_checkpoint(incident_id)` | Returns anchored checkpoint(s) from independent anchor store. |
| `validate(incident_id)` | Recomputes chain from genesis through latest event; compares to independent checkpoint; reports valid/invalid/missing/gap/rewrite. |

Provider options must meet these contracts. Candidate stores using existing $0 systems:

- **B2 existing bucket:** event objects under `outbox/incidents/<incident_id>/<seq>-<event_hash>.json`; immutable-looking names but **object overwrite/delete is possible without versioning/Object Lock**. B2 Versioning, Object Lock, Retention Lock, lifecycle, credentials, and current capacity are UNVERIFIED and MUST NOT be claimed as protection without independent evidence.
- **Git repository:** events and checkpoints as files/commits in a protected branch; Git history can be rewritten by admin (force push), branch deleted, or access broadened; branch protection, force-push disabling, required reviews, rulesets, and audit retention are UNVERIFIED settings. Git alone does not guarantee append-only.
- **Dual independent stores (recommended architecture):** event log in one store, Trust Anchor/checkpoint in a different store/domain under different authority/credential. For example B2 objects + protected Git checkpoint commit, or Git event file + B2 checkpoint object, provided both stores' required capabilities are verified and the writer cannot rewrite the other. The owner selects the pairing; provider capability status remains UNVERIFIED until checked.

No provider is assumed to have Object Lock/retention/versioning. If a proposed provider cannot meet durability, append-only detection, versioning/rewrite detection, access separation, and independent anchor requirements, it is not acceptable and restore remains BLOCKED.

### 9.3 Required event schema

Each event is canonical JSON (UTF-8, sorted keys, reject NaN/Infinity) with at least:

| Field | Required content |
|---|---|
| `incident_id` | immutable incident ID (UTC timestamp + random suffix; unique) |
| `event_id` | UUID/unique ID generated from CSPRNG; idempotency key |
| `event_seq` | monotonic per-incident integer starting at 1; no gaps/duplicates |
| `previous_event_hash` | hash of previous event (genesis uses fixed `GENESIS` constant); must match listed previous |
| `event_hash` | SHA-256 of canonical event payload excluding `event_hash` |
| `timestamp` | UTC time event created (and recorded time at store if different) |
| `actor_identity` | authenticated GitHub/operator identity (and DB `session_user` if applicable) |
| `actor_role` | role such as incident_writer, operator, owner_approver, verifier |
| `action` | event type (`incident_detected`, `ledger_secured`, `quiescence_confirmed`, `restore_started`, `epoch_created`, `epoch_applied`, `candidate_decision`, `incident_resolved`, `resume_approved`, `gate_opened`, etc.) |
| `affected_database` | logical target identifier (never password/DSN; e.g., service name + database name or non-secret hash) |
| `backup_identifier` | backup ID/filename/object key |
| `backup_sha256` | manifest SHA-256 (or `unknown` before manifest verification, with reason) |
| `old_publication_epoch_id` | previous epoch UUID or null |
| `new_publication_epoch_id` | new epoch UUID for epoch events or null |
| `affected_delivery_ids` | list of delivery IDs/keys (or empty) |
| `affected_part_ids` | list of part IDs/indices/part-attempt IDs (or empty) |
| `reconciliation_status` | candidate/incident status relevant to event |
| `evidence_references` | source names/paths/URLs/run IDs (no secrets) |
| `evidence_hashes` | SHA-256 of harvested evidence items |
| `reason` | human-readable reason; explicit `unknown` when unknown |
| `approval_reference` | owner approval event_id/hash when required |
| `checkpoint_reference` | anchor checkpoint ID/hash after checkpointing (in later event or anchor record) |

Events are immutable. Corrections append a new event referencing the corrected event ID and reason; old event stays. Never edit/delete an event to correct a mistake.

### 9.4 Write failure and crash behavior

- If append fails, times out, or read-back does not return identical canonical bytes/hash: treat as not written. Do not proceed to the next runbook step. Restore does not start; gates remain closed; incident remains not `resolved` (state `blocked` or earlier). No "success" or quiescence claim is recorded.
- If crash occurs before append: on restart operator must re-check state; no restore until ledger event exists.
- If crash occurs after durable write but before local acknowledgement: retry append with same `event_id`/payload; idempotent existing match is success; conflicting existing event is blocked.
- Local buffer can be used only to hold pending event bytes during a transient outage; it is not evidence and cannot be used to pass preflight. If buffer is lost, event is lost; incident blocked until recaptured from authoritative source.
- Reader/verifier checks every event's canonical hash and chain; any mismatch, gap, duplicate seq, missing first event, or anchor mismatch blocks restore.

---

## 10. Ledger Durability and Trust Anchor

### 10.1 Why hash chain alone is insufficient

A hash chain detects modification only if at least one trusted copy of a hash is held beyond the writer's control. If one writer can rewrite every event and recompute all hashes (or delete a suffix/replace the log), the chain is internally consistent and deceptive. Therefore V8.2 requires a separate Trust Anchor with distinct authority and access path.

### 10.2 Trust Anchor requirements

- Stores at minimum `incident_id`, `checkpoint_seq`, `checkpoint_event_hash`, `checkpoint_time`, `checkpoint_actor`, and anchor record hash/signature; append-only/immutable or audit-versioned.
- Different credential/domain from the incident event writer. The writer credential MUST NOT be able to delete/overwrite anchor entries. Example separation: incident writer appends to B2; only owner-controlled protected Git (or separate owner account) writes anchor commits; or vice versa. Enforcement depends on verified provider permissions; UNVERIFIED until proven.
- Checkpoint written at least: after incident creation/ledger secured; after quiescence evidence before restore; after epoch creation/application; after reconciliation/approval; after gate open and post-resume check. Latest pre-restore checkpoint must cover the quiescence event and epoch event.
- Validation after crash/restore: read all events from ledger, recompute hash chain from genesis, read latest anchor checkpoint from independent store, require anchored `(seq, hash)` matches chain at that seq, require no missing earlier events, and require all mandatory pre-restore events are at or before checkpoint (or explicitly append+checkpoint them before proceeding). Events after checkpoint are allowed only as new unanchored tail; they must be anchored before they authorize any action (especially restore/open).
- If Trust Anchor is unavailable/unreadable or lacks a checkpoint covering mandatory events: restore does not start; gate stays closed; incident blocked. Local buffer or "we will anchor later" is not allowed for restore preflight.
- If ledger store is unavailable: same fail-closed rule.
- Anchor/ledger retention must not be tied to DB backup prune. Deleting anchor history or old events is prohibited while any incident is open or within owner-defined audit retention; actual retention policy is an owner decision and UNVERIFIED where provider dependent.

### 10.3 Provider assessment (no unverified claims)

| Provider candidate | Capabilities required | What is verified now | What remains UNVERIFIED |
|---|---|---|---|
| Existing B2 bucket for events | Durable object storage, versioning/retention/immutability or compensating anchor, credential separation, capacity | Repository docs mention B2 free tier and bucket; workflow resolver may choose B2 or R2 | Actual account active, bucket/key permissions, versioning/Object Lock/Retention Lock availability, current space, write-only credential existence, delete/overwrite protection |
| Existing GitHub repository for events/checkpoints | Protected branch, force-push disabled, branch deletion disabled, restricted collaborators, audit log retention, immutable commit history | Repo exists; Git history exists; no protection settings read in this phase | Branch protection/rulesets, admin ability to force-push/delete, token permissions/secrets, audit retention, whether separate writer/reader accounts exist |
| Dual store | Independent trust anchor with separate authority | Architecture requirements defined | Provider capability/credential provisioning; all above checks |

No claim is made that B2 Object Lock, versioning, or GitHub protection is enabled. Owner/provider verification is an open external dependency (§26) and a restore precondition.

---

## 11. Hash Chain Integrity

### 11.1 Canonicalization and hash chain

- Canonical JSON: UTF-8, keys sorted lexicographically, separators `(',', ':')` with no extra spaces, reject NaN/Infinity, no duplicate keys, deterministic number/string encoding.
- Genesis constant: `previous_event_hash = "GENESIS"` for seq 1; event hash excludes `event_hash` and any anchor/checkpoint field added later.
- `event_hash = lowercase_hex(SHA-256(canonical_json(event_without_event_hash)))`.
- `event_seq` strictly increments by 1 per incident; duplicate seq/event_id with different content is conflict.
- Chain verification algorithm (runs after restore and whenever reading ledger):
  1. List events ordered by `event_seq`; verify first seq=1 and genesis previous hash.
  2. For each event verify `previous_event_hash` equals previous event's `event_hash`; recompute `event_hash` from canonical bytes and compare constant-time/equality.
  3. Verify no gaps/duplicates/out-of-order records; verify all `event_id`s unique.
  4. Read checkpoint(s) from independent anchor; verify anchor record itself with its own chain/hash as applicable; require latest anchored `(seq, hash)` exists in event list and matches; verify mandatory events are covered by anchored checkpoint.
  5. Verify event actor/role/approval references are present for events requiring them (e.g., `resume_approved` requires owner identity/role and approval reference; `quiescence_confirmed` requires prior run/quiescence evidence hashes).
  6. Any failure returns `INVALID` with reason; restore/gate open is blocked; append new incident event describing failure if ledger available.
- Verification tooling must read raw stored bytes; provider may reorder listing, so verification sorts by seq and rejects duplicates.

### 11.2 Detecting deletion/rewrite/reorder

| Attack/error | Detection mechanism | Result |
|---|---|---|
| Modify event payload | Recomputed event hash differs; next event previous hash differs | INVALID |
| Delete last event(s) | Latest anchor checkpoint seq/hash higher than ledger head or missing anchored event | INVALID/BLOCKED |
| Delete middle event | Sequence gap or previous hash mismatch | INVALID |
| Reorder events | seq order/hash chain mismatch | INVALID |
| Rewrite entire chain by writer | Independent anchor checkpoint differs from rewritten chain at anchored seq; writer cannot change anchor without separate authority | INVALID/BLOCKED |
| Delete/replace anchor | Separate store/access audit detects missing/changed checkpoint; owner verification; if anchor unavailable → blocked | BLOCKED |
| Fork/two conflicting chains | Anchor selects one; conflict detected; incident blocked, operator investigates | BLOCKED |
| Truncated/missing ledger | Anchor has checkpoint but ledger missing; blocked | BLOCKED |

### 11.3 Privacy and evidence references

Ledger stores metadata, IDs, hashes, and references; it must not contain secrets, credentials, DSNs, tokens, full raw message bodies, or personal sensitive content. Evidence files (logs/exports/screenshots) are hashed and referenced; hashes are stored in event; raw evidence stored in a restricted evidence location, not in the public repo. Hashing an evidence file does not make it trustworthy by itself; source and collection provenance are recorded as UNVERIFIED/VERIFIED per evidence rules.

---

## 12. Publication Epoch Architecture

### 12.1 UUID epoch replaces numeric counter

- Gate stores `publication_epoch_id uuid` (plus existing `gate_generation bigint` for transition ordering only). No `publication_epoch bigint`, no `greatest(...) + 1`, no numeric comparison of epochs.
- Every period started after a Restore Incident gets a freshly generated UUID created with a cryptographically secure generator (CSPRNG): UUIDv4 from a secure OS/Java/Python cryptographic RNG, or a securely generated UUIDv7 if ordering is desired; never a constant, counter, timestamp-only, backup value, restored gate value, or predictable value. Recommended base: UUIDv4 from CSPRNG (or UUIDv7 from CSPRNG if time-sortable ID is preferred).
- The UUID must not already exist in the incident ledger history or in current DB gate/claims. The generator is outside the restored DB in the operator/tool path; the DB does not mint the new epoch after restore, to avoid trusting restored state.
- Ordering of epochs comes from Incident Ledger event sequence/time, not UUID byte/lexicographic comparison.
- All new send authorizations depend on the current UUID: `claim_delivery` and `start_part_attempt` capture/compare `publication_epoch_id`; old workers/leases have old UUID and cannot start after reopen.
- Epoch applies to Outbox function paths only. Legacy direct Telegram paths do not use epochs; they are stopped by shared external fence + runner/process quiescence (§8, §13). Do not claim epoch fences legacy RPC calls.

### 12.2 Schema/state rules

| Field | Location | Rule |
|---|---|---|
| `publication_epoch_id` | gate row | null before first era; UUID set only while gate closed via ledger-verified `set_publication_epoch_id`; unchanged on close; replaced with fresh UUID only through the post-restore protocol |
| `claimed_epoch_id` | Delivery claim/lease fields | copied from gate at claim; compared on start |
| `started_epoch_id` | Part-Attempt row | copied from gate at start; immutable; used for evidence/reconciliation |
| `gate_generation` | gate row | bigint monotonic per restore history; not used alone for fencing across restore |
| Ledger `old_publication_epoch_id` / `new_publication_epoch_id` | epoch events | old from gate/ledger before change; new UUID generated once |

### 12.3 Post-restore epoch protocol (exact order)

1. **Validate ledger and anchor** (§10–§11). Read latest recorded epoch history and last anchored checkpoint. If invalid/unavailable: BLOCKED; do not proceed; gate remains closed.
2. **Generate fresh UUID** with CSPRNG; verify it is not in ledger history and not equal to any old/restored epoch.
3. **Append `epoch_created` event** to ledger with `incident_id`, `old_publication_epoch_id` (ledger/known value; if unknown record `unknown`), `new_publication_epoch_id`, actor, reason, approval/incident reference; require durable read-back; write/verify independent Trust Anchor checkpoint covering this event. If ledger/anchor write fails: BLOCKED; do not apply to DB; retry append with same UUID/event_id (idempotent), never generate a second UUID.
4. **Apply to restored DB while gate is closed:** call operator-only `set_publication_epoch_id(p_epoch_id := new_uuid, p_event_hash := ledger_event_hash)` in a transaction with `SET LOCAL synchronous_commit=on`. Function locks gate row `FOR UPDATE`, requires `is_open=false`, verifies event hash supplied matches approval? At minimum DB stores `epoch_applied_event_hash`; the ledger remains authority for event content; sets `publication_epoch_id = new_uuid`, increments `gate_generation`, records old/new epoch evidence fields if present; commits while `is_open=false` so no send is authorized.
5. **Read back DB value:** query gate `publication_epoch_id`, `is_open`, `gate_generation`; compare UUID exactly with ledger `new_publication_epoch_id`. If DB write failed or value mismatch: gate stays closed; incident BLOCKED; retry DB apply with the same recorded UUID (never new UUID). If the function result/commit is uncertain: query gate; if UUID matches and gate closed, proceed; if not, do not retry with a new UUID; append blocked/retry event and keep closed.
6. **Append `epoch_applied` event** and checkpoint (with DB gate_generation/read-back hash) after successful DB read-back. If ledger write fails now: DB has UUID but gate remains closed; incident BLOCKED; keep closed; retry append/checkpoint the same event; no reopen until verified. If anchor fails, no reopen.
7. **Fencing check:** verify no old worker can obtain new authorization; confirm old leases' `claimed_epoch_id` != new UUID; confirm no old-epoch `start_part_attempt` can pass (current epoch UUID mismatch; gate closed until later). Record evidence.
8. **Complete Reconciliation and get separate resume approval** (§14–§16). Only then call `open_delivery_gate` with `p_epoch_id = new_uuid` and approval event hash; function requires gate closed, UUID equals stored, ledger approval referenced, `gate_generation` increment, sets `is_open=true`; commit durable. No new UUID is generated on open; the epoch created for this incident is reused.

### 12.4 Crash/retry invariants for epoch protocol

- Each incident has at most one new UUID for its publication era. If step 3 succeeded, all retries use the UUID from the ledger event. A new UUID is generated only if no epoch event exists for that incident (or owner opens a new incident with explicit ledger event; never silently).
- If DB apply succeeds but ledger confirmation fails: gate stays closed; retry ledger append/checkpoint; do not apply another UUID.
- If ledger succeeds but DB fails: gate stays closed; retry DB apply with same UUID; never append a second `epoch_created` with different UUID for the same incident.
- If both succeed but mismatch detected: gate closed; BLOCKED; operator must not "fix" by generating another UUID without a new ledger event and investigation. New event can record mismatch; applying a different UUID requires a new incident/owner approval, not silent retry.
- If DB is restored again after epoch applied (second restore): the previous epoch event is in ledger; a new incident (or new epoch event under owner approval) must generate a fresh UUID; old restored epoch is never reused. Do not compare numeric values.

---

## 13. Epoch Recovery and Idempotency

### 13.1 Idempotency keys

- `epoch_created` event_id = deterministic UUID derived from `(incident_id, "epoch_created")` using a secure hash-to-UUID scheme, or stored uniquely by incident; only one epoch creation event per incident. The event payload contains `new_publication_epoch_id`; retry reads existing event and uses its UUID.
- `epoch_applied` event_id = derived from `(incident_id, new_publication_epoch_id, "epoch_applied")`; repeated apply/read-back uses same event id.
- DB `set_publication_epoch_id` is idempotent: if called with the same UUID already stored while gate closed, return success (and evidence hash match); if called with a different UUID for same incident, raise `EpochConflict` and roll back; do not overwrite silently.
- `open_delivery_gate` requires `p_epoch_id` equal stored UUID and approval event hash; retry with same values after an uncertain commit queries gate first; if already open with same UUID/approval, safe verify; if open with different UUID, fail closed.

### 13.2 Recovery matrix

| Failure point | Ledger state | DB state | Allowed recovery | Gate |
|---|---|---|---|---|
| Before `epoch_created` append | none | old/closed | Retry generate? Only if caller has no record of generated UUID; if UUID was generated locally but not recorded, generate a new one only after confirming no ledger event exists for incident; record once | Closed |
| Append result unknown | possibly event | old/closed | Query ledger by event_id/incident; if event exists with same UUID, use it; if absent, retry same append with same event_id/UUID; if conflict, blocked | Closed |
| `epoch_created` succeeded; DB apply fails/not run | event + checkpoint | old/closed | Retry DB apply with ledger UUID; no new UUID | Closed |
| DB apply result unknown | event | maybe new/closed | Query gate; if UUID matches ledger and `is_open=false`, proceed to append `epoch_applied`; if mismatch/blocked, stay closed | Closed |
| DB apply succeeded; `epoch_applied` append/anchor fails | epoch_created only | new/closed | Keep closed; retry append same event/checkpoint; read DB matches ledger; no new UUID | Closed |
| `epoch_applied` succeeded; open fails | epoch + applied | new/closed | Retry open with same UUID/approval after reconciliation; no new UUID; if tried before reconciliation, blocked | Closed |
| Open commit unknown | epoch + applied + approval | maybe open | Query gate; if open with same UUID and approval hash, verify post-check and record; if open other UUID, force-close and blocked; if closed, retry or stay closed | Query-dependent; never assume open |
| Ledger unavailable after DB apply | epoch_created (maybe applied) | new/closed | Gate closed; restore not resumed; no new UUID; recover ledger/anchor then verify | Closed |
| Second restore after open | history has prior epoch | old restored maybe open | New incident; force-close; full ledger/epoch protocol with fresh UUID; never reuse old | Closed until new approval |

### 13.3 Fencing limits

UUID epoch rejects new starts from old workers with old claims/leases after reopen. It does not cancel an HTTP request already started before close/reopen; that request's result remains recordable under its existing Part-Attempt token and is reconciled as `unknown`/`confirmed_*` per evidence. Quiescence and no-new-auth are both required.

---

## 14. Incident State Machine

### 14.1 Incident operational status (minimum states)

`incident_detected` → `ledger_secured` → `publishing_quiesced` → `restore_in_progress` → `restore_verified` → `reconciliation_in_progress` → (`blocked` | `resolved`) → `publishing_resumed`.

Additional explicit failure state: `restore_failed` (restore/preflight/post-verification failed; gate closed; transitions to `blocked` or retry `restore_in_progress` after operator decision). `blocked` can return to `reconciliation_in_progress` with new evidence or to `restore_in_progress` after a failed restore is retried from a valid backup. `restore_verified` is not the same as `resolved`: it only proves the DB restore and post-verification completed under gate closed/epoch protocol; reconciliation may still block publication.

Incident operational status is separate from publication eligibility (§16).

### 14.2 Transition table

| From → To | Actor | Required evidence / condition | Action | Crash / invalidation |
|---|---|---|---|---|
| none → `incident_detected` | Owner/operator or alert | Detection reason/time; incident ID | Immediately disable external gate and triggers; create incident record/event in ledger | If ledger unavailable, keep external/DB gates closed, incident BLOCKED; no restore. Crash → retry detection; no restore. |
| `incident_detected` → `ledger_secured` | Owner/operator | Ledger/trust-anchor access proven; incident event appended/read back; anchor checkpoint covering it available | Append `ledger_secured`; read-back verify; record checkpoint | If append/anchor fails: stay `incident_detected`/BLOCKED; restore forbidden. Crash → re-verify, retry same event. |
| `ledger_secured` → `publishing_quiesced` | Owner/operator | External switch off; workflows/runners stopped/quiesced; legacy paths blocked; DB gate closed if DB reachable; started Part-Attempt inventory; wait timeout/lease; quiescence evidence hashes; no sender remains | Run §8; append `quiescence_confirmed` event + checkpoint | If any step uncertain: stay BLOCKED, no restore. Crash → re-check quiescence from zero; never assume earlier success. |
| `publishing_quiesced` → `restore_in_progress` | Owner/operator | Manifest valid (§17–§19); backup hash/size/list/db/version verified; ledger/epoch ready; quiescence confirmed; gates closed; restore operator authorized | Record backup ID/hash in ledger; start restore command with single-transaction/exit-on-error (§20) | If ledger write/preflight fails: no restore. Crash during restore → state `restore_in_progress`; gates closed; inspect DB; no reopen. |
| `restore_in_progress` → `restore_verified` | Owner/operator | `pg_restore` exit 0; transaction committed; post-restore verification all pass (§21); DB gate closed/provisioned; UUID epoch applied/verified; ledger epoch events/checkpoint complete | Append restore/applied/verified events + checkpoint | If exit non-zero, commit unknown, or verification fails: `restore_failed`/`blocked`. Crash before record → outcome unverified; do not assume success; inspect, then append. |
| `restore_in_progress` / `restore_verified` → `restore_failed` / `blocked` | Owner/operator | Failure evidence, exit code, stderr hash, verification failure | Keep gates closed; record blocked; no reopen; retry only from verified backup according to operator decision | Incident stays blocked; evidence appended; no auto retry. |
| `restore_verified` → `reconciliation_in_progress` | Owner/operator | Candidate inventory from DB + external evidence; unresolved list; ledger intact | Reconcile per candidate matrix (§15–§16); append evidence/decisions | Crash → candidates remain unresolved/blocked; gate closed. |
| `reconciliation_in_progress` → `blocked` | Owner/operator | Any candidate `unresolved`; missing evidence; contradictory evidence; epoch/ledger/anchor/quiescence failure | Append block reason; keep closed | Safe state; gate closed. |
| `reconciliation_in_progress` → `resolved` | Owner/operator (with owner approval for quarantine decisions) | All candidates have final candidate status (`confirmed_sent`, `confirmed_not_sent`, `superseded_by_new_delivery`, `quarantined`, or `confirmed_sent_wrong_destination`); zero `unresolved`; all evidence recorded; valid UUID epoch and ledger/anchor verified; no open recovery | Append `incident_resolved` event + checkpoint | If evidence changes later, append event and return to reconciliation; never edit history. Crash → unresolved until append verified. |
| `blocked` → `reconciliation_in_progress` | Owner/operator | New evidence or explicit quarantine decision | Append evidence/decision; re-evaluate all unresolved | Crash → still blocked until verified event. |
| `blocked` → `restore_in_progress` (only after restore failure) | Owner/operator | Valid backup manifest and preflight again; gates closed; quiescence still valid or redone | Retry verified restore from trusted backup; record new attempt ID | No blind continuation on half-restored DB; see §20. |
| `blocked` → `resolved` | Not allowed directly | — | Must ensure all unresolved cleared explicitly; no risk-acceptance shortcut | If attempted, reject and remain blocked. |
| `resolved` → `publishing_resumed` | Owner approver + operator | Separate `resume_approved` event with owner identity/role, approval reference, incident resolved, epoch verified, no unresolved candidates, no open recovery; `open_delivery_gate` called with UUID/approval hash; gate open verified; external enabled; post-check passes | Open DB gate (same epoch; new generation), enable external switch, run bounded post-check; append events/checkpoint | If open commit unknown: query gate; if open with same UUID/approval, verify; else force-close and block. If post-check fails: disable external, close gate, return to `blocked`. |
| `resolved` → `reconciliation_in_progress` | Owner/operator | New contradictory evidence | Append event; re-open reconciliation; gate closed if already opened (close first) | No silent history change. |
| `publishing_resumed` → `publishing_quiesced`/`blocked` | Owner/operator | New incident or suspected duplicate/error | Disable external, quiesce, close gate with new incident/generation | Fail closed. |

### 14.3 Invariants

- `resolved` is determined by candidate statuses, not by owner risk acceptance or time.
- `resolved` does not authorize publication; a separate `resume_approved` event and gate open are required.
- `blocked` remains while any candidate is `unresolved`; a `quarantined` candidate can allow operational `resolved` only through an explicit owner quarantine decision and never becomes eligible for republish.
- Every state transition appends to the durable ledger and is checkpointed before the next destructive/open step; if ledger write fails, no next step.
- Incident state is historical append-only evidence; operational status may change but history is never rewritten.

---

## 15. Candidate Reconciliation State Machine

### 15.1 Candidate statuses

| Candidate status | Definition | Evidence required to enter | History/effect |
|---|---|---|---|
| `unresolved` | Outcome not proven either way; initial for every candidate without decisive evidence (including missing Delivery after restore, ambiguous HTTP, missing start proof, conflicting evidence) | Candidate created with source/unknown reason | Blocks incident `resolved`; blocks publication eligibility; no auto/ordinary retry; cannot be cleared by risk acceptance |
| `confirmed_sent` | Attributable successful delivery to the intended destination (valid message ID/chat/time/content/fingerprint or reliable Telegram confirmation) | Message ID + destination + timestamp + matching manifest/chunk hash/evidence hash; for wrong destination use separate state | No resend to same destination; publication eligibility = ineligible/no-resend; history preserved |
| `confirmed_not_sent` | Reliable proof no request reached Telegram / Telegram rejected it (not mere absence of logs) | Destination check + no-request/rejection evidence + corroboration; absence of logs alone insufficient | New publication allowed only as new Delivery/new key after separate approval; no automatic retry of old candidate; policy controls |
| `superseded_by_new_delivery` | Operator/owner authorized a new Delivery with a new key for the intended content after resolving the old candidate's non-eligibility | Reference and link to new Delivery ID/key, approval event, reason; old candidate remains blocked from resend | Old candidate never retried; only new Delivery path may publish; old history stays |
| `quarantined` | Owner explicitly decides an ambiguous candidate and its content must NEVER be republished; this is a containment decision, not proof of non-send | Owner decision event with identity, reason, affected candidate/content fingerprints; original ambiguity recorded | Permanently ineligible for retry/republish of same candidate/content; `unresolved` history remains; does not convert to not_sent |
| `confirmed_sent_wrong_destination` (additional state, from V8.1 case 9) | Message proven sent to wrong destination | Evidence of wrong chat + message ID; check intended destination for duplicate | No resend to wrong chat; intended destination publication only as new Delivery/new key after approval; history preserved |
| `confirmed_sent_partial` (optional composite for multi-part) | Some parts sent, others unresolved; model per-Part candidates: sent parts `confirmed_sent`, unknown parts `unresolved`; Delivery summary blocked if any unresolved | Per-part evidence/message IDs | Sent parts never retried; unknown parts block; no resend of sent parts |

### 15.2 Allowed transitions

- Candidate starts `unresolved`. Transitions from `unresolved` to any final status require appended ledger event with evidence hashes and actor; no direct automatic transitions.
- `confirmed_sent`, `confirmed_not_sent`, `superseded_by_new_delivery`, `quarantined`, `confirmed_sent_wrong_destination` are final for that candidate/content; later new evidence can append a correction event but does not erase prior status. If new evidence contradicts a final status, incident returns to `blocked`/`reconciliation_in_progress` for review; do not silently overwrite.
- `superseded_by_new_delivery` requires a real new Delivery key and approval; simply intending to resend does not qualify.
- `quarantined` can be entered only by owner role (or named approver) decision; operator can propose. It remains permanently ineligible; no automatic or ordinary resend of same content/candidate.
- `confirmed_not_sent` does not itself create a send; publication requires a separate new Delivery/new key and policy/approval; no automatic retry of old candidate.

### 15.3 Reconciliation matrix (V8.1 cases mapped)

| Evidence state | Candidate status | Auto retry | Republish | Publication eligibility | Operator/Owner | Duplicate risk residual |
|---|---|---|---|---|---|---|
| Send confirmed (valid ID, destination match) | `confirmed_sent` | Prohibited | Prohibited to same destination | `ineligible_already_sent` | Operator records; owner only if incident ambiguity | None if exact match; residual if attribution weak → keep unresolved |
| Non-send confirmed (reliable proof) | `confirmed_not_sent` | No automatic retry of old candidate; new Delivery only per new policy | Only via new Delivery/new key after approval | `eligible_new_delivery_only` (candidate itself ineligible for old-key resend) | Operator + owner approval for new send | None if proof complete; otherwise unresolved |
| Unknown/ambiguous (HTTP started result missing, start not provable, missing DB delivery, conflicting/incomplete evidence, similar messages unattributed, multi-part unknown) | `unresolved` | Prohibited | Prohibited | `ineligible_blocked` | Operator collects evidence; owner may quarantine; cannot declare sent/not_sent by acceptance | Unknown/high |
| Ambiguity accepted and quarantined | `quarantined` | Prohibited | Prohibited forever for this candidate/content | `ineligible_quarantined` | Owner decision; operator records | Unknown remains historical fact; containment not proof |
| Replaced by new Delivery | `superseded_by_new_delivery` | Prohibited for old candidate | Only via new Delivery path | `old_ineligible_new_path_only` | Operator + owner approval + new key | None for old if never sent; new Delivery has normal Outbox protections |
| Wrong destination confirmed | `confirmed_sent_wrong_destination` | Prohibited to wrong destination | Intended destination only via new Delivery/new key after approval and duplicate check | `wrong_ineligible_new_path_only` | Operator + owner | Low for intended if truly unsent there; check required |

Rule: ambiguous state never becomes automatic retry. Risk acceptance never converts `unresolved` to `confirmed_not_sent` or `confirmed_sent`; owner may only quarantine/contain (or leave blocked).

---

## 16. Resolved / Blocked / Quarantined Semantics

### 16.1 Two independent axes

1. **Incident operational status:** `incident_detected`, `ledger_secured`, `publishing_quiesced`, `restore_in_progress`, `restore_verified`, `reconciliation_in_progress`, `blocked`, `resolved`, `publishing_resumed` (+ `restore_failed`). Describes recovery workflow state.
2. **Publication eligibility:** per candidate/content and per gate. Values: `eligible_for_new_delivery_after_approval`, `ineligible_already_sent`, `ineligible_blocked`, `ineligible_quarantined`, `ineligible_wrong_destination`, `ineligible_old_superseded`, `gate_closed`, `gate_open_epoch_current`. Describes whether any new send is allowed; independent of incident status.

`incident_resolution` (operational) and `publication_eligibility` must be stored/derived separately. A resolved incident can still have a quarantined candidate (permanent ineligibility). Publication resumed is allowed only when incident is `resolved`, separate `resume_approved`, epoch valid, all candidates publication-eligibility checks pass, and gate opened.

### 16.2 Testable definition of `resolved`

Incident is `resolved` iff all of the following are recorded and verified in ledger/anchor:

1. Every candidate has a final candidate status; count of `unresolved` candidates = 0.
2. No Delivery/Part-Attempt state is ambiguous without a candidate record/decision; all started attempts accounted for.
3. All required evidence references/hashes for each decision are present; gaps are recorded only if they support quarantine/confirmed_sent/confirmed_not_sent? Missing essential evidence leaves candidate unresolved/blocked.
4. Restore verified: DB schema/ownership/ACL/functions/gate closed/epoch UUID applied and matched ledger.
5. Ledger/anchor validation `VALID` covering all mandatory events.
6. No open Recovery/Incident references; no in-flight sender unknown unaccounted.
7. Owner identity/role recorded for any quarantine or new-delivery approval; operator cannot self-approve quarantine/risk.

`resolved` does not imply publication is allowed. Separate `resume_approved` event + gate open required.

### 16.3 `blocked` vs `resolved` vs `quarantined`

- `blocked`: at least one candidate `unresolved`, or missing/contradictory evidence, or invalid epoch/ledger/anchor, or restore not verified, or open recovery. Gates closed. Cannot transition directly to `resolved` by owner risk acceptance.
- `resolved` with quarantined candidate: owner explicitly decided never to republish that ambiguous candidate/content; quarantine event recorded; ambiguity remains documented; incident operations can be complete and other non-ambiguous new work may resume after approval; quarantined candidate remains permanently ineligible. This does not claim it was not sent.
- `owner_risk_acceptance` event alone: may be recorded as a separate ledger event acknowledging residual risk for operational decisions; it MUST NOT change candidate status, MUST NOT set `confirmed_not_sent`, MUST NOT clear `unresolved`, MUST NOT make incident `resolved`, and MUST NOT enable publication of that candidate. If owner wants to stop a candidate forever, use `quarantined` with explicit owner decision; if owner wants to proceed with new content despite risk, a new Delivery/new key and explicit separate approval are needed and the old candidate remains `quarantined`/`unresolved` (if still unresolved, incident remains blocked until quarantined or resolved).
- Reopening gate is independently justified by `incident == resolved` + `resume_approved` + valid current UUID epoch + no unresolved candidates + no open recovery + verified ledger/anchor + quiescence complete. None alone suffices.

---

## 17. Backup Manifest

### 17.1 Current gap (VERIFIED IN CODE)

`scripts/backup.sh` checks exit status via `set -euo pipefail`, verifies dump non-empty, validates `pg_restore --list`, uploads with `rclone copy`, verifies remote byte size, deletes temp file. It does not compute SHA-256 and does not create a manifest. `scripts/restore.sh` verifies none of those; it downloads if missing and restores. Current backup/restore identity is shared `secrets.DATABASE_URL` (role UNVERIFIED). These gaps are corrected by design only; no script is changed in this phase.

### 17.2 Required manifest

Every restorable backup MUST have an independent manifest stored outside the backup file and outside the Production DB. At minimum:

| Field | Requirement |
|---|---|
| `backup_id` | Unique ID, e.g., `bk-<UTC timestamp>-<random>`; immutable; object key derived from it; matches manifest/DB/ledger |
| `created_at` | UTC backup start/completion timestamps |
| `database_identifier` | Logical service/database identifier; no password/DSN; e.g., service name + database name (non-secret) |
| `backup_format` | `pg_dump` custom format (`-Fc` current); tool allows future; no ambiguity |
| `postgresql_major_version` | Server major version (e.g., 18) and client `pg_dump` version; restore must use matching/newer client as appropriate |
| `source_environment_identifier` | e.g., `APP_ENV`/GitHub environment/branch; record `unknown` if not available (current `backup.yml` does not set `APP_ENV`) |
| `backup_file_name` | Exact object/file name |
| `backup_file_size` | Bytes, must match local and remote and manifest |
| `sha256` | Lowercase hex SHA-256 of backup file bytes computed after dump completion and before/independent of upload; verified before restore |
| `backup_completion_status` | `pending`/`uploaded_verified`/`valid`/`invalid`; only `valid` is restorable |
| `tool_version_metadata` | `pg_dump`/`pg_restore` version, postgres image tag, backup script version/commit |
| `schema_version_metadata` | Alembic revision/catalog snapshot if extractable safely; otherwise `unknown` with reason; do not fail a valid dump solely for unknown optional field unless required by restore plan |
| `manifest_version` | Manifest schema version |
| `manifest_sha256` | Hash of manifest or independent ledger reference/checkpoint hash |
| `created_by` | Actor (workflow run ID/identity) |

Manifest must be hash-protected and registered in the Incident Ledger/independent registry plus checkpointed. A manifest stored only as a sibling alongside the backup under the same write credential is weaker; at minimum it must be independently registered/hash-anchored. No manifest means backup is NOT restorable.

### 17.3 Manifest generation and registration protocol

1. Run dump to a restricted temp path; observe exit code; require success; file exists and size > 0.
2. Validate archive readability with `pg_restore --list` (matching image/tool). Require success.
3. Compute SHA-256 over the exact dump bytes; record size.
4. Build manifest with status `pending_upload` and all known metadata; unknown fields explicit `unknown`.
5. Upload to object key derived from `backup_id`; verify remote size; verify remote cryptographic checksum if provider exposes one AND do a read-back SHA-256 (download and hash or stream-read) for the integrity proof; a size-only match is insufficient. If read-back fails or hash differs: mark `invalid`; do not register valid; no prune; fail.
6. Store manifest at independent manifest location (e.g., object `outbox/manifests/<backup_id>.json` and/or ledger event). Read back and verify manifest hash.
7. Append `backup_valid`/registration event to Incident/Backup Ledger with `backup_id`, size, SHA-256, manifest hash, object key, source environment, actor; read-back verify; update Trust Anchor checkpoint if required for restore proof.
8. Only after steps 1–7 succeed is the backup marked `valid` and advertised as a restore point. If manifest generation, upload verification, read-back, ledger registration, or checkpoint fails: status `invalid`/`unverified`; backup MUST NOT be used as a restore point; alert; no prune.
9. Local temp file deletion only after verification; if crash before final registration, backup remains pending/invalid; rerun idempotently with same backup_id if bytes identical or create a new backup_id; never mark an unverified object valid.

### 17.4 Backup identity and tooling

- Actual login role of `DATABASE_URL` remains UNVERIFIED. The design requires a dedicated backup identity (`outbox_backup_reader`/login for Outbox schema; separate full-DB role) as in V8.1; do not claim `avnadmin` or any role without evidence.
- Backup manifest generation/upload should run with credentials scoped to backup path; the manifest writer may need write to manifest prefix; it must not have Production runtime write or DB DDL privileges. B2 key permissions/capacity remain UNVERIFIED.
- Manifest object/backup file encryption at rest, bucket privacy, access logs are provider features; do not assume beyond verified settings.

---

## 18. Backup Integrity Protocol

### 18.1 What "valid backup" means

A backup is `valid` only if: dump command exited 0; file non-empty; `pg_restore --list` succeeded; SHA-256 computed; upload existed with matching size; read-back SHA-256 matched; manifest created; manifest hash read back; ledger registration/checkpoint verified; metadata (DB/version/source env) recorded; status `valid`. Any missing/failed item = invalid/not restorable.

### 18.2 Pre-restore integrity checks

Before using a backup for restore, repeat these checks independently at restore time (do not trust a previous `valid` flag alone if manifest/ledger retrieval is required):

- Retrieve manifest by `backup_id` from independent store; verify manifest hash/ledger event/anchor.
- Download backup; verify file size equals manifest exactly.
- Compute SHA-256 of downloaded bytes; constant-time compare with manifest and ledger; mismatch = abort.
- `pg_restore --list` on downloaded file; require exit 0 and non-empty TOC; fail = abort.
- Check PostgreSQL major/client compatibility: restore tool version must be appropriate for archive/server; server major matches manifest/expected target; mismatch = abort unless owner-approved migration plan with evidence (not automatic).
- Verify database identifier/source environment expected; if manifest field is `unknown` or mismatched, require explicit operator resolution before restore; do not guess.
- Verify archive TOC contains required schemas/objects expected for target (including `outbox` if expected; if backup predates Outbox, record that and plan provisioning closed gate).
- Verify ledger/anchor valid; record backup ID/hash/manifest hash in incident ledger event and checkpoint before restore.

### 18.3 Backup scheduling and prune interactions

- Backup workflow currently has no prune call; prune is manual. V8.2 does not change workflow or run prune.
- Prune must not delete a backup that is referenced by an open incident, an active restore, or any manifest/ledger-referenced restore point. Policy must be extended in future implementation to skip referenced backup IDs; current script knows only filename/age, so operators must freeze prune during incident. Prune must not run before restore verification/evidence needs are complete.
- Manifest/ledger retention is independent of backup file prune; deleting the backup file does not delete incident evidence/approval history. Conversely, a backup with no manifest/ledger entry is not restorable even if the file exists.

---

## 19. Restore Preflight

Restore MUST NOT start unless every preflight item passes and is recorded in the ledger/anchor. Any failure = abort, gate closed, incident `blocked`/`restore_failed`.

| Step | Check | Failure action |
|---|---|---|
| 1 | Receive approved `backup_id` (not just filename from a user prompt); verify it is a `valid` backup in manifest/ledger | Abort; no download/restore |
| 2 | Retrieve independent manifest and verify manifest hash/ledger event/anchor | Abort |
| 3 | Download backup to restricted temp path; verify expected file size equals manifest | Abort; delete temp |
| 4 | Compute SHA-256 of file and compare with manifest/ledger; mismatch = abort | Abort; mark incident blocked; no restore |
| 5 | Verify archive readable (`pg_restore --list` exit 0; non-empty TOC) | Abort |
| 6 | Verify PostgreSQL/tool major version and server major compatibility; current production server major must match manifest/archive expectations or approved plan | Abort/block; no silent mismatch |
| 7 | Verify target database identifier/source environment and schema expectations; note Outbox presence/absence | Abort if mismatch/unknown not resolved |
| 8 | Verify Ledger/Trust Anchor valid; record backup ID/SHA-256/manifest hash and `restore_preflight` event; write read-back + checkpoint | Abort if ledger unavailable/unverifiable |
| 9 | Verify incident state is `publishing_quiesced` with quiescence evidence (§8) covering all send paths and all runners; started Part-Attempt inventory recorded | Abort/delay; never assume |
| 10 | Verify external gate off; DB gate closed if DB reachable (or DB unreachable recorded); UUID epoch protocol ready; no open incident checks missing | Abort if gate not closed/confirmed |
| 11 | Verify restore operator identity/role and dedicated restore credential/memberships (post-restore roles pre-provisioned); no `--no-owner` plan | Abort |
| 12 | Verify no conflicting restore running (lock/lease file/ledger restore_in_progress not held by live process; single operator) | Abort/coordinate |
| 13 | Record `restore_started` event + checkpoint with backup ID/hash, operator, time, target, planned pg_restore flags | Proceed only if write verified |

Preflight is read-only until step 13; it must not mutate DB/business tables. Temp files are deleted on abort. No write to Production except gate close already done under incident protocol.

### 19.1 Restore command design (future implementation)

For the current in-place single-database path, proposed command shape (flags must be verified in local PostgreSQL 18 test, not run now):

```text
pg_restore -d "$SYNC_DB_URL" \
  --clean --if-exists \
  --single-transaction \
  --exit-on-error \
  --role=outbox_owner   # only for the Outbox-schema phase, not whole DB if other owners exist
  <backup_file>
```

- `--single-transaction` wraps emitted commands in `BEGIN/COMMIT`; PostgreSQL 18 docs state it implies `--exit-on-error` and ensures either all commands complete or no changes apply. https://www.postgresql.org/docs/18/app-pgrestore.html (VERIFIED IN DOCUMENTATION). It is not combined with `-j/--jobs` (docs: multiple jobs cannot be used with `--single-transaction`) and not with `--create` (database drop/create is outside this restore path; current script does not use it).
- `--exit-on-error` is still stated explicitly for clarity and for any restore scope where single-transaction cannot be used.
- For whole-database restore with mixed owners, do not use a single `--role=outbox_owner`; split schema-phase restore per V8.1 role model and verify ownership. The command above is only for the Outbox schema scope; full-DB restore uses its own authorized identity/role phase.
- `--single-transaction` compatibility with `--clean --if-exists`, extensions, triggers, and schema-scoped restore MUST be proven in local disposable PostgreSQL 18 tests before live use. If a specific scope is not compatible (e.g., an object command cannot run in a transaction), then this restore path is BLOCKED until an owner-approved clean-target rebuild procedure exists; do not drop `--single-transaction` and accept partial restore.
- `--no-owner`/`--no-privileges` MUST NOT be used for live restore; roles pre-exist; `--role`/membership must be provisioned.
- Tool version matches server major (postgres:18 image / PG18 client); no timestamp/string interpolation of backup filename into shell; pass as argument/quoted env; temp file restricted permissions; never print DSN/password; capture stdout/stderr to a restricted evidence file, redact secrets, hash it.

---

## 20. Restore Failure Handling

### 20.1 Required error handling

- `pg_restore` MUST run with `--single-transaction` (implies `--exit-on-error`) for the current in-place path; `--exit-on-error` must be explicit in scripts/logging and tests. Without single-transaction, `--exit-on-error` alone stops on first error but leaves earlier statements applied (partial DB), which is unacceptable.
- Check the actual exit status and signal/timeout status; `set -o pipefail` and no pipe swallowing; never treat `|| true` as success. Timeout/termination is failure. On failure, exit code and stderr hash are recorded; no "Restore completed successfully" message.
- Gate stays closed during entire restore. Do not run open gate function on failure. Arming/opening gate is a separate later step after reconciliation + approval.
- Do not run a second restore/retry automatically. Operator decides retry from a verified backup after inspecting DB state; record attempt ID/event.
- On failure, incident status is `restore_failed` then `blocked`; if ledger is unavailable, no next step; local log is temporary evidence.
- If pg_restore reports success but post-verification fails, treat restore as failed/unverified (`restore_failed`/`blocked`), not successful.
- Temp dump/evidence files: on failure retain hash/evidence only as allowed, delete secret-capable temp files per policy, record cleanup; never upload raw dump to public repo.

### 20.2 Required responses by failure case

| Failure | Detection | DB state | Required action | Gate/incident |
|---|---|---|---|---|
| File SHA-256 wrong | Preflight step 4 | DB unchanged | Abort; mark backup invalid; do not restore; delete temp; investigate object corruption/tamper | Closed; incident blocked |
| Manifest missing/invalid/unverified | Preflight step 2 | DB unchanged | Abort; backup not restorable; record gap | Closed; blocked |
| Archive unreadable | `pg_restore --list` fails | DB unchanged | Abort; mark backup invalid; no restore | Closed; blocked |
| `pg_restore --list` fails/corrupt TOC | Preflight step 5 | DB unchanged | Abort; no restore | Closed; blocked |
| DB connection lost mid-restore | pg_restore non-zero/timeout; connection error | With `--single-transaction`, transaction rolls back on disconnect; DB remains pre-restore (assuming connection loss triggers rollback) | Verify DB state and transaction outcome; do not assume; check no partial objects; record; retry only from verified preflight after operator inspection | Closed; restore_failed/blocked |
| Partial restore / tool fails midway | pg_restore non-zero; some objects maybe changed if single-transaction not in effect or a non-transactional scope failed | Dirty/partial possible | Treat DB as dirty/unverified; do not resume blind; no trust in partial state; restore again from verified backup into clean/known state using approved procedure; if cannot establish clean state, blocked | Closed; blocked |
| Process crashes before recording result | Missing `restore_finished`/event; operator finds restore process absent | Unknown whether COMMIT happened: with single-transaction, either committed all or none if connection/process termination caused rollback; crash after server commit can still be committed | Query DB/verify server transaction outcome via post-verification/schema checks; check ledger; if all verified and ledger can record, append outcome + checkpoint; if uncertain, treat failed/blocked; do not open gate | Closed until verified; blocked if uncertain |
| Restore succeeds but post-verification fails | §21 checks fail | Restored but unverified/wrong | Mark restore failed/blocked; gates closed; do not open; investigate/retry from verified backup or clean state | Closed; blocked |
| Ledger unavailable mid-operation | append/read fails before/during/after restore | Depends on step | If before restore: do not start. If after restore started: stop any further destructive step, keep gate closed, record locally buffer only; once ledger/anchor restored, verify state, append missing events with exact time/hash; no reopen until ledger valid + anchor checkpointed; if cannot, blocked | Closed; blocked |
| Ledger/anchor mismatch after restore | validation §11 fails | DB restored but unverified | No reopen; incident blocked; investigate tampering/conflict; do not "fix" by rewriting chain | Closed; blocked |
| Epoch apply failed/mismatch | §12 protocol/read-back | Gate closed | Keep closed; retry same ledger UUID only; mismatch → blocked; no new UUID | Closed; blocked |
| Post-restore gate says open from dump | force-close check fails/not run | Gate may be open in restored snapshot | Immediately force close via operator function; if function fails, DB unusable for publication; block; no runner | Closed after force-close; if unable, BLOCKED |

### 20.3 Recovery after failure

- Do not continue blindly on a half-restored DB. If single-transaction rolled back, DB is pre-restore state; verify and decide whether to retry restore from verified backup (after re-running preflight and ledger event).
- If DB state is dirty/partial, the only accepted recovery is a verified restore from a valid backup into a clean/known target using the approved procedure (with `--clean --if-exists --single-transaction` if verified compatible) or an owner-approved recovery procedure. No selective patching of a partial restore.
- If clean state cannot be established within the free-tier single-database policy (no second Restore DB), keep incident `blocked` and escalate to owner; publication remains disabled. Do not create a paid fork/second service or accept partial state.
- Every failed/retried attempt gets a new `restore_attempt_id`/ledger event; old failure evidence is preserved; success requires all preflight/verification steps, not just rerun.
- No gate open after incomplete or unverified restore; no legacy publisher enabled as fallback.

---

## 21. Post-Restore Verification

All checks below MUST pass and be recorded (event + evidence hash + checkpoint) before incident can move past `restore_verified`; any failure = `restore_failed`/`blocked`, gates closed, no reopen.

| # | Check | Method (design) | Failure behavior |
|---|---|---|---|
| 1 | Expected schema/objects present | Query catalogs/psql read-only for `outbox` schema/tables/sequences/functions/triggers/indexes/constraints, plus application `public` tables and alembic version. Do not print row contents. | Fail: blocked |
| 2 | Ownership and ACL | Verify owners (`outbox_owner`, schema/tables/functions), privileges for worker/operator/backup/restore roles, `PUBLIC` revokes, default privileges; `SET ROLE` membership checks where safe | Fail: blocked |
| 3 | Function status | Verify all expected SECURITY DEFINER functions exist, owner `outbox_owner`, `prosecdef=true`, `search_path` set safe, EXECUTE grants only intended, gate/epoch/recovery functions present | Fail: blocked |
| 4 | Gate state | Verify `outbox.telegram_delivery_gate` row exists single id=1, `is_open=false`, active incident ID set, `publication_epoch_id` equals ledger-approved UUID or null if not yet applied, generation matches ledger | Fail: force close/provision or blocked |
| 5 | Epoch new UUID | Verify DB `publication_epoch_id` equals ledger `new_publication_epoch_id` event and `epoch_applied` event/checkpoint; no numeric comparison; old leases' epoch differs | Fail: blocked; keep closed |
| 6 | Migration state | Verify `alembic_version` and expected tables/migration revision; if dump predates Outbox, provisioning record and gate closed | Fail: blocked/provision only with operator procedure |
| 7 | Required roles/access | Verify dedicated backup/restore/migration/runtime/operator roles exist pre-provisioned and memberships; restore credential no longer used except restore; no missing role caused wrong owner | Fail: blocked |
| 8 | Backup ID/manifest match | Verify restored DB corresponds to backup ID/manifest (schema version/expected row ranges/critical tables; record counts/hashes of critical Outbox metadata available) and backup hash/manifest referenced in ledger | Fail: blocked |
| 9 | Critical Outbox record status | Count/query statuses for Deliveries/Parts/Attempts/Part-Attempts/Recoveries/Gate/Tombstones; verify no unexpected `started`/`sending` without candidate; verify unknown/unresolved flagged for reconciliation; no row contents/secrets in logs | Fail/ambiguity: blocked |
| 10 | Incident Ledger state | Re-validate hash chain and anchor; verify preflight/restore/epoch events present, anchored, no gaps; verify DB gate closed before reconciliation | Fail: blocked |
| 11 | Evidence independent reconciliation | Verify external evidence inventory (workflow logs/runs/operator checks/backup metadata) hashed and candidate list created; unresolved candidates known | Missing evidence: blocked |
| 12 | Post-restore functions smoke | Only safe read-only/controlled test in local/throwaway later; live production test not run here. Verify gate closed rejects create/claim/start, record/finalize/expiry allowed, in local test matrix before implementation | Implementation gate; live failure -> blocked |
| 13 | No runners/stale connections | Verify no publication workflow/runner/local sender active; DB connections/leases accounted; external gate disabled; no old-epoch process can authorize (epoch mismatch check) | Fail: remain quiesced/blocked |
| 14 | Restore output/evidence | Store restore exit code, redacted stdout/stderr hash, tool version, start/end time, operator, backup ID/hash/manifest hash in ledger | Missing: blocked |

None of these checks is claimed to have been executed against Aiven in this phase. They are design/implementation requirements; local/Aiven evidence is UNVERIFIED until actually run.

---

## 22. Updated Recovery Runbook

Mandatory order for a Restore Incident (supersedes V8.1 where different):

1. **Detect and record incident.** Disable external publishing switch (`OUTBOX_PUBLISH_ENABLED` unset/false) immediately; stop new triggers/dispatch if possible. Create incident ID; append `incident_detected` to durable ledger; if ledger unavailable, keep all gates closed and mark BLOCKED (restore forbidden).
2. **Secure ledger and trust anchor.** Verify writer/reader access and append/read-back/checkpoint; append `ledger_secured`; checkpoint. If anchor/ledger unavailable → BLOCKED, gates closed.
3. **Stop workflows and legacy paths.** Disable/stop `cron.yml`, `daily_card_test.yml`, manual/local publisher scripts, out-of-scope Telegram paths (shared fence or explicit disable); disable Telegraph creation/other publication side effects; record run IDs/times.
4. **Quiesce runners/processes.** Cancel/wait all active runs; stop all local/manual senders; verify no new runs possible; record evidence.
5. **Close DB gate** (`close_delivery_gate`/`force_close_delivery_gate`, `synchronous_commit=on`, lock gate row first); confirm commit. If DB unreachable, record and proceed only with external gate/quiescence evidence; after restore force close/provision before runners.
6. **Inventory started attempts and wait.** Identify all Part-Attempts with start authorization from DB if reachable and external logs/notes; wait at least request timeout + lease duration after last sender stopped; record results/expire to `unknown`; never send a test message.
7. **Prove no authorized sender remains.** Verify runner/process termination, no live worker with send authorization, no unexpired active lease held by a live confirmed process (expiry alone is not proof of process death); record residual unknowns. If quiescence not proven, incident BLOCKED and restore does not start.
8. **Record quiescence evidence + checkpoint.** Append `quiescence_confirmed` with hashes of run list/gate close/attempt inventory/wait duration; read-back verify; update Trust Anchor. If write/anchor fails → BLOCKED; no restore.
9. **Execute restore preflight.** Verify approved backup ID, independent manifest, file SHA-256, file size, archive readability, `pg_restore --list`, DB/target identifier, PostgreSQL major/tool match, role prerequisites, ledger/anchor validity, gates closed, quiescence evidence; record `restore_preflight` + `restore_started` events and checkpoint. Any failure → abort/BLOCKED.
10. **Start destructive restore.** Use verified backup, dedicated restore identity/role, `--single-transaction --exit-on-error`, no `--jobs`, no `--create`, no `--no-owner`/`--no-privileges` for live restore; gates remain closed. Record start time/operator/attempt ID.
11. **Verify restore outcome.** Check exit status; on failure or unknown outcome use §20 (single-transaction rollback/clean restart; no blind continuation). Append `restore_finished`/failure event with redacted output hash.
12. **Provision/verify Outbox schema, gate, ACL, functions.** If schema absent, provision operator-only with gate closed/durable. Force close gate even if dump says open. Verify ownership/ACL/functions/triggers/migrations/roles; record checks.
13. **Apply new UUID epoch while closed.** Validate ledger/anchor and read epoch history; generate fresh CSPRNG UUID; append `epoch_created` + checkpoint; apply `set_publication_epoch_id` to DB (gate closed) with ledger event hash; read back/compare; append `epoch_applied` + checkpoint; verify old epoch/leases rejected. No numeric comparison; never reuse restored epoch; retry uses same UUID.
14. **Post-restore verification.** Complete all §21 checks; any failure → `restore_failed`/`blocked`, gates closed, no reopen.
15. **Collect external evidence.** Harvest GitHub runs/logs/artifacts (before expiry), operator Telegram checks, pre-restore notes/downloads, backup metadata; hash/store in ledger; record gaps. Include known delivery keys/attempts/destinations/message IDs/fingerprints.
16. **Reconcile candidates.** Build list including missing Deliveries after T and per-part candidates; apply §15 matrix. Record per-candidate status/evidence; no auto resend. Any unresolved → `blocked`.
17. **Resolve or quarantine.** `resolved` only when all candidates final, evidence complete, epoch verified, ledger/anchor valid, no unresolved/open recovery. Ambiguous candidate can be `quarantined` only by owner decision; quarantine is not proof of not-sent. Risk acceptance alone never resolves.
18. **Owner resume approval.** Append separate `resume_approved` event with owner identity/role, incident ID, resolved evidence, approved epoch UUID; read-back + checkpoint. Incident resolved alone does not open gate.
19. **Open DB gate.** Call `open_delivery_gate` with approved UUID and approval event hash while gate closed; verify commit/read back; `gate_generation` increments; no new UUID; old epoch remains rejected for new starts.
20. **Enable external switch.** Only after DB gate open/verified; set `OUTBOX_PUBLISH_ENABLED=true`; re-enable workflows/manual controls per policy; record actor/time/approval; update ledger + checkpoint.
21. **Post-resume check.** Bounded non-destructive check: gate open/current UUID, no old-epoch claim accepted, no unexpected sends/duplicates, ledger/DB consistent, no residual quiescence issue. Any anomaly → disable external first, quiesce, close DB gate, reopen `blocked` and reconcile.

Fail-closed rule at every step: if ledger/anchor unavailable, gate could not be closed/verified, quiescence unproven, restore unverified, epoch mismatch, or any candidate unresolved, stay closed/BLOCKED, no legacy publisher, no new Outbox delivery, no automatic retry. A crashed/uncertain step never implies success; retry idempotently while closed, preserving attempt/event IDs.

---

## 23. Security and Role Implications

### 23.1 Preserved role model

V8.1 matrix retained: `outbox_owner` NOLOGIN owner; `outbox_worker` function-only runtime EXECUTE; `outbox_operator` operator functions only; `outbox_backup_reader` + dedicated login SELECT on Outbox tables/sequences only (no worker SELECT); `outbox_restore_executor` + dedicated login member of `outbox_owner` with INHERIT/SET for restore; `migration_role` pre-provisioned; full-DB backup/restore identities separate. No new privileges are granted by V8.2.

### 23.2 Additional requirements from V8.2

- **Ledger writer/verifier separation:** incident writer identity can append events; it must not be able to rewrite Trust Anchor/checkpoint. Reader/verifier identity can validate; owner/approver identity can write anchor/approval events by a separate path. Credential storage uses existing secret mechanism only; no new paid service. Provider permissions UNVERIFIED.
- **Owner/approver role:** `quarantined` decisions and `resume_approved` require owner/named approver identity recorded from authenticated GitHub/operator identity; operator may prepare evidence but cannot self-approve quarantine/risk acceptance or resume if policy separates them. Implementation must enforce via GitHub environment/approval or separate credential; actual repository protection settings UNVERIFIED.
- **Restore identity:** dedicated `outbox_restore_login` only for restore; runbook must not use application `DATABASE_URL` for restore if dedicated identity exists. Full-DB restore admin remains separate; Aiven ability to grant memberships/drop objects remains UNVERIFIED.
- **Gate/epoch functions:** operator-only SECURITY DEFINER, `search_path` safe, EXECUTE revoked from PUBLIC, `SET LOCAL synchronous_commit=on`; `set_publication_epoch_id` cannot set gate open; `open_delivery_gate` requires stored UUID + approval hash; `create_delivery`/claim/start require gate open/current epoch; result/expiry functions do not require gate open.
- **Ledger data minimization:** event schema records IDs/hashes, not secrets/payload bodies; evidence store restricted; no DSNs/tokens in logs or Git. Restore output redacted before hashing/storage.
- **Tamper detection:** actual provider controls (B2 Object Lock/versioning, Git force-push disabled/protected branch, separate credentials) must be verified by owner before use. Design does not claim these are enabled; missing control = restore BLOCKED (or owner must select a provider pair that meets requirements).
- **Single database/no 2PC** unchanged; no new database/role/service beyond roles defined in V8.1 and UUID/ledger metadata objects (future implementation).
- **Aiven facts:** role grant/SET ROLE/global default privilege/restore ownership/extension behavior remain UNVERIFIED; no Aiven claim is made.

---

## 24. Failure Matrix

| # | Scenario | Required behavior | Gate/Incident outcome |
|---|---|---|---|
| 1 | Start and close race | Gate row lock serializes; close waits for active start commit; after close commit no new start; already-authorized start may send via quiescence protocol | Close linearized; in-flight tracked |
| 2 | Close timeout/deadlock | Retry close; no restore until confirmed or DB unreachable + quiescence proven; start timeout rolls back no auth | Gate state verified; blocked until proven |
| 3 | Commit ack lost on start | Worker must not send; query attempt; uncertain = no send; expiry unknown | No duplicate |
| 4 | Old worker after reopen | Old `claimed_epoch_id` UUID mismatch rejected; no new start; result recording only for existing started attempt under lease rules | Fenced |
| 5 | Result after gate close | Record via Part-Attempt token even closed/epoch changed; no new send | Outcome preserved |
| 6 | Two workers same Part | Row locks/unique constraint; one starts, other rejects | No duplicate |
| 7 | Ledger unavailable before restore | No restore; gates closed; BLOCKED; no success/quiescence claim | Closed/blocked |
| 8 | Ledger write fails after quiescence | Same; attempt local buffer only temporary; restore waits | Blocked |
| 9 | Hash chain tampered/recomputed | Independent anchor mismatch → INVALID; no restore/reopen | Blocked |
| 10 | Anchor unavailable/deleted | Anchor missing/unreadable → no restore/reopen | Blocked |
| 11 | Provider B2 lacks Object Lock/versioning | Cannot claim append-only; use verified dual-store/alternative; else restore blocked | Blocked/UNVERIFIED |
| 12 | Git force push/branch delete possible | Cannot claim append-only; need verified protection/separate anchor; else blocked | Blocked/UNVERIFIED |
| 13 | Epoch UUID collision with old (theoretical) | Generator CSPRNG + check ledger/DB existing; if collision detected regenerate only before ledger append; after append conflict blocked | Blocked if mismatch |
| 14 | Ledger epoch event written, DB apply fails | Retry same UUID; no new UUID; gate closed | Closed/blocked until applied |
| 15 | DB epoch applied, ledger confirmation fails | Gate closed; retry same ledger event/checkpoint; no new UUID | Closed/blocked |
| 16 | DB/ledger epoch mismatch | Gate closed; blocked; no silent correction | Blocked |
| 17 | Missing Delivery after restore | Candidate `unresolved`; no auto recreate/same key; owner may quarantine; new Delivery only with approval/evidence | Blocked unless quarantined/final |
| 18 | Ambiguous candidate + owner risk acceptance | Acceptance recorded only; candidate remains unresolved; incident not resolved; no publish | Blocked |
| 19 | Owner quaranines ambiguous candidate | Candidate `quarantined`; ambiguity preserved; no republish; incident may resolve operationally after all candidates final | Resolved (operational) only with explicit quarantine; permanent ineligibility |
| 20 | Incident resolved but candidate quarantined | Publication eligibility for candidate ineligible; incident can resume other approved work after separate approval/gate open | `resolved` + ineligible candidate |
| 21 | Invalid backup hash | Preflight abort; backup invalid; no restore; no prune | Blocked |
| 22 | Missing manifest | Not restorable; abort | Blocked |
| 23 | Archive unreadable / pg_restore --list fails | Abort; backup invalid | Blocked |
| 24 | pg_restore fails mid-way | Single transaction rolls back; verify; retry only verified backup/clean state | Restore failed/blocked |
| 25 | Partial restore without rollback (e.g. incompatible scope) | Dirty DB not accepted; no blind continuation; verified clean restore or blocked | Blocked |
| 26 | Restore process crashes before event | Outcome unknown; inspect DB/verify; append only after proof; no gate open; uncertain => blocked | Blocked/closed |
| 27 | Restore succeeds, post-verification fails | Treat failed/unverified; keep gates closed; no reopen | Blocked |
| 28 | Ledger unavailable mid-restore | Stop further destructive/open step; keep gate closed; recover ledger/anchor; no reopen until events verified | Blocked |
| 29 | Backup workflow manifest/registration fails | Backup not marked valid/restorable; no prune; alert | N/A |
| 30 | Prune during incident | Prohibited; operator must freeze; implementation policy must skip referenced backups | Incident/policy block |
| 31 | Aiven-specific role/restore capability unknown | Remain UNVERIFIED; no claim; B-1F/non-Production evidence required before live use | Implementation gate |
| 32 | B2 actual capacity/permission unknown | Remain UNVERIFIED; do not assume 10 GB/Object Lock; backup/manifest storage verification required | External dependency |

---

## 25. Owner Decisions

These are new decisions for the five V8.2 defects. They are distinct from V8.1 OD-1..OD-15; those remain as recorded in V8.1 and are not renumbered. Status values: DESIGN DECIDED, OWNER APPROVAL REQUIRED, UNVERIFIED EXTERNAL DEPENDENCY, BLOCKED.

| Decision ID | موضوع | تصمیم پیشنهادی | دلیل | اثر بر امنیت/دسترس‌پذیری | وابستگی به شواهد بیرونی | وضعیت |
|---|---|---|---|---|---|---|
| OD-16 | Gate lock order and start authorization | Gate row first (`FOR SHARE` start/claim/create; `FOR UPDATE` close/open); start locks gate, re-reads open/current epoch, locks Delivery/Part, inserts Part-Attempt, commits; commit = authorization | One shared row serializes close vs new authorization; no stale gate read; lock order prevents deadlock | Security: strong no-new-auth after close. Availability: brief row lock contention; `lock_timeout` retries required | None for design; PG row lock behavior documented; local test future | DESIGN DECIDED |
| OD-17 | Gate close linearization and in-flight HTTP | Close linearization = gate update commit; close never claims no HTTP in flight; already-authorized start may send and must be handled by quiescence; result recording independent of gate/epoch | DB cannot cancel HTTP; conflating would hide duplicate risk | Security: clear boundary and no false assurance. Availability: close may wait for active start/retry | None | DESIGN DECIDED |
| OD-18 | Restore quiescence proof | 9-step sequence: external off → stop workflows/legacy → close DB gate → inventory started Part-Attempts → wait timeout/lease → prove no sender → ledger evidence → only then restore | Lease expiry alone is not proof of process termination | Security: prevents restore while sender active. Availability: restore slower; blocked if proof missing | Run/process inventory capability; GitHub run retention/visibility UNVERIFIED | DESIGN DECIDED (procedure); external visibility UNVERIFIED |
| OD-19 | Ledger durability and trust model | Provider-independent append-only event ledger outside Production DB + independent Trust Anchor (checkpoint) in separate store/authority; writer cannot rewrite anchor; read-back + checkpoint before restore; local runner only buffer | Hash chain alone can be fully rewritten by one writer; crash loses local files | Security: tamper-evident across restore. Availability: ledger/anchor outage blocks restore | Provider capabilities/credentials UNVERIFIED | DESIGN DECIDED |
| OD-20 | Ledger/trust-anchor provider pairing | Use verified dual-store pairing; primary recommendation: existing B2 prefix for events + protected Git checkpoint (or inverse), provided both capability sets are verified; no new paid service | Meets $0 policy and separation; avoids trusting a single store | Security depends on provider controls; failure blocks restore | B2 Object Lock/versioning/key permissions/capacity and GitHub protection/audit retention UNVERIFIED | UNVERIFIED EXTERNAL DEPENDENCY |
| OD-21 | Ledger writer/reader/anchor credentials | Separate incident-writer, verifier/reader, and owner/approver anchor credentials; writer cannot modify anchor; secrets stored in existing secret store, never in ledger | Access separation is required for trust anchor meaning | Security: prevents writer-only rewrite. Availability: more credentials/process steps | Actual secret provisioning, permissions, repo roles UNVERIFIED | OWNER APPROVAL REQUIRED |
| OD-22 | Publication epoch representation | Replace numeric epoch with CSPRNG UUID `publication_epoch_id`; generate outside restored DB; record in ledger/anchor before DB apply; gate closed during apply; open uses same UUID after approval | Numeric rollback/`greatest(...)+1` collision risk; UUID is non-repeatable and independent of restored counter | Security: fences old workers. Availability: one UUID per incident; no comparison ordering by UUID | None for design; CSPRNG availability in operator tool; local test future | DESIGN DECIDED |
| OD-23 | Epoch protocol retry/idempotency | One UUID per incident; ledger event_id idempotent; DB apply idempotent for same UUID; mismatch/conflict blocks; no second UUID on retry; open requires stored UUID + approval hash | Prevents divergent epochs and false resume after partial failure | Security: consistent fencing evidence. Availability: failed apply requires operator retry/block | DB function behavior UNVERIFIED on Aiven | DESIGN DECIDED |
| OD-24 | Incident state machine and candidate status set | Incident states: incident_detected, ledger_secured, publishing_quiesced, restore_in_progress, restore_verified (+restore_failed), reconciliation_in_progress, blocked, resolved, publishing_resumed; candidate statuses: unresolved, confirmed_sent, confirmed_not_sent, superseded_by_new_delivery, quarantined (+confirmed_sent_wrong_destination, per-part composite) | Separates operational workflow, candidate status, and publication eligibility; testable transitions | Security: prevents ambiguous resolution. Availability: blocked pending evidence is intentional | None | DESIGN DECIDED |
| OD-25 | Resolved/Blocked/Quarantined and risk acceptance | `resolved` only when zero unresolved candidates, all final, evidence complete, epoch/ledger verified, no open recovery; `blocked` while any unresolved; `quarantined` only by owner decision and not proof of not-sent; owner risk acceptance never changes candidate status or resolves incident; publication resumed requires separate resume approval + gate open | Risk acceptance cannot change historical truth; quarantine is containment | Security: no false safe state; owner-controlled containment. Availability: ambiguous candidate may block new work until quarantined | Owner identity/approval enforcement settings UNVERIFIED | DESIGN DECIDED (semantics); owner role settings UNVERIFIED |
| OD-26 | Backup manifest and independent registration | Require independent manifest with listed fields (backup_id, timestamps, DB ID, format, PG version, env, filename, size, SHA-256, status, tool/schema metadata) stored outside file/DB and registered in ledger/anchor; backup valid only after dump/list/hash/upload/read-back/manifest/ledger/checkpoint success | Size-only/no-hash cannot prove integrity; manifest inside dump cannot protect itself | Security: verifiable restore point. Availability: extra hashing/read-back time; backup may be invalid if manifest registration fails | Storage/ledger provider UNVERIFIED; backup role identity UNVERIFIED | DESIGN DECIDED; provider/identity UNVERIFIED |
| OD-27 | Restore command error handling | `--single-transaction` (implies `--exit-on-error`) + explicit `--exit-on-error`; no `-j`, no `--create`; no `--no-owner`/`--no-privileges` live; check exit/signal; failure/unknown => blocked, no reopen; partial DB never accepted; retry from verified backup/clean state only | Docs: single transaction all-or-nothing; `--exit-on-error` alone can leave partial state; current script lacks both | Security: avoids half-restored DB. Availability: locks/WAL during single transaction; incompatibility blocks rather than partial accept | Local PG18 compatibility test not run in this phase; Aiven behavior UNVERIFIED | DESIGN DECIDED; local test is implementation gate |
| OD-28 | Dedicated restore/full-DB ownership on Aiven | Provision `outbox_restore_executor`/login member of `outbox_owner`; full-DB restore uses separate admin/role phase, no single `--role=outbox_owner` over mixed owners; fail closed if roles/memberships missing | Dump privilege is not restore ownership privilege | Security: least privilege; avoids wrong ownership. Availability: restore blocked if provisioning absent | Aiven role grant/SET ROLE/drop ownership/extension restore UNVERIFIED; owner provisioning | UNVERIFIED EXTERNAL DEPENDENCY |
| OD-29 | Ledger/anchor retention and audit settings | Retention independent of DB backup prune; open incident never deletes evidence; owner defines minimum retention; verify provider retention/audit capabilities; no assumption of defaults | Deleting ledger/anchor invalidates incident history and trust | Security: audit durability. Availability: storage capacity use | B2/GitHub retention, audit log, branch protection settings UNVERIFIED | OWNER APPROVAL REQUIRED |
| OD-30 | Backup identity provisioning | Dedicated `outbox_backup_reader`/login for Outbox dumps and separate full-DB backup identity; actual `DATABASE_URL` role must be verified by owner; no worker SELECT | V8.1 role model; current shared secret UNVERIFIED/over-privileged | Security: least privilege. Availability: new secret/role provisioning, backup workflow change required | Secret existence/value, Aiven grant ability, provider permission UNVERIFIED | UNVERIFIED EXTERNAL DEPENDENCY |
| OD-31 | B2 capability/capacity verification | Verify account/bucket/key read-write, versioning/Object Lock/retention if relying on B2 for ledger/archive, current used/free bytes, prune state; do not assume 10 GB | V8.1 showed B2 claims unverified; hash/anchor durability depends on provider capabilities | Security/availability: wrong assumption could lose evidence or stop backup | Actual B2 account/console/API data required | UNVERIFIED EXTERNAL DEPENDENCY |
| OD-32 | Legacy direct paths and shared fence implementation | Stop all current legacy/out-of-scope paths during incidents via verified workflow/process controls + shared external fence; epoch/gate apply only to Outbox; do not claim epoch fences legacy RPC | V8.2 epoch/gate cannot cancel/control direct legacy calls | Security: prevents bypass. Availability: workflows must be disabled/stopped during restore | Current workflows do not check gate; repository permission settings UNVERIFIED | DESIGN DECIDED (requirement); implementation/controls UNVERIFIED |

---

## 26. Open External Dependencies

Architecture below is decided; these provider/Aiven/GitHub facts are not proven in this phase and must be verified before any live restore/backup/rollout:

| ID | Dependency | Current status | Required verification |
|---|---|---|---|
| X-01 | Real identity/privileges of `secrets.DATABASE_URL` (app/backup/migration/restore) | UNVERIFIED | Owner verifies secret role without sharing value; B-1F/non-Production |
| X-02 | Aiven ability to create NOLOGIN roles, dedicated logins, grant `WITH INHERIT TRUE, SET TRUE`, `SET ROLE outbox_owner`, global ALTER DEFAULT PRIVILEGES, restore ownership/ACL/drop objects | UNVERIFIED (only PG18.6 local B-1E) | B-1F on non-Production Aiven; no Production test |
| X-03 | B2 account active, backend selected (B2 vs R2), bucket/key permissions, write-only/reader separation, versioning/Object Lock/Retention Lock, current capacity/retention/prune state | UNVERIFIED | Owner console/API verification; no secrets printed; current bytes measured |
| X-04 | GitHub branch protection/rulesets, force-push/branch-delete disablement, required reviews, repository variable permissions, audit log retention, workflow run/log/artifact retention | UNVERIFIED | Owner checks repository settings/audit; configuration evidence |
| X-05 | Ledger/trust-anchor provider pairing capability and durability across crash/runner loss | UNVERIFIED external | Owner selects pairing after capability checks; test in non-Production |
| X-06 | Free plan Aiven backup retention/PITR/restore options and Aiven-managed backup behavior | UNVERIFIED | Owner Console/Support; no purchase |
| X-07 | Current DB size/free disk/WAL/TOAST/bloat and capacity thresholds behavior | UNVERIFIED | Owner-approved read-only measurement later |
| X-08 | `pg_restore --single-transaction --clean --if-exists` compatibility with actual schema/extensions/triggers and Postgres 18 archive | VERIFIED IN DOCUMENTATION for single transaction semantics; actual schema compatibility not tested (no SQL/test allowed in this phase) | Local disposable PostgreSQL 18 implementation test; then non-Production Aiven only; never Production trial |
| X-09 | GitHub Actions workflow behavior when external variable changed mid-run, active run cancellation, local/manual senders | Verified in documentation/GitHub semantics for variable; repository specifics UNVERIFIED | Non-production workflow test; owner procedure |
| X-10 | Aiven `synchronous_commit` live value and permissions/reloptions | UNVERIFIED (B-1D did not record current) | Owner-approved read-only query or B-1F |
| X-11 | Telegram transport hidden retries in pinned aiogram/aiohttp | UNVERIFIED (B-1B code audit only) | Non-production transport test in implementation |
| X-12 | Ledger/anchor storage capacity under B2 free tier and retention cost; archive capacity | UNVERIFIED | Owner capacity check; no design reliance on 10 GB |

No claim is made that any dependency above is satisfied. Restore/backup implementation remains blocked until required dependencies for the chosen provider are verified or owner explicitly accepts the risk in a decision (without falsifying evidence or unresolved candidate status).

---

## 27. Acceptance Criteria

V8.2 PASS (design revision) only when all are true:

1. Baseline branch/HEAD/parent match; V8 and V8.1 untouched; only new V8.2 file created; `phase_a_evidence.patch` unchanged; no commit/push (per B-1H.2 instruction).
2. All 28 required sections exist; five defects each have a clear, executable architecture (not "later" or "should lock" alone).
3. Gate lock protocol defines shared gate row, canonical lock order, exact `start_part_attempt` and `close_delivery_gate` behavior, deadlock/timeout/commit-unknown handling.
4. Linearization point stated: close commit blocks new start authorization; already-authorized HTTP is not cancelled; result recording remains allowed; close does not claim no HTTP in flight.
5. Race/crash matrix covers all required scenarios (before lock, after lock before attempt, after attempt before HTTP, HTTP timeout, concurrent close, old worker after reopen, result after close, two workers same Part).
6. Quiescence protocol has the required 9 steps and states that lease expiry is not proof of process stop; quiescence evidence recorded in ledger before destructive restore.
7. Ledger architecture is provider-independent with required capabilities, external to Production DB/backup lifecycle, durable across crash/runner loss, access separation, read-back, and fail-closed on unavailable/invalid.
8. Trust Anchor independent from writer required; hash chain alone explicitly rejected; B2 capabilities and Git force-push/branch deletion risks marked UNVERIFIED/not assumed.
9. Publication epoch uses CSPRNG UUID `publication_epoch_id`; post-restore protocol order (ledger validate → generate → ledger event → DB apply while closed → read-back compare → fence → reconcile → open same UUID) is defined; collision/retry/idempotency behavior described.
10. Incident state machine includes required states and transitions; candidate states include required five; `resolved` testable definition, `blocked` while any unresolved, `quarantined` not proof, risk acceptance cannot resolve/falsify, incident resolution and publication eligibility separated.
11. Reconciliation matrix includes required evidence/status/auto-retry/republish rows; unknown never auto-retried.
12. Backup manifest includes all required fields and is stored independently; backup valid only after dump/list/size/SHA-256/upload/read-back/manifest/ledger/checkpoint; actual backup identity remains UNVERIFIED.
13. Restore preflight includes 10+ required checks (manifest, size, SHA-256, archive readability, `pg_restore --list`, DB/version match, ledger record, quiescence, gates closed, epoch readiness, role prerequisites).
14. Restore error handling mandates `--single-transaction`/`--exit-on-error` (with documented compatibility restrictions and no `-j`/`--create`), checks exit status, prevents partial acceptance, defines all failure cases and does not reopen gate after incomplete/unverified restore.
15. Post-restore verification covers schema, ownership/ACL, functions, gate, epoch, migration, roles, backup manifest match, critical Outbox records, ledger state, evidence reconciliation, quiescence/no stale sender, restore output evidence.
16. Updated runbook includes ledger securing, quiescence, backup preflight, single-transaction restore, gate closed/provision, UUID epoch, post-verification, reconciliation, separate owner resume approval, gate open, external enable, post-check.
17. Security implications preserve function-only runtime, separated backup/restore/migration roles, no worker SELECT, no direct legacy fallback; provider/role settings UNVERIFIED noted.
18. Failure matrix and owner decisions table (columns: Decision ID, موضوع, تصمیم پیشنهادی, دلیل, اثر بر امنیت/دسترس‌پذیری, وابستگی به شواهد بیرونی, وضعیت; statuses limited to four allowed) present; decisions OD-16..OD-32 distinct from OD-1..OD-15.
19. Open external dependencies list real unverified items (Aiven/B2/GitHub/DB/Telegram transport) with required verification; no Aiven/B2/Production claims without evidence.
20. V8/V8.1 preserved decisions are not drifted: single DB, no 2PC, B-1C scope unchanged, no deletion of `original_text`/`ai_payload`, no auto-retry for `unknown`, no paid service.
21. No code/SQL/DB/Aiven/Telegram/backup/restore/prune/package/secret action; no commit/push/PR/merge/deploy performed.
22. Final status is exactly one of `PASS — DESIGN REVISION COMPLETE`, `PARTIAL — OPEN DECISIONS`, `BLOCKED — MISSING EVIDENCE`.

---

## 28. Final Status

**PARTIAL — OPEN DECISIONS**

Reason: all five architecture defects have bounded, testable designs and the fixed decisions in §1 are not reopened. However, provider/Aiven/GitHub/B2 capabilities and real runtime identities are UNVERIFIED (they cannot be proven without owner verification or non-Production tests), owner approvals for provider/credential/retention choices are required (OD-20, OD-21, OD-29, and external dependencies X-01..X-12), and no implementation or live test is authorized in this phase. Therefore V8.2 is a design revision for review, not an implementation basis or authorization to change Production, backup, restore, gate, or Outbox.

No new file other than this document was created; V8 and V8.1 and all other files are unchanged; `phase_a_evidence.patch` is untouched; no commit, push, database/Aiven connection, SQL, backup, restore, prune, or Telegram action was performed.
