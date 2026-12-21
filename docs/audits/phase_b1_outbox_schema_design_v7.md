# Phase B-1 — Telegram Outbox Design V7 (Consolidated)

Status: Consolidated design baseline — ready for independent technical review; NOT implementation authorization
Repository: jkiani89/middle-east-news-bot
Evidence baseline: commit 1d5135ef73c1b7269658dd5d5bf148b5e5933d7f
Parent: docs/audits/phase_b1_outbox_schema_design_v6.md
Scope: Design only. No code, migration, test execution, database, Telegram, production, PR, merge, or deployment changes.

## 0. Final design decision

V7 adopts a function-only database boundary and a conservative delivery protocol.

Runtime roles have no direct DML on Outbox tables. They can call only explicitly granted database functions.

State-changing functions are SECURITY DEFINER, owned by a dedicated NOLOGIN role, use a fixed safe search_path, and validate the authenticated session_user against a worker/operator group role.

One Delivery represents one Telegram destination. A logical publication to two destinations creates two independent Deliveries.

Every Telegram message/chunk is a Part. Each actual application-level Bot API invocation has a Part-Attempt row created and committed before the network call.

The Delivery lease token and generation fence all database writes. They cannot cancel a request already transmitted to Telegram.

If a Part may have been transmitted and its result is not durably recorded, it becomes unknown. unknown is never automatically retried.

Definite Telegram rejection (notably a received 429 response) can be retried under explicit rules. Generic timeout/network/reset outcomes are ambiguous unless transport evidence proves no request was transmitted.

No exactly-once or at-least-once guarantee is claimed. The design prioritizes avoiding blind duplicates; an ambiguous delivery may have reached Telegram or may be missing.

This is the final architectural baseline for Phase B-1, not production-ready SQL. Function bodies, managed-database role provisioning, and transport classification require implementation-stage proof and PostgreSQL integration tests before implementation approval.

## 1. Evidence baseline and current-code consequences

The following source facts were checked at the evidence commit above.

| Source | Observed behavior | Design consequence |
|---|---|---|
| app/telegram/publisher.py:158–198, send_telegram_message_resilient | Retries TimeoutError and TelegramNetworkError; handles TelegramRetryAfter by waiting and retrying; raises other TelegramAPIError. | Outbox-enabled paths must bypass this wrapper. One Part-Attempt maps to one Bot API call. |
| app/telegram/publisher.py:204–380, publish_report | Sends channel chunks; when a session/report is supplied, persists partial IDs. The optional admin summary is sent later and appended to the same sent list before final telegram_message_ids persistence. | DailyReport.telegram_message_ids cannot generally prove channel-only versus admin-only destination. Do not blindly backfill it. |
| app/telegram/publisher.py:402+, publish_admin_report | Sends admin chunks through the resilient wrapper; no independent durable delivery ledger. | Admin report must have its own destination-specific Delivery. |
| app/telegram/publisher.py:458–530, publish_daily_card_photo | Calls send_photo directly; supports admin/channel/both; no Outbox persistence. | Each destination is a separate Delivery; fingerprint includes actual image bytes. |
| app/telegram/publisher.py:754–830, publish_immediate_analysis | Sends chunks through the resilient wrapper; no Outbox persistence. | Outbox path must bypass the wrapper and use Part-level state. |
| app/telegram/publisher.py:960–1040, publish_flag_alert | Sends through the resilient wrapper and catches/swallow errors. | This path is included in the target scope, but needs a stable alert-batch identity before migration. |
| app/database/models.py:129, 151, 183 | DailyReport.telegram_message_ids, BulletinSlot.message_ids, and TelegraphReport.telegram_message_id exist. | These are legacy compatibility fields, not the new Outbox source of truth. |
| app/processors/pipeline.py:431, 2098 | Immediate publish helper currently receives analysis data rather than an explicit durable Article ID. | Implementation must thread a stable Article ID into the Outbox call; do not invent a process/run ID as the logical key. |
| app/scheduler/jobs.py:550, 579, 727, 778 | Slot channel publication and admin report publication are separate calls. | Slot channel and slot admin are independent Deliveries. |
| daily_report.py:1325–1355, 1428–1456 | Slot claim and mark_slot_published evidence. | Channel message IDs are copied into slot/report legacy fields; use only with record-specific proof. |
| Alembic migration alembic/versions/b1c2d3e4f5a6_add_article_processing_claim.py | Its down_revision is a8b9c0d1e2f3. | b1c2d3e4f5a6 is the known Phase A migration revision, not proof of the current Alembic head at a future implementation date. Re-check the actual graph before coding. |

### Mandatory transport rule

An Outbox publisher must not call send_telegram_message_resilient or another retrying wrapper for the same Part. It must use one direct Bot API invocation per Part-Attempt. The pinned aiogram version, HTTP client, proxy, middleware, and infrastructure must be checked for hidden POST retries. If any layer can replay a request after an ambiguous failure, it must be disabled or explicitly accounted for.

## 2. Scope and Delivery identity

### 2.1 One destination per Delivery

A Delivery has exactly one:

- Telegram chat_id;
- normalized message_thread_id ('' when absent);
- delivery type;
- stable logical key;
- immutable payload and ordered Part manifest.

A target=both operation creates two Deliveries with different destination identity. A failure at one destination cannot change the other destination's state.

### 2.2 Stable key contract

The key is deterministic, versioned, and includes the destination identity. It is not a process ID or an ephemeral job-run ID.

