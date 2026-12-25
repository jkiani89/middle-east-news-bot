# Phase B-1 — Trust Anchor and Backup Ledger Design V9.3 (Corrections after Independent Review)

Status: Read-only design and feasibility assessment — NOT implementation authorization; NOT final approval
Repository: jkiani89/middle-east-news-bot
Review branch: review/phase-b1-trust-anchor-v9.3
Review baseline commit: 4be9c024f8cfda5c5032111c582ad89dd359a952
Parent of review baseline: 335e18958bda3dd5624ae2d394d368a7f2f5ffff
Related documents:
- docs/audits/phase_b1_outbox_schema_design_v8_4.md
- docs/audits/phase_b1_local_restore_validation_report.md
Date: 2026-12-22
Scope: Design only. No SQL, migration, code, database connection, backup, restore, Aiven access, Telegram access, package installation, commit, or push.

Evidence classes used: VERIFIED IN CODE, VERIFIED IN DOCUMENTATION, VERIFIED LOCALLY, VERIFIED ON AIVEN, INFERRED, UNVERIFIED. No VERIFIED ON AIVEN claim is made. No external write test was performed in this phase.

---

## 1. Purpose and Result

V9.3 applies the six corrections requested after independent review of V9.2. It keeps the V9.1 architecture, but removes ambiguity in revocation, restore/revocation serialization, anchor sequencing, anti-rollback, canonicalization, and backup ID collision handling.

Core results:

- Revocation has six explicit states and a crash matrix.
- Restore and revocation cannot both receive conflicting authorization if the specified serialization protocol is used.
- The anchor has its own genesis, sequence, and hash chain, with intent and checkpoint record types.
- Anti-rollback is split into detection, prevention, independent witness, and recovery. Complete history deletion cannot be detected without an independent witness.
- Canonicalization now defines data types, numeric limits, Unicode rules, and edge-case test vectors.
- Backup ID collision and overwrite are fail-closed.
- GitHub, B2, and free-tier fit remain UNVERIFIED.
- No paid service, plan upgrade, or new infrastructure is proposed.

## 2. Baseline

| Item | Value |
|---|---|
| Review branch | review/phase-b1-trust-anchor-v9.3 |
| Review baseline commit | 4be9c024f8cfda5c5032111c582ad89dd359a952 |
| Parent of review baseline | 9050a5b965564d1974e05dea95b49b35977a13a7 |
| V9.1 file SHA-256 | de6f3191302e26e4a08fe6ee45f8eb6382c8db2457f3116686798ecabd0f209f |
| V9.1 line count | 771 |
| V9.2 file SHA-256 | 2281ea0fb4f31c2ccb5aae20cbdcb482046c6cb240e1df5852e3e8ffe24af481 |
| V8.4 SHA-256 | bee54dad7c508de575068aad567b34fb8288f1ae1b17bd635c6ab45409d9cdad |
| Local validation report SHA-256 | c26b1a23b45ee4d4933f7e3d555ded0cd71ffe4ba49832fc5f6d108726751b79 |
| phase_a_evidence.patch SHA-256 | f33464e6c9184377d82f9442f63640e4cffd08f585cd15f9709ad63031ca1c3c |
| Tracked modified files | none |

V9.1 remains unchanged on branch `review/phase-b1-trust-anchor-v9.1`.

All values above are VERIFIED LOCALLY.

## 3. Scope and Non-Goals

In scope:

- Architecture for an independent Backup Ledger.
- Architecture for an independent Trust Anchor.
- Event model, hash chain, checkpoint model, and read-back protocol.
- Validity and revocation protocol.
- Restore and revocation serialization protocol.
- Missing, unavailable, and invalid state handling.
- Canonicalization and hash specification.
- Backup identity and generation rules.
- Remote file hash verification rules.
- Anti-rollback and witness guarantees.
- Threat analysis for rewrite, rollback, replay, deletion, and credential loss.
- Candidate assessment for GitHub and B2 under free-tier limits.
- Read-only feasibility checks that can be performed later without changing production.

Out of scope:

- Writing ledger or anchor code.
- Creating real backups or manifests.
- Connecting to Production or Aiven.
- Executing SQL, migrations, restore, prune, or Telegram operations.
- Proving GitHub or B2 capabilities without tests.
- Adding paid services or plan upgrades.

## 4. Evidence and Claim Classes

- VERIFIED IN CODE: current repository scripts and files.
- VERIFIED IN DOCUMENTATION: PostgreSQL, GitHub, or B2 documentation, if cited.
- VERIFIED LOCALLY: commands run in this workspace, including PostgreSQL 18.7 local validation and SHA-256 computation for test vectors.
- VERIFIED ON AIVEN: none in this phase.
- INFERRED: reasoning from verified facts.
- UNVERIFIED: external capability or state not tested.

No capability is marked verified unless evidence exists. Missing evidence is reported as UNVERIFIED, not as failure or success.

## 5. Trust Model and Adversary

The system must protect against these cases:

1. A backup file is replaced with an older or different backup.
2. A manifest is rewritten to point to a different file.
3. A ledger event is deleted, inserted, or reordered.
4. The entire ledger history is rewritten after a credential compromise.
5. A valid backup is marked invalid, or an invalid backup is marked valid.
6. A restore is attempted from a backup that was never registered.
7. A backup is restored after its validity was revoked.
8. A checkpoint is delayed, replayed, or recorded twice.
9. The storage account or credential is deleted or lost.
10. An attacker has read access but not write access.
11. An attacker has write access to one store but not the other.

The design assumes that no single credential, account, or process may be the only authority for both ledger and anchor.

## 6. Backup Ledger Architecture

The Backup Ledger is a durable, append-only record of backup lifecycle events. It is not the database, not the backup file, and not the manifest.

Minimum requirements:

- Append-only at the application level.
- Every event has a unique event ID and a monotonic sequence number per backup ID.
- Every event references the previous event hash for the same backup ID.
- Every event contains a canonical payload hash.
- Every event records actor, timestamp, backup ID, and event type.
- Every write is followed by a read-back from durable storage.
- Failed or partial writes are detectable.
- The ledger is readable independently of the backup file and manifest.
- The ledger does not contain secrets, connection strings, raw Telegram payloads, or database row content.

The ledger may store hashes, sizes, object keys, event references, and verification results. It must not store enough data to reconstruct protected content.

## 7. Event Model and Hash Chain

Minimum event types:

- backup_created
- backup_hash_verified
- backup_upload_verified
- manifest_created
- manifest_registered
- backup_valid
- backup_invalid

