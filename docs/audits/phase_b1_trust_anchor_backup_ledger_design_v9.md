# Phase B-1 — Trust Anchor and Backup Ledger Design V9 (Read-only Feasibility)

Status: Read-only design and feasibility assessment — NOT implementation authorization; NOT final approval
Repository: jkiani89/middle-east-news-bot
Branch: phase-a-atomic-article-claim
Baseline commit: 5241de5a8634e65972b5fb432b9b666660d9d3e5
Related documents:
- docs/audits/phase_b1_outbox_schema_design_v8_4.md
- docs/audits/phase_b1_local_restore_validation_report.md
Date: 2026-12-22
Scope: Design only. No SQL, migration, code, database connection, backup, restore, Aiven access, Telegram access, package installation, commit, or push.

Evidence classes used: VERIFIED IN CODE, VERIFIED IN DOCUMENTATION, VERIFIED LOCALLY, VERIFIED ON AIVEN, INFERRED, UNVERIFIED. No VERIFIED ON AIVEN claim is made. No external write test was performed in this phase.

---

## 1. Purpose and Result

V9 answers one question: how can the system prove that a backup is the exact backup that was previously created, hashed, uploaded, manifested, and declared valid, and that its history was not rewritten, rolled back, replayed, or deleted?

V9 does not implement the ledger or anchor. It defines the minimum architecture, independence rules, failure behavior, cost limits, and read-only checks needed before any implementation.

Core results:

- A hash chain alone is not enough. It detects accidental or unauthorized changes only if at least one independent checkpoint survives.
- Backup Ledger and Trust Anchor must be separate trust domains. Two copies in the same account or credential are not independent.
- `valid_restorable` is a derived state, not a stored flag. It requires successful file, manifest, ledger, and anchor read-backs.
- Missing data is not proof of safety. A missing ledger event, manifest, or anchor makes the backup not restorable.
- GitHub and B2 are candidates only. Their actual append-only, retention, deletion, and read-back behavior is UNVERIFIED.
- No paid service, plan upgrade, or new infrastructure is proposed.

## 2. Baseline

| Item | Value |
|---|---|
| Branch | phase-a-atomic-article-claim |
| HEAD | 5241de5a8634e65972b5fb432b9b666660d9d3e5 |
| V8.4 SHA-256 | bee54dad7c508de575068aad567b34fb8288f1ae1b17bd635c6ab45409d9cdad |
| Local validation report SHA-256 | c26b1a23b45ee4d4933f7e3d555ded0cd71ffe4ba49832fc5f6d108726751b79 |
| phase_a_evidence.patch SHA-256 | f33464e6c9184377d82f9442f63640e4cffd08f585cd15f9709ad63031ca1c3c |
| Tracked modified files | none |

All values above are VERIFIED LOCALLY.

## 3. Scope and Non-Goals

In scope:

- Architecture for an independent Backup Ledger.
- Architecture for an independent Trust Anchor.
- Event model, hash chain, checkpoint model, and read-back protocol.
- State machine for backup validity.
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
- VERIFIED LOCALLY: commands run in this workspace, including PostgreSQL 18.7 local validation.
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
- backup_valid_anchored (optional effectuation marker; see Section 12)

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

`previous_event_hash` for the first event is a fixed, versioned genesis value. The genesis value must be recorded in the design and must not be secret.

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
- ledger_event_seq
- ledger_event_hash
- ledger_root_or_latest_hash
- checkpoint_created_at
- actor
- anchor_record_hash

Minimum behavior:

- The anchor is append-only from the application's point of view.
- The anchor is read back after every write.
- The anchor is stored and read through a different credential or authority than the ledger writer.
- The anchor checkpoint must cover the exact `backup_valid` event sequence and hash.
- The anchor must be queryable even if the ledger writer is compromised.
- The anchor must not be the only copy of the backup or manifest.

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

## 12. Backup Validity State Machine

Effective states:

- created
- hashed
- uploaded_verified
- manifest_created
- manifest_registered
- valid_unanchored
- valid_restorable
- invalid
- unknown

Rules:

- `valid_unanchored` means the ledger has a valid `backup_valid` event, but the anchor checkpoint has not been read back successfully. It is not restorable.
- `valid_restorable` requires all conditions in Section 12.1.
- `invalid` is terminal for that backup ID.
- `unknown` means the ledger or anchor cannot be read or verified. It is not restorable.
- A later `backup_invalid` event supersedes `backup_valid`.
- If the anchor is behind the ledger, the backup is `valid_unanchored`, not restorable.
- If the ledger is behind the anchor, the state is `unknown` until reconciled.