| Path | Logical identity |
|---|---|
| Immediate article | Article ID + delivery subtype (public or admin_preview) + destination |
| Daily report public channel | DailyReport ID/report date + destination |
| Daily report operational admin summary | DailyReport ID/report date + admin_summary + destination |
| Scheduled slot channel | BulletinSlot ID (or stable (report_date, slot_hour)) + destination |
| Scheduled slot admin report | BulletinSlot ID + admin_report + destination |
| Daily card | Business date + destination |
| Flag alert | Durable alert-batch identity + destination |
| Standalone admin report | Durable report/job entity ID + destination; if no such ID exists, this path is not eligible for Outbox cutover |

Illustrative format:

- immediate:v1:article:<article_id>:public:<chat_id>:<thread_id>
- immediate:v1:article:<article_id>:admin_preview:<chat_id>:<thread_id>
- daily-report:v1:<daily_report_id>:channel:<chat_id>:<thread_id>
- daily-report:v1:<daily_report_id>:admin-summary:<chat_id>:<thread_id>
- slot:v1:<bulletin_slot_id>:channel:<chat_id>:<thread_id>
- slot:v1:<bulletin_slot_id>:admin-report:<chat_id>:<thread_id>
- daily-card:v1:<business_date>:<chat_id>:<thread_id>
- flag-alert:v1:<alert_batch_key>:<chat_id>:<thread_id>

Same key + same payload/manifest fingerprints returns the existing Delivery and its state. Same key + different fingerprint raises a hard conflict. Never mutate an existing Delivery to replace content.

Flag-alert identity: before migration, the caller must provide a durable batch ID or derive a deterministic alert_batch_key from a canonical sorted set of stable Article IDs and alert reason codes. The choice must be validated against the desired business semantics: an identical set should deduplicate; a genuinely new alert event needs a new stable event identity. Do not use the current JobLog ID unless retries preserve that ID.

## 3. State machine

### 3.1 Delivery

| State | Meaning | Claimable |
|---|---|---|
| pending | Created; no unresolved ambiguous send. | Yes |
| sending | One worker owns a valid lease. | No |
| sent | Every Part is confirmed sent and has a Telegram message ID. Terminal. | No |
| failed | Definite failure; retry policy is explicitly recorded. | Only if retryable=true and retry time has arrived |
| unknown | At least one request may have reached Telegram without a durable confirmed result. | Never automatically |

Required failure metadata: failure_class, retryable, optional retry_after_at, and bounded last_error_code. Error text is diagnostic and never drives retry eligibility.

### 3.2 Part

| State | Meaning |
|---|---|
| pending | Not yet attempted or safely awaiting retry. |
| sending | A Part-Attempt was committed before the Bot API call. |
| sent | Telegram returned success and the message ID was durably recorded. |
| failed | Definite rejection/pre-send failure with explicit retryability. |
| unknown | Request may have been transmitted; no reliable result was durably recorded. |

Invariants:

- sent requires telegram_message_id and sent_at.
- unknown is never automatically reset.
- sent Parts are preserved across retry and never resent.
- Only failed AND retryable Parts are reset to pending on retry.
- Pending Parts that were never started remain pending.
- A permanent failed Part makes the Delivery non-retryable unless a separate operator-approved correction creates a new Delivery.

### 3.3 Attempt and Part-Attempt

Delivery Attempt: running → sent | failed | unknown | lost_lease.

Part-Attempt: started → sent | failed | unknown.

Each Part-Attempt represents one application-level Bot API invocation boundary.

A Part-Attempt row is inserted and committed before the network call.

A crash after that commit but before the call is conservatively indistinguishable from a crash after the call; it becomes unknown.

No Part-Attempt row means the application protocol had not crossed the committed send boundary for that Part.

Attempt/Part-Attempt identity fields never change; terminal rows cannot be updated or deleted. A single transition from nonterminal to terminal is allowed.

## 4. Data model

Use a dedicated outbox schema. The following five tables are the authoritative data model. All foreign keys use ON DELETE RESTRICT; no cascade or automatic TTL is permitted in the initial rollout.

### 4.1 outbox.telegram_deliveries

| Column | Type | Contract |
|---|---|---|
| id | BIGINT GENERATED ALWAYS AS IDENTITY | Primary key |
| delivery_key | TEXT | Not null, unique, immutable |
| delivery_type | TEXT | Not null; allowlist: immediate_public, immediate_admin_preview, daily_report_channel, daily_report_admin_summary, slot_channel, slot_admin_report, daily_card, flag_alert, admin_report |
| destination_chat_id | TEXT | Not null, immutable |
| destination_thread_id | TEXT | Not null, default '', immutable |
| status | TEXT | pending/sending/sent/failed/unknown |
| payload | JSONB | Not null, immutable |
| payload_canonical | BYTEA | Not null; exact canonical bytes hashed by the application |
| payload_fingerprint | TEXT | fp:v1:<64 lowercase hex> |
| manifest_canonical | BYTEA | Not null; exact canonical manifest bytes |
| manifest_fingerprint | TEXT | fp:v1:<64 lowercase hex> |
| manifest_version | INTEGER | Not null, positive |
| expected_part_count | INTEGER | Not null, positive |
| manifest_frozen_at | TIMESTAMPTZ | Null only while being assembled inside create transaction |
| attempt_count | INTEGER | Not null, default 0, nonnegative |
| retryable | BOOLEAN | Not null, default false; true only in failed |
| failure_class | TEXT | Nullable |
| retry_after_at | TIMESTAMPTZ | Nullable |
| last_error_code | TEXT | Nullable |
| lease_token | UUID | Nullable |
| lease_generation | BIGINT | Not null, default 0, nonnegative |
| worker_id | TEXT | Nullable |
| claimed_at | TIMESTAMPTZ | Nullable |
| lease_expires_at | TIMESTAMPTZ | Nullable |
| sent_at | TIMESTAMPTZ | Nullable |
| unknown_reason | TEXT | Nullable |
| unknown_set_at | TIMESTAMPTZ | Nullable |
| created_at, updated_at | TIMESTAMPTZ | Not null, DB clock defaults |

