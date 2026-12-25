# Phase B-1 — Telegram Outbox Schema Design (Revision 6)

Date: 2026-12-21  
Branch: `phase-a-atomic-article-claim`  
HEAD: `f8b85255af95aff947c6ca46e37597bec9a2af1c`  
Status: read-only design. No migration, code, test or DB change. Supersedes v5.  
This revision is self-contained: full DDL, triggers, functions, roles, privileges.

---

## 0. Evidence base (HEAD `f8b8525`)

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
| Alembic head | `b1c2d3e4f5a6` (verified) |

---

## 1. PostgreSQL roles and privileges

```sql
-- Application role (worker): can claim, send, finalize via functions only
CREATE ROLE outbox_worker NOLOGIN;
-- Operator role: can run recovery function
CREATE ROLE outbox_operator NOLOGIN;
-- Admin role: schema owner
CREATE ROLE outbox_admin NOLOGIN;

-- Grant table access (worker: read + insert attempts via function)
GRANT SELECT, INSERT ON telegram_deliveries, telegram_delivery_parts,
    telegram_delivery_attempts TO outbox_worker;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO outbox_worker;
-- Worker cannot UPDATE status directly; must use functions
REVOKE UPDATE, DELETE ON telegram_deliveries, telegram_delivery_parts,
    telegram_delivery_attempts FROM outbox_worker;

-- Operator: read + recovery function
GRANT SELECT ON telegram_deliveries, telegram_delivery_parts,
    telegram_delivery_attempts, telegram_delivery_recoveries TO outbox_operator;
GRANT INSERT ON telegram_delivery_recoveries TO outbox_operator;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO outbox_operator;

-- Admin: full
GRANT ALL ON ALL TABLES IN SCHEMA public TO outbox_admin;
GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO outbox_admin;
```

### Function ownership and EXECUTE

```sql
-- Functions owned by outbox_admin; EXECUTE granted selectively
ALTER FUNCTION finalize_delivery(BIGINT, TEXT, INT) OWNER TO outbox_admin;
GRANT EXECUTE ON FUNCTION finalize_delivery(BIGINT, TEXT, INT) TO outbox_worker;

ALTER FUNCTION claim_delivery(TEXT, TEXT, INT) OWNER TO outbox_admin;
GRANT EXECUTE ON FUNCTION claim_delivery(TEXT, TEXT, INT) TO outbox_worker;

ALTER FUNCTION recover_delivery(BIGINT, TEXT, TEXT, TEXT, TEXT, TEXT, BOOLEAN) OWNER TO outbox_admin;
GRANT EXECUTE ON FUNCTION recover_delivery(BIGINT, TEXT, TEXT, TEXT, TEXT, TEXT, BOOLEAN) TO outbox_operator;
```

GUC (`app.allow_finalize`) is NOT a security boundary. It is only a convenience flag. Real enforcement is via REVOKE/GRANT and function ownership. A worker cannot bypass REVOKE with SET LOCAL.

---

## 2. Complete DDL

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
    fingerprint_version   TEXT NOT NULL DEFAULT 'fp:v1',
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

### 2.4 telegram_delivery_part_attempts (Attempt-Part history)

```sql
CREATE TABLE telegram_delivery_part_attempts (
    id                  BIGSERIAL PRIMARY KEY,
    attempt_id          BIGINT NOT NULL,
    part_id             BIGINT NOT NULL,
    outcome             TEXT NOT NULL,
    telegram_message_id BIGINT,
    error_message       TEXT,
    started_at          TIMESTAMPTZ NOT NULL,
    finished_at         TIMESTAMPTZ,
    CONSTRAINT fk_tdpa_attempt FOREIGN KEY (attempt_id)
        REFERENCES telegram_delivery_attempts(id) ON DELETE RESTRICT,
    CONSTRAINT fk_tdpa_part FOREIGN KEY (part_id)
        REFERENCES telegram_delivery_parts(id) ON DELETE RESTRICT,
    CONSTRAINT uq_tdpa_attempt_part UNIQUE (attempt_id, part_id),
    CONSTRAINT chk_tdpa_outcome CHECK (outcome IN ('sent','failed','unknown','skipped'))
);
CREATE INDEX idx_tdpa_attempt ON telegram_delivery_part_attempts (attempt_id);
CREATE INDEX idx_tdpa_part ON telegram_delivery_part_attempts (part_id);
```