Validity-determining events are `backup_valid` and `backup_invalid`. All other events are readiness events. They prepare the backup for validity but do not change validity by themselves.

`backup_valid` must be the last ledger event before the anchor checkpoint for that backup. If any readiness or validity event is appended after `backup_valid`, the current validity state is no longer trusted and a new validity decision is required.

Event hash rule:

`event_hash = SHA-256(canonical_event_without_event_hash)`

The canonical event includes:

- event_id
- backup_id
- event_type
- event_seq
- previous_event_hash
- created_at
- actor
- payload_hash

`previous_event_hash` for the first event is the versioned genesis hash defined in Section 14.

Hash chain rule:

- Each event's `previous_event_hash` must equal the prior event's `event_hash`.
- A gap, duplicate sequence, or mismatch makes the chain invalid.
- A valid chain proves internal consistency only. It does not prove that the chain itself was not replaced in full.

This is the central limitation: if an attacker can rewrite the ledger and anchor together, the hash chain will still look valid. Independence is required to reduce this risk.

## 8. Manifest and Ledger Relationship

The manifest remains immutable. It contains no status field.

Relationship rules:

- `manifest_created` records the manifest hash and file hash.
- `manifest_registered` records the manifest hash in the ledger.
- `backup_valid` references the manifest hash and file hash.
- The manifest file hash must equal the hash recorded in `backup_hash_verified`.
- The manifest hash must equal the hash recorded in `manifest_registered`.
- If any value differs, the backup is invalid.
- A manifest that exists but is not registered is not valid.
- A manifest that is registered but not anchored is not restorable.

This preserves the V8.3/V8.4 rule: status lives in ledger events, not in the manifest.

## 9. Trust Anchor Architecture

The Trust Anchor is a second, independent record that checkpoints the latest accepted ledger state for a backup.

Minimum anchor record:

- anchor_id
- backup_id
- anchor_seq
- anchor_record_type
- previous_anchor_hash
- anchor_record_hash
- ledger_event_seq
- ledger_event_hash
- ledger_root_or_latest_hash
- revocation_intent_id (nullable)
- reason_code (nullable)
- created_at
- actor
- canonicalization_version
- hash_algorithm
- domain

`anchor_record_type` must be one of:

- `checkpoint`
- `revocation_intent`

Minimum behavior:

- The anchor is append-only from the application's point of view.
- The anchor is read back after every write.
- The anchor is stored and read through a different credential or authority than the ledger writer.
- The anchor checkpoint must cover the latest ledger event for that backup.
- The anchor must be queryable even if the ledger writer is compromised.
- The anchor must not be the only copy of the backup or manifest.

### 9.1 Anchor Sequence Rules

1. `anchor_seq` is independent of the ledger sequence.
2. `anchor_seq` is scoped per `backup_id`.
3. The first anchor record for a backup has `anchor_seq = 1`.
4. `previous_anchor_hash` for the first anchor record is the versioned anchor genesis hash.
5. Each later record increments `anchor_seq` by exactly 1.
6. `previous_anchor_hash` must equal the prior record's `anchor_record_hash`.
7. A duplicate `anchor_seq` is invalid.
8. A gap in `anchor_seq` is invalid.
9. A reset or decrease in `anchor_seq` is invalid.
10. Replay of an old record is invalid.
11. Intent and checkpoint records both participate in the same anchor hash chain.
12. Retry of a request must not create a duplicate logical record or a conflicting sequence.
13. Two concurrent requests must not receive the same valid `anchor_seq`. This requires an atomic increment or compare-and-swap primitive. If no such primitive is verified, anchor sequence allocation is BLOCKED.

### 9.2 Anchor Genesis

Anchor genesis string:

`phase-b1-trust-anchor-genesis-v1`

Anchor genesis hash:

`2c2f94657be4ef3475057a47536e1d8a91e8eae434d8558e27bd6a4fa74ebe75`

This string and hash are versioned. A future anchor version must define a new genesis string.

### 9.3 Anchor Test Vector: Revocation Intent

These two records are hash-chain test vectors only. They do not represent a complete backup lifecycle. A complete operational revocation example would also include the initial valid checkpoint created before `backup_valid` was revoked.

Canonical input:

`{"actor":"b1_revocation_service","anchor_id":"55555555-6666-7777-8888-999999999999","anchor_record_type":"revocation_intent","anchor_seq":1,"backup_id":"11111111-2222-4333-8444-555555555555","canonicalization_version":"jcs-rfc8785-v1","created_at":"2026-12-22T00:00:02Z","domain":"trust-anchor-record-v1","hash_algorithm":"sha-256","ledger_event_hash":"04dd0cbb8cc8138734964e0bc819671247ec1c69d2e370dac6a0868314f6e0c5","ledger_event_seq":6,"ledger_root_or_latest_hash":"04dd0cbb8cc8138734964e0bc819671247ec1c69d2e370dac6a0868314f6e0c5","previous_anchor_hash":"2c2f94657be4ef3475057a47536e1d8a91e8eae434d8558e27bd6a4fa74ebe75","reason_code":"backup_hash_mismatch","revocation_intent_id":"66666666-7777-8888-9999-aaaaaaaaaaaa"}`

SHA-256 of the exact bytes above, without trailing newline:

`21a2beda6c849233ab5732a399199a2e8682868743c777e77643410743ad2e87`

Status: VERIFIED LOCALLY for the exact byte string above.

### 9.4 Anchor Test Vector: Final Checkpoint

Canonical input:

`{"actor":"b1_anchor_service","anchor_id":"77777777-8888-9999-aaaa-bbbbbbbbbbbb","anchor_record_type":"checkpoint","anchor_seq":2,"backup_id":"11111111-2222-4333-8444-555555555555","canonicalization_version":"jcs-rfc8785-v1","created_at":"2026-12-22T00:00:03Z","domain":"trust-anchor-record-v1","hash_algorithm":"sha-256","ledger_event_hash":"1111111122223333444455556666777788889999aaaabbbbccccddddeeeeffff","ledger_event_seq":7,"ledger_root_or_latest_hash":"1111111122223333444455556666777788889999aaaabbbbccccddddeeeeffff","previous_anchor_hash":"21a2beda6c849233ab5732a399199a2e8682868743c777e77643410743ad2e87","reason_code":null,"revocation_intent_id":null}`

SHA-256 of the exact bytes above, without trailing newline:

