# Phase B-1 — Telegram Outbox Design V8 (Aiven Free-Tier Compatible Revision)

Status: Design baseline revision — ready for owner review; NOT implementation authorization
Repository: jkiani89/middle-east-news-bot
Branch: phase-a-atomic-article-claim
HEAD expected and observed: 5e49bb28993bd333340a24f30980959fb009d343
Parent: docs/audits/phase_b1_outbox_schema_design_v7.md
Source audit: Phase B-1G (`docs/audits/phase_b1_outbox_schema_design_v7.md` baseline plus B-1G report, 2026-12-21)
Aiven documentation review date: 2026-12-21
Scope: Design only. No code, migration, SQL execution, database connection, Telegram send, Aiven setting, Git commit, PR, merge, or deployment change.

Convention used in this document:

- MUST / SHOULD / MAY state design requirements.
- Evidence classes: DOCUMENTED, VERIFIED LOCALLY, VERIFIED ON AIVEN, INFERRED, UNVERIFIED, UNSUPPORTED.
- B-1E results are standard PostgreSQL 18.6 local evidence. They are never presented as Aiven evidence.
- No exactly-once guarantee for Telegram delivery is claimed.

---

## 1. Executive Summary

V8 keeps the V7 security and duplicate-prevention model. It changes the design only where Aiven Free Tier constraints require it:

1. Single database, no 2PC. V7 has no dependency on `PREPARE TRANSACTION`, `COMMIT PREPARED`, `ROLLBACK PREPARED`, `max_prepared_transactions`, or a second Restore Database. V8 makes this explicit and forbids reintroducing it. A repository search on 2026-12-21 found no such statement or dependency in code or V7.
2. Transaction durability. Aiven documentation lists `pg.synchronous_commit` default as `off`. Every Outbox transaction that forms a send or deduplication boundary MUST make the commit durable with `SET LOCAL synchronous_commit = on` inside the transaction, in the database function and in the application transaction wrapper. Without this, a power or OS failure can erase a committed `start_part_attempt` row, and a later worker can resend a message Telegram already received.
3. Image storage. A locally rendered daily card measured 281–346 KiB (average about 315 KiB). Permanent `BYTEA` storage in a 1 GB database is not compatible with Free Tier. Primary choice: Option A (temporary DB bytes, purge only after a terminal state and grace period; keep SHA-256 and size). Alternative: Option B (existing Backblaze B2, content-addressed). Option C alone is not a complete design because recovery still needs bytes while a Delivery is unresolved.
4. Retention and evidence. No automatic TTL. Compact terminal rows are kept in the active layer. Optional Archive to B2 is deferred until measured growth requires it. Any pruning requires: verified archive object, no unknown or unresolved state, an operator-invoked function, and a unique-key tombstone so an old logical key cannot be reused.
5. Backup and Restore. The project already has a daily `pg_dump` to Backblaze B2 (10 GB free tier). `pg_dump` uses a consistent snapshot and includes the `outbox` schema if the schema exists. Aiven's Fork-based restore cannot fork to a Free plan, and Aiven Free backup retention is not documented. The realistic free path is the existing B2 dump and `scripts/restore.sh` into the existing free service. That path overwrites the database and may lose up to the last backup interval.
6. Recovery Gate. Any suspected restore or point-in-time rollback MUST block all Outbox publishing until an operator reconciles old Deliveries. The gate has two layers: an external switch kept outside the database (GitHub repository variable, not restored by a database restore) and a database gate table enforced by worker functions.
7. Connection budget. No long-running Bot exists. `run_once.py` uses at most 5 connections (`pool_size=3`, `max_overflow=2`). Outbox Worker stays in the same process. Migration and backup run in separate jobs. Total application peak SHOULD stay at or below 8, leaving headroom under `max_connections=20`.
8. Role model. V7 is kept. B-1E requirements are adopted: explicit `WITH INHERIT TRUE, SET TRUE` migration membership; global default-privilege revoke for `outbox_owner` functions; explicit post-create revoke. Aiven-specific behavior remains UNVERIFIED until B-1F.

Status of this revision: see §22 and §23. Unresolved owner decisions exist (image option, purge grace, retention period, Recovery Gate external control). Aiven-specific role behavior is not proven.

---

## 2. Scope and Non-Goals

### 2.1 In scope for Outbox (B-1C, unchanged)

- Immediate public delivery
- Immediate admin_preview delivery
- Daily Report channel delivery
- Daily Report admin_summary delivery
- Scheduled slot channel delivery
- Slot admin report delivery
- Scheduled Daily Card delivery
- Flag Alert delivery after a stable batch identity exists

### 2.2 Out of scope (B-1C, unchanged)

- Admin Operational Alerts (`app/notifications/alerts.py`, direct httpx POST)
- Dev/test alerts (`scripts/dev_only/send_test_alert.py`)
- Manual/test daily card script (`scripts/dev_only/send_daily_card.py`)
- Telegraph page creation
- News collection
- AI analysis

### 2.3 Non-goals

- Exactly-once Telegram delivery.
- Cross-database atomic commit.
- Changing the Telegram transport contract (B-1C).
- Editing V1–V7.
- Any paid plan, paid service, second PostgreSQL service, or trial.
- Any Production connection or SQL execution in this phase.

---

## 3. Free-Tier Policy

Owner policy is a design constraint, not a preference:

| # | Policy | V8 consequence |
|---|---|---|
| P-1 | Project cost stays $0/month | All decisions use only existing Free Tier resources |
| P-2 | Aiven plan is Free | No design assumes Startup/Business features |
| P-3 | No paid plan upgrade | No Pooling, no HA, no PITR assumption |
| P-4 | No second Aiven PostgreSQL | One database; no cross-database design |
| P-5 | No trial or temporary credit | No time-limited feature is a dependency |
| P-6 | No new paid or permanent external service | Only existing B2 free bucket is considered; no new secret unless unavoidable |
| P-7 | B2 only within existing free capacity (10 GB) | Archive is deferred and capacity MUST be verified before use |
| P-8 | Works on current infrastructure | No future upgrade is in the design path |
| P-9 | Duplicate prevention first | Unknown is never auto-retried; durability boundary is mandatory |
| P-10 | No exactly-once claim | V7 language is kept |
| P-11 | Ambiguous outcome fails closed | State machine unchanged |
| P-12 | Evidence is preserved | No unknown row is pruned; purge keeps hash and metadata |
| P-13 | Retention never removes needed evidence | Archive verified before database row removal; tombstones keep keys unique |

Where a guarantee cannot be met on Free Tier, it is listed as an explicit limitation, not resolved by assuming more resources.

---

## 4. Verified Aiven Constraints

All pages were re-read on 2026-12-21. Page dates shown are the "Last updated" dates shown by Aiven.

| ID | Constraint | Evidence text | Source | Class |
|---|---|---|---|---|
| A-01 | Single node, 1 CPU, 1 GB RAM, 1 GB disk | Free PostgreSQL services include: A single node, 1 CPU per virtual machine, 1 GB RAM, 1 GB disk storage | https://aiven.io/docs/products/postgresql/concepts/pg-free-tier (last updated Sep 8, 2026) | DOCUMENTED |
| A-02 | `max_connections = 20` | `max_connections` limit set to `20` | same | DOCUMENTED |
| A-03 | No connection pooling | No connection pooling; PgBouncer requires Startup plan or higher | same; https://aiven.io/docs/products/postgresql/concepts/pg-connection-pooling | DOCUMENTED |
| A-04 | One service of each type per organization | Only one service of each service type in your organization | free-tier page | DOCUMENTED |
| A-05 | No SLA | Not covered under Aiven's 99.99% SLA | free-tier page | DOCUMENTED |
| A-06 | No VPC, no static IP, no integrations | Limitations list | free-tier page | DOCUMENTED |
| A-07 | Free service may be powered off | Aiven reserves the right to power off free services with no initial usage, and with no continuative activity after notification; can power back on any time; may change cloud provider, region, or configuration | free-tier page; https://aiven.io/docs/platform/concepts/service-pricing (last updated Nov 6, 2026) | DOCUMENTED |
| A-08 | Fork to Free plan not allowed | Cannot fork a service to a free plan | free-tier page | DOCUMENTED |
| A-09 | Restore is fork-based, not in-place | Restore creates a new instance by forking; no rollback in-place | https://aiven.io/docs/products/postgresql/howto/restore-backup | DOCUMENTED |
| A-10 | Backup content | Daily full backup and WAL copied every 5 minutes | https://aiven.io/docs/products/postgresql/concepts/pg-backups (last updated Oct 30, 2026) | DOCUMENTED |
| A-11 | Free backup retention | Retention table lists Hobbyist, Startup, Business, Premium only; no Free row | same | UNVERIFIED for Free |
| A-12 | Free PITR | Pricing row "Restore to any point in time (PITR)": Free = "Single backup only for disaster recovery" | https://aiven.io/pricing/postgresql | DOCUMENTED wording; practical PITR on Free UNVERIFIED |
| A-13 | Aiven management connections | "Aiven can utilize any number of the connections for managing the service." No fixed number of 6 is documented | https://aiven.io/docs/products/postgresql/reference/pg-connection-limits (last updated Aug 5, 2026) | DOCUMENTED / reserved count UNVERIFIED |
| A-14 | `max_prepared_transactions` | Default `0`, max `10000`, changing causes service restart; no plan restriction stated | https://aiven.io/docs/products/postgresql/reference/advanced-params (last updated Jul 19, 2024) | DOCUMENTED; Free support UNVERIFIED |
| A-15 | `synchronous_commit` default | "The default is `off`" in `pg.synchronous_commit` description | same | DOCUMENTED; current live value UNVERIFIED |
| A-16 | `max_connections` parameter range | Parameter min `25`; contradicts Free plan limit `20` | same | DOCUMENTED contradiction |
| A-17 | Role management | `avnadmin` can `CREATE USER/ROLE`, `DROP USER/ROLE`, `CREATE DATABASE`, `GRANT/REVOKE`, `CREATE EXTENSION`, `REPLICATION`; no superuser | https://aiven.io/docs/products/postgresql/concepts/dba-tasks-pg | DOCUMENTED |
| A-18 | Developer tier is different | $5/month, 8 GB disk, same 20 connection limit, no pooling, never powered off automatically | https://aiven.io/docs/platform/concepts/service-pricing | DOCUMENTED |
| A-19 | `avnadmin` attributes on the existing service | `rolsuper=false`, `rolcreaterole=true`, `rolcreatedb=true`, `rolreplication=true`, `rolbypassrls=true`; catalog `outbox_*` absent; `pgcrypto` not installed; `max_prepared_transactions=0` | Phase B-1D read-only audit (historical); not re-queried in B-1H | VERIFIED ON AIVEN (read-only, Production) for those catalog facts only |

