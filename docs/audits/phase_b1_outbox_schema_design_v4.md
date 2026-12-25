# Phase B-1 — Telegram Outbox Schema Design (Revision 4)

Date: 2026-12-21  
Branch: `phase-a-atomic-article-claim`  
HEAD: `48e550ad7b67f18bf6b83fd93b71e8f108ac009f`  
Status: read-only design. No migration, code, test or DB change. Supersedes v3.

---

## 0. Evidence base (HEAD `48e550ad`)

| Claim | File:line |
|---|---|
| `send_telegram_message_resilient` retries Timeout/Network/429 internally; TelegramAPIError permanent | publisher.py:158-198 |
| `publish_report` stores channel chunk IDs then appends admin summary ID into same list | publisher.py:204-380 |
| `publish_admin_report` separate function | publisher.py:402 |
| `publish_daily_card_photo` no retry, no DB persistence, multi-destination | publisher.py:458-530 |
| `publish_immediate_analysis` resilient per chunk, no DB persistence | publisher.py:754-830 |
| `publish_flag_alert` swallows all exceptions | publisher.py:960-1040 |
| `DailyReport.telegram_message_ids` JSONB default list | models.py:129 |
| `BulletinSlot.message_ids` JSONB default list | models.py:151 |
| `TelegraphReport.telegram_message_id` BigInteger nullable | models.py:183 |
| `mark_slot_published` writes channel IDs into both BulletinSlot and DailyReport | daily_report.py:1428-1456 |
| Slot claim uses DB clock `now()` for expiry | daily_report.py:1325-1355 |
| Jobs call publish_report(persist=False) for slots; admin separate | jobs.py:550,579,727,778 |
| Immediate publish called from pipeline | pipeline.py:431 |
| Flag alert called from pipeline | pipeline.py:2098 |

---

## 1. Scope decision (per path)

| Path | In Outbox? | Notes |
|---|---|---|
| Immediate analysis (channel) | YES | per article per destination |
| Immediate analysis (admin_only) | YES | separate delivery |
| Daily report (channel) | YES | per date per destination |
| Daily report (admin summary) | YES | separate delivery |
| Slot notification (channel) | YES | per slot per destination |
| Slot admin report | YES | separate delivery |
| Daily card (admin) | YES | separate delivery |
| Daily card (channel) | YES | separate delivery |
| Flag alert | NO (explicitly out of scope) | best-effort by design; no anti-duplicate claim |

---

## 2. Schema (PostgreSQL DDL)

### 2.1 telegram_deliveries

```sql
CREATE TABLE telegram_deliveries (
    id                    BIGSERIAL PRIMARY KEY,
    delivery_key          TEXT NOT NULL,
    delivery_type         TEXT NOT NULL,
    destination_chat_id   TEXT NOT NULL,
    destination_thread_id TEXT NOT NULL DEFAULT '',
    status                TEXT NOT NULL DEFAULT 'pending',
    payload_fingerprint   TEXT NOT NULL,
    manifest_fingerprint  TEXT NOT NULL,
    payload               JSONB NOT NULL,
    manifest_version      INT NOT NULL DEFAULT 1,
    expected_part_count   INT NOT NULL,
    manifest_frozen_at    TIMESTAMPTZ,
    attempt_count         INT NOT NULL DEFAULT 0,
    lease_token           TEXT,
    lease_generation      INT NOT NULL DEFAULT 0,
    worker_id             TEXT,
    lease_expires_at      TIMESTAMPTZ,
    claimed_at            TIMESTAMPTZ,
    sent_at               TIMESTAMPTZ,
    error_message         TEXT,
    unknown_reason        TEXT,
    unknown_set_at        TIMESTAMPTZ,
    unknown_set_by        TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    CONSTRAINT uq_td_delivery_key UNIQUE (delivery_key),
    CONSTRAINT chk_td_status CHECK (status IN ('pending','sending','sent','failed','unknown')),
    CONSTRAINT chk_td_type CHECK (delivery_type IN ('immediate','daily_report','slot_notification','slot_admin','daily_card')),
    CONSTRAINT chk_td_expected_parts CHECK (expected_part_count > 0),
    CONSTRAINT chk_td_manifest_version CHECK (manifest_version >= 1)
);
CREATE INDEX idx_td_status_lease ON telegram_deliveries (status, lease_expires_at);
CREATE INDEX idx_td_type_created ON telegram_deliveries (delivery_type, created_at);
CREATE INDEX idx_td_dest ON telegram_deliveries (destination_chat_id, destination_thread_id);
```