`d7064636d0e14b888ba5083c5e60d7e3e55dbd117e16f359253eb0e17ffbb145`

Status: VERIFIED LOCALLY for the exact byte string above.

The anchor is a witness, not a database. It should be small, durable, and cheap to read.

## 10. Independence Requirements

True independence requires all of these:

1. Different storage system or at least a different account and credential.
2. Different write credential from the ledger writer.
3. Different read credential for verification where possible.
4. Different failure domain or provider.
5. No shared root administrator.
6. No shared secret that can rewrite both stores.
7. Documented recovery if one side is lost.

Weaker but possible option:

- Same provider, separate account, separate bucket/repository, and separate token.
- This is cheaper and simpler, but it remains vulnerable to provider-wide compromise or account-level compromise.
- It must be labeled as weaker independence, not as full independence.

Not acceptable:

- Same bucket or repository for ledger and anchor.
- Same token with write access to both.
- Same process with one credential writing both and no external read-back.
- A local file on the same server as the database.
- A Git branch in the same repository with the same write token as the application.

## 11. Read-Back Protocol

Every trust-critical write must follow this sequence:

1. Write to durable storage.
2. Read the written object or event back from storage.
3. Recompute its canonical hash.
4. Compare stored hash, returned hash, and expected hash.
5. Record success or failure in the next trust step.
6. If any read-back fails, the backup is not restorable.

Read-back sources must be:

- The remote or durable object after upload.
- The manifest store.
- The ledger durable read.
- The independent anchor store.

Read-back must not use:

- Process memory only.
- A local variable.
- An unverified cache.
- A success flag returned by the same write operation.

## 12. Backup Validity, Revocation, and Crash Analysis

### 12.1 Validity-Determining Events

Only these events change backup validity:

- `backup_valid`: transitions the backup to a valid state, subject to anchor coverage.
- `backup_invalid`: transitions the backup to an invalid state.

All other events are readiness events. They do not make a backup restorable by themselves.

### 12.2 Backup Validity States

- `valid_unanchored`: the latest validity event is `backup_valid`, but the anchor checkpoint does not yet cover it. Not restorable.
- `valid_restorable`: the latest validity event is `backup_valid`, the anchor checkpoint covers it, and no later invalid event exists. Restorable only if restore preflight also passes.
- `invalid_unanchored`: the latest validity event is `backup_invalid`, but the anchor checkpoint does not yet cover it. Not restorable.
- `invalid`: the backup is invalid and must not be restored.
- `unknown`: the ledger or anchor cannot be read or verified. Not restorable.

### 12.3 Conditions for `backup_integrity_valid`

`backup_integrity_valid` is an intrinsic property. It does not depend on restore preflight.

All of the following must be true after independent read-back:

1. The backup file SHA-256 and size match `backup_hash_verified`.
2. The remote object SHA-256 and size match the same values.
3. The manifest exists, is immutable, and its file hash and size match the verified file hash and size.
4. The manifest canonical hash matches `manifest_registered`.
5. The ledger chain is valid from genesis to the latest event.
6. The latest ledger event is `backup_valid`.
7. The `backup_valid` event references the exact manifest hash and file hash.
8. The Trust Anchor checkpoint covers the latest ledger event sequence and hash.
9. The anchor read-back succeeds and its record hash is valid.
10. No later `backup_invalid` event exists.

### 12.4 Restore Authorization

Restore is authorized only when all of these are true:

1. `backup_integrity_valid` is true.
2. `restore_preflight_passed` is true.
3. The delivery gate is closed.
4. Quiescence is proven.
5. No unresolved candidate or incident blocks restore.
6. The restore path and target mode are valid.

`restore_preflight_passed` is an operational check performed at restore time. It is not a condition for creating `backup_integrity_valid`.

### 12.5 Revocation Protocol and State Machine

Revocation operation identifiers:

- `revocation_operation_id`: unique ID for the whole operation.
- `revocation_intent_id`: unique ID for the anchor intent record.
- `backup_invalid_event_id`: unique ID for the ledger event.

A retry must reuse all three IDs. A new revocation request must generate new IDs.

Revocation states:

- `valid`: no revocation operation is in progress.
- `revocation_pending`: the revocation intent has been read back from the anchor, but `backup_invalid` is not yet recorded in the ledger.
- `revocation_recorded`: `backup_invalid` has been read back from the ledger, but the final anchor checkpoint is not yet written.
- `revocation_effective`: the final anchor checkpoint covering `backup_invalid` has been read back.
- `invalid`: derived validity state after `revocation_effective`.
- `unknown`: verification cannot be completed.

No incomplete revocation state permits restore.

Protocol:

1. Detect the revocation condition.
2. Generate `revocation_operation_id` and `revocation_intent_id`.
3. Write a `revocation_intent` anchor record. The record includes backup ID, target ledger event sequence, target ledger event hash, reason code, actor, intent ID, and timestamp. Read it back.
4. Append `backup_invalid` to the ledger. The event references `revocation_intent_id`. Read it back.
5. Write a final `checkpoint` anchor record covering the `backup_invalid` event. Read it back.
6. Derive `invalid` only after step 5 succeeds.

Step-level behavior:

| Step | Operation | Data written | Read-back | Success state | Failure state | Retry | Duplicate |
|---|---|---|---|---|---|---|---|
| 1 | Detect condition | None | None | Continue | Stop | Restart detection | Not applicable |
| 2 | Generate operation and intent IDs | None | None | Continue | Stop | Reuse generated IDs | Match or fail closed |
| 3 | Write revocation intent | Anchor intent record | Anchor durable read | `revocation_pending` | `unknown` | Retry same intent ID | Match fields or fail closed |
| 4 | Append invalid event | Ledger event | Ledger durable read | `revocation_recorded` | `unknown` | Retry same event ID | Match fields or fail closed |
| 5 | Write final checkpoint | Anchor checkpoint | Anchor durable read | `revocation_effective`, then `invalid` | `unknown` | Retry same checkpoint ID | Match fields or fail closed |
| 6 | Derive invalid state | None | Ledger and anchor re-read | `invalid` | `unknown` | Re-run derivation | Not applicable |

Crash matrix:

| Crash point | Resulting state | Restore allowed | Retry action |
|---|---|---|---|
| Before step 3 starts | `valid` or `revocation_pending` if intent was read back | No if intent exists | Resume from last confirmed step |
| During intent write, before read-back | `unknown` | No | Retry same intent ID |
| After intent read-back, before ledger append | `revocation_pending` | No | Append `backup_invalid` |
| During ledger append, before read-back | `unknown` | No | Retry same event ID |
| After ledger read-back, before final checkpoint | `revocation_recorded` | No | Write final checkpoint |
| During final checkpoint write, before read-back | `unknown` | No | Retry same checkpoint ID |
| After final checkpoint read-back | `revocation_effective` / `invalid` | No | No-op or idempotent retry |

Duplicate request handling:

- If the same `revocation_operation_id` is received again, return the current state.
- If the same `revocation_intent_id` exists with identical fields, reuse it.
- If the same `revocation_intent_id` exists with different fields, treat the state as `unknown` and block.
- If the same `backup_invalid_event_id` exists with identical fields, treat it as recorded.
- If it exists with different fields, treat the state as `unknown` and block.
- If the same final checkpoint ID exists with identical fields, treat it as effective.
- If it exists with different fields, treat the state as `unknown` and block.

### 12.6 Revocation Detection

- If `backup_invalid` is later deleted from the ledger, the anchor still references it. The mismatch is detectable if the anchor survives.
- If the anchor is rewritten to an older checkpoint, its sequence decreases or its hash changes. This is detectable if a later checkpoint or witness survives.
- If the revocation intent is present but the final checkpoint is missing, the state is `revocation_recorded` and restore remains blocked.
- If both ledger and anchor are compromised, detection fails. This residual risk must be documented.

### 12.7 Revocation State Machine

Transitions are forward-only:

- `valid` -> `revocation_pending` after intent read-back.
- `revocation_pending` -> `revocation_recorded` after `backup_invalid` read-back.
- `revocation_recorded` -> `revocation_effective` after final checkpoint read-back.
- `revocation_effective` -> `invalid` as the derived validity state.
- Any state may become `unknown` if verification fails.

No state may be skipped. A missing success confirmation is not success.

## 13. Restore and Revocation Serialization

Restore and revocation for the same `backup_id` must not both receive conflicting authorization.

Proposed coordination record, stored in an independent store:

- backup_id
- gate_state: `open`, `held`, or `blocked`
- holder_id
- lease_expiry
- record_version
- fencing_token

State definitions:

- `open`: no restore or revocation operation holds the gate.
- `held`: a restore operation holds a lease that has not expired.
- `blocked`: revocation holds the gate. No restore lease can be acquired.

A `held` record is valid only while `lease_expiry` is in the future. An expired `held` record does not authorize restore.

Restore protocol:

1. Generate `restore_preflight_id`.
2. Attempt an atomic compare-and-swap (CAS) to set `gate_state = held` with `holder_id = restore_preflight_id` and a lease expiry.
3. If CAS fails, restore is blocked.
4. Read ledger and anchor.
5. Compute `restore_preflight_passed`.
6. Perform a final gate check immediately before applying the restore. Re-read gate state, holder, version, lease expiry, and anchor.
7. If the gate changed, the holder changed, the lease expired, or a revocation intent exists, abort.
8. Release the lease after the decision.

Revocation protocol:

1. Before writing the revocation intent, attempt CAS to set `gate_state = blocked` with `holder_id = revocation_operation_id`.
2. If the gate is held by an active restore lease, wait until lease expiry or restore completion, then retry.
3. Once the gate is blocked, no new restore lease can be acquired.
4. A restore authorization issued before the gate changed becomes invalid when the gate version changes.

Cache invalidation:

- A preflight result is valid only for the gate version used to compute it.
- If the gate version changes, the result is invalid.

Expired lease:

- An expired lease is not a valid restore authorization.
- Restore must re-acquire the gate.
- A restore operation that started with an expired lease must abort before applying data.

Fencing token:

- Every successful gate acquisition returns a `fencing_token`.
- The token is bound to `holder_id`, `record_version`, and `lease_expiry`.
- Restore must present the fencing token at the final gate check and at the point of application.
- If the gate version changed or the lease expired, the old token is invalid.
- Without a fencing token, or an equivalent primitive that prevents an old lease holder from acting, race-safe serialization is BLOCKED.

Final decision point:

- The final gate check happens immediately before restore application. This is the last point at which revocation can block restore.

Scenarios:

1. Restore first:
   - Restore acquires the lease and computes preflight.
   - Revocation waits for lease expiry or completion.
   - If revocation succeeds later, any restore not yet applied aborts at the final gate check.
2. Revocation first:
   - Revocation sets the gate to blocked.
   - Restore CAS fails.
   - Restore is blocked.
3. Concurrent requests with crash:
   - If revocation CAS succeeds first, restore lease acquisition fails.
   - If restore lease succeeds first, revocation waits.
   - If restore crashes, the lease expires and revocation can proceed.
   - If revocation crashes after writing intent, restore remains blocked.

Primitive requirement:

- This protocol requires an atomic CAS or lease primitive in an independent store.
- No such primitive is verified in this phase.
- Status: BLOCKED until an independent CAS or lease primitive is verified.

## 14. Canonicalization and Hash Specification

### 14.1 Canonicalization Standard

- Canonicalization identifier: `jcs-rfc8785-v1`
- Standard: RFC 8785, JSON Canonicalization Scheme (JCS)
- Encoding: UTF-8 without BOM
- Hash algorithm identifier: `sha-256`
- Hash algorithm: SHA-256
- No trailing newline is included in the hashed bytes
- No insignificant whitespace
- Object keys are sorted as required by JCS
- No duplicate keys
- Numbers use the shortest representation required by JCS
- Strings are escaped as required by JCS
- `null` is encoded as `null`
- Booleans are encoded as `true` or `false`
- Arrays preserve semantic order. Arrays that represent sets must be sorted by their canonical JSON string.
- Timestamps use RFC 3339 UTC with second precision and `Z`. Fractional seconds are not used.
- Unicode text is normalized only if the field definition explicitly requires it. Otherwise, the exact UTF-8 value is used.
- `NaN` and `Infinity` are forbidden.
- Empty objects and arrays are allowed only if the schema permits them.

### 14.2 Schema Data Types and Constraints

Allowed types by field category:

- IDs: string containing a UUID version 4.
- Hashes: lowercase hexadecimal string of exactly 64 characters.
- Timestamps: string in RFC 3339 UTC with second precision and `Z`.
- Sequences and counters: integer.
- Nullable fields: JSON null only if the field is explicitly nullable.
- Arrays: array only if the schema permits it.

Numeric limits:

- Sequence fields and counters must be integers in the range `0` to `9007199254740991` (2^53 - 1).
- A value above this limit is invalid.
- JCS relies on IEEE-754 double precision for JSON numbers. Therefore, a sequence or counter above the safe integer limit must not be encoded as a JSON number.
- If a larger value is ever required, it must be encoded as a decimal string with strict validation, or the schema must define a new version.

Null handling:

- `null` is allowed only in explicitly nullable fields.
- A non-nullable field containing `null` is invalid.

Duplicate keys:

- Duplicate JSON keys are invalid.
- A parser must reject them before canonicalization.

Unicode handling:

- Input must be valid UTF-8.
- Lone surrogates are invalid.
- Invalid UTF-8 is invalid.
- JCS sorts object keys by UTF-16 code unit order.

Array handling:

- Arrays with semantic order preserve that order.
- Arrays that represent sets must be sorted by their canonical JSON string.
- An empty array is allowed only if the schema permits it.

Timestamp handling:

- Timestamps must use UTC.
- Timestamps must use second precision.
- Fractional seconds are invalid.
- The format must be `YYYY-MM-DDTHH:MM:SSZ`.

Unknown version handling:

- An unknown `canonicalization_version` is invalid.
- An unknown `hash_algorithm` is invalid.
- A record with no version is invalid.

### 14.3 Domain Separation

Each hashed object includes a `domain` field with a versioned value:

- Manifest: `backup-manifest-v1`
- Ledger event: `backup-ledger-event-v1`
- Trust Anchor record: `trust-anchor-record-v1`

The `domain` field prevents two different object types from sharing the same hash input by accident. A future version must use a new domain value.

### 14.4 Genesis

The genesis value for the first ledger event is:

`previous_event_hash = SHA-256(UTF-8 bytes of "phase-b1-backup-ledger-genesis-v1")`

Genesis hash:

`a8fb50577c20e0d645e96bb5c89e87e1af1ab372f96541658b4e239aaa8e1ff1`

This string and hash are versioned. A future ledger version must define a new genesis string.

### 14.5 Event Hash Input

The event hash input is the canonical JSON object with these fields:

- domain
- canonicalization_version
- hash_algorithm
- event_id
- backup_id
- event_type
- event_seq
- previous_event_hash
- created_at
- actor
- payload_hash

The `event_hash` field itself is not included in its own input.

### 14.6 Anchor Record Hash Input

The anchor record hash input is the canonical JSON object with these fields:

- domain
- canonicalization_version
- hash_algorithm
- anchor_id
- backup_id
- anchor_seq
- anchor_record_type
- previous_anchor_hash
- ledger_event_seq
- ledger_event_hash
- ledger_root_or_latest_hash
- revocation_intent_id
- reason_code
- created_at
- actor

The `anchor_record_hash` field itself is not included in its own input.

### 14.7 Version Changes

- A change to canonicalization or hash algorithm requires a new `canonicalization_version` or `hash_algorithm` identifier.
- Old records are verified with the version recorded in them.
- Old records are not rehashed under a new algorithm.
- If a record has no version, it is treated as unknown and blocked.
- A version change does not by itself invalidate old backups, but new backups must use the new version.

### 14.8 Test Vector: Ledger Event

Canonical input:

`{"actor":"b1_backup_service","backup_id":"11111111-2222-4333-8444-555555555555","canonicalization_version":"jcs-rfc8785-v1","created_at":"2026-12-22T00:00:00Z","domain":"backup-ledger-event-v1","event_id":"22222222-3333-4444-8555-666666666666","event_seq":6,"event_type":"backup_valid","hash_algorithm":"sha-256","payload_hash":"33333333-4444-5555-9666-777777777777","previous_event_hash":"a8fb50577c20e0d645e96bb5c89e87e1af1ab372f96541658b4e239aaa8e1ff1"}`

SHA-256 of the exact bytes above, without trailing newline:

`04dd0cbb8cc8138734964e0bc819671247ec1c69d2e370dac6a0868314f6e0c5`

Status: VERIFIED LOCALLY for the exact byte string above.

### 14.9 Legacy Test Vector: V9.1 Trust Anchor Record (Not V9.2 Schema)

This vector uses the older V9.1 anchor schema. It is retained for hash verification only. It is not a valid test vector for the V9.2 anchor schema defined in §9 and §14.6.

Canonical input:

`{"actor":"b1_anchor_service","anchor_id":"44444444-5555-6666-8777-888888888888","backup_id":"11111111-2222-4333-8444-555555555555","canonicalization_version":"jcs-rfc8785-v1","checkpoint_created_at":"2026-12-22T00:00:01Z","domain":"trust-anchor-record-v1","hash_algorithm":"sha-256","ledger_event_hash":"04dd0cbb8cc8138734964e0bc819671247ec1c69d2e370dac6a0868314f6e0c5","ledger_event_seq":6,"ledger_root_or_latest_hash":"04dd0cbb8cc8138734964e0bc819671247ec1c69d2e370dac6a0868314f6e0c5"}`

SHA-256 of the exact bytes above, without trailing newline:

`7ddb1bdabec0d1b2c3ea4c1799fe029fe573cc77f5f5eb658699b130adc461a8`

Status: VERIFIED LOCALLY for the exact byte string above.

### 14.10 Canonicalization Edge-Case Test Vectors

The following inputs are canonical JSON. Invalid inputs are listed separately and have no hash.

Valid inputs:

`{"value":0}`

SHA-256: `23d7b286bd429460b92a2a1c21b6afc34110446c5034c17363fda363aa0a7c5d`

`{"value":9007199254740991}`

SHA-256: `16c63bddb910905c4ee8abf36273baa20dba53020dbaf265da5936013ded185d`

`{"value":"9007199254740993"}`

SHA-256: `c061a71507a5574768f5bdbb701f297f2e06f33183d3fae1615561e7c56c1549`

`{"a":"x","é":"y"}`

SHA-256: `309331d378c17f96bfb0944aa4ba8a74fa2792ecdb5539aec4eab21457b4040d`

`{"items":[{"a":1,"b":2}]}`

SHA-256: `0d6fab27394cc878d553836842e2a5527e0eab89cff39e779e465747ad2f160a`

`{"value":null}`

SHA-256: `1c197daef20de3f47eec5e2f735ec6669869d3180cc29f35be4788511e0af0f8`

`{"created_at":"2026-12-22T00:00:00Z"}`

SHA-256: `725b9721b44007c30557090f02fd329dbd2e407dd661fd1721b9e6edae3b136b`

Notes:

- JSON negative zero canonicalizes to `0`. Its canonical hash is the same as `{"value":0}`.
- NaN and Infinity are invalid and have no hash.
- Duplicate keys are invalid and have no hash.
- Lone surrogates are invalid and have no hash.

Status: VERIFIED LOCALLY for the exact byte strings above.

## 15. Append-Only and Witness Guarantees

Three levels are distinct:

1. Application-level append-only: no update or delete method is exposed.
2. Storage-level constraint: versioning, retention, or append-only bucket if available and verified.
3. Witness-level: the independent anchor detects rewrite or deletion.

Checkpoint retention:

- All checkpoints for a backup must be retained for the audit period.
- At minimum, the latest valid checkpoint and the latest invalid checkpoint must be retained.
- Deleting an old checkpoint weakens history rewrite detection. It does not by itself invalidate the current backup if the latest checkpoint remains.
- Deleting the latest checkpoint makes the state unknown or blocked.

Anchor sequence:

- The anchor has its own monotonic sequence.
- A sequence decrease, reset, or gap is a failure.
- A checkpoint older than the last accepted checkpoint is rejected.
- Anchor rewrite is detectable only if at least one prior checkpoint survives or an external witness exists.

Prevention versus detection:

- Without verified WORM or retention, the design can detect some tampering but cannot prevent deletion by an administrator.
- If append-only storage cannot be proven, the limitation must be stated as a design boundary, not hidden.

### 15.1 Anti-Rollback Scenarios

1. Delete an old checkpoint:
   - Detectable: yes, if a later checkpoint survives and exposes a sequence gap.
   - Evidence: missing sequence number and anchor hash chain gap.
   - Detection time: next read or audit.
   - Resulting state: current validity may remain, but history integrity is degraded.
   - Recovery allowed: only if a retained copy or independent audit record exists.
2. Delete the latest checkpoint:
   - Detectable: yes, if an earlier checkpoint or external witness survives.
   - Evidence: expected latest sequence or hash is missing.
   - Detection time: next read or restore attempt.
   - Resulting state: `unknown` or `blocked`. Not restorable.
   - Recovery allowed: only through owner-approved re-anchoring or reconstruction, with an incident record.
3. Roll back the entire anchor to an old snapshot:
   - Detectable: not definitively, unless an independent witness survives outside the compromised store.
   - Evidence: witness mismatch, if a witness exists.
   - Detection time: comparison with the independent witness.
   - Resulting state: `unknown` or `blocked`. Not restorable.
   - Recovery allowed: only through owner-approved recovery using the independent witness.

### 15.2 Independent Witness Requirement

To claim rollback detection, the design needs at least one independent witness outside the ledger and anchor writer's control. Examples include a separate append-only log, a signed checkpoint, or a third store with separate credentials.

Without such a witness:

- The design can detect some deletion and sequence gaps.
- The design cannot prove detection of a complete history replacement.
- Strong anti-rollback claims are BLOCKED.

Residual risk:

- An administrator with access to both ledger and anchor accounts can rewrite both.
- Separate providers or accounts reduce but do not eliminate this risk.
- Monitoring and independent audit are required.

## 16. Event Taxonomy and Validity Determination

Validity-determining events:

- `backup_valid`
- `backup_invalid`

Readiness events:

- `backup_created`
- `backup_hash_verified`
- `backup_upload_verified`
- `manifest_created`
- `manifest_registered`

Effectuation record:

- Trust Anchor checkpoint

Rules:

- `backup_valid` must be the last ledger event before the anchor checkpoint.
- If a readiness event is appended after `backup_valid`, the backup is no longer trusted in its current state. A new validity decision is required.
- If `backup_invalid` is appended after `backup_valid`, the backup is invalid.
- The anchor checkpoint covers the latest ledger event for that backup.
- The validity state is derived from the latest validity event and the anchor checkpoint, not from a stored status field in the manifest.

## 17. Backup Identity and Generation

### 17.1 Generation Rules

`backup_id` rules:

- `backup_id` is generated only after a successful dump and file close.
- Use a version 4 UUID from a cryptographically secure random source, or another explicitly versioned unique identifier.
- A failed dump has no `backup_id`.
- A retry that re-runs the dump creates a new `backup_id`.
- A retry of upload, hash verification, manifest creation, or registration reuses the same `backup_id`.
- `backup_id` is never reused.
- The manifest, ledger, anchor, and object key all reference the same `backup_id`.
- Object keys include `backup_id` and file hash to prevent overwrite.
- A collision is detected by the ledger and treated as a failure.

Timestamp alone is not sufficient for uniqueness.

### 17.2 Uniqueness Authority

- The ledger is the authority for `backup_id` reservation.
- A `backup_id` becomes reserved only when `backup_created` is durably written and read back.
- If the ledger write fails, the ID is not reserved.
- Object storage alone cannot reserve an ID.

### 17.3 Atomic Overwrite Prevention

- Object writes must use a conditional operation that fails if the target key already exists, or an equivalent atomic compare-and-swap mechanism.
- If the provider cannot prevent overwrite atomically, that capability is UNVERIFIED and the path is BLOCKED.
- An existing object with the same key must not be overwritten.

### 17.4 Collision Handling

- If `backup_created` already exists with the same ID and identical fields, the retry is idempotent.
- If it exists with different fields, the operation fails closed and the state becomes `unknown`.
- If the object exists but the ledger does not, the state is `blocked` and no overwrite is allowed.
- If a UUID collision occurs, the operation stops and fails closed.

### 17.5 Atomic Uniqueness Primitive

- The ledger must enforce `backup_id` uniqueness with an atomic primitive, such as a unique constraint, unique index, or compare-and-swap.
- Conditional object writes prevent overwrite, but they do not reserve a ledger ID.
- If no atomic primitive is verified, `backup_id` uniqueness is BLOCKED.
- A concurrent duplicate insert must fail closed and must not create a second logical backup.

## 18. Remote File Hash Verification

Upload success is not proof of integrity.

Rules:

- Do not treat a provider ETag as SHA-256 unless the provider documents and the implementation verifies that meaning.
- Read-back methods, in order of strength:
  1. Full object GET and SHA-256 over the returned bytes.
  2. Ranged GET over all chunks and SHA-256 over the reassembled bytes.
  3. Provider checksum, only if the API documents it and it is independently verified. This is corroborating evidence only.
- Verify object key, size, and version ID.
- If read-back is impossible, the status is `UNVERIFIED` or `BLOCKED`. The backup is not valid.

