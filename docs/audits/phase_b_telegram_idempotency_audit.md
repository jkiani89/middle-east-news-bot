# Phase B — Telegram Delivery Idempotency: Read-Only Architecture Audit

Date: 2026-12-21  
Branch: `phase-a-atomic-article-claim`  
HEAD: `22d4f8d94133ddcfd9d677be1a24d6a985677361`  
Scope: read-only. No files, code, migrations, settings, DB or data changed. No commit/push/PR/merge/deploy. Phase A, PR #42, PR #43 and main untouched.

## 1. Delivery-path inventory

### 1.1 Immediate Article publication
- Entry point: `app/processors/pipeline.py` → `_publish_immediate_safely` (line ~410) → `publish_immediate_analysis` (publisher.py:754)
- Caller: `process_collected_articles` in pipeline.py (inside the per-article loop, after analysis/finalization)
- Publisher: `publish_immediate_analysis` (single destination: channel or admin chat depending on `admin_only`)
- Retry: `send_telegram_message_resilient` (publisher.py:158), max_retries=3, backoff on TimeoutError/TelegramNetworkError/TelegramRetryAfter
- Transaction boundary: article DB writes are committed before publish (Claim finalization). Publish is outside the DB transaction.
- Existing message ID persistence: none (immediate analysis is not persisted as a message ID anywhere)
- Existing duplicate guards: none for immediate publish (each article triggers one publish; no dedup key)
- Multi-chunk/multi-dest: multi-chunk (split_text), single destination per call

### 1.2 Daily Report (scheduled)
- Entry point: `app/scheduler/jobs.py` → `daily_report_job` (line ~700) → `publish_report` (publisher.py:204) with session
- Caller: scheduler
- Publisher: `publish_report` (channel + admin summary)
- Retry: `send_telegram_message_resilient`
- Transaction boundary: DB report persisted; publish commits message IDs to DailyReport.telegram_message_ids during chunks
- Existing message ID persistence: `DailyReport.telegram_message_ids` (JSONB list)
- Existing duplicate guards: partial-resume by comparing existing_ids count vs chunks count
- Multi-chunk/multi-dest: yes (channel chunks + admin summary)

### 1.3 Scheduled Bulletin Slots (12-hour)
- Entry point: `app/scheduler/jobs.py` → `publish_slot_briefing` (line 381) → `publish_report` (persist=False) + `publish_admin_report`
- Caller: scheduler / cron
- Publisher: `publish_report` (channel notification) + `publish_admin_report` (admin full report)
- Retry: `send_telegram_message_resilient`
- Transaction boundary: Telegraph pages first, then Telegram; slot claim/release via bulletin_slots table
- Existing message ID persistence: `bulletin_slots.message_ids` (JSONB), `TelegraphReport.telegram_message_id` (single int)
- Existing duplicate guards: slot status (published/in_flight/claimed), `claim_slot` with timeout; `record_telegram_status`
- Multi-chunk/multi-dest: channel notification (1 message) + admin report (multi-chunk)

### 1.4 Admin notifications
- Entry point: `publish_admin_report` (publisher.py:402)
- Caller: `publish_slot_briefing` (jobs.py), and potentially others
- Publisher: `publish_admin_report` (admin chat only, multi-chunk)
- Retry: `send_telegram_message_resilient`
- Transaction boundary: none (no DB persistence of message IDs for admin report)
- Existing message ID persistence: none
- Existing duplicate guards: none
- Multi-chunk/multi-dest: multi-chunk, single destination

### 1.5 Daily Card (07:00)
- Entry point: `app/scheduler/jobs.py` → `daily_card_job` (line ~770) → `publish_daily_card_photo` (publisher.py:458)
- Caller: scheduler
- Publisher: `publish_daily_card_photo` (photo send to admin/channel based on target mode)
- Retry: none (direct `bot.send_photo`, no retry wrapper)
- Transaction boundary: none (no DB persistence)
- Existing message ID persistence: none
- Existing duplicate guards: none
- Multi-chunk/multi-dest: multi-destination (admin + channel), single photo each