### 2.5 telegram_delivery_recoveries

```sql
CREATE TABLE telegram_delivery_recoveries (
    id                  BIGSERIAL PRIMARY KEY,
    delivery_id         BIGINT NOT NULL,
    operator_id         TEXT NOT NULL,
    action              TEXT NOT NULL,
    reason              TEXT NOT NULL,
    evidence_ref        TEXT,
    evidence_hash       TEXT,
    previous_status     TEXT NOT NULL,
    new_status          TEXT NOT NULL,
    duplicate_risk_ack  BOOLEAN NOT NULL DEFAULT FALSE,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    CONSTRAINT fk_tdr_delivery FOREIGN KEY (delivery_id)
        REFERENCES telegram_deliveries(id) ON DELETE RESTRICT,
    CONSTRAINT chk_tdr_action CHECK (action IN ('to_sent','to_failed','manual_resend')),
    CONSTRAINT chk_tdr_prev CHECK (previous_status IN ('unknown')),
    CONSTRAINT chk_tdr_new CHECK (new_status IN ('sent','failed'))
);
CREATE INDEX idx_tdr_delivery ON telegram_delivery_recoveries (delivery_id);
```

---

## 3. Triggers and functions

### 3.1 Part ownership (delivery_id immutable)

```sql
CREATE OR REPLACE FUNCTION prevent_part_delivery_change() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.delivery_id IS DISTINCT FROM OLD.delivery_id THEN
        RAISE EXCEPTION 'part delivery_id immutable';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_part_delivery_immutable BEFORE UPDATE ON telegram_delivery_parts
FOR EACH ROW EXECUTE FUNCTION prevent_part_delivery_change();
```

### 3.2 Part destination consistency (INSERT + finalize)

```sql
CREATE OR REPLACE FUNCTION check_part_destination() RETURNS TRIGGER AS $$
DECLARE d_chat TEXT; d_thread TEXT;
BEGIN
    SELECT destination_chat_id, destination_thread_id INTO d_chat, d_thread
    FROM telegram_deliveries WHERE id = NEW.delivery_id;
    IF d_chat IS DISTINCT FROM NEW.destination_chat_id OR d_thread IS DISTINCT FROM NEW.destination_thread_id THEN
        RAISE EXCEPTION 'part destination mismatch delivery';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_part_dest BEFORE INSERT OR UPDATE ON telegram_delivery_parts
FOR EACH ROW EXECUTE FUNCTION check_part_destination();
```

### 3.3 Manifest freeze (structural immutable, status mutable)

```sql
CREATE OR REPLACE FUNCTION prevent_manifest_structure_mutation() RETURNS TRIGGER AS $$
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
    -- UPDATE: structural fields immutable after freeze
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
CREATE TRIGGER trg_manifest_structure BEFORE INSERT OR UPDATE OR DELETE ON telegram_delivery_parts
FOR EACH ROW EXECUTE FUNCTION prevent_manifest_structure_mutation();
```

### 3.4 Delivery destination immutable after freeze

```sql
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

### 3.5 Attempt immutability

```sql
CREATE OR REPLACE FUNCTION prevent_attempt_mutation() RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'attempts are append-only; delete forbidden';
    END IF;
    IF NEW.delivery_id IS DISTINCT FROM OLD.delivery_id
       OR NEW.attempt_number IS DISTINCT FROM OLD.attempt_number
       OR NEW.worker_id IS DISTINCT FROM OLD.worker_id
       OR NEW.lease_token IS DISTINCT FROM OLD.lease_token
       OR NEW.lease_generation IS DISTINCT FROM OLD.lease_generation THEN
        RAISE EXCEPTION 'attempt identity fields immutable';
    END IF;
    IF OLD.outcome <> 'pending' THEN
        IF NEW IS DISTINCT FROM OLD THEN
            RAISE EXCEPTION 'completed attempt is immutable';
        END IF;
    END IF;
    IF OLD.outcome = 'pending' AND NEW.outcome <> 'pending' THEN
        IF NEW.finished_at IS NULL THEN
            RAISE EXCEPTION 'finished_at required on completion';
        END IF;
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

