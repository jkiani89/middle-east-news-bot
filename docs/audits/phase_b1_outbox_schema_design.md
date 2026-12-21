# Phase B-1 — Telegram Outbox Schema Design (Revised)

Date: 2026-12-21  
Branch: `phase-a-atomic-article-claim`  
HEAD: `797cd2f023c70bd8373bb69073af4c8799c1a1fa`  
Status: read-only design. No migration, code, test or DB change.

---

## 1. Decisions (final)

| # | Decision | Rationale |
|---|---|---|
| D1 | Three tables: `telegram_deliveries`, `telegram_delivery_parts`, `telegram_delivery_attempts` | Separates logical delivery, chunk-level progress and attempt history; avoids wide rows |
| D2 | One `telegram_deliveries` row per logical delivery unit, not per Article | Logical unit differs per path (see §2) |
| D3 | `telegram_delivery_parts` one row per (delivery, destination, chunk_index) | Tracks per-chunk message ID for partial resume |
| D4 | `telegram_delivery_attempts` append-only audit of every claim/attempt | Forensics and debugging |
| D5 | Fencing mirrors Article claim: token + generation + DB clock lease | Reuses proven pattern |
| D6 | Status `unknown` never auto-reverts to `pending` | Prevents duplicate sends on ambiguous outcomes |
| D7 | Expired `sending` → `unknown` (not `pending`) | Expired SENDING ≠ not sent |
| D8 | `payload_fingerprint` mismatch on same key → hard error, no silent overwrite | Detects payload drift |
| D9 | Migration adds tables only; backfill of existing message IDs is a separate manual step | Reversible, low risk |
| D10 | DB clock (`clock_timestamp()`) for all lease timestamps | Consistent with Phase A |

## 2. Logical delivery identity (unique key)

`delivery_key` format: `{type}:{scope}:{destination}`

| Path | delivery_key example | Scope |
|---|---|---|
| Immediate analysis | `immediate:{article_id}:{dest_chat}` | per article per destination |
| Daily report (channel) | `daily_report:{date}:channel` | per date per destination |
| Daily report (admin summary) | `daily_report:{date}:admin` | per date per destination |
| Slot notification (channel) | `slot:{date}:{hour}:channel` | per slot per destination |
| Slot admin report | `slot:{date}:{hour}:admin` | per slot per destination |
| Daily card | `daily_card:{date}:{dest}` | per date per destination |
| Flag alert | `flag_alert:{run_id}:admin` | per run |

Unique constraint: `UNIQUE (delivery_key)`.

## 3. Table: telegram_deliveries

```sql
CREATE TABLE telegram_deliveries (
    id              BIGSERIAL PRIMARY KEY,
    delivery_key    TEXT NOT NULL UNIQUE,
    delivery_type   TEXT NOT NULL,          -- immediate, daily_report, slot_notification, slot_admin, daily_card, flag_alert
    destination     TEXT NOT NULL,          -- chat_id
    status          TEXT NOT NULL DEFAULT 'pending',  -- pending, sending, sent, failed, unknown
    payload_fingerprint TEXT NOT NULL,      -- sha256 of canonical payload
    payload         JSONB NOT NULL,         -- rendered text/chunks or reference
    attempt_count   INT NOT NULL DEFAULT 0,
    lease_token     TEXT,
    lease_generation INT NOT NULL DEFAULT 0,
    worker_id       TEXT,
    lease_expires_at TIMESTAMPTZ,
    claimed_at      TIMESTAMPTZ,
    sent_at         TIMESTAMPTZ,
    error_message   TEXT,
    unknown_reason  TEXT,                  -- reason when status=unknown
    unknown_set_at  TIMESTAMPTZ,
    unknown_set_by  TEXT,                  -- operator/worker
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT chk_delivery_status CHECK (status IN ('pending','sending','sent','failed','unknown')),
    CONSTRAINT chk_delivery_type CHECK (delivery_type IN ('immediate','daily_report','slot_notification','slot_admin','daily_card','flag_alert'))
);
```

Indexes:
- `idx_td_status_lease` on (status, lease_expires_at) for recovery scans
- `idx_td_type_created` on (delivery_type, created_at)
- `idx_td_destination` on (destination)

## 4. Table: telegram_delivery_parts

```sql
CREATE TABLE telegram_delivery_parts (
    id              BIGSERIAL PRIMARY KEY,
    delivery_id     BIGINT NOT NULL REFERENCES telegram_deliveries(id) ON DELETE CASCADE,
    part_index      INT NOT NULL,          -- chunk index (0-based)
    destination     TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'pending',
    telegram_message_id BIGINT,
    sent_at         TIMESTAMPTZ,
    error_message   TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (delivery_id, destination, part_index),
    CONSTRAINT chk_part_status CHECK (status IN ('pending','sending','sent','failed','unknown'))
);
```

Index: `idx_tdp_delivery` on (delivery_id).

## 5. Table: telegram_delivery_attempts

```sql
CREATE TABLE telegram_delivery_attempts (
    id              BIGSERIAL PRIMARY KEY,
    delivery_id     BIGINT NOT NULL REFERENCES telegram_deliveries(id) ON DELETE CASCADE,
    attempt_number  INT NOT NULL,
    worker_id       TEXT NOT NULL,
    lease_token     TEXT NOT NULL,
    lease_generation INT NOT NULL,
    outcome         TEXT NOT NULL,        -- sent, failed, unknown, lost_claim
    error_message   TEXT,
    started_at      TIMESTAMPTZ NOT NULL,
    finished_at     TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
```

Index: `idx_tda_delivery` on (delivery_id, attempt_number).

## 6. State machine