Required constraints:

- UNIQUE(delivery_key).
- Status and delivery-type allowlists.
- expected_part_count > 0, attempt_count >= 0, lease_generation >= 0.
- sending requires non-null token, worker, claimed time, and lease expiry.
- sent requires sent_at, no active lease, and retryable=false.
- unknown requires reason/time and retryable=false.
- retryable=true is allowed only when status='failed'.
- Fingerprints must match the versioned format.
- Structural identity/payload fields are immutable after insertion; manifest is frozen before the create transaction commits.

Indexes:

- (status, retry_after_at, created_at) for eligible work;
- (status, lease_expires_at) for expired lease scans;
- (destination_chat_id, destination_thread_id, created_at) for operational lookup.

### 4.2 outbox.telegram_delivery_parts

| Column | Type | Contract |
|---|---|---|
| id | BIGINT GENERATED ALWAYS AS IDENTITY | Primary key |
| delivery_id | BIGINT | Not null, FK to Delivery, RESTRICT |
| part_index | INTEGER | Not null, nonnegative |
| part_kind | TEXT | text or photo |
| destination_chat_id | TEXT | Not null, must equal parent |
| destination_thread_id | TEXT | Not null, default '', must equal parent |
| chunk_text | TEXT | Required for text parts |
| caption | TEXT | Optional photo caption |
| parse_mode | TEXT | Nullable |
| send_options | JSONB | Not null, default {} |
| image_bytes | BYTEA | Required for photo in the initial design; immutable bytes used for resend |
| image_sha256 | TEXT | Required for photo; hash of actual image_bytes |
| chunk_hash | TEXT | Versioned hash of exact serialized part payload |
| status | TEXT | pending/sending/sent/failed/unknown |
| telegram_message_id | BIGINT | Required for sent |
| sent_at | TIMESTAMPTZ | Required for sent |
| retryable | BOOLEAN | Explicit per-Part retryability |
| failure_class, last_error_code | TEXT | Nullable |
| retry_after_at | TIMESTAMPTZ | Nullable; per-Part retry eligibility |
| created_at, updated_at | TIMESTAMPTZ | DB clock |

Constraints:

- UNIQUE(delivery_id, part_index).
- UNIQUE(id, delivery_id) to support composite ownership FKs.
- Text/photo content checks: text Parts have chunk_text and no image bytes; photo Parts have non-empty image_bytes and image_sha256. The initial design stores image bytes in PostgreSQL so a retry never depends on regenerating a potentially different image or an ephemeral file. Storage/WAL impact must be measured before rollout.
- sent requires message ID/time; unknown cannot be retryable.
- Destination equality is enforced on INSERT and UPDATE by a trigger and rechecked by finalization.
- After manifest freeze, all structural fields (delivery_id, index, destination, kind, text, caption, parse mode, options, image bytes, image hash, chunk hash) are immutable. Operational state fields can change only through fenced functions.

### 4.3 outbox.telegram_delivery_attempts

| Column | Type | Contract |
|---|---|---|
| id | BIGINT GENERATED ALWAYS AS IDENTITY | Primary key |
| delivery_id | BIGINT | Not null, FK to Delivery |
| attempt_number | INTEGER | Not null, positive |
| worker_id | TEXT | Not null |
| lease_token | UUID | Not null |
| lease_generation | BIGINT | Not null |
| outcome | TEXT | running/sent/failed/unknown/lost_lease |
| failure_class, last_error_code | TEXT | Nullable |
| started_at | TIMESTAMPTZ | Not null |
| finished_at | TIMESTAMPTZ | Null while running; required when terminal |

Constraints:

- UNIQUE(delivery_id, attempt_number).
- UNIQUE(id, delivery_id) for composite FK.
- CHECK for outcome and running/finished timestamp consistency.
- Identity columns immutable. Only running → terminal once; terminal rows are immutable.
- No DELETE.

### 4.4 outbox.telegram_delivery_part_attempts

| Column | Type | Contract |
|---|---|---|
| id | BIGINT GENERATED ALWAYS AS IDENTITY | Primary key |
| delivery_id | BIGINT | Not null |
| attempt_id | BIGINT | Not null |
| part_id | BIGINT | Not null |
| outcome | TEXT | started/sent/failed/unknown |
| telegram_message_id | BIGINT | Required for sent |
| failure_class, error_code | TEXT | Nullable |
| retry_after_at | TIMESTAMPTZ | Nullable; captures Telegram 429 retry_after evidence |
| started_at | TIMESTAMPTZ | Not null |
| finished_at | TIMESTAMPTZ | Null while started; required when terminal |

Required constraints:

- UNIQUE(attempt_id, part_id).
- Composite FK (attempt_id, delivery_id) → Attempt (id, delivery_id).
- Composite FK (part_id, delivery_id) → Part (id, delivery_id).
- These composite FKs prevent linking an Attempt from one Delivery to a Part from another.
- A row may transition only once from started to a terminal outcome; identity and terminal rows are immutable.
- No DELETE.
- Only Parts for which start_part_attempt committed have a Part-Attempt row. Parts never started in an Attempt remain represented by their Part state and absence of an Attempt-Part row; this is not treated as an ambiguous send.

### 4.5 outbox.telegram_delivery_recoveries