Separate evidence, not Aiven evidence:

| ID | Result | Class |
|---|---|---|
| E-01 | PostgreSQL 18.6 local: NOLOGIN owner, Worker/Operator group roles, no direct DML/sequence/DDL from runtime, SECURITY DEFINER owner and `session_user`, safe `search_path`, PUBLIC EXECUTE revoke, shadowing resistance, production isolation | VERIFIED LOCALLY (B-1E) |
| E-02 | PostgreSQL 18.6 local: creator with CREATEROLE gets `ADMIN OPTION=true, inherit=false, set=false`; `SET ROLE owner` fails until `GRANT ... WITH INHERIT TRUE, SET TRUE`; a CREATEROLE role with ADMIN can self-grant the `SET TRUE` membership | VERIFIED LOCALLY (B-1E) |
| E-03 | PostgreSQL 18.6 local: schema-scoped `ALTER DEFAULT PRIVILEGES ... REVOKE EXECUTE` was a no-op; global `ALTER DEFAULT PRIVILEGES FOR ROLE outbox_owner REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC` stored `defaclnamespace=0` and new functions did not get PUBLIC EXECUTE | VERIFIED LOCALLY (B-1E) |
| E-04 | Local measurement on 2026-12-21: `render_daily_card` JPEG (686x1024, quality 95) = 281–346 KiB | VERIFIED LOCALLY (measurement) |
| E-05 | Current code: `app/database/connection.py` pool_size=3, max_overflow=2; no long-running Bot in repository; hourly external trigger + one workflow concurrency group | VERIFIED LOCALLY (code inspection) |

No new connection to Aiven Production was made in B-1H. No secret, DSN, token, or environment file content was printed.

---

## 5. Single-Database Architecture

### 5.1 Decision

- MUST keep all Outbox tables and Telegram delivery state in the existing Application Database.
- MUST NOT use `PREPARE TRANSACTION`, `COMMIT PREPARED`, or `ROLLBACK PREPARED` in migration, function, script, or test design.
- MUST NOT enable `pg.max_prepared_transactions` for Outbox.
- MUST NOT create a second PostgreSQL service or a second database for Outbox.
- MUST NOT name or model any table as if it belongs to a separate "Restore Destination DB".

### 5.2 Dependency check on V7

A repository-wide search on 2026-12-21 for `PREPARE TRANSACTION`, `COMMIT PREPARED`, `ROLLBACK PREPARED`, `2PC`, `prepared transaction`, and "restore destination" returned no matches. V7 describes a single database with five `outbox.*` tables and function-only access. The earlier P1 idea of coordinating the Application DB with a "Restore Destination DB" through Prepared Transactions is not part of V7. V8 closes that path.

Restore in this project is not a second database. The existing scripts (`scripts/backup.sh`, `scripts/restore.sh`, `scripts/migrate_with_backup.sh`) dump and restore the same Application Database. The Restore Drill (`scripts/restore_drill.sh`) uses a throwaway local PostgreSQL on a CI runner only; it is not part of the Outbox architecture.

### 5.3 Transaction boundaries

```text
+---------------------------------------------------------------+
|                 Single Application Database                    |
|                                                               |
|  Business tables (articles, reports, slots, ...)              |
|  outbox.telegram_deliveries / parts / attempts /              |
|         part_attempts / recoveries / archive_batches /        |
|         delivery_key_tombstones / delivery_gate               |
|                                                               |
|  Functions owned by outbox_owner (SECURITY DEFINER)           |
|  Worker/Operator logins have EXECUTE only, no direct DML       |
+---------------------------------------------------------------+
        ^                                      |
        | 1. short TX: function call + commit  | 2. one Bot API call
        |    (SET LOCAL synchronous_commit=on) |    (outside TX)
        |                                      v
+---------------------------------------------------------------+
|                   External Telegram Bot API                    |
|       (no atomicity with PostgreSQL; response may be lost)     |
+---------------------------------------------------------------+
```

Internal transactions (per Delivery):

1. `create_delivery`: short DB transaction; persists Delivery, Parts, frozen Manifest; commits.
2. `claim_delivery`: short DB transaction; issues lease/generation; commits before any send.
3. `start_part_attempt`: short DB transaction; commits before one Bot API call.
4. One direct Bot API call; no retry wrapper, no POST replay.
5. `record_part_result`: short DB transaction; commits result or `unknown`.
6. `finalize_delivery`: short DB transaction when every Part is confirmed.

External transaction boundary: Telegram. V8 claims no atomicity between PostgreSQL and Telegram, and no atomicity with any other external service. Telegraph creation remains outside Outbox (V7 §10).

### 5.4 Optional business-state transaction

When a business action (for example, marking a report published) and `create_delivery` happen in the same database, the caller MAY call `create_delivery` in the same short transaction as the business update. This gives one local ACID commit for business state plus delivery intent. It does not cover the Telegram call.

---

## 6. Transaction Durability

### 6.1 Problem

Aiven documentation states `pg.synchronous_commit` default is `off` (A-15). With `off`, a commit is acknowledged after WAL write, before WAL flush. A backend crash keeps the data. An OS crash, power loss, or storage failure can lose the most recent committed transactions.

Two crash cases:

Case D-1 (application crash, no data loss):

1. `start_part_attempt` commits.
2. Worker sends to Telegram; Telegram accepts.
3. Worker crashes before `record_part_result`.
4. After lease expiry, `mark_expired_delivery_unknown` sees a started Part-Attempt and sets `unknown`.
Result: no automatic resend. This is V7 behavior.

Case D-2 (database loses recent commits):

1. `start_part_attempt` commits with `synchronous_commit=off`.
2. Worker sends to Telegram; Telegram accepts.
3. Power or OS failure loses the recent WAL records, including the Part-Attempt insert/update.
4. Database restarts; Delivery and Part are still `pending`.
5. A worker claims the Delivery and sends the same Part again.
Result: duplicate Telegram message. The safety property fails.

### 6.2 Requirement

- MUST execute `SET LOCAL synchronous_commit = on` in every Outbox transaction that forms a duplicate-prevention or durability boundary.
- MUST do this both inside the database function body and in the application transaction wrapper (`BEGIN; SET LOCAL synchronous_commit = on; ...; COMMIT;`).
- MUST NOT rely only on a function-level `SET synchronous_commit = on` clause in `CREATE FUNCTION`: that setting resets when the function returns, before the caller commits. Only `SET LOCAL` lasts to the transaction end.
- MUST NOT rely on a permanent Aiven parameter change. No parameter change is requested in this phase, and Free Tier support for changing it is UNVERIFIED.
- SHOULD verify that no role-level or database-level setting for `outbox_owner` or the application login overrides this; `SET LOCAL` overrides session/database defaults for the transaction anyway.

### 6.3 Where `SET LOCAL` is required