### 1.6 Alert/flag notifications
- Entry point: `app/processors/pipeline.py` line 2098 → `publish_flag_alert` (publisher.py:960)
- Caller: `process_collected_articles` (end of batch)
- Publisher: `publish_flag_alert` (admin chat, multi-chunk)
- Retry: `send_telegram_message_resilient`
- Transaction boundary: none
- Existing message ID persistence: none
- Existing duplicate guards: none (swallows exceptions; best-effort)
- Multi-chunk/multi-dest: multi-chunk, single destination

### 1.7 Manual/direct publishing paths
- `scripts/dev_only/send_daily_card.py` → `publish_daily_card_photo`
- `scripts/dev_only/send_test_alert.py` → `publish_flag_alert`
- CLI dry-run: `app/telegram/publisher.py` `_run_cli_dry_run` → `publish_report(dry_run=True)`

## 2. Retry semantics and failure classification

`send_telegram_message_resilient` (publisher.py:158):
- Retries on `TelegramRetryAfter` (FloodWait): waits `retry_after`, up to max_retries
- Retries on `TimeoutError`, `TelegramNetworkError`: exponential backoff, up to max_retries
- `TelegramAPIError` (permanent): raises immediately, no retry
- Other exceptions: not caught → propagate

Failure classification:
| Failure type | Classification | Safe to retry? |
|---|---|---|
| TimeoutError / TelegramNetworkError before response | Definite pre-send or lost-response | Retryable (current behavior) |
| TelegramRetryAfter (429) | Telegram rejection with retry hint | Retryable (current behavior) |
| TelegramAPIError (4xx permanent) | Definite Telegram rejection | Not retryable (current behavior) |
| Process crash during request | Unknown outcome | NOT safe to auto-retry without idempotency key |
| Connection reset / lost response | Unknown outcome | NOT safe to auto-retry without idempotency key |
| Successful response received | Success | N/A |

Critical gap: `send_telegram_message_resilient` cannot distinguish "request never reached Telegram" from "request reached Telegram but response was lost". Both surface as TimeoutError/TelegramNetworkError. Retrying in the second case causes duplicate delivery.

## 3. Outbox design evaluation

### Proposed approach: per-path durable delivery records

A single generic Outbox table for all paths is possible but has different logical units:
- Daily Report: one logical delivery per (report_date, destination). Multi-chunk.
- Bulletin Slot: one notification per (report_date, slot_hour). Multi-chunk (admin).
- Immediate analysis: one per article (or per event). Single message (multi-chunk if long).
- Daily card: one per (date, destination).
- Flag alert: one per run (best-effort, admin only).
- Admin report: part of slot briefing (separate destination).

### Proposed Outbox schema (conceptual)

Table: `telegram_deliveries`
- `id` (PK)
- `delivery_key` (unique) — logical unit of delivery, e.g. `immediate:{article_id}`, `daily_report:{date}:{dest}`, `slot:{date}:{hour}:channel`, `slot:{date}:{hour}:admin`, `daily_card:{date}:{dest}`, `flag_alert:{run_id}`
- `delivery_type` (enum: immediate, daily_report, slot_notification, slot_admin, daily_card, flag_alert)
- `destination` (chat_id)
- `status` (enum: pending, sending, sent, failed, unknown)
- `payload_fingerprint` (hash of text/chunks)
- `telegram_message_ids` (JSONB list)
- `attempt_count`
- `last_attempt_at`
- `lease_token`, `lease_generation`, `worker_id`, `lease_expires_at` (fencing, like Article claim)
- `created_at`, `updated_at`
- `error_message`

### State machine
```
PENDING → SENDING → SENT (terminal)
PENDING → SENDING → FAILED (retryable, → PENDING on next attempt by new claim)
PENDING → SENDING → UNKNOWN (timeout/crash; stays UNKNOWN until manual or verified recovery)
```