GitHub and B2 read-back behavior is UNVERIFIED in this phase.

## 19. Failure and Availability Analysis

| Failure | Required behavior |
|---|---|
| Ledger unavailable | Unknown; gate closed; no restore |
| Anchor unavailable | Unknown or valid_unanchored; not restorable |
| Ledger write succeeds but read-back fails | Unknown; retry same event ID or block |
| Anchor write succeeds but read-back fails | Not restorable; retry same checkpoint |
| Ledger and anchor disagree | Unknown; block and investigate |
| Anchor older than ledger | Not restorable |
| Ledger older than anchor | Unknown; possible rollback or tampering; block |
| Manifest missing | Blocked or invalid; not restorable |
| Manifest hash mismatch | Invalid |
| Backup file hash mismatch | Invalid |
| Duplicate event ID | Detect and treat as replay or idempotent retry |
| Delayed anchor | Not restorable until anchor catches up |
| Deleted anchor | Blocked; owner-approved recovery |
| Deleted ledger | Blocked; owner-approved recovery |
| Credential loss | Blocked; owner-approved recovery |

No failure path may open the delivery gate.

## 20. GitHub as Candidate Trust Anchor

GitHub is a candidate, not an approved anchor.

Potential strengths:

- Git commit hashes are content-addressed.
- Signed commits can provide non-repudiation if signing keys are managed well.
- Branch protection can reduce force-push risk.
- Free tier may be sufficient for small checkpoint files.

Potential weaknesses:

- Git history can be rewritten by an account with sufficient permissions.
- Branch protection can be changed by an administrator.
- Account compromise can bypass protection.
- GitHub is not a WORM storage system.
- Retention and availability terms are provider-controlled.
- Public repositories expose metadata; private repositories have access and automation limits.

Required verification before use:

- Branch protection settings.
- Required signed commits.
- Force-push and deletion settings.
- Token scope and storage.
- Retention and audit log availability.
- Rate limits for read and write.
- Recovery procedure if the repository or token is lost.

Status: UNVERIFIED. No GitHub write or read-back test was performed in this phase.

## 21. B2 as Candidate Trust Anchor

B2 is a candidate, not an approved anchor.

Potential strengths:

- Object storage is simple and durable.
- Separate buckets and application keys are possible.
- Free tier may provide enough capacity for small ledger and anchor records.
- Read-back is straightforward.

Potential weaknesses:

- Object Lock and retention are unverified.
- Versioning behavior and cost are unverified.
- Deletion may be possible with the same or another key.
- Same-account separation is weaker than separate-provider separation.
- Egress, API, and request limits are unverified.
- Credential management and rotation are unverified.

Required verification before use:

- Bucket creation and permissions.
- Application key scope.
- Versioning behavior.
- Object Lock or retention availability, if used.
- Delete and overwrite behavior.
- Read-back reliability.
- Free-tier capacity and request limits.

Status: UNVERIFIED. No B2 write or read-back test was performed in this phase.

## 22. Free-Tier Cost and Limits

Rules:

- No paid service, trial, plan upgrade, or new paid dependency.
- Use only existing free capacity.
- Ledger and anchor records must be small.
- Avoid frequent polling or large reads.
- Prefer event-driven checkpoints over periodic full scans.
- Count API requests and storage in design review.
- If free-tier limits prevent safe operation, the affected path is BLOCKED, not upgraded.

No cost estimate is presented as verified. Actual capacity and pricing must be checked by the owner before use.

## 23. Read-Only Feasibility Checks

These checks are proposed only. They were not executed in this phase.

| Check | Purpose | Status |
|---|---|---|
| Create a test ledger event in a non-production store | Verify append and read-back | NOT TESTED |
| Create an independent anchor checkpoint | Verify checkpoint write and read-back | NOT TESTED |
| Compare ledger and anchor after write | Verify exact sequence/hash match | NOT TESTED |
| Rewrite a ledger event in a test store | Verify detection by anchor mismatch | NOT TESTED |
| Delete an anchor checkpoint in a test store | Verify fail-closed behavior | NOT TESTED |
| Replay an old checkpoint | Verify rejection | NOT TESTED |
| Rotate or revoke a test credential | Verify blocked state and recovery | NOT TESTED |
| Measure request and storage usage | Verify free-tier fit | NOT TESTED |
| Test GitHub branch protection settings | Verify history protection | NOT TESTED |
| Test B2 bucket permissions and versioning | Verify storage behavior | NOT TESTED |
| Test atomic CAS or lease primitive | Verify restore/revocation serialization | NOT TESTED |
| Test conditional object write | Verify overwrite prevention | NOT TESTED |

No external API call was made for these checks.

## 24. Acceptance Criteria

V9.2 is acceptable as a read-only design when all of these are true:

1. Revocation has six explicit states and a crash matrix.
2. Restore and revocation serialization is defined, or explicitly BLOCKED.
3. Anchor sequence and hash chain are fully defined.
4. Anti-rollback distinguishes detection, prevention, witness, and recovery.
5. Canonicalization defines data types, numeric limits, Unicode rules, and edge-case test vectors.
6. Backup ID collision and overwrite are fail-closed.
7. `backup_integrity_valid` and `restore_preflight_passed` are distinct.
8. Missing, unavailable, and invalid states are distinct and all block restore.
9. GitHub and B2 are candidates with UNVERIFIED status.
10. Free-tier constraints are explicit.
11. Read-only checks are listed but not executed.
12. Verified and unverified claims are separated.
13. V8.4 remains unchanged.
14. No implementation or Production change is authorized.
15. Restore gate defines fencing or remains BLOCKED.
16. Backup ID uniqueness defines an atomic primitive or remains BLOCKED.

## 25. Status Matrix

| Item | Status |
|---|---|
| Trust model and threat analysis | DESIGN READY |
| Backup Ledger architecture | DESIGN READY |
| Hash chain model | DESIGN READY, with stated limitation |
| Trust Anchor architecture | DESIGN READY |
| Anchor schema and hash chain definition | DESIGN READY |
| Anchor sequence atomic allocation | BLOCKED (requires verified atomic primitive) |
| Independence requirements | DESIGN READY |
| Read-back protocol | DESIGN READY |
| Backup validity state machine | DESIGN READY |
| Revocation protocol | DESIGN READY |
| Revocation state machine | DESIGN READY |
| Restore/revocation race serialization | BLOCKED (requires verified CAS/lease primitive) |
| Canonicalization specification | DESIGN READY |
| Canonicalization edge-case vectors | DESIGN READY |
| Missing, unavailable, and invalid states | DESIGN READY |
| Anti-rollback and witness guarantees | DESIGN READY, detection-limited |
| GitHub as Trust Anchor | UNVERIFIED |
| B2 as Trust Anchor | UNVERIFIED |
| Free-tier fit | UNVERIFIED |
| Atomic overwrite prevention | UNVERIFIED |
| Read-only feasibility checks | NOT TESTED |
| Ledger implementation | NOT STARTED |
| Anchor implementation | NOT STARTED |
| V8.4 compatibility | PRESERVED |