| Transaction / function | Boundary purpose | `synchronous_commit` | Notes |
|---|---|---|---|
| `create_delivery` | Durable unique `delivery_key`, immutable manifest and fingerprint | MUST on | If lost, the same key could be created again with a different payload; loses duplicate protection |
| `claim_delivery` | Lease token and generation issuance | SHOULD on | If lost, retry is safe (still pending), but lease/generation evidence is lost |
| `start_part_attempt` | Committed send boundary | MUST on | Critical Case D-2 boundary |
| `record_part_result` | Durable sent/unknown/failed result | MUST on | A lost `sent` result turns a delivered Part into `unknown` after crash; safe from duplicates, but evidence is lost; a lost `failed` 429 result is safe |
| `finalize_delivery` | Terminal `sent` state | MUST on | Evidence integrity |
| `mark_expired_delivery_unknown` | `unknown` state stops automatic retry | MUST on | If `sending` with started Part-Attempt were restored to an older state, retry risk returns |
| `recover_delivery` | Operator state change, Recovery row, replacement Delivery | MUST on | Recovery proof |
| `purge_part_image_bytes` | Image byte purge after terminal state | MUST on | Purge must not precede or outlive its evidence metadata inconsistently |
| `close_delivery_gate` / `open_delivery_gate` | Recovery Gate state | MUST on | Gate close must persist before any restore workflow continues |
| `insert_archive_batch` / `mark_archive_verified` | Archive proof before prune | MUST on | Wrong prune risk |
| `prune_terminal_history` | Row removal after archive proof | MUST on | Evidence integrity |

### 6.4 PostgreSQL behavior notes

- `SET LOCAL` is valid only inside a transaction block. If the application calls a function in autocommit mode, PostgreSQL wraps the statement in an implicit transaction, and `SET LOCAL` applies to that transaction. This is safe.
- If the caller opens a transaction, calls several functions, does network I/O, and commits later, `SET LOCAL` stays on until commit, but the transaction is held across network I/O. V7 forbids this design; the application protocol MUST NOT hold a transaction across the Telegram call.
- SECURITY DEFINER does not block `SET LOCAL synchronous_commit = on`; `synchronous_commit` is a user-settable GUC. The function owner role's attributes do not give extra bypass.
- A function body can execute `SET LOCAL` directly as its first statement. It affects the caller's transaction.
- On `ROLLBACK`, `SET LOCAL` is rolled back with the transaction. The setting never persists beyond the transaction; the server default (`off`, as documented) returns.
- A database superuser can change server parameters. Outbox design grants no superuser to runtime or migration roles.
- Performance: `on` means one local WAL flush per Outbox commit. Telegram HTTP latency dominates; one local fsync per state transition is acceptable on the hourly batch.

### 6.5 Crash matrix with V8 durability

| Crash point | Commit state | Result after recovery | Automatic resend? |
|---|---|---|---|
| Before `start_part_attempt` commit | No Part-Attempt | Part stays pending; claim later | No (never sent) |
| After `start_part_attempt` commit, before HTTP | Part-Attempt exists | Lease expiry → `unknown` | No |
| HTTP accepted; crash before `record_part_result` | Part-Attempt started | Lease expiry → `unknown` | No |
| Power/OS failure after `start_part_attempt` commit | WAL flushed (`on`) | Row survives; `unknown` path | No |
| Power/OS failure with `synchronous_commit=off` (prohibited) | Recent commit may be lost | Delivery appears pending | YES — prohibited by design |
| After `record_part_result(sent)` commit | Part sent | Finalize sees sent; no resend | No |
| After `record_part_result(unknown)` commit | Part unknown | Delivery unknown; blocked | No |
| During `recover_delivery` before commit | Rolled back | Recovery not recorded | Repeating same key is idempotent |

---

## 7. Telegram Delivery Contract

This section keeps B-1C and V7 §8/§9 unchanged.

- MUST use one direct Bot API invocation per Part-Attempt.
- MUST bypass `send_telegram_message_resilient`.
- MUST NOT use any SDK, HTTP client, or infrastructure automatic retry for POST.
- MUST disable redirects for the dedicated Outbox HTTP session (B-1C: `allow_redirects` default is `true` in aiohttp; must be set false).
- MUST set an explicit request timeout smaller than the lease.
- MUST validate payload and manifest before the `start_part_attempt` commit.

| Observed outcome | Classification | State | Auto retry |
|---|---|---|---|
| Local validation error before request construction | Definite pre-send | failed | No (needs corrected payload/new key) |
| DNS/connect failure proven before any request bytes | Definite pre-send | failed | Bounded retry allowed |
| Timeout after request may have started | Ambiguous | unknown | No |
| Connection reset after request may have started | Ambiguous | unknown | No |
| Generic Telegram network error without pre-send proof | Ambiguous | unknown | No |
| Received 429 with retry_after | Definite rejection | failed, retryable, per-Part retry time | Yes, after retry time |
| Received 413 (entity too large) | Definite rejection | failed, non-retryable | No |
| Received 400/401/403/404/409 | Definite rejection | failed, non-retryable | No |
| 5xx or malformed response | Ambiguous unless transport proves rejection | unknown | No |
| Crash after start_part_attempt commit | Ambiguous boundary | unknown after expiry | No |

Each Part-Attempt row is committed before the call. V8 adds the `synchronous_commit=on` rule for that commit (§6).

---

## 8. Image Storage and Lifecycle

### 8.1 Facts

- The only Part kind that carries bytes is the Daily Card photo (`publish_daily_card_photo`, `app/telegram/publisher.py:458-530`; renderer `app/reports/daily_card.py:153-201`).
- Measured bytes (E-04): 281–346 KiB per image, average about 315 KiB.
- JPEG compresses poorly under TOAST. Each image is stored as roughly 160 TOAST chunks.
- Current default target is `admin` (`app/config.py:110`); mode `both` creates two destinations, and in V7 two independent Deliveries would each store the bytes unless shared.
- V7 stores `image_bytes BYTEA` permanently and forbids deletion.

### 8.2 Options

#### Option A — Temporary bytes in PostgreSQL (primary)

- `create_delivery` stores `image_bytes` as in V7.
- Bytes MUST be kept while Delivery or any Part is `pending`, `sending`, `failed` (retryable or awaiting cause correction), or `unknown`; also while any open Recovery or unresolved Attempt exists.
- Bytes MAY be purged only when:
  - Delivery status is terminal (`sent` or `failed` with `retryable=false`),
  - every Part is terminal,
  - no Part-Attempt is `started`,
  - no open Recovery references the Delivery,
  - the Delivery has not been updated for a grace period (default proposed 14 days; owner decision),
  - the operator or a bounded maintenance function calls `purge_part_image_bytes`.
- The purge sets `image_bytes = NULL` and writes `image_purged_at`, while keeping `image_sha256`, `image_size_bytes`, and the frozen manifest bytes and fingerprint.
- `claim_delivery` and `start_part_attempt` MUST fail closed for a photo Part where `image_bytes IS NULL` and `image_sha256 IS NOT NULL`.
- Purge MUST be performed by an operator-only function. No TTL, no trigger-based auto-delete, no direct DELETE.

Cost and behavior: zero extra cost. Disk stays bounded by active and unresolved images. Retry works for all states where retry is allowed. Recovery is possible for every non-terminal state. Evidence keeps content hash and size, not the bytes.

Risk: after purge, an operator manual resend of an old Delivery must create a new Delivery with newly supplied bytes; the new Delivery has a new key (derived from the recovery request key) and its own hash. If the new bytes differ, that is explicit new content with duplicate-risk acknowledgement. This does not change the original Delivery fingerprint.

#### Option B — Existing Backblaze B2, content-addressed (alternative)

- Store image at key `outbox/images/sha256/<hex>` in the existing bucket using the existing B2 credentials (`B2_APPLICATION_KEY_ID`, `B2_APPLICATION_KEY`, `B2_BUCKET_NAME`). No new paid service.
- Upload is idempotent: an object with the same SHA-256 key and same size is accepted if already present.
- DB keeps `image_storage='b2'`, `image_object_key`, `image_sha256`, `image_size_bytes`, `image_purged_at` (when local copy is removed), and `image_missing_at`.
- Outbox needs image bytes at `create_delivery` validation and at every send attempt (including manual resend). It does not need bytes after Delivery is terminal and no resend is authorized.
- If the object is missing or unavailable when a Part must be sent: fail closed. Part remains `failed`/non-retryable (no send occurs) or Delivery cannot be created. Never send with different content.
- Risk: the existing B2 bucket also holds daily dumps and has a documented 10 GB free limit (`docs/BACKUP_RESTORE.md`). Current free space is UNVERIFIED. The existing B2 key can write to the bucket; if the key is read-limited, upload fails and the design must fail closed. No new secret is required if the existing key has write access; that is UNVERIFIED.

#### Option C — Remove image after send

- This is the terminal half of Option A. It is not sufficient alone because `pending`/`sending`/`failed retryable`/`unknown` states still need the exact bytes for retry or evidence.

### 8.3 Comparison