Note: `destination_thread_id` is TEXT NOT NULL DEFAULT '' to avoid NULL uniqueness ambiguity. Empty string means "no thread".

### 2.2 telegram_delivery_parts

```sql
CREATE TABLE telegram_delivery_parts (
    id                    BIGSERIAL PRIMARY KEY,
    delivery_id           BIGINT NOT NULL,
    part_index            INT NOT NULL,
    destination_chat_id   TEXT NOT NULL,
    destination_thread_id TEXT NOT NULL DEFAULT '',
    status                TEXT NOT NULL DEFAULT 'pending',
    telegram_message_id   BIGINT,
    chunk_hash            TEXT NOT NULL,
    chunk_text            TEXT NOT NULL,
    sent_at               TIMESTAMPTZ,
    error_message         TEXT,
    created_at            TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    updated_at            TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    CONSTRAINT fk_tdp_delivery FOREIGN KEY (delivery_id)
        REFERENCES telegram_deliveries(id) ON DELETE RESTRICT,
    CONSTRAINT uq_tdp_delivery_dest_part UNIQUE (delivery_id, destination_chat_id, destination_thread_id, part_index),
    CONSTRAINT chk_tdp_status CHECK (status IN ('pending','sending','sent','failed','unknown')),
    CONSTRAINT chk_tdp_part_index CHECK (part_index >= 0)
);
CREATE INDEX idx_tdp_delivery ON telegram_delivery_parts (delivery_id);
CREATE INDEX idx_tdp_status ON telegram_delivery_parts (status);
```

### 2.3 telegram_delivery_attempts

```sql
CREATE TABLE telegram_delivery_attempts (
    id                  BIGSERIAL PRIMARY KEY,
    delivery_id         BIGINT NOT NULL,
    attempt_number      INT NOT NULL,
    worker_id           TEXT NOT NULL,
    lease_token         TEXT NOT NULL,
    lease_generation    INT NOT NULL,
    outcome             TEXT NOT NULL DEFAULT 'pending',
    error_message       TEXT,
    started_at          TIMESTAMPTZ NOT NULL,
    finished_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    CONSTRAINT fk_tda_delivery FOREIGN KEY (delivery_id)
        REFERENCES telegram_deliveries(id) ON DELETE RESTRICT,
    CONSTRAINT uq_tda_delivery_attempt UNIQUE (delivery_id, attempt_number),
    CONSTRAINT chk_tda_outcome CHECK (outcome IN ('pending','sent','failed','unknown','lost_claim','recovered_to_sent','recovered_to_failed'))
);
CREATE INDEX idx_tda_delivery ON telegram_delivery_attempts (delivery_id, attempt_number);
```

Fix vs v3: `outcome` allows 'pending' (initial). CHECK includes 'pending'.

### 2.4 Destination consistency constraint

Add a trigger to ensure part destination matches delivery destination:

```sql
CREATE OR REPLACE FUNCTION check_part_destination() RETURNS TRIGGER AS $$
DECLARE d_chat TEXT; d_thread TEXT;
BEGIN
    SELECT destination_chat_id, destination_thread_id INTO d_chat, d_thread
    FROM telegram_deliveries WHERE id = NEW.delivery_id;
    IF d_chat IS DISTINCT FROM NEW.destination_chat_id OR d_thread IS DISTINCT FROM NEW.destination_thread_id THEN
        RAISE EXCEPTION 'part destination mismatch';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_part_dest BEFORE INSERT OR UPDATE ON telegram_delivery_parts
FOR EACH ROW EXECUTE FUNCTION check_part_destination();
```