### Delivery level
```
pending → sending → sent          (terminal success)
pending → sending → failed        (retryable, new claim may retry)
pending → sending → unknown       (ambiguous: timeout/crash after request)
unknown → (manual/verified) → sent or failed   (operator action only)
```

### Part level
```
pending → sending → sent
pending → sending → failed
pending → sending → unknown
```

Rules:
- `sent` is terminal.
- `unknown` is never auto-reverted.
- `failed` may be retried by a new claim (status → pending requires explicit claim).
- Expired `sending` → `unknown` (not `pending`).

## 7. Fencing and lease

Mirror Article claim (Phase A):

- `claim_delivery(session, delivery_key, worker_id, lease_seconds)`:
  - `SELECT ... FOR UPDATE SKIP LOCKED` on row (if exists) or INSERT then lock.
  - Only claim if status in (pending, failed) and (lease expired or null).
  - Set status='sending', lease_token, lease_generation++, worker_id, lease_expires_at=clock_timestamp()+lease.
  - Commit.
- `renew_delivery_claim`: row lock first, then check lease > clock_timestamp(), extend.
- `verify_and_lock_delivery`: finalization acquires row lock; checks token+generation+lease.
- Stale worker (wrong token/generation) → UPDATE affects 0 rows → finalization blocked.
- DB clock failure → raise (no fallback), consistent with `_db_now`.

## 8. Payload fingerprint behavior

- Compute `payload_fingerprint = sha256(canonical_json(payload))`.
- On claim: if existing row has different fingerprint → raise `PayloadMismatchError`. No silent overwrite.
- Same key + same fingerprint → idempotent claim (resume).
- Different destination or type → different key (by construction).

## 9. Retry eligibility

| Error | Classification | Retry? |
|---|---|---|
| TimeoutError / TelegramNetworkError | Ambiguous (pre-send or lost response) | Only if status remains `failed` after verified recovery; NOT auto |
| TelegramRetryAfter (429) | Telegram rejection with hint | Retryable (known rejection) |
| TelegramAPIError (4xx permanent) | Definite rejection | Not retryable |
| Process crash | Unknown | No auto-retry; stays `unknown` |
| Connection reset | Unknown | No auto-retry |

Rule: ambiguous outcomes → `unknown`, never `failed` auto-retry.

## 10. UNKNOWN recovery (explicit)

- No auto-retry of `unknown`.
- Recovery requires:
  1. Operator review (or a verified safe check).
  2. Explicit state transition with `unknown_reason`, `unknown_set_by`, `unknown_set_at`.
  3. If re-send is attempted, create a NEW delivery row (new key suffix) or require manual confirmation; never silently reuse.
- Log all recovery actions in `telegram_delivery_attempts`.

## 11. Multi-destination and multi-chunk

- Each (delivery, destination) is a separate `telegram_deliveries` row (delivery_key includes destination).
- Each chunk is a `telegram_delivery_parts` row.
- Partial success: parts track individual message IDs; resume from last sent part.
- Crash between send and DB commit: part status stays `sending` → on recovery becomes `unknown`; operator decides.

## 12. Migration from existing data

Existing sources:
- `DailyReport.telegram_message_ids` → can backfill `telegram_deliveries` + parts (one delivery per date per destination, message IDs as parts).
- `BulletinSlot.message_ids` → backfill slot deliveries.
- `TelegraphReport.telegram_message_id` → backfill slot_admin delivery (single message).

Migration plan:
1. Add tables (nullable, no FK to existing tables initially).
2. Backfill script (manual, idempotent) reads existing message IDs and creates delivery rows with status='sent'.
3. Mark backfilled rows with `backfilled=true` flag (add column or use error_message marker).
4. New code uses Outbox; old columns remain for read-only compatibility.
5. After verification, deprecate old columns (separate migration, later).

Rollback: drop new tables; old columns untouched. Reversible.

## 13. PostgreSQL test plan (independent connections)

1. Concurrent claim of same delivery_key: only one wins (FOR UPDATE SKIP LOCKED).
2. Expired sending → becomes unknown, not pending.
3. Stale worker (wrong token/generation) cannot update status or parts.
4. Partial chunk progress survives crash (message IDs preserved).
5. DB clock failure → raise, no fallback.
6. Payload mismatch on same key → hard error.
7. Unknown recovery requires explicit operator action.
8. Backfill idempotency: running twice produces same rows.

## 14. Unresolved decisions

1. Should `flag_alert` (best-effort, swallowed) be in Outbox or remain fire-and-forget? Recommendation: remain fire-and-forget (low value, high noise).
2. Should `publish_admin_report` (no persistence) be in Outbox or remain best-effort? Recommendation: include in Outbox (admin report is user-visible).
3. Storage growth for immediate (per-article rows): consider TTL/cleanup policy for sent deliveries older than N days.
4. Whether to keep old columns after migration or drop: decide after Phase B-7.

## 15. Minimal implementation phases (file scope)

- B-1: migration adding 3 tables + alembic revision. Files: `alembic/versions/...`, `app/database/models.py`.
- B-2: ORM models + claim/renew/verify helpers + tests. Files: `app/database/models.py`, new `app/telegram/outbox.py`, `tests/test_telegram_outbox_pg.py`.
- B-3: Route daily report through Outbox behind feature flag. Files: `app/scheduler/jobs.py`, `app/telegram/publisher.py`.
- B-4: Route bulletin slot notification. Files: `app/scheduler/jobs.py`, `app/reports/daily_report.py`.
- B-5: Route immediate analysis. Files: `app/processors/pipeline.py`.
- B-6: Route daily card. Files: `app/scheduler/jobs.py`.
- B-7: Remove old inline publish + deprecate columns. Files: multiple.

Each phase separate commit, separate approval, no production deploy without explicit authorization.
---

*Read-only design. No files modified except this report.*
