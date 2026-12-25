# Phase B-1 — Telegram Outbox Schema Design (Revision 3)

Date: 2026-12-21  
Branch: `phase-a-atomic-article-claim`  
HEAD: `48e550ad7b67f18bf6b83fd93b71e8f108ac009f`  
Status: read-only design. No migration, code, test or DB change. Supersedes v2.

---

## 0. Evidence base (HEAD `48e550ad`)

| Claim | File:line |
|---|---|
| `send_telegram_message_resilient` retries Timeout/Network/429 internally; TelegramAPIError is permanent | publisher.py:158-198 |
| `publish_report` stores message IDs in `DailyReport.telegram_message_ids` (JSONB list, channel IDs only); admin summary is separate message | publisher.py:204-380 |
| `publish_admin_report` exists separately | publisher.py:402 |
| `publish_daily_card_photo` sends photo to admin/channel/both, no retry, no DB persistence | publisher.py:458-530 |
| `publish_immediate_analysis` calls resilient sender per chunk, no DB persistence | publisher.py:754-830 |
| `publish_flag_alert` swallows all exceptions, best-effort | publisher.py:960-1040 |
| `DailyReport.telegram_message_ids` JSONB default list | models.py:129 |
| `BulletinSlot.message_ids` JSONB default list | models.py:151 |
| `TelegraphReport.telegram_message_id` BigInteger nullable | models.py:183 |
| `mark_slot_published` writes channel message IDs into both BulletinSlot and DailyReport.telegram_message_ids | daily_report.py:1428-1456 |
| Slot claim uses `now()` (DB clock) for expiry | daily_report.py:1325-1355 |
| Jobs call publish_report(persist=False) for slots; admin report separate | jobs.py:550,579,727,778 |
| Immediate publish called from pipeline | pipeline.py:431 |
| Flag alert called from pipeline | pipeline.py:2098 |

---

## 1. Schema (PostgreSQL DDL)

### 1.1 telegram_deliveries

```sql
CREATE TABLE telegram_deliveries (
    id                  BIGSERIAL PRIMARY KEY,
    delivery_key        TEXT NOT NULL,
    delivery_type       TEXT NOT NULL,
    destination_chat_id TEXT NOT NULL,
    destination_thread_id TEXT,
    status              TEXT NOT NULL DEFAULT 'pending',
    payload_fingerprint TEXT NOT NULL,
    manifest_fingerprint TEXT NOT NULL,
    payload             JSONB NOT NULL,
    manifest_version    INT NOT NULL DEFAULT 1,
    expected_part_count INT NOT NULL,
    attempt_count       INT NOT NULL DEFAULT 0,
    lease_token         TEXT,
    lease_generation    INT NOT NULL DEFAULT 0,
    worker_id           TEXT,
    lease_expires_at    TIMESTAMPTZ,
    claimed_at          TIMESTAMPTZ,
    sent_at             TIMESTAMPTZ,
    error_message       TEXT,
    unknown_reason      TEXT,
    unknown_set_at      TIMESTAMPTZ,
    unknown_set_by      TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    CONSTRAINT uq_td_delivery_key UNIQUE (delivery_key),
    CONSTRAINT chk_td_status CHECK (status IN ('pending','sending','sent','failed','unknown')),
    CONSTRAINT chk_td_type CHECK (delivery_type IN ('immediate','daily_report','slot_notification','slot_admin','daily_card','flag_alert')),
    CONSTRAINT chk_td_expected_parts CHECK (expected_part_count > 0),
    CONSTRAINT chk_td_manifest_version CHECK (manifest_version >= 1)
);
CREATE INDEX idx_td_status_lease ON telegram_deliveries (status, lease_expires_at);
CREATE INDEX idx_td_type_created ON telegram_deliveries (delivery_type, created_at);
CREATE INDEX idx_td_dest ON telegram_deliveries (destination_chat_id, destination_thread_id);
```

### 1.2 telegram_delivery_parts

```sql
CREATE TABLE telegram_delivery_parts (
    id                  BIGSERIAL PRIMARY KEY,
    delivery_id         BIGINT NOT NULL,
    part_index          INT NOT NULL,
    destination_chat_id TEXT NOT NULL,
    destination_thread_id TEXT,
    status              TEXT NOT NULL DEFAULT 'pending',
    telegram_message_id BIGINT,
    chunk_hash          TEXT NOT NULL,
    chunk_text          TEXT NOT NULL,
    sent_at             TIMESTAMPTZ,
    error_message       TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    CONSTRAINT fk_tdp_delivery FOREIGN KEY (delivery_id)
        REFERENCES telegram_deliveries(id) ON DELETE RESTRICT,
    CONSTRAINT uq_tdp_delivery_dest_part UNIQUE (delivery_id, destination_chat_id, destination_thread_id, part_index),
    CONSTRAINT chk_tdp_status CHECK (status IN ('pending','sending','sent','failed','unknown')),
    CONSTRAINT chk_tdp_part_index CHECK (part_index >= 0)
);
CREATE INDEX idx_tdp_delivery ON telegram_delivery_parts (delivery_id);
CREATE INDEX idx_tdp_status ON telegram_delivery_parts (status);
```