| Criterion | A: temporary DB | B: B2 reference | C: delete after send |
|---|---|---|---|
| Cost | $0 | $0 within existing 10 GB | $0 |
| Disk | Bounded by non-terminal/unknown images | Almost none | Same as A |
| WAL | One insert per photo Delivery; no rewrite on retry | Small row only | Same as A |
| Complexity | Low: one purge function | Medium: upload, download, verify, failure handling, B2 outage path | Low, incomplete alone |
| Retry | Available while non-terminal | Available if B2 reachable | Not available after send (not needed) |
| Recovery | Available while non-terminal | Depends on B2 availability | Available only while non-terminal |
| Evidence | Keeps hash, size, manifest; bytes only if unresolved | Keeps hash, size, object key | Keeps hash, size |
| B2 dependency | None | Yes for create/retry | None |
| Wrong-image risk | None while bytes exist; fail closed after purge | Fail closed on hash/size mismatch or missing object | None |
| Free-tier fit | Good | Good if free space and write permission exist | Good as part of A |

### 8.4 Decision

- Primary: Option A.
- Alternative: Option B, deferred (SHOULD NOT be built in the first implementation; MAY be added later if archive or audit requires bytes beyond the grace period).
- Option C is included in A as the purge mechanism.
- Fingerprint rule: `manifest_fingerprint` is fixed at `create_delivery` and never changes. The canonical manifest bytes contain `image_sha256` and, if useful, `image_size_bytes`; they do not contain `image_bytes`. After purge, the original fingerprint remains provable from stored canonical manifest and hash metadata. PostgreSQL still cannot recompute SHA-256 of purged bytes; that limitation is recorded explicitly (V7 §7.2).

---

## 9. Retention and Archival

### 9.1 Per-table classification

| Table | Write pattern | Must persist permanently | Can be archived | Can be removed from DB after archive | Needed for recovery | Needed to prove no duplicate | Unique key that must stay |
|---|---|---|---|---|---|---|---|
| `telegram_deliveries` | Insert + many state updates | All `pending/sending/failed/unknown`; open recovery; recent terminal rows | Terminal rows older than retention window | Only after verified archive + no open references | Yes while non-terminal | Yes (`delivery_key`, fingerprints, status) | `delivery_key` (see tombstone) |
| `telegram_delivery_parts` | Insert + state updates; `image_bytes` purge | All non-terminal Parts; hashes for terminal | Terminal rows older than window | With parent Delivery only | Yes while non-terminal | Yes (manifest, chunk hash, message ID) | `(delivery_id, part_index)`; composite `(id, delivery_id)` |
| `telegram_delivery_attempts` | Insert (running) + one terminal update | Attempt history for reconciliation | Terminal rows older than window | With parent Delivery only | History only | Proves no hidden sends | `(delivery_id, attempt_number)` |
| `telegram_delivery_part_attempts` | Insert (`started`) + one terminal update | All rows supporting sent/unknown | Terminal rows older than window | With parent Delivery only | Critical for unknown boundary | Critical (send boundary) | `(attempt_id, part_id)` |
| `telegram_delivery_recoveries` | Append-only | All rows; open recovery rows never archived | Closed rows older than window | With archive batch only | Yes | Yes (operator evidence) | `recovery_request_key` |
| `telegram_delivery_key_tombstones` (new) | Append-only | Permanently, even after all other rows are pruned | Copy in archive only | NEVER from DB | No | Yes, prevents key reuse | `delivery_key` |
| `telegram_delivery_archive_batches` (new) | Insert + one verification update | Verified batch proof | — | Keep summary permanently | Yes | Yes | `batch_key` |
| `telegram_delivery_gate` (new) | Single-row updates | Always (one row) | No | Never | Yes | Gate blocks publish | Fixed singleton id |

### 9.2 Two-layer model

Active layer (database):

- All non-terminal Deliveries and Parts: `pending`, `sending`, `failed`, `unknown`.
- All open Recovery rows and unresolved Attempt / Part-Attempt rows.
- Terminal rows within the retention window (proposed default 12 months; owner decision).
- Compact rows only: photo bytes purged per §8 after grace; text, manifest, hashes, message IDs, attempt history kept.
- Gate and tombstones.

Archive layer (optional, deferred):

- Export of terminal, non-unknown Deliveries older than the retention window, as NDJSON where each line is a Delivery with its Parts, Attempts, Part-Attempts and Recoveries, gzip compressed, plus a manifest containing row counts and SHA-256 of each object.
- Target: existing bucket, prefix `outbox/archive/<UTC date>/`.
- The daily full `pg_dump` is already a full backup, but it is not a selective, verifiable, independently restorable archive of Outbox history. Full backup covers every table and is restored by overwriting the whole database; archive contains only terminal Outbox evidence and can be read without restoring the live database.

### 9.3 Retention rules (mandatory)

- TTL automatic deletion MUST NOT be used.
- Runtime roles MUST NOT delete rows.
- `unknown` Deliveries MUST NEVER enter pruning, regardless of age.
- Deliveries with any `pending`, `sending`, `failed`, unresolved Attempt/Part-Attempt, or open Recovery MUST NEVER be pruned.
- Recovery rows MUST NOT be deleted unless their archive object is verified.
- A Delivery row MUST NOT be pruned unless a tombstone row with the same `delivery_key` is committed in the same transaction.
- A key MUST NOT be reusable after pruning: `create_delivery` checks both `telegram_deliveries.delivery_key` and `telegram_delivery_key_tombstones.delivery_key`. If a key is in tombstones, `create_delivery` returns a conflict (not a new Delivery), unless a separately approved operator action with evidence explicitly authorizes a new delivery under a new key.
- Pruning MUST be an operator-only SECURITY DEFINER function; it runs in bounded batches; it deletes children in canonical order under the same Delivery locks.

### 9.4 Archive protocol (only if/when enabled)

1. Select eligible terminal Deliveries, oldest first, bounded batch.
2. Build NDJSON.gz and a manifest; compute SHA-256.
3. Upload to B2 using existing credentials; verify remote size and checksum.
4. Commit `archive_batches` row with object key, SHA-256, counts and status `verified` (`synchronous_commit=on`).
5. Only then, in a separate short transaction, prune rows and insert tombstones referencing `batch_id`.
6. If upload fails or B2 unavailable: stop. No database row is deleted.
7. If crash occurs before step 4: repeat is safe (upload is idempotent by object key; no prune happened).
8. If crash occurs after step 4 before prune: repeat sees verified batch and finishes prune idempotently.
9. If crash occurs during prune: transaction rollback leaves rows; repeat deletes the same set.

Recommendation: SHOULD DEFER building archive. At Normal volume, compact terminal rows are under ~100 MiB/year (§16). Revisit when measured database usage approaches 60–70% of disk or after 12 months, whichever comes first. Existing daily B2 dump with 8-day prune policy is not sufficient as a long-term archive unless its retention is changed by the owner.

---

## 10. Backup and Restore

### 10.1 Existing project backup

Inspected files (2026-12-21): `docs/BACKUP_RESTORE.md`, `.github/workflows/backup.yml`, `.github/workflows/restore-drill.yml`, `scripts/backup.sh`, `scripts/restore.sh`, `scripts/restore_drill.sh`, `scripts/prune_backups.sh`, `scripts/migrate_with_backup.sh`.

Facts:

- Daily `pg_dump -Fc` of `DATABASE_URL` via `postgres:18-alpine`, validated with `pg_restore --list`, uploaded to `<remote>:<bucket>/db/newsbot-backup-<UTC>.dump`, size verified.
- `pg_dump` runs as `avnadmin` on the Application Database (the `DATABASE_URL` secret).
- `pg_restore` is not run against Aiven by the workflows. The restore drill restores to a throwaway local PostgreSQL 18 container with `--no-owner --no-privileges`, and checks only the existing `public` tables list (`EXPECTED_TABLES` in `scripts/restore_drill.sh`). It does not know about `outbox`.
- `scripts/restore.sh` restores in place into `DATABASE_URL` with `--clean --if-exists`; this drops and recreates objects in the existing database.
- Pruning is explicit and separate (`scripts/prune_backups.sh --yes`); default keep newest 3 and dumps older than 8 days eligible.
- `docs/BACKUP_RESTORE.md` states B2 free tier 10 GB, zero egress (up to 3x stored data per day), bucket-scoped key.
- `migrate_with_backup.sh` forces a verified backup before any pending migration.

### 10.2 Answers to the required questions

