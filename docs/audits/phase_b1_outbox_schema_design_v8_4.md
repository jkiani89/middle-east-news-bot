# Phase B-1 — Telegram Outbox Design V8.4 (Bounded Corrections to V8.3: Backup Event Order, Trust-Anchor Valid Event, Full-Restore Clean Target)

Status: Bounded design correction to V8.3 — NOT implementation authorization; NOT final approval
Repository: jkiani89/middle-east-news-bot
Branch: phase-a-atomic-article-claim
HEAD expected and observed at start: 40a09efab43e28251c14b96d7cbc42e0c42c058b
Parent: c1fbeceead2b332a8ca2e8085a38ce43b61df043
Baseline documents: `docs/audits/phase_b1_outbox_schema_design_v8.md`, `_v8_1.md`, `_v8_2.md`, `_v8_3.md`
Review date: 2026-12-22
Scope: Design only. Only the three corrections requested by the owner review are made. No code, SQL, migration, database or Aiven connection, Telegram, backup, restore, prune, secret change, package change, commit, or push.

Evidence classes: VERIFIED IN CODE, VERIFIED IN DOCUMENTATION, VERIFIED LOCALLY, VERIFIED ON AIVEN, INFERRED, UNVERIFIED. In this phase VERIFIED LOCALLY is limited to Git status, file existence, and SHA-256 of the untracked patch. No database, SQL, backup, restore, or test was run.

---

## 1. Purpose and Result

V8.4 corrects exactly three defects identified in the owner review of V8.3:

1. **Backup event order/hash source.** `backup_upload_verified` must compare the remote file read-back hash against the hash computed in `backup_hash_verified`, not against a manifest that does not exist yet. `manifest_created` must then embed and cross-check the same verified file hash.
2. **Trust Anchor and `backup_valid`.** The `backup_valid` event itself must be written to the ledger, read back, checkpointed in the independent Trust Anchor, and read back from the anchor before a backup is advertised as restorable. No state where a backup is called valid while its latest validity event is not anchored.
3. **Real Full Restore target state.** `pg_restore --clean` drops only archive objects; post-backup extra objects can remain. Path A (Full Database Restore) therefore requires a known-clean/compatible target, an explicit verified cleanup of extra objects, or it is BLOCKED. The full design now states what must be true of the target, how extra/incompatible objects are handled, and that inability to clean/verify blocks restore.

All other V8.3 decisions are preserved. OD-1 through OD-44 remain unchanged; one new decision OD-45 records the clean-target/cleanup policy. No existing file is modified.

Final status: **DESIGN REVISION COMPLETE (bounded V8.4 corrections)**; Full Restore on Aiven remains **BLOCKED / UNVERIFIED EXTERNAL DEPENDENCY**; Outbox Schema Restore on Aiven remains UNVERIFIED.

---

## 2. Baseline

| Item | Observed |
|---|---|
| Branch | `phase-a-atomic-article-claim` |
| HEAD | `40a09efab43e28251c14b96d7cbc42e0c42c058b` |
| HEAD parent | `c1fbeceead2b332a8ca2e8085a38ce43b61df043` |
| Tracked modified/staged files | none |
| Untracked files before V8.4 | `phase_a_evidence.patch` |
| `phase_a_evidence.patch` SHA-256 | `f33464e6c9184377d82f9442f63640e4cffd08f585cd15f9709ad63031ca1c3c` |
| V8.3 file | exists, tracked at HEAD, 95522 bytes, unchanged |
| V8/V8.1/V8.2 | unchanged |

All records above are VERIFIED LOCALLY. Baseline matches. `scripts/backup_outbox.sh` does not exist in the repository (VERIFIED IN CODE from previous inspection); current `scripts/backup.sh` produces a full `pg_dump -Fc` archive with no manifest/hash registration (VERIFIED IN CODE).

---

## 3. Correction 1 — Backup Event Order and Hash Source

### 3.1 Defect in V8.3 §12

V8.3 ordered `backup_hash_verified → backup_upload_verified → manifest_created`, but its `backup_upload_verified` condition compared the remote SHA-256 to the manifest hash, while the manifest did not exist until the later `manifest_created` event. The transition was circular/undefined.

### 3.2 Corrected rules