Key rules:
- SENDING expired does NOT mean "not sent". It becomes UNKNOWN, not PENDING.
- UNKNOWN is never auto-reverted to PENDING.
- Stale worker cannot overwrite (fencing token + generation).
- Recovery of expired SENDING: mark as UNKNOWN, do not auto-retry. Require manual verification or a safe re-send check (e.g., check if message exists via getUpdates — not reliable).

### Fencing and concurrency
- Reuse Article claim pattern: `FOR UPDATE SKIP LOCKED`, generation counter, lease with DB clock.
- `claim_delivery(session, delivery_key, worker_id, lease_seconds)` → atomic.
- `renew_delivery_claim`, `verify_and_lock_delivery` mirror Article claim.

### Multi-chunk and multi-destination
- Each chunk could be a separate delivery row, or one row with a chunks array. Recommendation: one row per logical delivery with `telegram_message_ids` list tracking partial progress (like current DailyReport pattern). For true idempotency across chunks, each chunk needs its own delivery key if independent send is required. Recommendation: keep one row per logical delivery, track chunk-level message IDs, resume from last successful chunk.

## 4. Critical correctness requirements (verified against code)

1. DB transaction and Telegram API call are NOT atomic — confirmed (publish commits DB before/after API call in publish_report).
2. UNKNOWN must not auto-revert to PENDING — must be enforced in state machine.
3. Expired SENDING ≠ not sent — must be enforced (currently slot claim releases on failure; this is unsafe for timeout-after-send).
4. Stale worker must not overwrite Outbox — fencing required (currently no fencing on telegram delivery).
5. Unique key must be per logical delivery unit, not Article ID — specified above.
6. Existing Telegram message IDs must be preserved — DailyReport.telegram_message_ids, TelegraphReport.telegram_message_id, bulletin_slots.message_ids already exist.
7. No exactly-once claim without Telegram idempotency key — Telegram Bot API has no client-provided idempotency key; at-most-once cannot be guaranteed; design for at-least-once with duplicate detection.

## 5. Migration and rollout plan (minimal phases)

Phase B-1: Add `telegram_deliveries` table (migration) with unique delivery_key. No code changes to publishers yet.
Phase B-2: Implement Outbox claim/renew/verify helpers (mirror Article claim). Add tests.
Phase B-3: Route one path (recommend: daily report) through Outbox behind a feature flag. Keep old path as fallback.
Phase B-4: Migrate bulletin slot notification path.
Phase B-5: Migrate immediate analysis path.
Phase B-6: Migrate daily card and flag alert.
Phase B-7: Remove old inline publish calls after verification.

Each phase: separate migration, tests, no production deploy without approval.

## 6. PostgreSQL test plan (independent connections)

- Concurrent claim of same delivery_key: only one wins.
- Expired SENDING → stays UNKNOWN, not PENDING.
- Stale worker (wrong token/generation) cannot update status.
- Partial chunk progress preserved across crash.
- Recovery: new worker sees UNKNOWN, does not auto-retry without manual action.
- Message ID persistence survives crash after send.

## 7. Explicit limitations and unresolved decisions

1. Telegram Bot API provides no client idempotency key. True exactly-once is impossible. Design achieves at-most-once-best-effort with UNKNOWN state for unverifiable outcomes.
2. Recovery of UNKNOWN deliveries requires either manual intervention or a heuristic (e.g., check chat history) which is unreliable. Decision needed: auto-retry UNKNOWN after N hours with dedup by message text? Or require human review?
3. Immediate publish has no DB persistence of message IDs currently. Adding Outbox for it means every article gets a delivery row — storage growth. Decision: batch-level or per-article?
4. Admin report (publish_admin_report) has no message ID persistence and no dedup. Should it be in Outbox or remain best-effort?
5. Daily card uses `bot.send_photo` directly (no retry wrapper). Should it use `send_telegram_message_resilient` equivalent for photos?
6. Flag alert is best-effort and swallowed. Should it be in Outbox or remain fire-and-forget?

## 8. Recommended next step

Do NOT implement yet. Present this audit to the user for approval of Phase B-1 (schema only) before any code or migration work.

---

*This audit is read-only. No files were modified except this new report file.*
