# Phase B-1 — Telegram Outbox Schema Design (Revision 5)

Date: 2026-12-21  
Branch: `phase-a-atomic-article-claim`  
HEAD: `bb48db4e3e8c4dc5289e2819dc08c09f0e55f24a`  
Alembic head (verified): `b1c2d3e4f5a6`  
Status: read-only design. No migration, code, test or DB change. Supersedes v4.

---

## 0. Evidence base (HEAD `bb48db4`)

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
| Alembic head | `b1c2d3e4f5a6` (verified via `.venv/bin/alembic heads`) |

---

## 1. Manifest freeze (corrected triggers)

### 1.1 Freeze semantics
- `manifest_frozen_at` set at claim time (T1).
- After freeze, structural fields of parts are immutable: `destination_chat_id`, `destination_thread_id`, `part_index`, `chunk_hash`, `chunk_text`.
- Status changes are allowed only via fenced operations (T2).
- INSERT/DELETE of parts forbidden after freeze.
- Delivery destination fields immutable after freeze.

### 1.2 DDL additions

```sql
ALTER TABLE telegram_deliveries ADD COLUMN manifest_frozen_at TIMESTAMPTZ;
ALTER TABLE telegram_deliveries ADD COLUMN fingerprint_version TEXT NOT NULL DEFAULT 'fp:v1';
```

### 1.3 Triggers

```sql
-- Prevent structural mutation of parts after freeze
CREATE OR REPLACE FUNCTION prevent_part_structure_mutation() RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF (SELECT manifest_frozen_at FROM telegram_deliveries WHERE id = OLD.delivery_id) IS NOT NULL THEN
            RAISE EXCEPTION 'manifest frozen; part delete forbidden';
        END IF;
        RETURN OLD;
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF (SELECT manifest_frozen_at FROM telegram_deliveries WHERE id = NEW.delivery_id) IS NOT NULL THEN
            RAISE EXCEPTION 'manifest frozen; part insert forbidden';
        END IF;
        RETURN NEW;
    END IF;
    -- UPDATE: check structural fields
    IF (SELECT manifest_frozen_at FROM telegram_deliveries WHERE id = NEW.delivery_id) IS NOT NULL THEN
        IF NEW.destination_chat_id IS DISTINCT FROM OLD.destination_chat_id
           OR NEW.destination_thread_id IS DISTINCT FROM OLD.destination_thread_id
           OR NEW.part_index IS DISTINCT FROM OLD.part_index
           OR NEW.chunk_hash IS DISTINCT FROM OLD.chunk_hash
           OR NEW.chunk_text IS DISTINCT FROM OLD.chunk_text THEN
            RAISE EXCEPTION 'manifest frozen; structural part fields immutable';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_part_structure BEFORE INSERT OR UPDATE OR DELETE ON telegram_delivery_parts
FOR EACH ROW EXECUTE FUNCTION prevent_part_structure_mutation();

-- Prevent delivery destination mutation after freeze
CREATE OR REPLACE FUNCTION prevent_delivery_dest_mutation() RETURNS TRIGGER AS $$
BEGIN
    IF OLD.manifest_frozen_at IS NOT NULL THEN
        IF NEW.destination_chat_id IS DISTINCT FROM OLD.destination_chat_id
           OR NEW.destination_thread_id IS DISTINCT FROM OLD.destination_thread_id THEN
            RAISE EXCEPTION 'manifest frozen; delivery destination immutable';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_delivery_dest BEFORE UPDATE ON telegram_deliveries
FOR EACH ROW EXECUTE FUNCTION prevent_delivery_dest_mutation();
```

---

## 2. Retry after FAILED (transition matrix)

### 2.1 Rules
- Only definite failures (4xx, 429) allow retry. Status `failed` is retryable by claim.
- UNKNOWN never auto-retries. Claim blocked for `unknown` status.
- Previously sent parts are not re-sent (status='sent' skipped).
- Failed parts can be reprocessed in next attempt.
- Manifest unchanged across retries.
- New attempt gets new attempt_number (incremented).
- Attempt-Part relationship: attempt owns the mutation; parts track current status.

### 2.2 Transition matrix

| From | Event | To | Parts | Attempt |
|---|---|---|---|---|
| pending | claim | sending | freeze manifest | new attempt (pending) |
| failed | claim | sending | reuse manifest, reset failed parts to pending | new attempt (pending) |
| sending | part success | sending | part→sent | (no change) |
| sending | part definite fail | failed | part→failed | attempt→failed |
| sending | part ambiguous | unknown | part→unknown | attempt→unknown |
| sending | all parts sent + finalize | sent | all sent | attempt→sent |
| sending | lease expired | unknown | sending→unknown | attempt→unknown |
| unknown | operator → sent | sent | verify all sent | recovered_to_sent |
| unknown | operator → failed | failed | verify | recovered_to_failed |
| sent | (terminal) | — | — | — |
| failed | (retry via claim) | sending | failed parts→pending | new attempt |