### 2.5 Attempt immutability (all columns + delete)

```sql
CREATE OR REPLACE FUNCTION prevent_attempt_mutation() RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'attempts are append-only; delete forbidden';
    END IF;
    IF OLD.outcome IS NOT NULL AND OLD.outcome <> 'pending' THEN
        -- already completed: no change allowed
        IF NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'completed attempt is immutable';
        END IF;
    END IF;
    -- allow outcome transition pending -> terminal only once
    IF OLD.outcome = 'pending' AND NEW.outcome <> 'pending' THEN
        IF NEW.finished_at IS NULL THEN
            RAISE EXCEPTION 'finished_at required on completion';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_attempt_immutable BEFORE UPDATE OR DELETE ON telegram_delivery_attempts
FOR EACH ROW EXECUTE FUNCTION prevent_attempt_mutation();
```

---

## 3. Transaction boundaries

### 3.1 T1: Claim + manifest freeze (single transaction)

```
BEGIN;
SELECT ... FROM telegram_deliveries WHERE delivery_key = :key FOR UPDATE;
-- if not exists: INSERT ... RETURNING id; then lock
-- check: status IN (pending, failed) AND (lease_expires_at IS NULL OR lease_expires_at < clock_timestamp())
-- if not eligible: ROLLBACK, return not_claimed
UPDATE telegram_deliveries SET
  status='sending', lease_token=:token, lease_generation=lease_generation+1,
  worker_id=:worker, lease_expires_at=clock_timestamp()+:lease,
  claimed_at=clock_timestamp(), attempt_count=attempt_count+1
WHERE id=:id;
-- freeze manifest: insert parts if none exist
INSERT INTO telegram_delivery_parts (...) SELECT ... WHERE NOT EXISTS (SELECT 1 FROM ... WHERE delivery_id=:id);
UPDATE telegram_deliveries SET manifest_frozen_at=clock_timestamp() WHERE id=:id AND manifest_frozen_at IS NULL;
-- attempt row
INSERT INTO telegram_delivery_attempts (delivery_id, attempt_number, worker_id, lease_token, lease_generation, outcome, started_at)
VALUES (:id, :attempt, :worker, :token, :gen, 'pending', clock_timestamp());
COMMIT;
```

Locks held only during this transaction. No network calls inside.

### 3.2 T2: Per-part send (short transaction per part)

```
BEGIN;
SELECT ... FROM telegram_delivery_parts WHERE id=:part_id FOR UPDATE;
-- verify delivery lease:
SELECT lease_token, lease_generation, lease_expires_at FROM telegram_deliveries WHERE id=:delivery_id FOR UPDATE;
-- check token/gen/expiry; if invalid: ROLLBACK, return lost_claim
UPDATE telegram_delivery_parts SET status='sending' WHERE id=:part_id;
COMMIT;
-- NETWORK CALL (outside transaction): bot.send_message / send_photo (single attempt, no internal retry)
BEGIN;
-- verify lease again
-- on success: UPDATE part SET status='sent', telegram_message_id=:mid, sent_at=clock_timestamp()
-- on ambiguous: UPDATE part SET status='unknown', error_message=:err; UPDATE delivery SET status='unknown', unknown_reason=:r, unknown_set_at=clock_timestamp(), unknown_set_by=:worker
-- on definite rejection: UPDATE part SET status='failed', error_message=:err; UPDATE delivery SET status='failed', error_message=:err
COMMIT;
```

### 3.3 T3: Finalization (single transaction)

```
BEGIN;
SELECT ... FROM telegram_deliveries WHERE id=:id FOR UPDATE;
-- verify lease token+gen+expiry
-- check all parts sent and count == expected_part_count (via finalize function)
-- if yes: UPDATE delivery SET status='sent', sent_at=clock_timestamp()
-- update attempt: UPDATE attempts SET outcome='sent', finished_at=clock_timestamp() WHERE id=:attempt_id
COMMIT;
```