| Column | Type | Contract |
|---|---|---|
| id | BIGINT GENERATED ALWAYS AS IDENTITY | Primary key |
| recovery_request_key | UUID | Not null, unique; idempotency key for operator retries |
| delivery_id | BIGINT | Not null, FK to Delivery |
| part_id | BIGINT | Nullable only for delivery-level administrative action; otherwise composite FK to Part (id, delivery_id) |
| operator_db_role | TEXT | Derived from session_user; never caller supplied |
| action | TEXT | confirm_part_sent/confirm_part_not_sent/authorize_manual_resend |
| reason | TEXT | Not null, nonblank |
| evidence_ref | TEXT | Required for confirmation actions |
| evidence_sha256 | TEXT | Optional/required according to evidence type |
| previous_status, new_status | TEXT | Recorded transition |
| duplicate_risk_ack | BOOLEAN | Required true for manual resend |
| replacement_delivery_id | BIGINT | Required for manual resend; FK RESTRICT |
| created_at | TIMESTAMPTZ | DB clock |

Recovery rows are append-only. Runtime roles have no direct DML. Recovery insertion and the corresponding state change happen in one database transaction.

## 5. Roles, privileges, and SECURITY DEFINER

### 5.1 Roles

- outbox_owner NOLOGIN: owns schema, tables, triggers, and state-changing functions.
- outbox_worker NOLOGIN: group role for application logins.
- outbox_operator NOLOGIN: group role for authorized operator logins.
- A migration/deployment role is separate from runtime roles. Its actual permissions must be established from the managed PostgreSQL provider and current deployment process.

Do not assume the provider permits runtime creation of roles or role membership changes. If roles must be pre-provisioned by an administrator, the migration must fail closed with a clear prerequisite rather than silently weaken the privilege model.

### 5.2 Runtime privileges

Revoke all schema/table/sequence/function privileges from PUBLIC. Also set default privileges for outbox_owner so future functions do not regain PUBLIC EXECUTE by PostgreSQL's default; every new function must receive an explicit role grant.

Worker:

- USAGE on outbox;
- EXECUTE only on worker functions listed in §6;
- no direct SELECT, INSERT, UPDATE, DELETE, TRUNCATE, sequence access, schema CREATE, ownership, CREATEROLE, or BYPASSRLS;
- status/claim results are returned by functions; operational reads use explicitly granted redacted views or read-only functions.

Operator:

- USAGE on outbox;
- EXECUTE only on recover_delivery and approved read-only functions/views;
- no direct table DML and no direct Recovery INSERT.

outbox_owner:

- NOLOGIN;
- owns all Outbox objects;
- is never granted to runtime logins;
- runtime logins cannot SET ROLE outbox_owner.

### 5.3 Function security contract

Every state-changing function:

- is SECURITY DEFINER;
- is owned by outbox_owner;
- declares SET search_path = pg_catalog, outbox, pg_temp with pg_temp explicitly last;
- schema-qualifies all table/function references;
- has EXECUTE revoked from PUBLIC;
- checks pg_has_role(session_user, 'outbox_worker', 'member') or the operator equivalent;
- validates all identifiers, sizes, durations, enum values, and fingerprints;
- never trusts a caller-supplied operator name;
- does not use a caller-settable GUC as an authorization boundary.

SECURITY DEFINER changes current_user; therefore the authenticated login must be checked using session_user. The role membership graph, default privileges, schema ownership, and function ownership must be inspected during implementation review. A database superuser can bypass these controls; the application login must never be a superuser.

No GUC bypass: V7 removes the V6 app.allow_finalize design. Direct status updates are blocked by lack of table privileges, not by a caller-controlled setting. The finalization function is the only runtime path that can set Delivery/Part to sent.

## 6. Function API and exact transaction protocol

### 6.0 Proposed function signatures

The implementation should use these stable logical signatures (minor type/name changes require a documented review):

- create_delivery(p_delivery_key text, p_delivery_type text, p_destination_chat_id text, p_destination_thread_id text, p_payload jsonb, p_payload_canonical bytea, p_payload_fingerprint text, p_manifest_version integer, p_manifest jsonb, p_manifest_canonical bytea, p_manifest_fingerprint text) RETURNS TABLE(delivery_id bigint, current_status text, created boolean);
- claim_delivery(p_delivery_id bigint, p_worker_instance_id uuid, p_lease_seconds integer) RETURNS TABLE(delivery_id bigint, attempt_id bigint, lease_token uuid, lease_generation bigint, lease_expires_at timestamptz, parts jsonb);
- start_part_attempt(p_delivery_id bigint, p_lease_token uuid, p_lease_generation bigint, p_attempt_id bigint, p_part_id bigint, p_lease_seconds integer) RETURNS TABLE(part_attempt_id bigint, lease_expires_at timestamptz);
- record_part_result(p_delivery_id bigint, p_lease_token uuid, p_lease_generation bigint, p_attempt_id bigint, p_part_id bigint, p_outcome text, p_telegram_message_id bigint, p_failure_class text, p_retryable boolean, p_error_code text) RETURNS TABLE(delivery_status text, part_status text, already_recorded boolean);
- finalize_delivery(p_delivery_id bigint, p_lease_token uuid, p_lease_generation bigint, p_attempt_id bigint) RETURNS TABLE(finalized boolean, delivery_status text);
- mark_expired_delivery_unknown(p_batch_limit integer) RETURNS TABLE(processed_count integer, unknown_count integer, safely_released_count integer);
- recover_delivery(p_recovery_request_key uuid, p_delivery_id bigint, p_part_id bigint, p_action text, p_reason text, p_evidence_ref text, p_evidence_sha256 text, p_telegram_message_id bigint, p_retryable boolean, p_duplicate_risk_ack boolean) RETURNS TABLE(recovery_id bigint, replacement_delivery_id bigint, delivery_status text, part_status text);

worker_instance_id is diagnostic identity only. It is not an authorization credential. Fencing is exclusively the DB-issued token plus generation. The authenticated database login is derived from session_user.

PostgreSQL functions do not independently COMMIT. Each function runs inside the caller's transaction. The application must open a short transaction, call one function, commit, and only then perform any network I/O.