### 1.3 telegram_delivery_attempts

```sql
CREATE TABLE telegram_delivery_attempts (
    id                  BIGSERIAL PRIMARY KEY,
    delivery_id         BIGINT NOT NULL,
    attempt_number      INT NOT NULL,
    worker_id           TEXT NOT NULL,
    lease_token         TEXT NOT NULL,
    lease_generation    INT NOT NULL,
    outcome             TEXT NOT NULL,
    error_message       TEXT,
    started_at          TIMESTAMPTZ NOT NULL,
    finished_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT (clock_timestamp()),
    CONSTRAINT fk_tda_delivery FOREIGN KEY (delivery_id)
        REFERENCES telegram_deliveries(id) ON DELETE RESTRICT,
    CONSTRAINT uq_tda_delivery_attempt UNIQUE (delivery_id, attempt_number),
    CONSTRAINT chk_tda_outcome CHECK (outcome IN ('sent','failed','unknown','lost_claim','recovered_to_sent','recovered_to_failed'))
);
CREATE INDEX idx_tda_delivery ON telegram_delivery_attempts (delivery_id, attempt_number);
```

### 1.4 Lease/fencing columns
- `lease_token` (TEXT, nullable): opaque token generated at claim.
- `lease_generation` (INT): incremented on every successful claim.
- `lease_expires_at` (TIMESTAMPTZ): set using DB clock + timedelta (never Worker clock).

---

## 2. Retry policy (Outbox separates from resilient sender)

### 2.1 Separation
- Outbox path does NOT call `send_telegram_message_resilient` (publisher.py:158).
- Outbox uses a single `bot.send_message` (or `send_photo`) call per attempt.
- Internal retries (Timeout/Network/429 loops) are removed from the Outbox send path.
- `send_telegram_message_resilient` remains for non-Outbox legacy paths until migration complete.

### 2.2 Classification and outcome

| Error | Telegram behavior | Classification | Outbox outcome | Auto-retry? |
|---|---|---|---|---|
| TimeoutError | Request may or may not have reached Telegram | Ambiguous | `unknown` | NO |
| TelegramNetworkError | Connection failure, unknown delivery | Ambiguous | `unknown` | NO |
| Connection reset / lost response | Unknown if request reached server | Ambiguous | `unknown` | NO |
| TelegramRetryAfter (429) | Telegram explicitly rejected with retry_after; request did NOT send | Definite rejection | `failed` | NO (cross-attempt); same-attempt sleep not used |
| TelegramAPIError (4xx) | Definite API rejection | Definite rejection | `failed` | NO |
| 5xx (server error) | Server error, unknown delivery | Ambiguous | `unknown` | NO |
| Process crash | Unknown | Unknown | `unknown` (on expiry) | NO |
| DB error after Telegram success | Telegram succeeded, DB failed | Ambiguous (outcome unrecorded) | `unknown` (requires manual recovery) | NO |

Rule: ambiguous → `unknown`. Never auto-retry.

---

## 3. Fencing contract (full)

### 3.1 Operation order
1. **Claim** (transaction T1):
   - Lock delivery row `FOR UPDATE` (or INSERT then lock).
   - Check status in (pending, failed) AND (lease expired or null).
   - Set status='sending', lease_token, lease_generation++, worker_id, lease_expires_at=clock_timestamp()+lease, claimed_at=clock_timestamp().
   - Freeze manifest: insert parts (if not exists) with status='pending'.
   - Insert attempt row (attempt_number = attempt_count+1, outcome pending).
   - Commit.
2. **Send** (outside DB transaction, per part):
   - For each part in part_index order:
     - Lock part row + verify lease (token+gen+expiry).
     - Set part status='sending'.
     - Call Telegram API (single attempt, no internal retry).
     - On success: record message_id, status='sent', sent_at=clock_timestamp().
     - On ambiguous error: part status='unknown', delivery status='unknown'.
     - On definite rejection: part status='failed', delivery status='failed'.
   - Commit per part.
3. **Finalize** (transaction Tn):
   - Lock delivery row `FOR UPDATE`.
   - Verify lease token+generation+expiry.
   - If all parts sent → status='sent', sent_at=clock_timestamp().
   - Update attempt outcome.
   - Commit.