### 3.6 Recovery append-only

```sql
CREATE OR REPLACE FUNCTION prevent_recovery_mutation() RETURNS TRIGGER AS $$
BEGIN
    IF TG_OP = 'DELETE' OR TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'recoveries are append-only';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_recovery_immutable BEFORE UPDATE OR DELETE ON telegram_delivery_recoveries
FOR EACH ROW EXECUTE FUNCTION prevent_recovery_mutation();
```

### 3.7 Direct status→sent prevention (security)

```sql
CREATE OR REPLACE FUNCTION prevent_direct_sent() RETURNS TRIGGER AS $$
BEGIN
    IF NEW.status = 'sent' AND OLD.status IS DISTINCT FROM 'sent' THEN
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

Note: GUC is convenience only; real enforcement is REVOKE UPDATE on telegram_deliveries for worker role. Even if worker sets GUC, REVOKE blocks the UPDATE.

---

## 4. Functions

### 4.1 claim_delivery

```sql
CREATE OR REPLACE FUNCTION claim_delivery(
    p_key TEXT,
    p_worker TEXT,
    p_lease_seconds INT
) RETURNS TABLE(delivery_id BIGINT, attempt_number INT, token TEXT, gen INT) AS $$
DECLARE
    v_id BIGINT;
    v_status TEXT;
    v_lease TIMESTAMPTZ;
    v_gen INT;
    v_token TEXT;
    v_attempt INT;
BEGIN
    -- Lock delivery (or insert)
    SELECT id, status, lease_expires_at, lease_generation
    INTO v_id, v_status, v_lease, v_gen
    FROM telegram_deliveries WHERE delivery_key = p_key FOR UPDATE;

    IF NOT FOUND THEN
        -- insert pending row (must already exist from creation; or create here)
        -- For design: delivery row created by application before claim
        RETURN;
    END IF;

    -- Eligibility
    IF v_status NOT IN ('pending','failed') THEN
        RETURN; -- not claimable
    END IF;
    IF v_lease IS NOT NULL AND v_lease >= clock_timestamp() THEN
        RETURN; -- lease still active
    END IF;

    v_token := gen_random_uuid()::TEXT;
    v_gen := v_gen + 1;

    UPDATE telegram_deliveries SET
        status = 'sending',
        lease_token = v_token,
        lease_generation = v_gen,
        worker_id = p_worker,
        lease_expires_at = clock_timestamp() + (p_lease_seconds || ' seconds')::INTERVAL,
        claimed_at = clock_timestamp(),
        attempt_count = attempt_count + 1
    WHERE id = v_id;

    -- Freeze manifest if not frozen
    UPDATE telegram_deliveries SET manifest_frozen_at = clock_timestamp()
    WHERE id = v_id AND manifest_frozen_at IS NULL;

    -- Reset failed parts to pending (retry)
    UPDATE telegram_delivery_parts SET status = 'pending', error_message = NULL
    WHERE delivery_id = v_id AND status = 'failed';

    v_attempt := (SELECT attempt_count FROM telegram_deliveries WHERE id = v_id);
    INSERT INTO telegram_delivery_attempts (delivery_id, attempt_number, worker_id, lease_token, lease_generation, outcome, started_at)
    VALUES (v_id, v_attempt, p_worker, v_token, v_gen, 'pending', clock_timestamp());

    RETURN QUERY SELECT v_id, v_attempt, v_token, v_gen;