Canonical lock order for all mutating functions:

1. Delivery row FOR UPDATE;
2. relevant Part rows in ascending part_index FOR UPDATE;
3. Delivery Attempt row FOR UPDATE;
4. relevant Part-Attempt rows in ascending Part order.

Never lock a Part or Attempt before its Delivery. For batch expiry scanning, select candidate Delivery IDs with FOR UPDATE SKIP LOCKED, then process each Delivery in the same canonical order.

### 6.1 create_delivery

Caller: worker. Transaction: one short transaction; no network call.

Inputs: stable delivery key and type; destination chat/thread; payload JSON and canonical payload bytes/fingerprint; ordered Part manifest and canonical manifest bytes/fingerprint; fingerprint/manifest version; for photo Parts, the input manifest carries base64-encoded image bytes for insertion into image_bytes; the canonical manifest hashes the image content via image_sha256, not via filename.

Contract:

- Validate key, destination, non-empty manifest, contiguous Part indices 0..n-1, expected count, destination consistency, Part-kind requirements, fingerprint syntax, and size limits.
- Insert Delivery as pending only.
- Insert all Parts as pending only.
- Freeze manifest before commit.
- Same key + same fingerprints returns existing Delivery and state without mutation.
- Same key + different fingerprints raises DeliveryConflict.
- The caller cannot supply status, lease, Attempt, message ID, or recovery fields.
- Any failure rolls back Delivery and all Parts.

### 6.2 claim_delivery

Caller: worker. Transaction: short; commit before any send.

Inputs: Delivery ID, worker ID, bounded positive lease seconds.

Contract:

- Lock Delivery, then Parts in canonical order.
- Claim only pending, or failed where retryable=true and retry time has arrived. Delivery retry_after_at is the maximum retry time among its retryable failed Parts; each Part also retains its own retry time.
- Never claim sending, sent, or unknown. An expired sending row must first be reconciled by §6.6.
- Reject if any Part is unknown or any failed Part is non-retryable.
- On retry, preserve every sent Part. Reset only failed AND retryable Parts to pending; already pending Parts remain pending. Clear the reset Part's retry_after_at; preserve its previous Part-Attempt history.
- Increment lease generation and attempt count; issue a fresh UUID token; set worker/claim/expiry using clock_timestamp().
- Insert one running Delivery Attempt.
- Return token, generation, Attempt ID, lease expiry, and ordered Parts that need sending.
- A concurrent claimant receives no claim. Repeated calls do not extend an existing lease.

### 6.3 start_part_attempt

Caller: current worker. Transaction: short; commit before Bot API call.

Inputs: Delivery ID, token, generation, Attempt ID, Part ID, lease duration.

Contract:

- Lock Delivery → Parts → Attempt.
- Verify status sending, exact token/generation/worker, lease not expired, Attempt ownership, Part ownership, and Part status pending.
- Enforce sequential sending: no other Part in this Delivery may be sending or have an unresolved started Part-Attempt; the selected Part must be the lowest-index Part not already sent. Parallel Part sends within one Delivery are prohibited in the initial protocol.
- Extend the lease from DB clock for this one Part request. This is the only renewal mechanism in the initial design; there is no heartbeat during network I/O.
- Insert Part-Attempt with outcome started; update Part to sending.
- Commit. Only after commit may the caller invoke exactly one Bot API request for this Part.
- If the process crashes after this commit, the Part becomes unknown on expiry—even if the crash happened immediately before the HTTP call. This is deliberately conservative.

### 6.4 record_part_result

Caller: current worker. Transaction: short, after the one Bot API call.

Inputs: Delivery ID, token, generation, Attempt ID, Part ID, classified outcome, message ID or error metadata.

Contract:

- Lock Delivery → Part → Attempt → Part-Attempt.
- First detect an exact already-committed identical result for this Part-Attempt and return it read-only (already_recorded=true). A conflicting replay is rejected. This permits a caller that lost the function response to learn the committed result without mutating state.
- Otherwise verify current token/generation, lease still valid, Attempt ownership, Part status sending, and Part-Attempt status started.
- sent: require a valid Telegram message ID; atomically set Part sent, store ID/time, and close Part-Attempt sent.
- Definite failure: set Part failed, record failure class/retryability, close Part-Attempt failed; set Delivery failed and Attempt failed, clear lease. Delivery retryable is true only when every failed Part is retryable and no Part is unknown/permanently failed. Delivery retry_after_at is the maximum of the retryable failed Parts' retry times. Unstarted Parts remain pending.
- Ambiguous outcome: set Part unknown, Delivery unknown, Attempt unknown, close Part-Attempt unknown, clear lease; stop processing this Delivery.
- If the recorded success makes every Part sent, the same transaction may finalize Delivery and Attempt as sent; otherwise finalize_delivery performs the final check.
- A stale worker gets LeaseLost and cannot write a result. A repeated identical result returns the already persisted result; a conflicting result is rejected.

### 6.5 finalize_delivery

Caller: current worker or trusted internal recovery path. Transaction: short.

Contract:

- Lock Delivery → all Parts ordered → Attempt.
- Verify token/generation and lease if called by worker; an internal expiry-reconciliation path may finalize without a live worker only when all Part results are already durably sent.
- Verify frozen manifest, expected count, exact contiguous indices, destination equality, payload/manifest version, and stored fingerprint equality.
- Verify every Part is sent with a non-null message ID and no Part-Attempt remains started. Each Part's current message ID must be supported either by a Part-Attempt sent row carrying that same ID or by an append-only confirm_part_sent Recovery carrying that ID. Historical failed/unknown Part-Attempts from earlier attempts remain immutable and do not invalidate a later confirmed success.
- Set Delivery and Attempt sent, timestamp, clear lease, and commit atomically.
- Any pending/sending/failed/unknown Part fails closed.
- A repeated call after sent is read-only and returns already-finalized only if invariants still hold.