| # | Question | Answer | Class |
|---|---|---|---|
| 1 | Does existing `pg_dump` cover Outbox? | Yes, if the `outbox` schema exists. `pg_dump` without `--schema` includes all schemas and their tables, data, indexes, constraints, triggers, functions and ACLs. | INFERRED from command/script and PostgreSQL behavior; not run |
| 2 | Is backup consistent? | Yes within one database. `pg_dump` reads one consistent MVCC snapshot across tables. It does not stop writers. In-flight uncommitted transactions are excluded by snapshot semantics. | DOCUMENTED PostgreSQL behavior; not run |
| 3 | Are Delivery, Attempt, Recovery rows present? | Yes, as ordinary table data in the dump, including uncommitted-then-committed records visible at the snapshot. | INFERRED |
| 4 | Is a separate Outbox archive required? | Not for backup coverage. Only needed later for selective evidence beyond DB retention (§9). | Design choice |
| 5 | Can restore run on an empty Free-compatible PostgreSQL? | Yes for schema and data; roles must exist first. `outbox_owner`, `outbox_worker`, `outbox_operator` and runtime logins are cluster-level objects; `pg_dump` does not create roles. | INFERRED; Aiven-specific ownership/role restore UNVERIFIED |
| 6 | Does restore require a new service? | Not with the project's `pg_dump` path: restore goes into the existing database. Aiven's native restore is fork-based and does create a new service. | DOCUMENTED (A-09) |
| 7 | Does a new service hit one-per-organization? | Yes, a second Free PostgreSQL is not available (A-04); and Fork to Free is not allowed (A-08). | DOCUMENTED |
| 8 | Can the existing DB be reused? | Yes via `pg_restore --clean --if-exists`, but it overwrites all tables; this is the only free in-place path. Data written after the dump is lost. | DOCUMENTED in script; consequence INFERRED |
| 9 | Must restore be tested in a separate environment? | Yes: restore drill on a throwaway local PostgreSQL MUST be extended to cover the `outbox` schema in the future. Real restore into the live free service MUST NOT be part of the drill. | MUST |
| 10 | Who may run restore? | Owner/operator only. `scripts/restore.sh` requires typing `yes`; the workflow-boundary and secrets are owner-controlled. Outbox has no restore function. | MUST |
| 11 | When may Telegram be re-enabled? | Only after the Recovery Gate procedure in §11 completes and the owner/operator opens the gate. | MUST |

### 10.3 Aiven-native backup limitations

- Free backup retention is not documented (A-11). Do not rely on a specific number of days.
- PITR is not documented for Free; pricing calls it "Single backup only for disaster recovery" (A-12).
- Restore creates a fork; fork to Free is not allowed (A-08, A-09). A paid fork is forbidden by policy.
- Therefore the project MUST treat the existing B2 `pg_dump` as the primary evidence-bearing backup, with explicit retention decided by the owner. The current 8-day prune window is short for Outbox audit; owner decision required.

### 10.4 Backup vs Archive

- Full database backup (`pg_dump`): all tables and schemas, single consistent snapshot, restore overwrites the whole database, binary custom format, relatively large, includes non-Outbox tables.
- Outbox archive (optional): terminal Outbox evidence only, NDJSON.gz + SHA-256 manifest, small, append-only per batch, verifiable independently, does not restore the live database.
- They are not substitutes: backup answers "restore the database to a past point"; archive answers "keep a verifiable record of old terminal deliveries after removing rows from a 1 GB database".

### 10.5 Restore risk after lost evidence

A restore returns the database to snapshot time T. Telegram may have accepted messages after T whose Outbox state existed only after T. Without a gate, a worker could claim and resend such Deliveries. §11 addresses this.

Role prerequisite for restore:

- Before restore into a fresh database, cluster roles (`outbox_owner`, `outbox_worker`, `outbox_operator`, runtime logins) MUST be provisioned, or `pg_restore` will fail on ownership/ACL entries.
- Whether `avnadmin` can execute `pg_restore --clean --if-exists` on objects owned by `outbox_owner` is UNVERIFIED. This is an implementation gate (see §22).

---

## 11. Recovery Gate

### 11.1 Rule

After any suspected restore, database rollback, failover to an older backup, or unexplained Outbox inconsistency, no old Delivery may be auto-resent. Telegram publishing MUST remain blocked until reconciliation is complete.

### 11.2 Two-layer gate

Layer 1 — external to the database (primary):

- A non-secret repository variable, for example `OUTBOX_PUBLISH_ENABLED`, read by the Batch Runner from environment/vars.
- It is not restored by `pg_restore`, so it survives a database rollback.
- Default when unset: disabled.
- The owner/operator disables it before a restore and enables it only after reconciliation.

Layer 2 — inside the database (defense in depth):

- Single-row table `outbox.telegram_delivery_gate (id smallint primary key check id=1, is_open boolean not null default false, closed_reason text, closed_at timestamptz, opened_at timestamptz, opened_by text)`.
- On fresh migration, gate MUST be `is_open=false`.
- `create_delivery`, `claim_delivery`, and `start_part_attempt` MUST check `is_open=true`; otherwise raise `DeliveryGateClosed`. Worker functions check inside the locked transaction.
- `mark_expired_delivery_unknown`, `record_part_result`, `finalize_delivery` MUST still be allowed when the gate is closed, so existing in-flight state can be recorded safely. They are not new sends.
- `open_delivery_gate` is operator-only SECURITY DEFINER, requires reason and evidence; `close_delivery_gate` is operator-only; both `SET LOCAL synchronous_commit=on`.

A restored database snapshot contains the gate state from snapshot time, which may be `open`. Therefore the external layer is mandatory and the restore procedure MUST call `close_delivery_gate` immediately after restore, before any Batch Runner starts.

### 11.3 Exit criteria (evidence required)

Before opening the gate after a restore at or before T:

1. Identify the backup filename, its UTC dump time T, and the dump's SHA-256 or archive listing.
2. Record in Recovery evidence: restore operator, time, reason, backup object key.
3. List all Deliveries that are `sending`, `pending`, or `unknown`, or that have any Attempt/Part-Attempt with `started_at <= T` or `updated_at >= T` where relevant; also check legacy message ID fields (`DailyReport.telegram_message_ids`, `BulletinSlot.message_ids`, `TelegraphReport.telegram_message_id`) for the affected window.
4. For each ambiguous Part, reconcile against Telegram evidence (manual or operator-provided reference).
5. Use `recover_delivery` with `confirm_part_sent`, `confirm_part_not_sent`, or `authorize_manual_resend` (duplicate risk acknowledged) as appropriate. Each action uses a unique `recovery_request_key` and evidence reference.
6. Verify no Delivery remains in `sending`, and all `unknown` rows are either confirmed or explicitly acknowledged.
7. Open the gate in the database and enable the external switch; record both actions.

### 11.4 Which layer is required

- Both. The external switch is the only layer that is guaranteed not to be rolled back with the database. The database gate enforces fail-closed behavior for every function caller even if the application flag is misconfigured.

---

## 12. Connection Budget

Aiven Free `max_connections=20` (A-02). Aiven states it can use "any number" for management (A-13). The number 6 reserved is not documented and MUST NOT be assumed.

| Consumer | Max connections | Timing | Note |
|---|---|---|---|
| `run_once.py` Batch (including Outbox Worker) | 5 | Hourly batch | `pool_size=3` + `max_overflow=2` in `app/database/connection.py` |
| Alembic migration | 1 | In the same cron job, before `run_once.py`, sequential | Not concurrent with batch pool |
| `scripts/backup.sh` (`pg_dump`) | 1 | Separate daily workflow at 01:00 UTC; can overlap the hourly batch by a few minutes | One extra connection |
| Restore / operator query (manual) | 1–2 | Manual only | Must not run during batch without owner coordination |
| Telegram Bot long-running | 0 | Does not exist in repository | No polling/webhook process |
| Aiven management/monitoring | unknown | any time | Keep headroom |
| Aiven restore drill (local CI PostgreSQL) | 0 on Aiven | Never reaches Aiven | Local only |

Decisions:

- MUST keep Outbox Worker inside the same process/pool as `run_once.py`; it MUST NOT open a second engine or pool.
- MUST use at most 5 connections from the application process in normal operation; target peak application usage ≤8 including migration and backup.
- SHOULD close the SQLAlchemy engine/pool at the end of `run_once.py` (existing process exit does this; no change required if engine disposes on exit).
- SHOULD NOT hold a transaction open across a Telegram HTTP request. The Outbox protocol uses short transactions around each function call.
- MAY lower `pool_size` to 2 / `max_overflow` to 2 if evidence shows actual concurrency below 4, but this is not required and MUST NOT be changed in this phase.
- Backup timing SHOULD avoid the top of the hour (existing 01:00 UTC is acceptable; cannot be guaranteed to avoid overlap). Headroom of at least 12 connections covers overlap.
- Migration and batch run sequentially in the same workflow; no concurrent migration.
- No PgBouncer. No connection pooling service.

Budget summary: documented limit 20; planned application peak 5 in normal batch, 6 including backup; worst planned 8; at least 12 connections left for Aiven management and noise. No reliance on the unverified "6 reserved" claim.

---

## 13. Security and Role Model

V7 §5 is kept. V8 applies B-1E findings.

### 13.1 Roles

- `outbox_owner`: NOLOGIN; owns schema, tables, triggers, functions, sequences.
- `outbox_worker`: NOLOGIN group role for application login (for example the runtime login used by `DATABASE_URL`). Runtime login MUST NOT be a superuser, schema owner, or member of `outbox_owner`.
- `outbox_operator`: NOLOGIN group role for operator logins; only for recovery, gate, purge, archive/prune functions.
- migration role: separate from runtime roles.