### 12.1 Conditions for `valid_restorable`

All of the following must be true after independent read-back:

1. The backup file SHA-256 and size match `backup_hash_verified`.
2. The remote object SHA-256 and size match the same values.
3. The manifest exists, is immutable, and its file hash and size match the verified file hash and size.
4. The manifest canonical hash matches `manifest_registered`.
5. The ledger chain is valid from genesis to the latest event.
6. The latest ledger state event is `backup_valid`.
7. The `backup_valid` event references the exact manifest hash and file hash.
8. The Trust Anchor checkpoint covers the exact `backup_valid` event sequence and hash.
9. The anchor read-back succeeds and its record hash is valid.
10. No later `backup_invalid` event exists.
11. Restore preflight repeats all checks independently.

## 13. Threat Analysis

### 13.1 Hash Chain Alone

A hash chain proves that events are internally consistent. It does not prove that the whole chain is the original chain. An attacker with write access to the ledger store can replace the entire history and recompute all hashes. The chain will still verify.

Mitigation:

- Keep an independent checkpoint outside the ledger writer's control.
- Make the checkpoint small and easy to compare.
- Detect sequence gaps and unexpected resets.
- Treat a reset or missing history as failure, not as an empty valid state.

### 13.2 Ledger Rewrite

If the ledger store is compromised, the attacker can rewrite events. If the anchor is independent and survives, the mismatch is detectable.

Residual risk:

- If both stores are compromised, detection fails.
- If the anchor is deleted, the system must fail closed and require owner-approved recovery.

### 13.3 Replay

Replay can occur if an old event or checkpoint is presented again.

Mitigations:

- Monotonic sequence numbers.
- Event IDs that are unique per backup ID.
- Checkpoint sequence comparison.
- Reject a checkpoint that is older than the last accepted checkpoint.
- Record actor and time, but do not trust time alone.

### 13.4 Rollback

A partial write or failed transaction can leave a ledger or anchor in an inconsistent state.

Mitigations:

- Use transactional append where the store supports it.
- Use unique event IDs to make retries idempotent.
- Re-read after every write.
- If read-back fails, mark the state unknown and stop.
- Do not continue a restore on an uncertain ledger state.

### 13.5 Deletion

Deletion of a file, manifest, ledger event, or anchor must never be interpreted as success.

Mitigations:

- Missing required data means not restorable.
- A deleted anchor means `valid_unanchored` or `unknown`, not valid.
- A deleted ledger means unknown and blocked.
- Deletion of an old backup must be a separate, explicit, recorded operation and must not affect evidence for newer backups.

### 13.6 Credential Loss

If ledger or anchor credentials are lost:

- The affected store becomes unreadable or unwritable.
- The system must fail closed.
- Recovery requires owner-approved credential re-establishment.
- The new credential must not be assumed to have the same history.
- Prior anchor continuity may be broken; this must be recorded as an incident.
- No automatic fallback to a weaker store is allowed.

## 14. Failure and Availability Analysis

| Failure | Required behavior |
|---|---|
| Ledger unavailable | Backup state unknown; gate closed; no restore |
| Anchor unavailable | `valid_unanchored` or unknown; not restorable |
| Ledger write succeeds but read-back fails | Unknown; retry same event ID or block |
| Anchor write succeeds but read-back fails | Not restorable; retry same checkpoint |
| Ledger and anchor disagree | Unknown; block and investigate |
| Anchor older than ledger | Not restorable |
| Ledger older than anchor | Unknown; possible rollback or tampering; block |
| Manifest missing | Invalid |
| Manifest hash mismatch | Invalid |
| Backup file hash mismatch | Invalid |
| Duplicate event ID | Detect and treat as replay or idempotent retry |
| Delayed anchor | Not restorable until anchor catches up |
| Deleted anchor | Blocked; owner-approved recovery |
| Deleted ledger | Blocked; owner-approved recovery |
| Credential loss | Blocked; owner-approved recovery |

No failure path may open the delivery gate.

## 15. GitHub as Candidate Trust Anchor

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

## 16. B2 as Candidate Trust Anchor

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