The database can validate stored structure/count/state and compare stored fingerprint values. Unless a verified database hashing extension and canonicalization implementation are adopted, it cannot independently prove that the supplied SHA-256 corresponds to the stored canonical bytes. That limitation is explicit in §7.

### 6.6 mark_expired_delivery_unknown

Caller: worker recovery loop or dedicated scheduler. Transaction: short bounded batch.

For each expired sending Delivery:

- Lock Delivery → Parts → Attempt → Part-Attempts.
- If any Part-Attempt remains started, that Part may have been transmitted. Mark that Part and Delivery unknown, close unresolved Part-Attempts and Attempt as unknown, clear lease. No automatic retry.
- If there is no unresolved started Part-Attempt, the protocol proves no request is currently ambiguous:
  - if all Parts are already sent, finalize Delivery and current Attempt as sent;
  - if any permanent failure exists, set Delivery failed, non-retryable;
  - if retryable failed Parts exist, set Delivery failed, retryable only if every failed Part is retryable;
  - otherwise return Delivery to pending so unstarted Parts can safely be claimed.
- If Part/Part-Attempt state is internally inconsistent (for example a Part is sending without a matching started Part-Attempt), fail closed to unknown and require reconciliation.
- Close the expired Attempt as lost_lease when safely returning to pending or failed; when all Parts are already sent, close it as sent; when ambiguity/inconsistency is found, close it as unknown.
- Never infer that a request was not sent merely from a missing response; a committed started Part-Attempt is the ambiguity boundary.

This distinction avoids marking a Delivery unknown when a worker crashed after claiming but before crossing the committed Part send boundary, while preserving conservative handling after that boundary.

### 6.7 recover_delivery

Caller: operator only. Transaction: one atomic DB transaction; no Telegram send inside the function.

Inputs include a unique recovery_request_key, Delivery ID, Part ID, action, reason, evidence reference/hash, and action-specific fields. The operator identity is derived from session_user.

Supported actions:

- confirm_part_sent: requires a Telegram message ID and evidence reference. Only an unknown Part can be reconciled. The function sets that Part sent; if every Part is now sent, Delivery becomes sent; otherwise it remains unknown while any unknown Part remains.
- confirm_part_not_sent: requires evidence that the request was not accepted/transmitted. The Part becomes failed; p_retryable is accepted only when the evidence and failure class prove a safe retry. Otherwise it is non-retryable. Once no unknown Parts remain, Delivery is recomputed as failed or pending according to remaining Part states. No automatic retry occurs until the normal claim rules allow it.
- authorize_manual_resend: requires duplicate_risk_ack=true. It creates a new one-Part Delivery containing only the selected unknown Part, with a new unique key derived from the original Delivery/Part and the stable recovery_request_key. The original Delivery/Part remains unknown; it is not reset. The Recovery row references the replacement Delivery. This action may create a duplicate if Telegram accepted the original request.

Idempotency:

- recovery_request_key is unique.
- Repeating the same operator request returns the prior Recovery/replacement Delivery.
- Reusing the same key with different action/evidence is a hard conflict.

No operator can insert Recovery rows directly. Recovery insert and state change/replacement Delivery creation are atomic.

## 7. Fingerprint and manifest integrity

### 7.1 fp:v1 canonicalization

Application canonicalization contract:

- UTF-8 bytes;
- JSON keys sorted lexicographically;
- separators (',', ':');
- ensure_ascii=False;
- reject NaN/Infinity;
- normalize absent optional values versus explicit null consistently;
- integer Part indices;
- normalized destination identifiers;
- deterministic ordering by Part index.

payload_fingerprint hashes the exact canonical payload bytes. chunk_hash hashes the exact per-Part serialized request payload. image_sha256 hashes actual image bytes, not filename or metadata. manifest_fingerprint hashes the ordered manifest including Part index, destination, kind, exact text/caption, parse mode, send options, and image hash. It excludes lease, worker, timestamps, and Telegram message IDs.

### 7.2 Database/Application boundary

Application computes hashes from the exact immutable values it supplies.

create_delivery validates structure, ordering, count, destination, version and hash format, then stores canonical bytes and fingerprints.

create_delivery must parse the canonical byte fields as UTF-8 JSON and compare the parsed structures with the supplied JSON payload/manifest and inserted Parts. For photo Parts, the transport input may carry image_bytes_base64, but canonical manifest bytes contain image_sha256 instead; the function must remove the transport-only base64 field before comparing manifest structure. This checks byte-to-structure consistency but does not prove that the supplied SHA-256 is correct.

PostgreSQL freezes stored canonical bytes and structural Part fields.

finalize_delivery validates the frozen manifest's structure and compares the expected fingerprint with the stored fingerprint.

This is not an independent cryptographic recomputation by PostgreSQL. If database-side SHA-256 verification is required, the implementation must prove the extension is installed, permitted, and byte-identical to application canonicalization, then add real PostgreSQL tests.

A hash detects accidental mismatch; it does not authenticate a caller or prove Telegram delivery.

## 8. Telegram error classification

The Outbox sender bypasses the resilient wrapper and makes one Bot API invocation per Part.