4. **Release on failure** (only for definite rejection):
   - Set status='failed' (not pending; retry requires new claim with status check).
   - Actually: failed status IS retryable by claim (status in (pending, failed)). So next claim picks it up.

### 3.2 Expired lease recovery
- If lease_expires_at < clock_timestamp() and status='sending':
  - Worker's finalization blocked (verification fails).
  - Status transitions to 'unknown' (NOT 'pending') via recovery scan.
  - Parts with status='sending' → 'unknown'.
  - Attempt outcome → 'unknown'.

### 3.3 New worker after expiry
- New worker claims: status must be in (pending, failed, unknown?).
  - Decision: claim allowed only for (pending, failed). `unknown` requires operator action.
  - So expired `sending` → `unknown` → NOT auto-claimed. Operator must resolve.
- This prevents re-sending unknown parts.

### 3.4 Database fencing limitation vs in-flight Telegram request
- DB fencing prevents stale worker from updating rows.
- It does NOT cancel an in-flight Telegram HTTP request.
- If Worker A's request succeeds but A's lease expired, the message is sent but A cannot record it.
- Result: part stays 'sending'/'unknown'; message exists in Telegram but not in DB.
- Recovery: operator verifies via Telegram message ID (if A logged it) or marks unknown.
- This is an inherent limitation; design documents it as accepted risk.

### 3.5 Stale worker attempt recording
- Stale worker's attempt insert fails (lease verification fails before insert).
- If somehow insert succeeds (race), outcome='lost_claim' recorded by recovery scan.

---

## 4. Attempt model (completion with immutable boundary)

### 4.1 Decision: completion model
- Attempt row created at claim time with outcome=NULL (or 'pending').
- Outcome updated exactly once at finalization.
- After outcome is set (not null), row becomes immutable (enforced by trigger or role).

### 4.2 Immutability enforcement
```sql
CREATE OR REPLACE FUNCTION prevent_attempt_update() RETURNS TRIGGER AS $$
BEGIN
    IF OLD.outcome IS NOT NULL AND (NEW.outcome IS DISTINCT FROM OLD.outcome OR NEW.finished_at IS DISTINCT FROM OLD.finished_at) THEN
        RAISE EXCEPTION 'attempt outcome immutable';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;
CREATE TRIGGER trg_attempt_immutable BEFORE UPDATE ON telegram_delivery_attempts
FOR EACH ROW EXECUTE FUNCTION prevent_attempt_update();
```

### 4.3 Stale worker behavior
- Stale worker's finalization UPDATE affects 0 rows (lease mismatch).
- Stale worker logs 'lost_claim' locally; no DB write.
- Recovery scan (if stale attempt row exists) sets outcome='lost_claim'.

---

## 5. Delivery identity (revised)

### 5.1 Rules
- Each real destination = separate delivery. "both" → two deliveries (admin + channel).
- flag_alert key: use deterministic scope, not run ID. Use `flag_alert:{date}:{batch_window}` or `flag_alert:{date}`. Run ID is not a stable logical identity.
  - Recommendation: `flag_alert:{report_date}:{slot_or_batch}`. If no natural scope, use `flag_alert:{date}:{hour}`.
- thread/topic: `destination_thread_id` column; key includes thread if present: `{base}:{chat}:{thread}`.

### 5.2 Updated keys

| Path | Key |
|---|---|
| Immediate analysis | `immediate:{article_id}:{chat}:{thread}` |
| Daily report (channel) | `daily_report:{date}:channel:{chat}:{thread}` |
| Daily report (admin) | `daily_report:{date}:admin:{chat}:{thread}` |
| Slot notification (channel) | `slot:{date}:{hour}:channel:{chat}:{thread}` |
| Slot admin report | `slot:{date}:{hour}:admin:{chat}:{thread}` |
| Daily card | per destination: `daily_card:{date}:admin:{chat}` and `daily_card:{date}:channel:{chat}` |
| Flag alert | `flag_alert:{date}:{hour}:{chat}:{thread}` |

---

## 6. Backfill (corrected)

### 6.1 DailyReport.telegram_message_ids
- Current code: publish_report stores channel chunk message IDs only (publisher.py:~310, 345). Admin summary is a separate message not stored.
- mark_slot_published copies message_ids to DailyReport.telegram_message_ids (daily_report.py:1456).
- Backfill: channel delivery gets these IDs as parts (part_index = position).
- Admin delivery: no stored message IDs → status='unknown' (cannot prove delivery). Backfill as unknown.

### 6.2 BulletinSlot.message_ids
- Same channel message IDs (daily_report.py:1443, 1451).
- Backfill channel delivery as sent; admin delivery unknown.