### 13.2 Migration role membership

- MUST use: `GRANT outbox_owner TO migration_role WITH INHERIT TRUE, SET TRUE, ADMIN TRUE;`
- SHOULD be provisioned out-of-band by the owner/administrator before migration runs.
- SHOULD NOT be created by the migration itself; a migration that creates its own privileged role weakens separation and fails on providers that restrict `ADMIN` delegation.
- Migration MUST fail closed with a clear prerequisite error if the membership with `SET TRUE` is absent.
- The migration MUST NOT weaken the model by falling back to runtime-owned objects or SECURITY INVOKER when membership is missing.
- Aiven-specific ability to execute this grant from `avnadmin` is UNVERIFIED (B-1E is local PostgreSQL 18.6 evidence only).

Preflight check idea (future implementation): verify `pg_has_role(current_user, 'outbox_owner', 'MEMBER')` and successfully execute `SET ROLE outbox_owner` in a pre-DDL transaction; abort on failure.

### 13.3 Default privileges

- MUST execute before creating any Outbox function:
  `ALTER DEFAULT PRIVILEGES FOR ROLE outbox_owner REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;`
- MUST use the global form (no `IN SCHEMA`); schema-scoped form was a no-op in B-1E (E-03).
- MUST also explicitly `REVOKE ALL ON FUNCTION ... FROM PUBLIC;` after each `CREATE FUNCTION` (defense in depth).
- MUST revoke all schema/table/sequence/function privileges from PUBLIC.
- Worker: USAGE on `outbox`; EXECUTE only on approved worker functions; no direct SELECT/INSERT/UPDATE/DELETE/TRUNCATE; no sequence access; no schema CREATE; no ownership; no CREATEROLE; no BYPASSRLS.
- Operator: USAGE on `outbox`; EXECUTE only on operator functions and approved read-only functions/views; no direct table DML; no direct Recovery INSERT.
- `outbox_owner` is never granted to runtime logins.

### 13.4 SECURITY DEFINER contract

Every state-changing function MUST:

- be SECURITY DEFINER;
- be owned by `outbox_owner`;
- declare `SET search_path = pg_catalog, outbox, pg_temp` (pg_temp last);
- schema-qualify all object references;
- have EXECUTE revoked from PUBLIC and explicit grants only;
- authorize using `pg_has_role(session_user, 'outbox_worker', 'member')` or operator equivalent;
- check the gate where applicable;
- use `SET LOCAL synchronous_commit = on` first statement (§6);
- validate all inputs and never trust caller-supplied operator identity;
- not use a caller-settable GUC as an authorization boundary;
- not accept an `image_bytes` value whose SHA-256 the application supplies without structure check (V7 §7.2 boundary kept).

### 13.5 Aiven-specific status

Everything above is VERIFIED LOCALLY on PostgreSQL 18.6 (E-01..E-03). On Aiven it is UNVERIFIED except where §4 cites documented privileges. No claim of Aiven verification is made.

---

## 14. State Machine

States and transition rules are unchanged from V7.

Delivery and Part: `pending`, `sending`, `sent`, `failed`, `unknown`.
Attempt: `running`, `sent`, `failed`, `unknown`, `lost_lease`.
Part-Attempt: `started`, `sent`, `failed`, `unknown`.

Non-weakenable rules:

- Committed Part-Attempt is the ambiguity boundary.
- Timeout, network reset, crash after commit, HTTP 5xx, malformed response → `unknown`.
- Valid 429 → `failed`, retryable per Part.
- 413 → `failed`, permanent.
- 400/401/403/404/409 → `failed`, permanent.
- `unknown` is never automatically retried.
- Sent Parts are preserved on retry; only failed retryable Parts reset to pending.
- One Bot API call per Part.
- No hidden retry in SDK or transport; no `send_telegram_message_resilient`; no POST replay; redirects disabled.
- Recovery is operator-only, with evidence, unique idempotency key, atomic state change and evidence insert, explicit duplicate-risk acknowledgement for manual resend.
- Terminal Attempt/Part-Attempt/Recovery rows are immutable and cannot be deleted directly.
- Gate: `create_delivery`, `claim_delivery`, `start_part_attempt` require open gate; recording/finalizing/expiry still allowed with closed gate so no state is left inconsistent.

V8 additions are limited to: gate checks, photo-byte purge function on terminal rows, optional tombstone/archive tables, and durability setting. None of these adds a path to resend an ambiguous Part.

---

## 15. Fingerprint and Evidence

V7 §7 is kept.

- `fp:v1` canonicalization: UTF-8, sorted keys, `(',', ':')` separators, `ensure_ascii=False`, reject NaN/Infinity, deterministic ordering, normalized destination, integer indices.
- `payload_fingerprint`, `chunk_hash`, `manifest_fingerprint`, `image_sha256` as V7.
- `manifest_fingerprint` is frozen at `create_delivery`; it is never recomputed after image purge.
- Canonical manifest and payload bytes are immutable and retained even after byte purge or row archive.
- When photo bytes are purged, the Part keeps `image_sha256`, `image_size_bytes`, `image_purged_at`; the original Delivery and manifest fingerprints remain unchanged.
- Database cannot independently prove the SHA-256 matches supplied bytes unless a verified DB hashing extension is adopted; V7 limitation is retained.
- Evidence for Recovery: `telegram_delivery_recoveries` row with `operator_db_role` from `session_user`, reason, evidence ref, SHA-256 if applicable, previous/new status, duplicate-risk acknowledgement, replacement Delivery id.
- Archive manifest (if archive is built) includes SHA-256 of each object and row counts; archive object key and hash are recorded in `archive_batches`.

---

## 16. Capacity and Growth Estimates

### 16.1 Assumptions (explicit)

All numbers are estimates. Existing database size on Aiven is unknown (UNVERIFIED); thresholds below refer to Outbox share of the 1 GB limit.

| Assumption | Low | Normal | High |
|---|---|---|---|
| Deliveries per day | 10 | 30 | 100 |
| Average Parts per Delivery | 1.5 | 2.0 | 3.0 |
| Average Part-Attempts per Part | 1.0 | 1.3 | 2.0 |
| Average Delivery row size (Payload JSONB + payload_canonical + manifest bytes, after TOAST compression) | ~1 KiB | ~2 KiB | ~4 KiB |
| Average text Part row size (text/caption/options + hashes) | ~0.6 KiB | ~0.8 KiB | ~1.0 KiB |
| Attempt row | ~0.12 KiB | ~0.12 KiB | ~0.12 KiB |
| Part-Attempt row | ~0.12 KiB | ~0.12 KiB | ~0.12 KiB |
| Recovery row | negligible | negligible | negligible |
| Update/version factor (MVCC dead tuples + heap updates) and index overhead | ×2.0 | ×2.2 | ×2.5 |
| WAL generated | ~2× bytes written | ~2× bytes written | ~2× bytes written |
| Photos | 1 scheduled card per day; bytes stored only while non-terminal (Option A) | same | same |

Photo size (measured, E-04): 281–346 KiB, average ~315 KiB.

### 16.2 Estimated Outbox growth (compact rows, photos purged after terminal)

| Scenario | Deliveries/day | Parts/day | Part-Attempts/day | Heap+Index/day | Heap+Index/month | Heap+Index/year | 3 years | WAL/year (generated, recycled) |
|---|---|---|---|---|---|---|---|---|
| Low | 10 | 15 | 15 | ~45 KiB | ~1.3 MiB | ~16 MiB | ~48 MiB | ~32 MiB |
| Normal | 30 | 60 | 78 | ~270 KiB | ~8.1 MiB | ~98 MiB | ~294 MiB | ~200 MiB |
| High | 100 | 300 | 600 | ~2.0 MiB | ~61 MiB | ~730 MiB | ~2.2 GiB | ~1.4 GiB |

Notes:
- High scenario is not sustainable on 1 GB without pruning/archive after roughly the first year.
- Photo bytes transient: a Delivery in `pending/sending/unknown` holds one 315 KiB copy (two copies if two destinations create two Deliveries). If an `unknown` card remains unreconciled for 30 days, it holds ~9.5 MiB. With Option A, bytes are purged after terminal state + grace period; normal steady-state photo storage is near zero.
- WAL volume does not permanently occupy table space; PostgreSQL recycles WAL segments, but archived WAL/backups hold changes and B2 capacity counts them.
- Dead tuples: V7 update-heavy rows (Delivery/Part state changes, lease renewals) create dead tuples. Autovacuum must keep up (§17).
- Tombstones: ~0.1 KiB per pruned Delivery; negligible (100/day → ~3.6 MiB/year).
- Archive objects (if later enabled): NDJSON.gz of terminal rows is much smaller than heap, roughly 0.3–0.5 KiB per Delivery compressed.

### 16.3 Threshold crossing (Outbox share of 1 GB; ignoring existing data)

Thresholds used: 10% = 100 MiB (early warning), critical = 800 MiB (80% of disk). Existing tables, indexes, WAL and system objects consume part of the 1 GB and are not known; thresholds will be reached earlier in real use.