### 2.3 Retry claim (failed → sending)

```sql
-- In T1, for failed status:
UPDATE telegram_delivery_parts SET status='pending', error_message=NULL
WHERE delivery_id=:id AND status='failed';
-- manifest NOT changed; manifest_frozen_at already set
```

---

## 3. Lock ordering

Canonical order: **Delivery → Part → Attempt**

All operations acquire locks in this order. No operation locks Attempt before Part or Part before Delivery.

### 3.1 Deadlock prevention
- Single lock order eliminates circular waits.
- Short transactions (no network calls inside locks).
- Recovery scans use `SKIP LOCKED` to avoid blocking.

### 3.2 Race conditions
- Claim uses `FOR UPDATE` on delivery; concurrent claims serialize.
- Part mutations verify lease under delivery lock.
- Finalize acquires delivery lock last (after parts) but follows order.

---

## 4. Finalization (complete function)

```sql
CREATE OR REPLACE FUNCTION finalize_delivery(
    p_delivery_id BIGINT,
    p_token TEXT,
    p_gen INT
) RETURNS BOOLEAN AS $$
DECLARE
    v_expected INT;
    v_total INT;
    v_sent INT;
    v_frozen TIMESTAMPTZ;
BEGIN
    -- Lock delivery
    PERFORM 1 FROM telegram_deliveries WHERE id = p_delivery_id FOR UPDATE;
    -- Verify lease
    IF NOT EXISTS (
        SELECT 1 FROM telegram_deliveries
        WHERE id = p_delivery_id
          AND lease_token = p_token
          AND lease_generation = p_gen
          AND lease_expires_at > clock_timestamp()
    ) THEN RETURN FALSE; END IF;
    -- Verify manifest frozen
    SELECT manifest_frozen_at, expected_part_count INTO v_frozen, v_expected
    FROM telegram_deliveries WHERE id = p_delivery_id;
    IF v_frozen IS NULL THEN RETURN FALSE; END IF;
    -- Verify part count and all sent
    SELECT COUNT(*), COUNT(*) FILTER (WHERE status = 'sent')
    INTO v_total, v_sent
    FROM telegram_delivery_parts WHERE delivery_id = p_delivery_id;
    IF v_total <> v_expected OR v_sent <> v_expected OR v_expected = 0 THEN
        RETURN FALSE;
    END IF;
    -- Verify fingerprint consistency (parts match manifest)
    -- (application-level check; DB ensures count + status)
    -- Finalize
    UPDATE telegram_deliveries
    SET status = 'sent', sent_at = clock_timestamp()
    WHERE id = p_delivery_id AND status = 'sending';
    IF NOT FOUND THEN RETURN FALSE; END IF;
    RETURN TRUE;
END;
$$ LANGUAGE plpgsql;
```

### 4.1 Prevent direct status→sent

```sql
CREATE OR REPLACE FUNCTION prevent_direct_sent() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.status = 'sent' AND OLD.status <> 'sent' THEN
        -- only allowed if called within finalize (checked via session variable)
        IF current_setting('app.allow_finalize', true) IS DISTINCT FROM 'true' THEN
            RAISE EXCEPTION 'direct status->sent forbidden; use finalize_delivery()';
        END IF;
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_prevent_direct_sent BEFORE UPDATE ON telegram_deliveries
FOR EACH ROW EXECUTE FUNCTION prevent_direct_sent();
```

Application sets `SET LOCAL app.allow_finalize = 'true'` inside finalize transaction.

---

## 5. Attempt immutability (corrected)

```sql
CREATE OR REPLACE FUNCTION prevent_attempt_mutation() RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'attempts are append-only; delete forbidden';
    END IF;
    -- immutable fields (never change)
    IF NEW.delivery_id IS DISTINCT FROM OLD.delivery_id
       OR NEW.attempt_number IS DISTINCT FROM OLD.attempt_number
       OR NEW.worker_id IS DISTINCT FROM OLD.worker_id
       OR NEW.lease_token IS DISTINCT FROM OLD.lease_token
       OR NEW.lease_generation IS DISTINCT FROM OLD.lease_generation THEN
        RAISE EXCEPTION 'attempt identity fields immutable';
    END IF;
    -- after completion, no column changes
    IF OLD.outcome <> 'pending' THEN
        IF NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'completed attempt is immutable';
        END IF;
    END IF;
    -- only allowed transition: pending -> terminal (once)
    IF OLD.outcome = 'pending' AND NEW.outcome <> 'pending' THEN
        IF NEW.finished_at IS NULL THEN
            RAISE EXCEPTION 'finished_at required on completion';
        END IF;
        -- cannot revert to pending
    END IF;
    IF OLD.outcome <> 'pending' AND NEW.outcome = 'pending' THEN
        RAISE EXCEPTION 'cannot revert to pending';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_attempt_immutable BEFORE UPDATE OR DELETE ON telegram_delivery_attempts
FOR EACH ROW EXECUTE FUNCTION prevent_attempt_mutation();
```