### 3.4 T4: Expired lease recovery (single transaction)

```
BEGIN;
SELECT ... FROM telegram_deliveries WHERE id=:id FOR UPDATE;
-- if status='sending' AND lease_expires_at < clock_timestamp():
UPDATE telegram_deliveries SET status='unknown', unknown_reason='lease_expired', unknown_set_at=clock_timestamp(), unknown_set_by='system' WHERE id=:id;
UPDATE telegram_delivery_parts SET status='unknown' WHERE delivery_id=:id AND status IN ('pending','sending');
UPDATE telegram_delivery_attempts SET outcome='unknown', finished_at=clock_timestamp() WHERE delivery_id=:id AND outcome='pending';
COMMIT;
```

### 3.5 T5: UNKNOWN recovery by operator (single transaction)

```
BEGIN;
SELECT ... FOR UPDATE;
-- require explicit operator identity + reason + evidence
-- unknown -> sent: verify all parts have message IDs; set status='sent', sent_at=clock_timestamp()
-- unknown -> failed: set status='failed'
-- insert attempt outcome='recovered_to_sent'/'recovered_to_failed'
COMMIT;
```

No auto-retry. Manual re-send must create a new delivery (new key) and is logged as duplicate risk.

---

## 4. Part fencing

- Every part mutation acquires delivery row lock first, verifies token+generation+expiry.
- Stale worker: verification fails → 0 rows → no mutation → logs 'lost_claim'.
- In-flight Telegram request limitation: DB fencing stops row updates but cannot cancel HTTP request. If request succeeds after lease expiry, message sent but unrecorded → part stays 'sending'/'unknown'. Operator resolves via recovery.
- Expired sending → unknown (not pending). Prevents auto-resend.

---

## 5. Manifest immutability

- `manifest_frozen_at` set at claim time (T1).
- Trigger prevents part insert/update/delete when manifest_frozen_at IS NOT NULL:

```sql
CREATE OR REPLACE FUNCTION prevent_manifest_mutation() RETURNS TRIGGER AS $$
BEGIN
    IF (SELECT manifest_frozen_at FROM telegram_deliveries WHERE id = COALESCE(NEW.delivery_id, OLD.delivery_id)) IS NOT NULL THEN
        RAISE EXCEPTION 'manifest frozen; parts immutable';
    END IF;
    RETURN COALESCE(NEW, OLD);
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_manifest_freeze BEFORE INSERT OR UPDATE OR DELETE ON telegram_delivery_parts
FOR EACH ROW EXECUTE FUNCTION prevent_manifest_mutation();
```

- Part count and order must match manifest_fingerprint. Verified in finalize.

---

## 6. SENT invariant (database-enforceable)

Use a finalize function, not a CHECK:

```sql
CREATE OR REPLACE FUNCTION finalize_delivery(p_delivery_id BIGINT, p_token TEXT, p_gen INT) RETURNS BOOLEAN AS $$
DECLARE
    v_expected INT;
    v_sent_count INT;
    v_total INT;
BEGIN
    -- verify lease
    PERFORM 1 FROM telegram_deliveries
    WHERE id=p_delivery_id AND lease_token=p_token AND lease_generation=p_gen
      AND lease_expires_at > clock_timestamp();
    IF NOT FOUND THEN RETURN FALSE; END IF;
    SELECT expected_part_count INTO v_expected FROM telegram_deliveries WHERE id=p_delivery_id;
    SELECT COUNT(*) FILTER (WHERE status='sent'), COUNT(*) INTO v_sent_count, v_total
    FROM telegram_delivery_parts WHERE delivery_id=p_delivery_id;
    IF v_total <> v_expected OR v_sent_count <> v_expected OR v_expected = 0 THEN
        RETURN FALSE;
    END IF;
    UPDATE telegram_deliveries SET status='sent', sent_at=clock_timestamp() WHERE id=p_delivery_id;
    RETURN TRUE;
END;
$$ LANGUAGE plpgsql;
```

