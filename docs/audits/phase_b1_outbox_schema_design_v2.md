# Phase B-1 — Telegram Outbox Schema Design (Revision 2)

Date: 2026-12-21  
Branch: `phase-a-atomic-article-claim`  
HEAD: `797cd2f023c70bd8373bb69073af4c8799c1a1fa`  
Status: read-only design. No migration, code, test or DB change. Supersedes `phase_b1_outbox_schema_design.md`.

---

## 1. Delivery identity (7 paths)

Destination identity = `chat_id` (+ optional `thread_id`/`topic_id` for forum groups). Part of the key.

| # | Path | delivery_key (stable, retry-invariant) | Destination | Evidence |
|---|---|---|---|---|
| 1 | Immediate analysis | `immediate:{article_id}:{dest_chat}` | channel or admin chat (admin_only) | pipeline.py:431 |
| 2 | Daily report (channel) | `daily_report:{date}:channel:{channel_chat}` | channel | jobs.py:727 |
| 3 | Daily report (admin summary) | `daily_report:{date}:admin:{admin_chat}` | admin chat | jobs.py:550,579 |
| 4 | Slot notification (channel) | `slot:{date}:{hour}:channel:{channel_chat}` | channel | jobs.py:550 |
| 5 | Slot admin report | `slot:{date}:{hour}:admin:{admin_chat}` | admin chat | jobs.py:579 |
| 6 | Daily card | `daily_card:{date}:{dest}:{chat}` | admin/channel/both | jobs.py:778 |
| 7 | Flag alert | `flag_alert:{run_id}:admin:{admin_chat}` | admin chat | pipeline.py:2098 |

Rules:
- Key is deterministic from logical unit + destination. Retry reuses same key.
- If destination changes, key changes (new delivery, old one stays as-is).
- Telegram chat_id is string; thread_id appended as `:{thread}` when present.

## 2. Part fencing contract

### 2.1 Ownership
- A `telegram_deliveries` row owns all its parts.
- Only the worker holding the current valid lease (token+generation, unexpired) may mutate parts.
- Parts are created at claim time (manifest frozen). No part added after claim.

### 2.2 Operation contract (every part mutation)
1. Acquire row lock on delivery (`SELECT ... FOR UPDATE`).
2. Verify `lease_token == :token AND lease_generation == :gen AND lease_expires_at > clock_timestamp()`.
3. If verification fails → 0 rows affected → operation returns false, no mutation.
4. Only then mutate part.

### 2.3 Stale worker scenario
```
T0: Worker A claims delivery (token=A, gen=1, lease=+60s)
T1: Worker A sends chunk 0 to Telegram (success, message_id=100)
T2: Worker A lease expires (clock passes)
T3: Worker B claims delivery (token=B, gen=2, lease=+60s) — A's token now invalid
T4: Worker A tries to UPDATE part 0 message_id=100 → verification fails (token mismatch) → 0 rows. No overwrite.
T5: Worker B sees part 0 still pending (A's commit never landed or was rolled back). B re-sends or marks unknown.
```
Result: stale worker cannot overwrite. Final state determined by valid lease holder.

### 2.4 Crash before commit
- If Worker A crashes after Telegram send but before DB commit, part stays `sending` (or `pending` if send not recorded).
- Lease expires → status becomes candidate for `unknown` (not `pending`).
- New worker sees `unknown`/expired `sending` → does not auto-retry; requires operator decision.

## 3. Error classification

Based on `send_telegram_message_resilient` (publisher.py:158-198):

| Error | Type | Classification | Auto-retry? |
|---|---|---|---|
| TimeoutError | ambiguous | Pre-send or lost-response | NO |
| TelegramNetworkError | ambiguous | Pre-send or lost-response | NO |
| Connection reset / lost response | ambiguous | Unknown outcome | NO |
| TelegramRetryAfter (429) | definite rejection with hint | Telegram rejected, retry hint given | Only within same attempt (current behavior); across attempts → NO auto |
| TelegramAPIError (4xx permanent) | definite rejection | Not retryable | NO |
| 5xx (not caught currently) | ambiguous | Server error | NO (not currently retried; stays as-is) |
| Process crash | unknown | Unknown outcome | NO |
| Successful response | success | Sent | N/A |