- The authoritative file hash produced by `backup_hash_verified` is named `verified_file_sha256` for the remainder of the workflow. It is a lowercase hex SHA-256 over the exact dump bytes, computed after the local file is closed/fsynced and re-read from disk.
- `backup_upload_verified` validates the remote stored object against `backup_hash_verified.backup_file_sha256` and `backup_hash_verified.backup_file_size` (NOT against any manifest). It records the `backup_hash_verified` event ID/hash it relies on, the remote object key, remote size, and remote read-back SHA-256.
- `manifest_created` builds the immutable manifest using `backup_file_sha256` equal to `verified_file_sha256` and `backup_file_size` equal to the verified size. After storing the manifest and reading it back, it canonicalizes the manifest and verifies `manifest.backup_file_sha256 == backup_hash_verified.backup_file_sha256` and `manifest.backup_file_size == backup_hash_verified.backup_file_size`. Any mismatch → `backup_invalid`.
- `manifest_registered` registers the canonical manifest hash in the ledger and anchors it; it does not change file hashes or re-derive them from the manifest.
- `backup_valid` (see §4) must reference the exact event IDs/hashes of `backup_hash_verified`, `backup_upload_verified`, `manifest_created`, and `manifest_registered`, and require all recorded file size/hash and manifest hash values to agree.

### 3.3 Corrected event conditions (supersedes V8.3 §12 for these rows)

| Event | Required condition | Hash/source checked | State after event |
|---|---|---|---|
| `backup_created` | Dump exit 0; file exists; size > 0; `pg_restore --list` exit 0 with non-empty TOC | Size/TOC; no SHA yet | `created` (not restorable) |
| `backup_hash_verified` | Re-read local closed/fsynced file; SHA-256 and size recomputed; record `backup_file_sha256`/size; deterministic canonicalization not applicable to raw file bytes | Local disk bytes (not memory) | `hashed` (not restorable) |
| `backup_upload_verified` | Upload object; read back remote bytes (download/stream) and recompute SHA-256/size; require `remote_sha256 == backup_hash_verified.backup_file_sha256` and `remote_size == backup_hash_verified.backup_file_size`; provider checksum may corroborate only | `backup_hash_verified` event (manifest not yet created) | `uploaded_verified` (not restorable) |
| `manifest_created` | Build immutable manifest with `backup_file_sha256 = backup_hash_verified.backup_file_sha256`, `backup_file_size = backup_hash_verified.backup_file_size`; canonicalize `json-c14n-v1`; compute `manifest_sha256`; store; read back manifest; verify canonical hash and cross-check manifest file fields against `backup_hash_verified` | Manifest read-back + `backup_hash_verified` fields | `manifest_created` (not restorable) |
| `manifest_registered` | Append/read-back ledger event with `manifest_sha256`; anchor checkpoint (manifest registration checkpoint) written and read back; verify event hash/chain | Ledger + Trust Anchor read-back; manifest hash matches ledger | `manifest_registered` (not restorable) |
| `backup_valid` | All prior events valid; latest state for backup_id; manifest/registered anchored; file hash/size match across `backup_hash_verified`, `backup_upload_verified`, `manifest_created`; no `backup_invalid`/conflict | Cross-check all prior event hashes; see §4 anchoring requirement | `valid_unanchored` → `valid_restorable` only after §4 anchor read-back |
| `backup_invalid` | Any check failure, hash/size/field mismatch, missing read-back, conflict, invalidation of previously valid backup | Reason + failed step + evidence hashes | `invalid` terminal for backup_id; never restorable |

Transition chain: `created → hashed → uploaded_verified → manifest_created → manifest_registered → valid_unanchored → valid_restorable`; any failure reaches `invalid`. No manifest edit to express any state. If `manifest_created` fails or its fields disagree with `backup_hash_verified`, the backup cannot become valid.

---

## 4. Correction 2 — `backup_valid` Must Be Ledger- and Anchor-Effective

### 4.1 Rule

A backup becomes restorable only when **all** of the following are true after a read-back:

1. The latest state event for `backup_id` in the durable ledger is `backup_valid`.
2. The `backup_valid` event was appended, read back from the ledger, its canonical event hash/chain recomputed and matched, and its event ID/hash is recorded.
3. A Trust Anchor checkpoint covering the `backup_valid` event's `(backup_id, event_seq, event_hash)` was written to the independent anchor store and read back from that store; the anchor record itself was verified (hash/actor/incident/backup reference).
4. The immutable manifest read-back hash equals `manifest_registered`/`backup_valid` references and the file read-back hash equals the manifest file hash.
5. Restore preflight repeats checks 1–4 independently; a valid backup without anchored `backup_valid` is NOT restorable.

### 4.2 Exact sequence