Delivery reaches sent only via this function. No CHECK constraint can express cross-row count.

---

## 7. Delivery identity (revised, thread-safe)

- `destination_thread_id` TEXT NOT NULL DEFAULT '' (no NULL uniqueness issue).
- Keys include thread suffix only when non-empty.

| Path | Key |
|---|---|
| Immediate analysis | `immediate:{article_id}:{chat}:{thread}` |
| Daily report (channel) | `daily_report:{date}:channel:{chat}:{thread}` |
| Daily report (admin) | `daily_report:{date}:admin:{chat}:{thread}` |
| Slot notification (channel) | `slot:{date}:{hour}:channel:{chat}:{thread}` |
| Slot admin report | `slot:{date}:{hour}:admin:{chat}:{thread}` |
| Daily card (admin) | `daily_card:{date}:admin:{chat}` |
| Daily card (channel) | `daily_card:{date}:channel:{chat}` |

flag_alert: out of scope (no anti-duplicate claim).

---

## 8. Backfill (conservative)

### 8.1 DailyReport.telegram_message_ids
- Current publish_report stores channel chunk IDs then appends admin summary ID into the SAME list (publisher.py:~310, ~345).
- Therefore the final list may contain admin message ID mixed with channel IDs.
- Backfill rule: if list length matches channel chunk count (from report content) → channel delivery gets those IDs as parts (sent). Admin delivery → unknown (no separate proof).
- If counts mismatch or ambiguous → all deliveries unknown.
- Never assume channel-only.

### 8.2 BulletinSlot.message_ids
- Same message IDs as DailyReport (daily_report.py:1443,1451).
- Channel delivery: sent (if count matches). Admin delivery: unknown.

### 8.3 TelegraphReport.telegram_message_id
- Single message ID for slot admin notification (models.py:183).
- Destination chat_id NOT stored in TelegraphReport.
- Backfill: admin delivery with single part. Status='sent' ONLY if destination can be proven from settings AND settings unchanged since. Otherwise 'unknown'.

### 8.4 Idempotency
- Upsert on delivery_key. Re-running yields same rows.
- Ambiguous → unknown, never sent.

---

## 9. Fingerprint (versioned)

### 9.1 Payload fingerprint
- `payload_fingerprint = sha256(canonical_json(payload))` where canonical_json = sort_keys, separators (',',':'), ensure_ascii=False, UTF-8.
- payload includes: text, parse_mode, disable_web_page_preview, and send options.
- For photos: include `image_sha256` (sha256 of image bytes) in payload.
- Algorithm version: `fingerprint_version` column or prefix in fingerprint string. Use prefix `fp:v1:`.

### 9.2 Manifest fingerprint
- `manifest_fingerprint = sha256(canonical_json(sorted_parts))`.
- sorted_parts = list of {part_index, chunk_hash, destination_chat_id, destination_thread_id} sorted by part_index.
- chunk_hash = sha256(chunk_text.encode('utf-8')).

### 9.3 Conflict
- Same delivery_key with different fingerprint → `DeliveryConflictError`. No silent overwrite.

---

## 10. Recovery and operator audit

- UNKNOWN → SENT requires: operator identity, timestamp, reason, evidence (message ID verified or screenshot).
- UNKNOWN → FAILED requires: operator identity, timestamp, reason, evidence of non-delivery.
- Manual re-send creates new delivery (new key) and logs duplicate risk.
- No auto-transition unknown → pending.
- Audit row in attempts with outcome recovered_to_sent/recovered_to_failed.

---

## 11. Migration and rollback

### 11.1 Alembic compatibility
- New revision down_revision = current head (`b1c2d3e4f5a6` or latest). Verify with `alembic heads`.
- Additive only: CREATE TABLE. No alteration of existing tables.

### 11.2 Rollback policy
- Downgrade drops tables ONLY if:
  - `COUNT(telegram_delivery_attempts) = 0` AND
  - `COUNT(telegram_deliveries WHERE status IN ('sent','unknown')) = 0`.