| Observed outcome | Classification | State | Automatic retry |
|---|---|---|---|
| Local validation error before request construction | Definite pre-send | failed | Only after corrected payload/new key or explicit safe retry |
| DNS/connect failure proven before any request bytes could be sent | Definite pre-send | failed | Bounded retry may be allowed |
| Timeout after request may have started | Ambiguous | unknown | No |
| Connection reset after request may have started | Ambiguous | unknown | No |
| Generic TelegramNetworkError without proof of pre-send failure | Ambiguous | unknown | No |
| Received Telegram 429 with retry_after | Definite API rejection | failed, retryable with per-Part retry_after_at and Delivery max retry time | Yes, after delay |
| Received explicit 400/403 rejection | Definite API rejection | failed, usually permanent | No until cause corrected and a controlled new/retry authorization exists |
| 5xx or malformed response | Conservatively ambiguous unless transport proves rejection | unknown | No |
| Crash after start_part_attempt commit, before/after request | Ambiguous boundary | unknown after expiry | No |

Do not treat every TelegramAPIError as permanent or every network exception as retryable. Classification must be checked against the exact pinned client and transport version. When the evidence is insufficient, choose unknown.

## 9. Application protocol

For each Part:

1. Begin DB transaction; call start_part_attempt; commit.
2. Make one direct Bot API call. No retry wrapper or automatic POST replay.
3. On confirmed success, begin transaction; call record_part_result(sent, message_id); commit.
4. On definite rejection, record a classified failed result in a short transaction.
5. On ambiguous result, record unknown; stop this Delivery.
6. When all Parts are confirmed, call finalize_delivery if not already finalized by record_part_result.

Never hold a DB transaction or row lock across Telegram network I/O.

Lease policy:

- Lease is renewed at start_part_attempt, immediately before each Part call.
- No heartbeat is used while the HTTP request is in flight.
- The configured lease must exceed the single-request timeout plus a safety margin.
- If a request exceeds the lease, its result is rejected as stale and expiry reconciliation makes the Part unknown.
- DB clock failure fails closed; no application-clock fallback.

External side-effect limitation:

- DB fencing prevents stale database writes, not an already transmitted HTTP request.
- A stale in-flight request may still be accepted by Telegram.
- The new worker must never resend an expired sending Part with an unresolved Part-Attempt.

## 10. Legacy data and cutover

DailyReport.telegram_message_ids can contain channel chunk IDs and an admin summary ID in its final persisted list. Treat it as ambiguous unless exact destination composition is proven for the individual record. Do not split by count or guess.

BulletinSlot.message_ids may be backfilled only where the exact code path proves destination and chunk ordering for that record. Otherwise retain as legacy evidence and do not infer sent.

TelegraphReport.telegram_message_id must not be mapped to an Outbox Delivery merely because it exists. Confirm its producer, destination, and meaning before any backfill.

Ambiguous legacy records remain untouched. Import as unknown only if a stable logical Delivery and destination are established; otherwise do not create an Outbox row.

During rollout, each publisher path has exactly one active owner: legacy publisher OR Outbox publisher, never both. Use per-path feature gates and a single atomic application-level cutover.

Preserve all legacy message-ID fields during compatibility. No automatic deletion or reinterpretation.

Telegraph page creation is a separate external side effect; Telegram Outbox does not make Telegraph creation exactly-once.

## 11. Concurrency and crash matrix

| Scenario | Required result |
|---|---|
| Two workers claim one pending Delivery | Delivery row lock serializes; one lease only |
| Two workers create same key/same fingerprints | One Delivery; second receives existing state |
| Same key/different fingerprint | Hard conflict; no overwrite |
| Two workers start same Part | One Part-Attempt insert; other fails state/unique check |
| Crash after claim, before any Part-Attempt | Expiry safely returns pending or reconciles already-sent Parts |
| Crash after Part-Attempt commit, before HTTP call | Part becomes unknown conservatively |
| Crash after Telegram accepts, before result commit | Part becomes unknown |
| Lease expires during in-flight request | Stale result rejected; Part/Delivery unknown; no resend |
| Stale worker reports after takeover/recovery | Token/generation mismatch; no DB mutation |
| 429 | Failed/retryable after retry_after; sent Parts preserved |
| Permanent 400/403 | Failed/non-retryable |
| Unknown Part exists | Delivery cannot be automatically claimed |
| Finalize races with result recording | Delivery lock serializes; no partial SENT |
| Recovery races with finalize | Delivery lock serializes; one valid transition |
| Direct Worker INSERT/UPDATE/DELETE | Permission denied |
| Worker sets arbitrary GUC | No privilege/state bypass |
| Worker attempts SET ROLE outbox_owner | Permission denied |
| Worker supplies fake operator identity | No such input; worker role rejected |
| Worker attempts sent INSERT | No direct table INSERT; create function only creates pending |
| Manifest mutation after freeze | Trigger/function rejects |
| DB clock failure | Function errors; no client-clock fallback |
| Attempt/Part-Attempt terminal mutation | Trigger and privilege boundary reject |
| Recovery UPDATE/DELETE | Trigger and privilege boundary reject |
| Recovery call response lost then repeated with same request key | Existing Recovery/replacement returned; no second resend Delivery |

## 12. Migration and deployment gates

No migration is authorized by this design.

Before implementation:

1. Fetch the actual branch HEAD and full Alembic graph. Do not assume the historical b1c2d3e4f5a6 remains head.
2. Confirm managed PostgreSQL/Aiven support for role provisioning, schema ownership, SECURITY DEFINER, function ownership, grants, and pg_has_role.
3. Identify actual runtime login roles and ensure none is superuser, schema owner, or member of outbox_owner.
4. Confirm the deployment executor's CREATEROLE/ownership capabilities. If unavailable, provision roles out-of-band and document the operator prerequisite.
5. Confirm the pinned Telegram client and transport do not automatically replay ambiguous POST requests.
6. Add a dry-run/canary path and per-publisher feature gate. No path may send via both legacy and Outbox publishers.
7. Keep migration additive; do not drop legacy columns.
8. Do not run any Production migration as part of design approval.

Downgrade:

- If any Delivery, Part, Attempt, Part-Attempt, or Recovery exists, downgrade must refuse.
- Never cascade-delete audit history.
- If all tables are empty, removal is allowed only after checking dependencies and role memberships.
- Otherwise use a separately reviewed forward-only rollback plan.

## 13. PostgreSQL integration test plan

Implementation must include real PostgreSQL tests for:

- Worker cannot directly SELECT/INSERT/UPDATE/DELETE/TRUNCATE Outbox tables or use their sequences.
- PUBLIC cannot execute state-changing functions.
- Worker cannot SET ROLE outbox_owner.
- GUC manipulation cannot bypass privileges.
- Worker cannot insert Delivery/Part as sent.
- SECURITY DEFINER owner and safe search_path are correct; temporary-object shadowing is ineffective.
- Same key/same fingerprints returns existing Delivery.
- Same key/different fingerprints conflicts.
- Concurrent claims yield one lease.
- Lease generation increments on valid retry.
- Stale token/generation cannot start or finalize a Part.
- Part-Attempt is committed before the external-call boundary.
- Part-Attempt terminal transition occurs exactly once; terminal rows cannot mutate/delete.
- Composite FKs reject cross-Delivery Attempt/Part association.
- Confirmed sent Part persists message ID.
- Retryable 429 becomes claimable only after retry time.
- Permanent rejection cannot be claimed.
- Timeout/reset after possible transmission becomes unknown.
- Expired sending with unresolved Part-Attempt becomes unknown.
- Expired lease with no started Part-Attempt is safely recoverable.
- Unknown cannot be automatically claimed.
- Sent Parts are preserved when retrying failed Parts.
- Manifest order/count/destination/fingerprint mismatch fails closed.
- Structural manifest mutation after freeze fails.
- Finalization requires every Part sent with a message ID.
- Direct Delivery/Part transition to sent is denied.
- Recovery identity derives from session_user; Worker cannot invoke it.
- Recovery and state transition are atomic.
- Recovery append-only and idempotent request-key behavior hold.
- Recovery/finalize race serializes without inconsistent state.
- DB clock failure fails closed.
- Alembic upgrade/downgrade guard and migration role behavior are tested.
- Each publisher path produces the intended stable key and separate destination Delivery.
- The Outbox path makes one Bot API invocation per Part and bypasses resilient retry wrappers.

No tests are claimed as run by this design.

## 14. V6 issue disposition

| V6 defect | V7 resolution |
|---|---|
| Functions lacked a real SECURITY DEFINER privilege boundary | §5 defines owner, security mode, fixed search_path, session_user membership check, and no direct runtime DML |
| Worker could INSERT a Delivery/Part as sent | §5 revokes direct table DML; §6.1 permits only pending creation |
| Part-Attempt table was not written by functions | §6.3–6.4 define pre-send insert and atomic result recording |
| Part fencing was incomplete | §6 requires Delivery token/generation validation for every Part transition |
| Recovery action mismatch and spoofable operator | §6.7 defines exact actions, session_user identity, request idempotency, and atomic state changes |
| Failed did not distinguish retryable/permanent | §3 and §6.2 require explicit retryability and retry time |
| Expired sending had no executable recovery | §6.6 distinguishes unresolved send boundary from pre-send lease expiry |
| Manifest fingerprint was not validated | §7 defines canonical bytes, frozen structure, and honest DB/Application boundary |
| Attempt/Recovery append-only enforcement incomplete | §4 defines terminal immutability, composite ownership FKs, and no runtime DML |
| Lock order was contradictory | §6 defines one canonical Delivery → Part → Attempt → Part-Attempt order |
| Destination/key ambiguity | §2 defines one destination per Delivery and stable destination-aware keys |
| DailyReport backfill assumption was wrong | §10 treats mixed legacy message IDs as ambiguous |
| Photo fingerprint omitted content bytes | §4.2 and §7 require SHA-256 of actual image bytes |
| Manual resend path was incomplete | §6.7 creates an explicit new one-Part Delivery with duplicate-risk acknowledgement and idempotent recovery request key |

## 15. Remaining gates and honest limitations

These are not reasons to keep redesigning the state machine; they are implementation prerequisites that must be evidenced:

1. Managed DB role capability: actual runtime/migration roles and Aiven permission limits are not available in this read-only design review.
2. Telegram transport semantics: pinned aiogram/aiohttp/proxy retry behavior must be inspected before implementation. Generic network errors remain unknown.
3. Canonical hash verification: V7 stores canonical bytes and fingerprints, but independent DB-side SHA-256 verification is optional until extension availability and byte identity are proven.
4. Flag-alert batch identity: caller must provide a durable batch ID or deterministic stable set key before cutover.
5. Immediate publisher identity: Article ID must be threaded into the current helper; current helper signature does not itself provide that identity.
6. Legacy backfill: no message ID is marked sent without record-specific destination and payload evidence.
7. Operator workflow: evidence capture, authorization, audit review, and manual-resend confirmation need an operational interface/process.
8. Operational tuning: lease duration must exceed the measured single-request timeout plus margin.
9. External side effects: Telegram Outbox does not solve Telegraph page creation idempotency.
10. Outbox cannot stop a request already in flight: a stale request may still reach Telegram; unknown prevents automatic duplicate retries but cannot determine the external outcome.

## 16. Approval status

V7 is the consolidated Phase B-1 design baseline and supersedes V1–V6 for further review. It resolves the identified V6 design contradictions at the protocol level.

It is not permission to implement, create a migration, run tests, access Production, send Telegram messages, open/modify PRs, merge, or deploy. Implementation authorization must be a separate explicit decision after the role/transport prerequisites and the function bodies have been reviewed.

The objective is not an impossible exactly-once promise. The objective is a durable, fenced, auditable delivery protocol that never automatically resends an ambiguous Telegram request.