1. Append `backup_valid` event to ledger with references to `backup_created`, `backup_hash_verified`, `backup_upload_verified`, `manifest_created`, `manifest_registered` event IDs/hashes, file hash, size, and manifest hash.
2. Read back the appended event from durable ledger storage; recompute canonical event hash and chain; require match. If read-back fails: backup is NOT restorable; state remains `valid_unanchored`/blocked; retry same event_id/hash or mark invalid; never advertise valid.
3. Write the independent Trust Anchor checkpoint for `backup_valid`: anchor record must include `backup_id`, `event_seq`, `event_hash`, `parent_event_hash` (if anchor schema includes), `checkpoint_time`, `actor`, anchor record hash/signature; separate authority/credential from ledger writer.
4. Read back the anchor checkpoint from the independent anchor store; verify its integrity/actor and require anchored `event_seq`/`event_hash` exactly match the read-back `backup_valid` event.
5. Only after steps 1–4 succeed, mark effective state `valid_restorable`. No additional ledger event after `backup_valid` is required (avoids anchor recursion); the anchor checkpoint is the independent effectuation record, and restore preflight verifies both.
6. If anchor write/read-back fails: state is `valid_unanchored`, backup is NOT restorable, gate/restore remains blocked for this backup; retry the same anchor checkpoint (same event seq/hash). Do not append a second `backup_valid` with a different id/hash for the same backup_id. If the anchor cannot be recovered, mark `backup_invalid` (which itself must be ledgered/anchored when possible) or keep blocked; never restore.
7. If a later `backup_invalid` event is appended (tamper/corruption discovered), it must likewise be ledgered/anchored to supersede validity; until anchored, behavior is fail-closed (not restorable if any uncertainty). Restore preflight requires latest anchored state event valid.

### 4.3 Effective state model

| Effective state | Ledger state | Anchor condition | Restorable? |
|---|---|---|---|
| `valid_unanchored` | Latest event `backup_valid`, read-back verified | No verified checkpoint covering `backup_valid` event | NO |
| `valid_restorable` | Latest event `backup_valid`, read-back verified | Verified read-back checkpoint covers exact `backup_valid` `(backup_id, seq, event_hash)` | YES, after full restore preflight |
| `invalid` | Latest event `backup_invalid` (or conflict) | Invalid is terminal; anchor if available; any uncertainty = not restorable | NO |
| `unknown` | Ledger/anchor unavailable or mismatch | Cannot verify | NO (BLOCKED) |

This closes the gap where `backup_valid` was recorded in the ledger without independent anchoring or where validity was claimed before read-back.

---

## 5. Correction 3 — Full Restore Requires a Clean/Known-Compatible Target

### 5.1 Problem

V8.3 correctly notes `pg_restore --clean` only drops objects present in the archive. Objects created after backup (new tables, columns, schemas, functions, sequences, indexes, types, triggers, extensions differences, extra data) survive `--clean`. A restore into such a database is not a true restore to backup time and can leave mixed schema/data, duplicate or inconsistent objects, and broken migration state. This is especially serious for Disaster Recovery claims.

### 5.2 Target states allowed for Path A

Path A (Full Database Restore) is allowed only in one of these target modes:

- **Mode A-Clean: verified empty/known-clean target.** The target database contains no non-extension user objects, or contains exactly the objects that the verified archive will drop/recreate with no additional user objects and no incompatible extension state. The operator must prove this before restore by comparing target catalog inventory against the verified archive TOC/expected baseline. For the strongest form, use an empty database created from `template0` (if policy and permissions allow) — but no second PostgreSQL service, no fork, no paid plan, and no second Outbox/Restore DB is assumed or allowed; whether Aiven permits such clean target handling is UNVERIFIED and part of why Path A is BLOCKED on Aiven.
- **Mode A-InPlaceClean: existing DB after explicit verified cleanup.** Before restore, the operator produces a deterministic cleanup plan that removes every user object not present in the verified archive (and handles changed extensions/objects that would conflict). Cleanup is destructive, executed only with gates closed and ledger events/checkpoint, preferably in a transaction scoped to the cleanup phase. Only after cleanup completes and the target inventory matches "archive objects only (plus approved pre-existing extensions)" may restore start. Cleanup plan must not drop system objects, extension-owned objects without explicit owner approval, or objects outside the restore target; if any required cleanup cannot be executed by the restore identity, Path A is BLOCKED.
- **Mode A-NoExtra:** In-place restore without cleanup is allowed ONLY if preflight proves there are zero extra/incompatible user objects beyond the archive and the restore identity can drop/recreate all archive objects/owners/ACL/extensions. If any extra/incompatible object exists, `--clean` alone is not acceptable.

If none of A-Clean, A-InPlaceClean, or A-NoExtra can be established and verified, **Full Restore is BLOCKED**. Do not run `--clean` over a database with unknown/extra objects and call it a successful disaster recovery.

### 5.3 Preflight comparison procedure (read-only inventory)