- Otherwise blocked; require data export.
- Old columns untouched.

### 11.3 Retention
- Append-only attempts: no deletion.
- TTL for sent deliveries (optional, future): archive then delete with FK cascade disabled (manual).
- No implicit cleanup.

---

## 12. Retry policy (Outbox separates from resilient sender)

- Outbox does NOT call `send_telegram_message_resilient` (publisher.py:158).
- Single `bot.send_message`/`send_photo` per attempt, no internal retry.
- `send_telegram_message_resilient` remains for legacy paths until migration.
- Contract: no other layer auto-retries ambiguous outcomes. Outbox worker must not call resilient sender.

---

## 13. Crash/concurrency matrix

| # | Scenario | Delivery | Parts | Attempts |
|---|---|---|---|---|
| 1 | Crash before send | sending→unknown (on expiry) | pending | unknown |
| 2 | Crash after send, before commit | sending→unknown | sending | unknown |
| 3 | Crash after commit (sent) | sent | sent | sent |
| 4 | Lease expiry during in-flight request | unknown (operator) | sending/unknown | unknown |
| 5 | New worker after expiry | not auto-claimed (unknown blocks) | unchanged | new attempt only if claim |
| 6 | Multi-part, failure mid-way | unknown | partial sent + rest pending/unknown | unknown |
| 7 | Telegram success + DB error | unknown | sending | unknown |
| 8 | DB clock failure | pending (no claim) | none | none (raise) |
| 9 | 429 rejection | failed | failed | failed |
| 10 | 4xx rejection | failed | failed | failed |
| 11 | 5xx server error | unknown | unknown | unknown |
| 12 | Timeout/NetworkError | unknown | unknown | unknown |
| 13 | UNKNOWN recovery → SENT | sent | sent | recovered_to_sent |
| 14 | UNKNOWN recovery → FAILED | failed | failed | recovered_to_failed |
| 15 | Concurrent claim same key | one wins | winner creates | winner attempt |
| 16 | Stale worker finalization | unchanged (0 rows) | unchanged | lost_claim |
| 17 | Thread uniqueness (null vs value) | distinct deliveries | distinct parts | distinct attempts |
| 18 | Manifest mutation after freeze | blocked by trigger | blocked | n/a |

---

## 14. Tests (PostgreSQL matrix)

Minimum tests:
1. Concurrent claim (two sessions, one wins).
2. Lease expiry → unknown (not pending).
3. Stale worker cannot update parts.
4. In-flight request after lease expiry (message sent, unrecorded).
5. Success followed by DB failure → unknown.
6. UNKNOWN recovery (operator → sent/failed).
7. Partial multi-part delivery + crash.
8. Two destinations (separate deliveries).
9. NULL/non-NULL thread uniqueness.
10. Manifest mutation after freeze (blocked).
11. Attempt immutability (update/delete blocked).
12. DB clock failure (raise, no fallback).
13. Backfill ambiguity (mixed IDs → unknown).
14. SENT invariant (incomplete manifest → not sent).
15. Payload fingerprint conflict (hard error).

---

## 15. Unresolved decisions

1. flag_alert: out of scope (best-effort). Confirmed.
2. publish_admin_report: Outbox (user-visible). Confirmed.
3. Immediate per-article rows: TTL for sent > N days (future).
4. Old columns deprecation timing: after Phase B-7.
5. daily_card photo retry wrapper: add in Phase B-6.
6. TelegraphReport destination: inferred from settings; ambiguous if changed. Needs product decision on storing destination.
7. Manual re-send duplicate risk: documented, operator acknowledges.

---

## 16. HEAD and evidence

- Branch: `phase-a-atomic-article-claim`
- HEAD: `48e550ad7b67f18bf6b83fd93b71e8f108ac009f`
- Evidence file/line refs verified against code on this HEAD.

---

*Read-only design. No files modified except this report.*