---

## 6. Operator recovery (auditable)

### 6.1 Recovery table

```sql
CREATE TABLE telegram_delivery_recoveries (
    id                  BIGSERIAL PRIMARY KEY,
    delivery_id         BIGINT NOT NULL REFERENCES telegram_deliveries(id) ON DELETE RESTRICT,
    operator_id         TEXT NOT NULL,
    action              TEXT NOT NULL,  -- 'to_sent' or 'to_failed'
    reason              TEXT NOT NULL,
    evidence_ref        TEXT,            -- message ID or external ref
    evidence_hash       TEXT,            -- sha256 of evidence
    previous_status     TEXT NOT NULL,
    new_status          TEXT NOT NULL,
    duplicate_risk_ack  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp())
);
CREATE INDEX idx_tdr_delivery ON telegram_delivery_recoveries (delivery_id);
```

### 6.2 Recovery rules
- Requires operator identity + reason + evidence.
- `duplicate_risk_ack=true` required for manual resend (new delivery).
- Recovery row is append-only (no update/delete).
- Permission: only authorized operators (application-level check).

---

## 7. Fingerprint and manifest (versioned)

### 7.1 Schema

```sql
ALTER TABLE telegram_deliveries ADD COLUMN fingerprint_version TEXT NOT NULL DEFAULT 'fp:v1';
```

### 7.2 Canonicalization
- `canonical_json`: sort_keys=True, separators=(',',':'), ensure_ascii=False, UTF-8.
- payload_fingerprint = sha256(canonical_json(payload)) with prefix `fp:v1:`.
- For photos: include `image_sha256` in payload.
- manifest_fingerprint = sha256(canonical_json(sorted_parts)) with prefix `fp:v1:`.
- sorted_parts = [{part_index, chunk_hash, destination_chat_id, destination_thread_id}] sorted by part_index.

### 7.3 Validation
- Manifest validated: count, order, destination, content of all parts.
- Fingerprint mismatch on same key → `DeliveryConflictError`.

---

## 8. Alembic migration design

### 8.1 Revision metadata
- `revision`: new id (e.g., `c2d3e4f5a6b7`)
- `down_revision`: `b1c2d3e4f5a6` (verified Alembic head)
- `branch_labels`: None
- `depends_on`: None

### 8.2 Upgrade steps
1. CREATE TABLE telegram_deliveries
2. CREATE TABLE telegram_delivery_parts
3. CREATE TABLE telegram_delivery_attempts
4. CREATE TABLE telegram_delivery_recoveries
5. CREATE all indexes, constraints, triggers, functions

### 8.3 Downgrade steps
- Drop tables ONLY if no real data (attempts count = 0 AND no sent/unknown deliveries).
- Otherwise raise exception, block downgrade.

---

## 9. PostgreSQL test plan

| # | Test | Expected |
|---|---|---|
| 1 | Manifest freeze + status change allowed | status updates work, structural fields blocked |
| 2 | Structural manifest mutation after freeze | blocked by trigger |
| 3 | Retry after definite failure | failed parts reset to pending, sent parts preserved |
| 4 | No retry for unknown | claim blocked for unknown status |
| 5 | Sent parts preserved across attempts | sent parts not re-sent |
| 6 | Attempt immutability | update/delete blocked |
| 7 | Concurrent claim | one wins |
| 8 | Stale worker | cannot update parts |
| 9 | Lock ordering (deadlock) | no deadlock with canonical order |
| 10 | Finalization race | only one succeeds |
| 11 | Operator recovery | auditable, append-only |
| 12 | Fingerprint mismatch | hard error |
| 13 | DB clock failure | raise, no fallback |
| 14 | Backfill ambiguity | unknown, not sent |
| 15 | In-flight request after lease expiry | unknown, operator resolves |
| 16 | Direct status→sent | blocked |
| 17 | Thread uniqueness (null/empty) | distinct |
| 18 | Manifest incomplete → not sent | finalize returns false |

---

## 10. Open decisions

1. flag_alert: out of scope (best-effort). Confirmed.
2. publish_admin_report: Outbox. Confirmed.
3. Immediate per-article rows: TTL future.
4. Old columns deprecation: after Phase B-7.
5. daily_card photo retry: add in B-6.
6. TelegraphReport destination: inferred from settings. Needs product decision.
7. Manual resend duplicate risk: documented, operator acknowledges.

---

## 11. HEAD and evidence

- Branch: `phase-a-atomic-article-claim`
- HEAD: `bb48db4e3e8c4dc5289e2819dc08c09f0e55f24a`
- Alembic head: `b1c2d3e4f5a6` (verified)
- Evidence file/line refs verified against code on this HEAD.

---

*Read-only design. No files modified except this report.*