1. From verified archive: `pg_restore --list` → TOC inventory: schemas, tables, sequences, functions, types, indexes, constraints, triggers, extensions, ACL/owner entries, migration objects.
2. From target: query catalogs (`pg_namespace`, `pg_class`, `pg_proc`, `pg_type`, `pg_extension`, `pg_trigger`, `pg_constraint`, `pg_default_acl`, `pg_auth_members`/role existence) → current user object inventory, owners, extension list/versions. No row content or secrets.
3. Compute set differences: archive-only (will be created/restored), target-only (extra objects not in archive), changed/conflicting (same name different type/owner/definition; extension version mismatch). Record inventory hashes and counts in incident ledger.
4. If target-only or conflicting objects exist: choose Mode A-Clean (clean target) or Mode A-InPlaceClean (cleanup plan) with owner approval; otherwise block. If archive-only objects already exist, `--clean` handles them only if restore identity has DROP/owner privilege; if not, block.
5. Extensions: compare archive extension create/objects with target. If target has an extension/version not in archive or archive expects creation and target differs, decide explicit handling (owner-approved pre-step or block). Do not drop/downgrade extensions silently; superuser/extension restrictions may block (Aiven).
6. Apply mode-specific pre-restore criteria; do not require post-restore equality before the restore:

- A-Clean: Before restore, verify that the target is empty of non-approved user objects (or contains only explicitly approved baseline objects/extensions that the restore procedure is proven to preserve safely). Record the clean-target inventory and its hash. Do NOT require the empty target to equal the archive TOC before restore. Restore may start only after this clean-state check and the required ownership/ACL/extension preflight pass.

- A-InPlaceClean: Before restore, execute the owner-approved cleanup plan for every target-only or incompatible object. The resulting target must match the cleanup plan's declared pre-restore baseline: no unapproved target-only objects, no unresolved conflicts, and only explicitly approved objects/extensions/roles may remain. Archive objects already present in the target are not by themselves a reason to fail; they must be handled by the documented restore operation (including DROP/recreate where applicable), and the restore identity must have the required privileges. Record and verify the post-cleanup inventory before starting restore.

- A-NoExtra: Before restore, prove that the target contains no extra or incompatible user objects beyond the archive's expected object set and approved baseline objects; verify that the restore identity can replace/recreate the archive objects and apply required owners/ACL/extensions. If any extra or incompatible object is found, this mode is disallowed; choose A-Clean/A-InPlaceClean or block.

- Post-restore (all modes): Only after restore completes successfully, compare the resulting target inventory against the archive's expected state, allowing only explicitly approved extensions/roles and documented platform-managed objects. Verify schemas, relations, sequences, functions, types, indexes, constraints, triggers, migration state, ownership, ACL/default privileges, and extension names/versions as applicable. Record inventory hashes and results. Any unexplained difference, failed ownership/ACL restoration, or extension mismatch keeps the gate closed and the restore unverified. "--clean --if-exists" is never claimed to remove objects absent from the archive.

### 5.4 Cleanup phase rules

- Cleanup is an explicit phase before restore, with its own ledger event/evidence: operator, approval, inventory of objects to drop (hashed), method, transaction boundary, start/end, exit/result.
- Gate remains closed. External switch off, runners quiesced, DB gate closed. Backup manifest/ledger/anchor valid. Ledger/anchor must be available; failure stops cleanup/restore.
- Prefer a single transaction for cleanup; if multi-object DDL cannot be transactional or fails midway, DB is dirty/unknown; do NOT continue blindly to restore; inspect and retry cleanup/restore via verified plan or mark blocked. No partial cleanup+restore accepted.
- Do not use `--no-owner`/`--no-privileges` to bypass cleanup/restore privilege errors. If cleanup requires privileges the identity lacks (including superuser-only extension operations), Path A is BLOCKED.
- After cleanup, if restore fails, target may be empty/partial; gate stays closed; recovery follows V8.3 §18: verified restore/clean-state retry only, no blind continuation, no gate reopen until complete post-verification.

### 5.5 Aiven status consequence

On Aiven, customer superuser is absent (B-1D historical), and the ability to create a clean target DB without violating single-DB/free constraints, drop all user/extension objects, or restore ownership/ACL across all owners is UNVERIFIED. Therefore **Full Database Restore on Aiven remains BLOCKED / UNVERIFIED EXTERNAL DEPENDENCY**. No definitive production command is added. Outbox Schema Restore (Path B) targets only the `outbox` schema with a verified Outbox TOC; public/post-backup objects outside `outbox` are out of its scope and must not be touched; its preflight separately verifies Outbox-only TOC. Full restore remains the only path responsible for whole-database extra objects.