END;
$$ LANGUAGE plpgsql;
```

### 4.2 finalize_delivery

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
    v_manifest_ok BOOLEAN;
BEGIN
    -- Lock delivery first (canonical order)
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

    -- Lock parts (canonical order: after delivery)
    PERFORM 1 FROM telegram_delivery_parts WHERE delivery_id = p_delivery_id FOR UPDATE;

    -- Verify count and all sent
    SELECT COUNT(*), COUNT(*) FILTER (WHERE status = 'sent')
    INTO v_total, v_sent
    FROM telegram_delivery_parts WHERE delivery_id = p_delivery_id;
    IF v_total <> v_expected OR v_sent <> v_expected OR v_expected = 0 THEN
        RETURN FALSE;
    END IF;

    -- Verify fingerprint consistency (application-level check documented; DB ensures count+status)
    -- Finalize in same transaction
    PERFORM set_config('app.allow_finalize', 'true', true);
    UPDATE telegram_deliveries
    SET status = 'sent', sent_at = clock_timestamp()
    WHERE id = p_delivery_id AND status = 'sending';
    IF NOT FOUND THEN RETURN FALSE; END IF;

    -- Update attempt outcome
    UPDATE telegram_delivery_attempts
    SET outcome = 'sent', finished_at = clock_timestamp()
    WHERE delivery_id = p_delivery_id
      AND lease_token = p_token
      AND lease_generation = p_gen
      AND outcome = 'pending';

    RETURN TRUE;
END;
$$ LANGUAGE plpgsql;
```

### 4.3 recover_delivery (operator)

```sql
CREATE OR REPLACE FUNCTION recover_delivery(
    p_delivery_id BIGINT,
    p_operator TEXT,
    p_action TEXT,
    p_reason TEXT,
    p_evidence_ref TEXT,
    p_evidence_hash TEXT,
    p_duplicate_risk_ack BOOLEAN
) RETURNS BOOLEAN AS $$
DECLARE
    v_prev TEXT;
    v_new TEXT;
BEGIN
    -- Lock delivery
    PERFORM 1 FROM telegram_deliveries WHERE id = p_delivery_id FOR UPDATE;

    SELECT status INTO v_prev FROM telegram_deliveries WHERE id = p_delivery_id;
    IF v_prev IS DISTINCT FROM 'unknown' THEN
        RAISE EXCEPTION 'recovery only from unknown state';
    END IF;

    IF p_action = 'to_sent' THEN v_new := 'sent';
    ELSIF p_action = 'to_failed' THEN v_new := 'failed';
    ELSE RAISE EXCEPTION 'invalid action';
    END IF;

    IF p_action = 'manual_resend' AND NOT p_duplicate_risk_ack THEN
        RAISE EXCEPTION 'duplicate risk acknowledgement required';
    END IF;

    -- Atomic: recovery row + delivery update
    INSERT INTO telegram_delivery_recoveries
        (delivery_id, operator_id, action, reason, evidence_ref, evidence_hash, previous_status, new_status, duplicate_risk_ack)
    VALUES (p_delivery_id, p_operator, p_action, p_reason, p_evidence_ref, p_evidence_hash, v_prev, v_new, p_duplicate_risk_ack);

    UPDATE telegram_deliveries
    SET status = v_new,
        sent_at = CASE WHEN v_new = 'sent' THEN clock_timestamp() ELSE sent_at END,
        unknown_reason = NULL,
        unknown_set_at = NULL,
        unknown_set_by = NULL
    WHERE id = p_delivery_id;

    -- Attempt outcome
    UPDATE telegram_delivery_attempts
    SET outcome = CASE WHEN v_new = 'sent' THEN 'recovered_to_sent' ELSE 'recovered_to_failed' END,
        finished_at = clock_timestamp()
    WHERE delivery_id = p_delivery_id AND outcome = 'unknown';

    RETURN TRUE;
END;
$$ LANGUAGE plpgsql;
```

---

## 5. Lock ordering

Canonical: **Delivery → Part → Attempt**

All operations (claim, part mutation, finalize, recovery, operator recovery) acquire locks in this order. No operation locks Attempt before Part or Part before Delivery.

---

## 6. Retry and Attempt-Part relationship

### 6.1 Rules
- Only definite failures (4xx, 429) → status `failed` → retryable.
- Permanent rejection (e.g., chat not found) also `failed` but application decides retry eligibility (not auto).
- UNKNOWN never auto-retries.
- Previously sent parts skipped (status='sent').
- Failed parts reset to 'pending' on retry claim.
- Manifest unchanged across retries.
- New attempt with new attempt_number.
- Attempt-Part history in `telegram_delivery_part_attempts`.