Rule: ambiguous outcomes → `unknown`, never `failed` with auto-retry.

Current retry behavior (within `send_telegram_message_resilient`): retries Timeout/Network/429 up to max_retries internally. This internal retry is within a single attempt and does not cross attempt boundaries. Design preserves this: internal retry stays; cross-attempt retry requires new claim.

## 4. UNKNOWN recovery (explicit, operator-driven)

### Evidence required to move UNKNOWN → SENT
- Telegram message ID verified (via `getChat`/message lookup if possible, or operator confirmation).
- Screenshot/log of successful delivery.
- Operator identity, timestamp, reason recorded.

### Evidence required to move UNKNOWN → FAILED
- Confirmed non-delivery (e.g., chat not found, message deleted).
- Operator identity, timestamp, reason.

### Schema fields for recovery
- `unknown_reason TEXT`
- `unknown_set_at TIMESTAMPTZ`
- `unknown_set_by TEXT` (operator id or worker)
- Recovery audit row in `telegram_delivery_attempts` with outcome='recovered_to_sent' or 'recovered_to_failed'.

### Rules
- No auto-retry of `unknown`.
- Creating a new delivery with a new key is NOT the default recovery path.
- `unresolved` status preserved until explicit action.

## 5. Attempt history (append-only, immutable)

### Technical guarantees
- `telegram_delivery_attempts` is append-only: no UPDATE or DELETE allowed (enforce via DB role/permissions or trigger).
- `attempt_number` UNIQUE per delivery: `UNIQUE (delivery_id, attempt_number)`.
- `ON DELETE CASCADE` removed: FK uses `ON DELETE RESTRICT` to preserve audit trail. Deletion of delivery blocked if attempts exist. Archival via separate process if needed.
- Worker fencing: attempt insert requires valid lease (token+generation). Stale worker's attempt insert fails (FK/lease check).

### Attempt record
- `outcome`: sent, failed, unknown, lost_claim, recovered_to_sent, recovered_to_failed
- `started_at`, `finished_at` timestamps.
- `error_message` for failures.

## 6. Part manifest

### Manifest definition
- `part_index` (0-based), `destination`, `chunk_text` (or reference), `chunk_hash`.
- `manifest_version` column on delivery (int, starts 1).
- `manifest_fingerprint = sha256(canonical_json(sorted parts))`.

### Rules
- Manifest frozen at claim time. No parts added/removed/reordered after claim.
- `payload_fingerprint` on delivery = sha256 of full payload (text). `manifest_fingerprint` = sha256 of part list.
- If payload or manifest changes for same delivery_key → Conflict (hard error, no silent overwrite).
- Delivery reaches `sent` only when ALL parts status = `sent`.

### Condition for SENT
- `COUNT(parts WHERE status != 'sent') = 0` AND `COUNT(parts) > 0` AND `COUNT(parts) == expected_part_count`.

## 7. Backfill

### Sources
- `DailyReport.telegram_message_ids` (publisher.py:255-260, 290-293): list of message IDs per chunk for channel delivery.
- `BulletinSlot.message_ids` (daily_report.py:1344-1350, 1452-1456): message IDs per slot.
- `TelegraphReport.telegram_message_id` (models.py:178): single message ID.

### Mapping
- DailyReport: one delivery per (date, channel) + one per (date, admin). Parts = message IDs in order (part_index = position).
- BulletinSlot: one delivery per (date, hour, channel) + one per (date, hour, admin). Parts = message IDs.
- TelegraphReport: one delivery per (date, hour, admin). Single part.