| Scenario | Reaches 100 MiB | Reaches 800 MiB | When retention/archive is required | 1 CPU adequacy |
|---|---|---|---|---|
| Low | ~6 years | far beyond 3 years | not needed before 3 years | Clearly sufficient |
| Normal | ~1 year | ~8 years | review at 12 months or 60–70% disk | Sufficient with short transactions and bounded batches |
| High | ~7 weeks | ~1.1 year | Archive/pruning required before 12 months | One CPU is tight during autovacuum + recovery batch; keep batch limits small |

Required indexes/queries:

- Claim scan: `(status, retry_after_at, created_at)` — no seq scan over all deliveries.
- Expiry scan: `(status, lease_expires_at)` — used by `mark_expired_delivery_unknown`; always bounded with `FOR UPDATE SKIP LOCKED` and `LIMIT`.
- Unique key and conflict lookup: `delivery_key`.
- Parts by Delivery: `(delivery_id, part_index)`.
- Attempts: `(delivery_id, attempt_number)`; `(attempt_id, part_id)`; composite FKs.
- Recovery: unique `recovery_request_key`.
- Optional destination lookup index only if an operational query really uses it; otherwise omit.
- Queries that must be batched: expiry reconciliation, photo-byte purge, archive selection, pruning. None may scan all rows in one statement on 1 CPU.

### 16.4 Operations and 1 CPU

- Short transactions and row-level locking are enough; one worker at a time (concurrency group) avoids parallel contention.
- `mark_expired_delivery_unknown`, purge, archive and prune MUST take a bounded batch (for example 50 Deliveries) per call.
- Autovacuum and a recovery batch may overlap; keep batch small and avoid long-running analytic queries.

---

## 17. Autovacuum and Index Strategy

### 17.1 Autovacuum

- Append-only tables (`attempts`, `part_attempts`, `recoveries`, `tombstones`, `archive_batches`) need no special tuning; table-level freeze and vacuum thresholds are acceptable.
- Update-heavy tables (`telegram_deliveries`, `telegram_delivery_parts`) can accumulate dead tuples. Default `autovacuum_vacuum_scale_factor=0.2` means a large table waits for 20% dead rows before vacuum.
- SHOULD set per-table reloptions on `telegram_deliveries` and `telegram_delivery_parts`:
  `ALTER TABLE outbox.telegram_deliveries SET (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_threshold = 50);`
  and the same for parts.
- Rationale: earlier vacuum of dead tuples keeps heap smaller on a 1 GB disk.
- Cost: slightly more frequent vacuum I/O and CPU; small tables, bounded.
- Free Tier applicability: table owner (`outbox_owner`) can set storage reloptions with standard `ALTER TABLE`; no service restart; Aiven permission is UNVERIFIED but follows standard ownership. MUST be verified in implementation.
- SHOULD NOT change global Aiven autovacuum parameters; no need and plan support is UNVERIFIED.
- No other tuning parameters are proposed.

### 17.2 Index strategy

- Keep only V7 indexes plus the new unique/index requirements for gate/tombstones/archive:
  - `telegram_deliveries`: unique `delivery_key`; `(status, retry_after_at, created_at)`; `(status, lease_expires_at)`; destination lookup index optional.
  - `telegram_delivery_parts`: unique `(delivery_id, part_index)`; unique `(id, delivery_id)` for composite FK.
  - `telegram_delivery_attempts`: unique `(delivery_id, attempt_number)`; unique `(id, delivery_id)`.
  - `telegram_delivery_part_attempts`: unique `(attempt_id, part_id)`; FKs.
  - `telegram_delivery_recoveries`: unique `recovery_request_key`; index on `delivery_id` if queries by Delivery exist.
  - `telegram_delivery_key_tombstones`: primary key `delivery_key`.
  - `telegram_delivery_archive_batches`: unique `batch_key`.
- Drop/avoid indexes with no matching query. Do not add speculative indexes on text/payload.

---

## 18. Legacy Cutover

V7 §10 and B-1C scope are kept without change:

- Legacy message ID fields are compatibility fields only (`DailyReport.telegram_message_ids`, `BulletinSlot.message_ids`, `TelegraphReport.telegram_message_id`). No blind backfill; ambiguous records stay untouched.
- During rollout, each publisher path has exactly one active owner: legacy OR Outbox. Per-path feature gates; one atomic cutover per path.
- Outbox paths: Immediate public, Immediate admin_preview, Daily Report channel, Daily Report admin_summary, Scheduled slot channel, Slot admin report, Scheduled Daily Card, Flag Alert.
- Out of Outbox: admin operational alerts, dev/test alerts, manual/test daily card script, Telegraph, collection, AI.
- Flag Alert identity: stable batch key built from sorted `(article_id, reason_code)` pairs; JobLog ID is not a stable identity.
- Immediate path must receive a stable `article_id` from the pipeline before cutover.
- Scheduled Daily Card is in Outbox; the test/manual card script is out.
- `cron.yml` paths must be reviewed before cutover so no run sends through both legacy and Outbox.
- V8 addition: external `OUTBOX_PUBLISH_ENABLED` switch and DB gate block Outbox paths; legacy paths are not gated by the Outbox gate. The owner MUST ensure the gate/cutover procedure does not enable legacy sending after cutover.

No scope contradiction was found in B-1H.

---

## 19. Failure Scenarios

| Scenario | V8 required behavior |
|---|---|
| Telegram timeout after request start | `unknown`; no auto retry |
| 429 with retry_after | `failed` retryable; retry after per-Part time |
| 413 / 400 / 401 / 403 / 404 / 409 | `failed`, permanent |
| 5xx / malformed response | `unknown` |
| Crash after Part-Attempt commit before HTTP | unknown after lease expiry |
| Power/OS crash after commit with sync on | data survives; unknown path |
| Power/OS crash with sync off | prohibited by design |
| DB unreachable before any Outbox tx | fail closed; no Telegram call; no `unknown` created |
| DB connection lost during HTTP call | outcome ambiguous; on reconnect, expiry → unknown |
| Aiven Free service powered off | Batch fails to connect; no send without dedicated connection; Retry after it is powered on |
| Aiven changes region/cloud/restarts | DNS/connection reset; pool_pre_ping/recycle reconnect; no send during outage |
| Lease expires during HTTP call | stale result rejected; Part/Delivery unknown; no resend |
| Two workers claim same Delivery | one lease |
| Same delivery key same fingerprints | returns existing Delivery |
| Same key different fingerprints | hard conflict |
| Photo bytes purged and retry attempted | fail closed; no send |
| B2 unavailable (Option B only) | fail closed; no send with alternate content |
| Unknown Delivery in cleanup | never pruned |
| Prune attempted with open Recovery | rejected |
| Prune without verified archive batch | rejected |
| Old logical key after prune | tombstone conflict; cannot recreate |
| Restore from old dump | external flag disabled + DB gate closed by restore procedure; all ambiguous old Deliveries reconciled before open |
| Gate closed | create/claim/start rejected; record/finalize/expiry still allowed |
| Restore requires cluster roles | roles pre-provisioned; otherwise restore fails closed |
| Migration role lacks SET TRUE | migration fails closed; no fallback |
| Default privilege global revoke missing | migration preflight fails; no PUBLIC EXECUTE functions created |
| PostgreSQL 18.6 local test only | Aiven results remain UNVERIFIED |

---

## 20. V7 vs V8 Decision Matrix

Classification: MUST CHANGE, SHOULD CHANGE, KEEP, DEFER, UNVERIFIED.