---

## 6. Updated Failure/Status Notes

| Scenario | V8.4 required handling |
|---|---|
| Remote hash checked before manifest exists | `backup_upload_verified` compares remote hash to `backup_hash_verified.backup_file_sha256`; `manifest_created` cross-checks its fields with same hash; mismatch invalid. |
| Manifest created but registration/anchor fails | Backup remains not restorable; ledger/anchor fail closed; no `backup_valid` effective state. |
| `backup_valid` ledgered but anchor write/read-back fails | Effective state `valid_unanchored`; not restorable; retry same anchor checkpoint for same event; no new validity id; if unrecoverable, blocked/invalid. |
| `backup_valid` anchored but manifest/file read-back mismatch | Not restorable; mark invalid; investigate; no restore. |
| Target has post-backup extra objects and `--clean --if-exists` run | Invalid disaster recovery; preflight must catch via inventory comparison; requires clean mode/cleanup or BLOCKED. |
| Cleanup fails midway | Gate closed; DB dirty/partial; no blind restore; verified recovery/retry or blocked. |
| Clean target creation not possible/unknown | Path A BLOCKED; no second DB/fork/superuser assumption. |
| Full restore on Aiven | BLOCKED / UNVERIFIED EXTERNAL DEPENDENCY; no production command. |

---

## 7. Preserved Decisions and Non-Changes

- Preserved: OD-1..OD-44 unchanged; V8/V8.1/V8.2/V8.3 unchanged; single-database Outbox; no 2PC/Prepared Transactions; B-1C scope unchanged (Immediate public, Immediate admin_preview, Daily Report channel, Daily Report admin_summary, Scheduled slot channel, Slot admin report, Scheduled Daily Card, Flag Alert after stable batch identity); out-of-scope paths unchanged; `unknown` never auto-retried; ambiguous fails closed; `original_text`/`ai_payload` never deleted; no paid service/trial/plan change; function-only runtime, separated backup/restore roles, UUID epoch, incident/candidate semantics, ledger/anchor, quiescence, limited deadlock claim, restore option rules, ownership/ACL verification, full restore blocked on Aiven.
- New owner decision: **OD-45 — Full Restore clean-target policy**: Mode A-Clean / Mode A-InPlaceClean / Mode A-NoExtra; cleanup plan requires owner approval; if none provable, Path A BLOCKED. Status: OWNER APPROVAL REQUIRED for Mode A-InPlaceClean/clean-target operational procedure; AIVEN UNVERIFIED/BLOCKED. Reason: `--clean` does not remove post-backup objects; true DR requires exact target consistency. Effect: security/evidence integrity up; availability lower (full restore blocked until clean target verified). External dependency: Aiven clean-target/DB-drop/restore privileges and single-DB policy interpretation.
- No code, SQL, migration, backup, restore, prune, Aiven/DB connection, Telegram, secret/config change, parameter change, package install, commit, or push was performed in this phase.
- Only new file: `docs/audits/phase_b1_outbox_schema_design_v8_4.md`. `phase_a_evidence.patch` untouched; SHA-256 remains `f33464e6c9184377d82f9442f63640e4cffd08f585cd15f9709ad63031ca1c3c` (verified before writing).

---

## 8. Acceptance Criteria and Final Status

V8.4 is acceptable as a bounded correction when:

1. `backup_upload_verified` compares remote read-back hash/size to `backup_hash_verified`, not to a not-yet-created manifest; `manifest_created` cross-checks the same verified file hash; transition table explicit.
2. `backup_valid` is ledgered/read back and then independently anchored in Trust Anchor and anchor-read-back verified; effective restorable requires anchor coverage of exact `backup_valid` seq/hash; no valid-without-anchor state.
3. Full Restore target cleanliness modes (A-Clean, A-InPlaceClean, A-NoExtra) defined; extra/incompatible post-backup objects inventory/difference and cleanup/failure/blocked rules defined; `--clean` limitation explicitly acknowledged; if cannot clean/verify target, Full Restore BLOCKED; Aiven remains BLOCKED.
4. OD-1..OD-44 preserved; new OD-45 recorded; B-1C scope/constraints preserved; no unverified Aiven/B2 claims; no other file changed; no commit/push.
5. Only three requested corrections changed; no reopening of prior decisions or broad redesign.

**Final Status: DESIGN REVISION COMPLETE (bounded V8.4 corrections).** Full Database Restore on Aiven remains **BLOCKED / UNVERIFIED EXTERNAL DEPENDENCY**; Outbox Schema Restore/Aiven and B2 remain UNVERIFIED. This is not final design approval and not implementation authorization.