## 17. Free-Tier Cost and Limits

Rules:

- No paid service, trial, plan upgrade, or new paid dependency.
- Use only existing free capacity.
- Ledger and anchor records must be small.
- Avoid frequent polling or large reads.
- Prefer event-driven checkpoints over periodic full scans.
- Count API requests and storage in design review.
- If free-tier limits prevent safe operation, the affected path is BLOCKED, not upgraded.

No cost estimate is presented as verified. Actual capacity and pricing must be checked by the owner before use.

## 18. Read-Only Feasibility Checks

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

No external API call was made for these checks.

## 19. Acceptance Criteria

V9 is acceptable as a read-only design when all of these are true:

1. Ledger and anchor are defined as separate trust domains.
2. Hash chain limitations are explicitly documented.
3. `valid_restorable` requires file, manifest, ledger, and anchor read-back.
4. Missing data is defined as not restorable.
5. Replay, rollback, deletion, and credential loss are addressed.
6. GitHub and B2 are candidates with UNVERIFIED status.
7. Free-tier constraints are explicit.
8. No paid service or upgrade is proposed.
9. Read-only checks are listed but not executed.
10. Verified and unverified claims are separated.
11. V8.4 remains unchanged.
12. No implementation or Production change is authorized.

## 20. Status Matrix

| Item | Status |
|---|---|
| Trust model definition | DESIGN READY |
| Backup Ledger architecture | DESIGN READY |
| Hash chain model | DESIGN READY, with stated limitation |
| Trust Anchor architecture | DESIGN READY |
| Independence requirements | DESIGN READY |
| Read-back protocol | DESIGN READY |
| Backup validity state machine | DESIGN READY |
| Threat analysis | DESIGN READY |
| GitHub as Trust Anchor | UNVERIFIED |
| B2 as Trust Anchor | UNVERIFIED |
| Free-tier fit | UNVERIFIED |
| Read-only feasibility checks | NOT TESTED |
| Ledger implementation | NOT STARTED |
| Anchor implementation | NOT STARTED |
| V8.4 compatibility | PRESERVED |

## 21. Preserved Decisions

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

## 22. Owner Decisions

New decisions only (OD-46+). OD-1 through OD-45 remain unchanged.

| Decision ID | Topic | Proposed decision | Status |
|---|---|---|---|
| OD-46 | Trust Anchor independence | Ledger and anchor must use separate credentials and preferably separate providers or accounts. Same-provider separation is weaker and must be labeled. | OWNER APPROVAL REQUIRED |
| OD-47 | No paid immutability features | Do not assume Object Lock, retention, or paid durability features. If free-tier immutability cannot be proven, the anchor path is BLOCKED. | OWNER APPROVAL REQUIRED |
| OD-48 | Missing data is not success | A missing ledger event, manifest, or anchor makes the backup not restorable. Silence or absence is never treated as validity. | DESIGN DECIDED |
| OD-49 | Hash chain limitation | Hash chains detect inconsistency but not full history replacement. An independent checkpoint is required. | DESIGN DECIDED |
| OD-50 | Credential loss recovery | Loss of ledger or anchor credentials blocks the affected path. Recovery requires owner approval and may break prior anchor continuity. | OWNER APPROVAL REQUIRED |
| OD-51 | Free-tier only | No paid service, plan upgrade, or new paid dependency is allowed for ledger or anchor. | DESIGN DECIDED |

## 23. Final Status

Overall: DESIGN REVISION COMPLETE (bounded V9 read-only feasibility).

Status by area:

| Area | Status |
|---|---|
| Trust model and threat analysis | DESIGN READY |
| Backup Ledger architecture | DESIGN READY |
| Trust Anchor architecture | DESIGN READY |
| Independence requirements | DESIGN READY |
| GitHub as Trust Anchor | UNVERIFIED |
| B2 as Trust Anchor | UNVERIFIED |
| Free-tier fit | UNVERIFIED |
| Read-only feasibility checks | NOT TESTED |
| Implementation | NOT AUTHORIZED |
| V8.4 | UNCHANGED |

No commit or push was performed in this phase. No SQL, database, Aiven, Telegram, backup, restore, or prune operation was performed. V8.4 and the local validation report remain unchanged. phase_a_evidence.patch remains untracked and unchanged. This document is a design and feasibility assessment, not implementation authorization or final approval.