| Topic | V7 | V8 | Classification | Reason | Risk |
|---|---|---|---|---|---|
| Single DB | Implicit; five outbox tables in app DB | Explicit; all Outbox tables in existing Application DB | KEEP + make explicit | Free Tier has one PG service per org | None; removes ambiguity |
| 2PC | Not present; older P1 idea mentioned Prepared Transactions | Forbidden in design, no `PREPARE TRANSACTION`; `max_prepared_transactions` remains 0 | MUST CHANGE (from P1, not from V7) | Free Tier, single-node, cost policy | None |
| Prepared Transactions | Not enabled | MUST stay disabled; monitoring only if someone enables it | KEEP | Avoid orphan locks and shared memory cost | Low |
| `synchronous_commit` | Not addressed | `SET LOCAL synchronous_commit=on` in all boundary transactions (function + app wrapper) | MUST CHANGE | Aiven default documented `off`; power-loss duplicate risk | Small commit latency; prevents duplicate risk |
| Image storage | Permanent `BYTEA`, no purge | Option A: bytes kept only while non-terminal; purge after terminal + grace; keep hash/size; Option B deferred | MUST CHANGE | 315 KiB/day persists too much on 1 GB | Evidence bytes removed after terminal; metadata kept |
| Retention | No TTL, no pruning | No automatic TTL; retention window for terminal rows (owner decision); operator-only pruning after verified archive + tombstone | SHOULD CHANGE | Disk growth under High volume | Requires owner choice; archive not built yet |
| Archival | None | Optional B2 NDJSON.gz archive; deferred initially; existing daily dump recognized | DEFER | Avoid parallel archive complexity | Disk growth if deferred too long |
| Backup/Restore | Not detailed | Existing B2 `pg_dump` primary; Aiven fork limits documented; restore procedure includes gate close; role prerequisite | SHOULD CHANGE | Aiven Free retention/PITR/fork unclear | Restore overwrites DB; up to backup interval lost |
| Connection Budget | Not quantified | Peak 5 per process, ≤8 app total, headroom under 20; no second pool | SHOULD CHANGE | 20 connection limit, no pooling | Backup overlap can add 1 |
| Role Model | V7 §5 | Kept unchanged | KEEP | Security boundary | None |
| Migration Membership | V7 says provider must permit; no exact syntax | `GRANT outbox_owner TO migration_role WITH INHERIT TRUE, SET TRUE, ADMIN TRUE`; pre-provision; fail closed | MUST CHANGE | B-1E local proof | Aiven grant ability UNVERIFIED |
| Default Privileges | V7 general wording | Global `ALTER DEFAULT PRIVILEGES FOR ROLE outbox_owner REVOKE EXECUTE ... FROM PUBLIC` + post-create explicit revoke | MUST CHANGE | B-1E schema-scoped revoke no-op | None locally; Aiven UNVERIFIED |
| Fingerprint | Frozen at create; includes image hash | Unchanged; remains provable after byte purge via manifest + hash | KEEP | Evidence integrity | PostgreSQL cannot recompute hash of purged bytes |
| Recovery Gate | Not present | External switch + DB gate table; restore closes gate; reconciliation criteria | MUST CHANGE | Restored old snapshot may resend already delivered Parts | Operator must follow procedure |
| Capacity | "measure before rollout" | Low/Normal/High assumptions, tables, thresholds; High needs retention before 1 year | SHOULD CHANGE | 1 GB disk | Estimates depend on unknown current DB usage |
| Autovacuum | Not addressed | Per-table smaller scale factor for deliveries/parts | SHOULD CHANGE | Dead tuples on 1 GB disk | Minor CPU/WAL; Aiven reloption permission UNVERIFIED |
| Telegram Scope | B-1C | Unchanged | KEEP | Owner-approved | None |
| Retry Contract | One call per Part, unknown never retried | Unchanged; durability added | KEEP | Duplicate prevention | None |
| Aiven role/security behavior | Not proven | Remain UNVERIFIED pending B-1F | UNVERIFIED | No non-Production Aiven | Implementation remains gated |

---

## 21. Unverified Items

| ID | Item | Why unverified | Future test |
|---|---|---|---|
| U-01 | `avnadmin` can create NOLOGIN roles and group roles with memberships on Aiven | No non-Production Aiven (B-1F blocked) | B-1F on non-Production service |
| U-02 | `GRANT ... WITH INHERIT TRUE, SET TRUE` and `SET ROLE outbox_owner` from migration role on Aiven | B-1F blocked | B-1F |
| U-03 | Ownership creation and `ALTER OWNER` to `outbox_owner` on Aiven | B-1F blocked | B-1F |
| U-04 | Global `ALTER DEFAULT PRIVILEGES FOR ROLE outbox_owner ...` allowed on Aiven | B-1E only local | B-1F |
| U-05 | `SECURITY DEFINER` function behavior and `pg_restore` ownership/ACL restore on Aiven | B-1F blocked | B-1F |
| U-06 | Current live value of `synchronous_commit` and `max_prepared_transactions` on the service | No Production connection in B-1H; B-1D read-only did not record them | Read-only query with owner permission, or B-1F non-Production |
| U-07 | Free backup retention days and actual PITR availability | Aiven pages do not list Free in retention table | Owner checks Aiven Console/Support; not via Production tests |
| U-08 | Whether a Free service can be restored from Aiven backup without paid fork | Fork to Free prohibited; policy forbids paid fork; no free path documented | Read-only review of Aiven Console restore options; no purchase |
| U-09 | Aiven management connection count | Docs say "any number"; 6 is not documented | Observe connection stats during normal run |
| U-10 | Current database size and free disk | Not queried in B-1H (no DB connection) | Read-only query later, owner-approved |
| U-11 | Existing B2 bucket free space and write permission for the existing key to a new prefix | Not tested; secrets not read | Owner check or non-destructive review |
| U-12 | Per-table `ALTER TABLE ... SET (autovacuum_*)` permission on Aiven from `outbox_owner` | Not tested | B-1F |
| U-13 | Whether `pg_restore --clean --if-exists` run by `avnadmin` can drop/recreate objects owned by `outbox_owner` | Not tested on Aiven | Isolated test or B-1F equivalent |
| U-14 | Telegram transport hidden retries in pinned aiogram/aiohttp on current runtime | B-1B code audit only; no live test | Implementation-stage transport test |
| U-15 | Archive/prune functions and restore-drill extension for `outbox` schema | Not implemented (design only) | Implementation phase + local PostgreSQL test |

---

## 22. Implementation Gates

No implementation is authorized by V8. Before implementation:

1. Owner decisions in §23 are resolved.
2. B-1F evidence exists on a real non-Production Aiven service, or the owner explicitly accepts risk with UNVERIFIED items recorded for the specific role operations.
3. Migration role membership with `INHERIT TRUE, SET TRUE` is provisioned and verified; migration fails closed otherwise.
4. Global default privilege revoke and explicit function revokes are in the migration.
5. Every state-changing function body starts with `SET LOCAL synchronous_commit = on`; application transaction wrapper also sets it; tests verify it under simulated transaction rollback.
6. Gate table and external flag are defined; fresh migration creates gate closed; restore procedure updated to close gate.
7. Image byte lifecycle and purge function are defined; claim/start reject purged photo Parts.
8. Retention/archive implementation is either deferred by owner decision or fully specified with verified-upload-before-prune and tombstone.
9. Connection budget is preserved; no second engine/pool.
10. Real PostgreSQL tests cover all V7 §13 items plus: gate closed/open, `synchronous_commit` setting, photo purge and fail-closed retry, tombstone conflict, prune refusal for unknown/unresolved/open recovery, restore gate procedure, and archive idempotency if enabled.
11. Restore drill is extended to check `outbox` schema and roles when restore path is tested.
12. No Production migration, Telegram send, or cutover without separate explicit authorization.

---

## 23. Open Decisions for Owner

| ID | Decision | Options | Effect | Recommendation |
|---|---|---|---|---|
| OD-1 | Image storage primary | A: temporary DB bytes + purge after terminal/grace (B deferred); B: B2 now; C alone | A: low complexity, zero dependency; B: extra B2 dependency and failure paths; C: incomplete | A now, B deferred |
| OD-2 | Photo purge grace period | 7 / 14 / 30 days | Longer = more recovery window and disk; shorter = earlier disk relief | 14 days |
| OD-3 | Retention window for terminal rows in DB | 12 / 24 months, or archive now | Affects evidence availability and disk; High scenario needs earlier action | 12 months, review at 12 months |
| OD-4 | External Recovery Gate control | GitHub repository variable; environment/secret; B2 marker object | Repo variable is simple and not restored with DB; B2 adds dependency | GitHub repository variable `OUTBOX_PUBLISH_ENABLED`, unset = disabled |
| OD-5 | B2 dump retention for Outbox evidence | Keep current 8 days; longer explicit retention; rely on DB retention only | Longer B2 retention uses 10 GB free capacity; shorter loses old restore points | Review current dump size and free B2 space before deciding; at least keep newest 3 |
| OD-6 | Archive build timing | Now; later when 60–70% disk; never (accept limits) | Build complexity vs disk capacity | Later, trigger measured |
| OD-7 | Migration role provisioning | Owner/administrator pre-provisions membership; migration attempts to grant | Pre-provision is safer and provider-tolerant; self-grant weakens role separation | Pre-provision, migration fail closed |
| OD-8 | Immediate Admin/PDF paths | Unchanged from B-1C scope | Confirms no scope change now | Keep B-1C |

---

## 24. Explicit Non-Changes

- No code, migration, test, script, workflow, requirements, or environment file was changed.
- No connection to Aiven Production or any database was made.
- No SQL, DDL, DCL, DML, or migration was executed.
- No role, schema, table, or function was created.
- No Aiven setting or parameter was changed.
- No Telegram message was sent; no publisher or production job was run.
- No backup or restore was run.
- No package was installed or removed.
- V1–V7 were not modified.
- `phase_a_evidence.patch` was not modified; SHA-256 remains `f33464e6c9184377d82f9442f63640e4cffd08f585cd15f9709ad63031ca1c3c`.
- No commit, push, PR, merge, or deploy was performed.
- The only new file is this document: `docs/audits/phase_b1_outbox_schema_design_v8.md`.
- No secret, DSN, password, token, or environment file content is included in this document.