## 26. Preserved Decisions

Preserved without change:

- Single database Outbox.
- No 2PC or Prepared Transactions.
- B-1C scope and out-of-scope paths.
- No automatic retry for `unknown`.
- Ambiguous outcomes fail closed.
- `original_text` and `ai_payload` are never deleted.
- No paid service, trial, or plan change.
- B2 only as existing unverified free capacity.
- No unverified Aiven or B2 capability is assumed.
- Function-only runtime and separated roles.
- V8.2 UUID epoch, incident, candidate, quiescence, ledger, and anchor concepts.
- V8.3 restore path separation and immutable manifest.
- V8.4 backup event order and clean-target rules.
- Local PostgreSQL 18 validation results.

## 27. Owner Decisions

New decisions only (OD-46+). OD-1 through OD-45 remain unchanged.

| Decision ID | Topic | Proposed decision | Status |
|---|---|---|---|
| OD-46 | Trust Anchor independence | Ledger and anchor must use separate credentials and preferably separate providers or accounts. Same-provider separation is weaker and must be labeled. | OWNER APPROVAL REQUIRED |
| OD-47 | No paid immutability features | Do not assume Object Lock, retention, or paid durability features. If free-tier immutability cannot be proven, the anchor path is BLOCKED. | OWNER APPROVAL REQUIRED |
| OD-48 | Missing data is not success | A missing ledger event, manifest, or anchor makes the backup not restorable. Silence or absence is never treated as validity. | DESIGN DECIDED |
| OD-49 | Hash chain limitation | Hash chains detect inconsistency but not full history replacement. An independent checkpoint is required. | DESIGN DECIDED |
| OD-50 | Credential loss recovery | Loss of ledger or anchor credentials blocks the affected path. Recovery requires owner approval and may break prior anchor continuity. | OWNER APPROVAL REQUIRED |
| OD-51 | Free-tier only | No paid service, plan upgrade, or new paid dependency is allowed for ledger or anchor. | DESIGN DECIDED |
| OD-52 | Canonicalization version | Use `jcs-rfc8785-v1` and `sha-256`. A future change requires a new versioned identifier. | OWNER APPROVAL REQUIRED |
| OD-53 | Revocation protocol | Revocation requires an anchor intent, a ledger invalid event, and a final anchor checkpoint. | OWNER APPROVAL REQUIRED |
| OD-54 | Missing versus invalid | Missing, unavailable, and invalid states are distinct. All block restore. | DESIGN DECIDED |
| OD-55 | Backup identity | `backup_id` is generated after a successful dump and is never reused. | DESIGN DECIDED |
| OD-56 | Remote hash verification | Remote hash requires read-back. Provider ETag is not trusted as SHA-256 unless proven. | DESIGN DECIDED |
| OD-57 | Checkpoint retention | Retain all checkpoints for the audit period. Deleting the latest checkpoint makes the state unknown or blocked. | OWNER APPROVAL REQUIRED |
| OD-58 | Revocation state machine | The six revocation states and crash matrix define revocation progress. No incomplete state permits restore. | DESIGN DECIDED |
| OD-59 | Restore/revocation serialization | A verified independent CAS or lease primitive is required. Until verified, race-safe serialization is BLOCKED. | OWNER APPROVAL REQUIRED |
| OD-60 | Anchor sequence scope | Anchor sequence is per backup. A global sequence is a future option, not a requirement. | OWNER APPROVAL REQUIRED |
| OD-61 | Anti-rollback witness | Strong rollback detection requires an independent witness. Without one, anti-rollback is detection-limited. | OWNER APPROVAL REQUIRED |
| OD-62 | Canonical numeric limits | Sequence fields use safe integers only. Larger values require decimal strings or a new schema version. | DESIGN DECIDED |
| OD-63 | Atomic overwrite prevention | Conditional object writes are required. If unavailable, the path is UNVERIFIED or BLOCKED. | OWNER APPROVAL REQUIRED |
| OD-64 | Restore gate fencing | A fencing token or equivalent primitive is required to prevent an expired lease holder from applying restore. | OWNER APPROVAL REQUIRED |
| OD-65 | Ledger atomic uniqueness | `backup_id` uniqueness requires an atomic ledger primitive. Without one, the path is BLOCKED. | OWNER APPROVAL REQUIRED |

## 28. Final Status

Overall: DESIGN REVISION COMPLETE (bounded V9.3 corrections after independent review).

Status by area:

| Area | Status |
|---|---|
| Trust model and threat analysis | DESIGN READY |
| Backup Ledger architecture | DESIGN READY |
| Trust Anchor architecture | DESIGN READY |
| Anchor schema and hash chain definition | DESIGN READY |
| Anchor sequence atomic allocation | BLOCKED (requires verified atomic primitive) |
| Independence requirements | DESIGN READY |
| Read-back protocol | DESIGN READY |
| Backup validity state machine | DESIGN READY |
| Revocation protocol | DESIGN READY |
| Revocation state machine | DESIGN READY |
| Restore/revocation race serialization | BLOCKED |
| Canonicalization specification | DESIGN READY |
| Canonicalization edge-case vectors | DESIGN READY |
| Missing, unavailable, and invalid states | DESIGN READY |
| Anti-rollback and witness guarantees | DESIGN READY, detection-limited |
| GitHub as Trust Anchor | UNVERIFIED |
| B2 as Trust Anchor | UNVERIFIED |
| Free-tier fit | UNVERIFIED |
| Atomic overwrite prevention | UNVERIFIED |
| Read-only feasibility checks | NOT TESTED |
| Implementation | NOT AUTHORIZED |
| V8.4 | UNCHANGED |

No commit or push was performed while writing this file. No SQL, database, Aiven, Telegram, backup, restore, or prune operation was performed. V8.4 and the local validation report remain unchanged. phase_a_evidence.patch remains untracked and unchanged. This document is a design and feasibility assessment, not implementation authorization or final approval.