### Verification requirements
- Destination must be proven: channel_chat_id from settings or report metadata. If ambiguous, mark as `unknown` not `sent`.
- Message ID alone without proven destination → `unknown` (not `sent`).
- Backfill must be idempotent: running twice yields same rows (upsert on delivery_key).

### Ambiguous data handling
- If message_ids list is empty but status='sent' → create delivery with status='unknown' (no proof).
- If destination cannot be determined → `unknown`.

## 8. Migration and rollback

### Constraints
- `telegram_deliveries.delivery_key` UNIQUE.
- `telegram_delivery_parts (delivery_id, destination, part_index)` UNIQUE.
- `telegram_delivery_attempts (delivery_id, attempt_number)` UNIQUE.
- FK: parts.delivery_id → deliveries.id (ON DELETE RESTRICT).
- FK: attempts.delivery_id → deliveries.id (ON DELETE RESTRICT).

### Indexes
- `idx_td_status_lease` on (status, lease_expires_at)
- `idx_td_type_created` on (delivery_type, created_at)
- `idx_tdp_delivery` on (delivery_id)
- `idx_tda_delivery` on (delivery_id, attempt_number)

### Rollback policy
- Rollback = drop new tables IF no real audit data exists (check attempt count > 0).
- If real data exists → rollback blocked; require data export first.
- Old columns (DailyReport.telegram_message_ids, etc.) remain untouched during migration. Deprecation is separate later phase.

### Check constraints
- `chk_delivery_status`: status IN (pending, sending, sent, failed, unknown)
- `chk_part_status`: status IN (pending, sending, sent, failed, unknown)
- `chk_delivery_type`: delivery_type IN (immediate, daily_report, slot_notification, slot_admin, daily_card, flag_alert)

## 9. Concurrency and crash matrix

| # | Scenario | Delivery final | Parts final | Attempts |
|---|---|---|---|---|
| 1 | Two workers claim same key concurrently | One wins (sending), other sees in_flight/claimed | Winner creates parts | Winner: attempt #1; Loser: no attempt |
| 2 | Lease expires, worker A still running | A's finalization blocked (token/generation stale) | No change by A | A: lost_claim |
| 3 | Worker B claims after A expiry | B sets sending, gen+1 | B may create new parts or reuse | B: attempt #N+1 |
| 4 | Crash before send | sending → (expiry) → unknown | pending | attempt with outcome=unknown |
| 5 | Crash after send, before commit | sending → (expiry) → unknown | sending (message_id may be lost) | attempt unknown |
| 6 | Crash after commit (status=sent) | sent (terminal) | sent | attempt sent |
| 7 | Partial delivery (2 of 3 chunks sent, crash) | unknown | 2 sent, 1 pending/unknown | attempt unknown |
| 8 | UNKNOWN recovery by operator → SENT | sent | sent (after verification) | recovered_to_sent |
| 9 | UNKNOWN recovery → FAILED | failed | failed | recovered_to_failed |
| 10 | DB clock failure during claim | pending (no claim) | none | none (raise) |

## 10. Unresolved decisions

1. `flag_alert` (best-effort, swallowed): in Outbox or fire-and-forget? Recommendation: fire-and-forget.
2. `publish_admin_report` (no persistence): in Outbox or best-effort? Recommendation: include in Outbox.
3. Immediate publish per-article rows: storage growth. Consider TTL for sent deliveries older than N days.
4. Old columns deprecation timing: decide after Phase B-7.
5. `daily_card` uses `bot.send_photo` directly (no retry). Should use retry equivalent? Recommendation: yes, add photo retry wrapper.

## 11. HEAD and evidence

- Branch: `phase-a-atomic-article-claim`
- HEAD: `797cd2f023c70bd8373bb69073af4c8799c1a1fa`
- Evidence file/line refs verified against code on this HEAD.

---

*Read-only design. No files modified except this report.*

|  |  |
| --- | --- |
|  |  |
|  |  |