### 6.3 TelegraphReport.telegram_message_id
- Single message ID for slot admin notification (models.py:183).
- Backfill: admin delivery, single part, status='sent' (proven by stored ID + destination from TelegraphReport context).
- But destination chat_id is NOT stored in TelegraphReport. Destination must be inferred from settings (admin chat). If settings changed, destination ambiguous → mark 'unknown'.

### 6.4 Idempotency
- Upsert on delivery_key. Running twice yields same rows.
- Ambiguous destinations → 'unknown', never 'sent'.

---

## 7. Fingerprint and manifest

### 7.1 Payload fingerprint
- `payload_fingerprint = sha256(canonical_json(payload))`.
- canonical_json: sort_keys=True, separators=(',',':'), ensure_ascii=False, UTF-8.
- payload includes: text, parse_mode, disable_web_page_preview, and any send options.

### 7.2 Manifest fingerprint
- `manifest_fingerprint = sha256(canonical_json(sorted_parts))`.
- sorted_parts = list of {part_index, chunk_hash, destination} sorted by part_index.
- chunk_hash = sha256(chunk_text.encode('utf-8')).

### 7.3 Conflict behavior
- If delivery_key exists with different payload_fingerprint or manifest_fingerprint → raise `DeliveryConflictError`. No silent overwrite.
- Same fingerprint → idempotent (resume).

### 7.4 SENT condition (database-enforceable)
```sql
-- Delivery reaches sent only when:
SELECT COUNT(*) FROM telegram_delivery_parts
WHERE delivery_id = :id AND status != 'sent' = 0
AND (SELECT COUNT(*) FROM telegram_delivery_parts WHERE delivery_id = :id) = expected_part_count
AND expected_part_count > 0;
```

---

## 8. Rollback and retention

### 8.1 Rollback policy
- Downgrade drops tables ONLY if `COUNT(telegram_delivery_attempts) = 0` AND `COUNT(telegram_deliveries WHERE status != 'pending') = 0`.
- Otherwise rollback blocked; require data export.
- Old columns untouched during migration.

### 8.2 Retention
- Append-only attempts: no deletion. TTL must not delete attempts.
- If retention needed: archive to cold storage, then delete with FK cascade disabled (manual).
- No implicit cleanup.

---

## 9. Crash/concurrency matrix

| # | Scenario | Delivery | Parts | Attempts |
|---|---|---|---|---|
| 1 | Crash before send | sending→(expiry)→unknown | pending | unknown |
| 2 | Crash after send, before commit | sending→unknown | sending (msg_id may be lost) | unknown |
| 3 | Crash after commit (sent) | sent | sent | sent |
| 4 | Lease expiry during in-flight Telegram request | unknown (operator resolves) | sending/unknown | unknown |
| 5 | New worker claims after expiry | not auto-claimed (unknown blocks) | unchanged | new attempt only if claim succeeds |
| 6 | Multi-part, failure mid-way | unknown | partial sent + remaining pending/unknown | unknown |
| 7 | Telegram success + DB error | unknown (msg sent but unrecorded) | sending (no msg_id) | unknown |
| 8 | DB clock failure | pending (no claim) | none | none (raise) |
| 9 | 429 rejection | failed | failed | failed |
| 10 | 4xx rejection | failed | failed | failed |
| 11 | UNKNOWN recovery → SENT | sent | sent | recovered_to_sent |
| 12 | UNKNOWN recovery → FAILED | failed | failed | recovered_to_failed |
| 13 | Concurrent claim same key | one wins | winner creates | winner attempt |
| 14 | Stale worker finalization | unchanged (0 rows) | unchanged | lost_claim |

---

## 10. Unresolved decisions

1. flag_alert: Outbox or fire-and-forget? Recommendation: fire-and-forget (best-effort by design).
2. publish_admin_report: Outbox or best-effort? Recommendation: Outbox (user-visible).
3. Immediate per-article rows: storage growth. Consider TTL for sent > N days (manual archive).
4. Old columns deprecation timing: after Phase B-7.
5. daily_card uses bot.send_photo (no retry). Add photo retry wrapper? Recommendation: yes.
6. flag_alert key scope: no natural stable scope exists in current code (pipeline.py:2098 passes only entries+total). Need to add date/hour context. Unresolved until pipeline modified.
7. TelegraphReport destination: not stored; inferred from settings. Ambiguous if settings changed. Unresolved.

---

## 11. HEAD and evidence

- Branch: `phase-a-atomic-article-claim`
- HEAD: `48e550ad7b67f18bf6b83fd93b71e8f108ac009f`
- Evidence file/line refs verified against code on this HEAD.
- V2's stale HEAD reference (797cd2f) corrected here.

---

*Read-only design. No files modified except this report.*