### 6.2 Transition matrix

| From | Event | To | Parts | Attempt |
|---|---|---|---|---|
| pending | claim | sending | freeze manifest | new attempt (pending) |
| failed | claim | sending | failed parts→pending; sent preserved | new attempt (pending) |
| sending | part success | sending | part→sent | (no change) |
| sending | part definite fail | failed | part→failed | attempt→failed |
| sending | part ambiguous | unknown | part→unknown | attempt→unknown |
| sending | all parts sent + finalize | sent | all sent | attempt→sent |
| sending | lease expired | unknown | sending→unknown | attempt→unknown |
| unknown | operator → sent | sent | verify all sent | recovered_to_sent |
| unknown | operator → failed | failed | verify | recovered_to_failed |
| sent | (terminal) | — | — | — |

---

## 7. Fingerprint (versioned)

- `fingerprint_version` column (TEXT NOT NULL DEFAULT 'fp:v1').
- canonical_json: sort_keys=True, separators (',',':'), ensure_ascii=False, UTF-8.
- payload_fingerprint = `fp:v1:` + sha256(canonical_json(payload)).
- For photos: include `image_sha256` in payload.
- manifest_fingerprint = `fp:v1:` + sha256(canonical_json(sorted_parts)).
- sorted_parts = [{part_index, chunk_hash, destination_chat_id, destination_thread_id}] sorted by part_index.
- Conflict on same key with different fingerprint → `DeliveryConflictError`.

---

## 8. Migration design

### 8.1 Alembic metadata
- `revision`: new id
- `down_revision`: `b1c2d3e4f5a6` (verified head)
- `branch_labels`: None
- `depends_on`: None

### 8.2 Upgrade
1. CREATE TABLE telegram_deliveries
2. CREATE TABLE telegram_delivery_parts
3. CREATE TABLE telegram_delivery_attempts
4. CREATE TABLE telegram_delivery_part_attempts
5. CREATE TABLE telegram_delivery_recoveries
6. CREATE all indexes, constraints, triggers, functions
7. CREATE roles and GRANT/REVOKE

### 8.3 Downgrade
- Drop tables ONLY if `COUNT(telegram_delivery_attempts)=0` AND `COUNT(telegram_deliveries WHERE status IN ('sent','unknown'))=0`.
- Otherwise raise exception, block.

---

## 9. PostgreSQL test matrix

| # | Test | Expected |
|---|---|---|
| 1 | Part transfer to another delivery | blocked (immutable delivery_id) |
| 2 | Wrong destination on INSERT | blocked (trigger) |
| 3 | Manifest structural mutation after freeze | blocked |
| 4 | Status change after freeze | allowed (fenced) |
| 5 | Retry after definite retryable failure | failed parts→pending, sent preserved |
| 6 | No retry after permanent failure | application blocks |
| 7 | No retry for unknown | claim blocked |
| 8 | Sent parts preserved | not re-sent |
| 9 | Attempt-Part history | recoverable |
| 10 | Stale worker | cannot complete |
| 11 | Concurrent finalization | one succeeds |
| 12 | GUC bypass attempt | blocked by REVOKE |
| 13 | Direct SQL status update | blocked by REVOKE |
| 14 | Operator recovery atomicity | row + status + attempt in one txn |
| 15 | Append-only recovery | update/delete blocked |
| 16 | Fingerprint mismatch | hard error |
| 17 | Concurrent recovery + finalization | serialize via lock |
| 18 | Lock ordering / deadlock | no deadlock |
| 19 | DB clock failure | raise, no fallback |
| 20 | Backfill ambiguity | unknown, not sent |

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
- HEAD: `f8b85255af95aff947c6ca46e37597bec9a2af1c`
- Alembic head: `b1c2d3e4f5a6` (verified)
- Evidence file/line refs verified against code on this HEAD.

---

*Read-only design. No files modified except this report.*
