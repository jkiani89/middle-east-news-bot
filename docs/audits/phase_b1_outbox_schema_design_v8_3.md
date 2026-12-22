# Phase B-1 — Telegram Outbox Design V8.3 (Restore Path Separation, Immutable Manifest, Limited Deadlock Claim, Ownership/ACL)

Status: Design revision — supersedes V8.2 for restore/backup/locking review only; NOT implementation authorization
Repository: jkiani89/middle-east-news-bot
Branch: phase-a-atomic-article-claim
HEAD expected and observed at B-1H.3 start: c1fbeceead2b332a8ca2e8085a38ce43b61df043
Parent: f45e6ac625ae96e28e18d4e9c9ede9545b73eddb
Baseline documents: docs/audits/phase_b1_outbox_schema_design_v8.md, phase_b1_outbox_schema_design_v8_1.md, phase_b1_outbox_schema_design_v8_2.md
Review date: 2026-12-22
Scope: Read-only design and documentation. No code, SQL, migration, database or Aiven connection, Telegram send, backup, restore, prune, secret/config change, package change, commit, push, PR, merge, or deploy.

Evidence classes: VERIFIED IN CODE, VERIFIED IN DOCUMENTATION, VERIFIED LOCALLY, VERIFIED ON AIVEN, INFERRED, UNVERIFIED.

- VERIFIED IN CODE means the cited repository file at baseline shows it. It does not prove secret values or runtime identity.
- VERIFIED IN DOCUMENTATION means a repository document or cited official PostgreSQL/GitHub/Aiven page states it.
- VERIFIED LOCALLY in this phase is limited to Git status, file existence, and SHA-256 of the untracked patch. No database, SQL, backup, restore, or test was run.
- VERIFIED ON AIVEN is used only for cited B-1D historical read-only facts. No Aiven connection was made here.
- A design option is not proof of Production behavior.

---

## 1. Executive Summary

V8.3 corrects four bounded ambiguities in V8.2 and fixes the backup/restore/manifest/locking contracts. It does not redesign Outbox, change B-1C scope, or reopen V8.1/V8.2 fixed decisions.

1. **Full Database Restore and Outbox Schema Restore are two separate paths.**
   - **Path A — Full Database Restore** applies only to the existing full `pg_dump -Fc` archive. It restores all schemas and objects with their original owners/ACL. `--role=outbox_owner` is forbidden for this path. Full restore requires a restore identity that can drop/create/restore every archived object with its original owner. On Aiven, customer superuser is absent and ownership/membership/extension privileges are not proven; therefore **Full Database Restore on Aiven is `BLOCKED` (UNVERIFIED EXTERNAL DEPENDENCY)**. No definitive Production command is proposed. The design is locally validatable with role fixtures, but not claimable on Aiven until evidence exists.
   - **Path B — Outbox Schema Restore** applies only when the archive itself is Outbox-only (`pg_dump --schema=outbox -Fc`) or a TOC list selects exactly the Outbox objects from a full archive. A full archive must never be treated as an Outbox archive without an inspected TOC filter. Path B uses `outbox_restore_executor`/dedicated login and `--role=outbox_owner` only for the Outbox TOC. It is design-ready and locally validatable; Aiven behavior remains UNVERIFIED.
2. **Immutable Backup Manifest.** The manifest is immutable after creation. Backup state is kept in Backup/Incident Ledger events, not by rewriting the manifest. `manifest_sha256 = SHA-256(canonical_manifest_without_manifest_sha256)` uses a versioned canonicalization (`json-c14n-v1`); an optional separate Envelope holds the hash and ledger reference, with no circular dependency. A backup is restorable only after `backup_valid` is recorded in the ledger/anchor and matches the immutable manifest and file hash.
3. **Limited deadlock claim.** The protocol only guarantees that the shared lock order of the Gate row and Delivery eliminates cycles caused by reversing those two locks. It does not claim all PostgreSQL deadlocks are impossible. Unique constraints, FK checks, triggers, SECURITY DEFINER internals, recovery and batch operations must be analyzed and tested separately. SQLSTATE `40P01`, lock timeout (`55P03`), serialization failure (`40001`), and commit-unknown behavior are defined; DB transaction retry never causes an HTTP retry.
4. **Restore failure and ownership/ACL.** Option compatibility is defined separately for Path A and Path B (archive, manifest, list, exit-on-error, single-transaction, no-owner, role, create, clean, if-exists, jobs, schema, TOC). In-place single-transaction restore is only proposed where compatible and locally proven; multi-phase restore keeps the gate closed, never accepts a partial stage, and rebuilds/retries only from a verified backup. Ownership and ACL verification differ for full DB (archive owners, possibly mixed) and Outbox (owner `outbox_owner`), and missing roles fail closed.

Path status summary:

| Area | Design status | Local validation | Aiven status |
|---|---|---|---|
| Full Database Restore | DESIGN READY (conditional, no Production command) | LOCALLY VALIDATABLE with role fixtures | **BLOCKED / UNVERIFIED EXTERNAL DEPENDENCY** |
| Outbox Schema Restore | DESIGN READY | LOCALLY VALIDATABLE | UNVERIFIED |
| Immutable Backup Manifest | DESIGN READY | LOCALLY VALIDATABLE | Provider storage UNVERIFIED |
| Locking / Deadlock scope | DESIGN READY (limited guarantee) | REQUIRES LOCAL CONCURRENCY TEST | UNVERIFIED |
| Restore failure handling | DESIGN READY | LOCALLY VALIDATABLE | UNVERIFIED |

Final status: **DESIGN REVISION COMPLETE** for the bounded V8.3 design, with explicit section-level `BLOCKED` / `UNVERIFIED EXTERNAL DEPENDENCY` markers. No implementation is authorized.

---

## 2. Baseline

Recorded before creating this document (VERIFIED LOCALLY):

| Item | Observed |
|---|---|
| Repository | `jkiani89/middle-east-news-bot` |
| Branch | `phase-a-atomic-article-claim` |
| HEAD | `c1fbeceead2b332a8ca2e8085a38ce43b61df043` |
| HEAD parent | `f45e6ac625ae96e28e18d4e9c9ede9545b73eddb` |
| Tracked modified files | none |
| Staged files | none |
| Untracked files before this document | `phase_a_evidence.patch` |
| `phase_a_evidence.patch` SHA-256 | `f33464e6c9184377d82f9442f63640e4cffd08f585cd15f9709ad63031ca1c3c` |
| V8 reference | `docs/audits/phase_b1_outbox_schema_design_v8.md` exists, 72614 bytes, tracked at HEAD unchanged |
| V8.1 reference | `docs/audits/phase_b1_outbox_schema_design_v8_1.md` exists, 142642 bytes, tracked unchanged |
| V8.2 reference | `docs/audits/phase_b1_outbox_schema_design_v8_2.md` exists, 129015 bytes, tracked unchanged |

HEAD and parent match the required baseline. No Git adjustment was made. No reference document was modified.

Current code facts used for compatibility (VERIFIED IN CODE):

- `scripts/backup.sh` produces a full `pg_dump -Fc` archive from `DATABASE_URL`; checks non-empty, validates with `pg_restore --list`, uploads via `rclone copy`, verifies remote byte size, deletes temp file. It has no SHA-256 manifest or independent registration.
- `scripts/restore.sh` uses `pg_restore -d "$SYNC_DB_URL" --clean --if-exists < "$TMP_PATH"` with `set -euo pipefail`; no `--single-transaction`, no explicit `--exit-on-error`, no manifest/hash/TOC check, no gate close, no role separation.
- `scripts/restore_drill.sh` uses `--no-owner --no-privileges --exit-on-error` only on a throwaway local DB and checks only `public` tables.
- `scripts/backup_outbox.sh` does NOT exist in the repository. `scripts/backup.sh`, `scripts/migrate_with_backup.sh`, `scripts/prune_backups.sh`, and `scripts/resolve_backup_storage.sh` are the only backup-related scripts found. No Outbox-specific archive exists today.
- `scripts/prune_backups.sh` is manual (`--yes`); no workflow invokes it.
- No workflow maps or checks `OUTBOX_PUBLISH_ENABLED`; all current Telegram paths are legacy.

---

## 3. Scope and Non-Goals

### 3.1 In scope for this revision

- Split full database and Outbox schema restore paths, including role/ownership limits.
- Immutable manifest structure, canonicalization, hash formula, backup ledger events, read-back sources.
- Limited lock/deadlock claim, deadlock sources analysis, error handling and retry rules.
- Restore option compatibility, failure/crash matrix, ownership/ACL verification, updated runbook.
- New owner decisions OD-33+ and external dependencies.

### 3.2 Non-goals

- No Outbox redesign, no schema/table/function creation, no code or script change, no migration.
- No implementation of backup/restore, no real backup/restore/prune, no live Aiven/B2/GitHub/Telegram access.
- No production command or procedure is authorized by this document.
- No claim of Aiven or B2 capability without evidence.
- No change to V8/V8.1/V8.2 files or `phase_a_evidence.patch`.

### 3.3 Preserved B-1C scope and constraints

Single database Outbox; no 2PC/Prepared Transactions; no second PostgreSQL service or Restore DB; no paid service/trial/plan change; no exactly-once claim; `unknown` never automatically retried; ambiguous outcome fails closed; Evidence preserved; `original_text` and `ai_payload` not deleted; B-1C scope unchanged: Immediate public, Immediate `admin_preview`, Daily Report channel, Daily Report `admin_summary`, Scheduled slot channel, Slot admin report, Scheduled Daily Card, Flag Alert after stable batch identity. Out of Outbox: Admin Operational Alerts, Dev/Test Alerts, Test/manual Daily Card scripts, Telegraph creation, News collection, AI analysis. Out-of-scope paths still must be stopped during incident by shared external fence or explicit disablement; they do not become Outbox Deliveries.

---

## 4. V8.2 Findings

| ID | V8.2 location | Finding | Class | Severity | V8.3 correction |
|---|---|---|---|---|---|
| F-01 | §19.1 | Example command combines full-archive restore with `--role=outbox_owner` for Outbox phase without defining how full archive becomes Outbox-only and how public/global objects are restored. | VERIFIED IN DOCUMENTATION (V8.2 text) | HIGH | Separate Full DB Restore (Path A) and Outbox Schema Restore (Path B); Path A forbids `--role=outbox_owner`; Path B requires Outbox-only archive or validated TOC. §5–§8. |
| F-02 | §19.1 | Full restore on Aiven not classified; implies restore role can handle all owners without proof. `avnadmin` limitations and absence of customer superuser not addressed. | VERIFIED IN DOCUMENTATION + history UNVERIFIED | HIGH | Full restore on Aiven marked BLOCKED/UNVERIFIED; no Production command; ownership/membership/extension requirements listed. §5, §8, §9. |
| F-03 | §17.2–17.3 | Manifest has mutable status fields (`pending_upload`, `uploaded_verified`, `valid`, `invalid`) inside the manifest; unclear whether rewriting manifest changes its hash; backup state stored in manifest. | VERIFIED IN DOCUMENTATION | HIGH | Manifest immutable; status only in ledger events; hash formula excludes own hash; separate envelope; events table. §10–§12. |
| F-04 | §17.2, §10 | Manifest hash circularity/registration ambiguity; read-back sources not fully separated (backup file vs manifest vs ledger vs anchor). | VERIFIED IN DOCUMENTATION | MEDIUM | Versioned canonicalization; `manifest_sha256` only in envelope/ledger; explicit read-back table with source and what each proves. §11, §13. |
| F-05 | §5.5, §7 | "Deadlock between gate and Delivery functions impossible by construction" is overbroad; constraints/FK/triggers/batch/recovery can still deadlock. | VERIFIED IN DOCUMENTATION | HIGH | Limited claim only for Gate/Delivery reverse order; full deadlock source analysis; SQLSTATE/retry rules; mandatory concurrency tests. §14–§16. |
| F-06 | §5.5, §7 | Retry rules do not fully separate DB transaction retry from HTTP side-effect; commit-unknown and serialization cases need explicit table. | VERIFIED IN DOCUMENTATION | HIGH | Per-error handling; no DB retry repeats HTTP; bounded backoff; no retry after commit unknown without state query; no side-effect retry. §16. |
| F-07 | §19, §20 | Restore option compatibility generalized across both paths; `--single-transaction` compatibility with `--clean`/TOC/role/phase not proven; multi-phase failure states incomplete. | VERIFIED IN DOCUMENTATION + PostgreSQL docs | HIGH | Separate compatibility matrix for Path A/B; single-transaction scope; multi-phase transaction boundaries; crash matrix; no partial acceptance. §17–§19. |
| F-08 | §5.2, §23 | Ownership/ACL verification lacks explicit per-path expected owners and missing-role behavior; grant timing after restore unclear. | VERIFIED IN DOCUMENTATION | MEDIUM | Expected owner tables for Path A/B; pre-existing roles; ACL restore from archive then verification; missing/wrong grant detection. §8, §19. |
| F-09 | §6, §8 | Runbook does not distinguish choosing Path A vs Path B before preflight; Outbox TOC/dependency validation missing; full restore blocked status not reflected. | VERIFIED IN DOCUMENTATION | HIGH | Updated runbook with path selection, TOC validation, path-specific preflight, immutable manifest/ledger verification, multi-phase failure handling. §20. |
| F-10 | §25 OD-16..32 | New decisions for path selection, manifest canonicalization, retry policy and full-restore blocking not recorded; V8.2 owner table did not include V8.3 IDs. | VERIFIED IN DOCUMENTATION | MEDIUM | New OD-33+ distinct from OD-1..OD-32; preserved decisions list; external dependencies. §22–§24. |

Open facts remain UNVERIFIED: actual Aiven object ownership/role graph, `avnadmin` memberships, extension restore ability, actual current DB object owners, B2 account/permissions/capacity, current full archive TOC contents, GitHub/B2 ledger storage controls, local compatibility test results (not run in this phase).

---

## 5. Full Database Restore Design

### 5.1 Definition and when it applies

Path A restores the existing full archive produced by `scripts/backup.sh` (`pg_dump -Fc`, all schemas/objects). It is the disaster-recovery path for the whole database. It MUST NOT use `--role=outbox_owner`, MUST NOT use `--no-owner`/`--no-privileges`, and MUST NOT treat the archive as Outbox-only.

Archive current state: full custom-format dump, includes all schemas (public, outbox if present, alembic/version, extensions/functions/sequences/ACL as present). The actual TOC of the current backup is not inspected in this phase (no B2/backup file access) — UNVERIFIED.

### 5.2 Required answers

| # | Question | Design answer | Class |
|---|---|---|---|
| 1 | Can a normal role perform full restore? | Only if it can connect, has CREATE/DROP/ALTER/OWNER/ACL privileges for every archived object owner, owns or is a member with appropriate privileges of each owner role, and can create/restore extensions/functions/triggers. A normal runtime role cannot. A dedicated restore role with required memberships can locally; Aiven capability unproven. | INFERRED / PostgreSQL docs; Aiven UNVERIFIED |
| 2 | Which operations need ownership/higher privilege? | `DROP` of existing objects (`--clean`), `CREATE` in target schemas/DB, `ALTER OWNER`/`SET SESSION AUTHORIZATION` (pg_restore defaults), `GRANT/REVOKE` ACL entries, `CREATE EXTENSION`, restoring functions/triggers/constraints, sequence/table owners, `SET ROLE`. `--clean` drops only archive objects; objects created after backup survive unless separately removed (clean-target plan needed for exact state). | VERIFIED IN DOCUMENTATION (pg_restore/pg_dump) + INFERRED |
| 3 | What are `avnadmin` limitations? | Historical B-1D/read-only docs: `avnadmin` is non-superuser (`rolsuper=false`), has CREATEROLE/CREATEDB/REPLICATION/BYPASSRLS, can CREATE USER/ROLE, DROP USER/ROLE, CREATE DATABASE, GRANT/REVOKE, CREATE EXTENSION (Aiven docs A-17). It cannot perform superuser-only operations. Its membership in owners (e.g., `outbox_owner`) and actual privileges for dropping every object are UNVERIFIED. | VERIFIED ON AIVEN (historical, those attributes); rest UNVERIFIED |
| 4 | Does absence of customer superuser block some restore parts? | Yes potentially: any archive statement requiring superuser (e.g., superuser-only extension objects, `ALTER SYSTEM`, superuser-only ownership/ACL operations, some event trigger/extension operations) fails. Also non-superuser restore needs membership/ownership for each object owner; if missing, DROP/ALTER OWNER/ACL fails. If such a statement exists, full restore on Aiven is impossible without a verified supported alternative. | INFERRED from PostgreSQL privilege model + Aiven no-superuser facts | 
| 5 | Is there an operational alternative? | Only verified alternatives: (a) restore identity with membership/ownership for every archive owner and extension support, tested on non-Production Aiven; (b) multi-phase restore by schema/owner where each phase is authorized and transaction-scoped, with gate closed and failure recovery defined; (c) if neither can be proven, Full Restore on Aiven is BLOCKED and cannot be claimed. No paid fork/second service or superuser is assumed. | DESIGN | 
| 6 | What must be prepared before restore? | Target DB exists/reachable; cluster roles for all archive owners/grantees exist (roles are not in dump); memberships/SET ROLE granted; extensions available/allowed; restore login credential dedicated; no conflicting sessions/runners; gate closed; ledger/manifest preflight passed; quiescence proven; clean-target/retry plan; backup verified. | DESIGN |
| 7 | How are ownership/ACL checked after restore? | Catalog queries: `pg_class.relowner`, `pg_namespace.nspowner`, `pg_proc.proowner/prosecdef/proconfig`, `pg_database.datdba`/datacl, `pg_default_acl`, `information_schema.role_table_grants`/`has_*_privilege`, `pg_has_role`, extension/function/trigger lists; compare expected owners/ACLs recorded from pre-backup manifest or known role model; any mismatch/missing grant blocks. Outbox must be `outbox_owner`; public owners must match archive expectations. No row content/secret printed. | DESIGN | 

### 5.3 Full restore transaction model

- Single-session, single-transaction full restore is valid only if one restore identity can handle every archived object's owner/ACL/extension in one session and no `--jobs`/`--create` is used. It is `LOCALLY VALIDATABLE` with role fixtures; `AIVEN UNVERIFIED/BLOCKED` until proven.
- If no single identity can handle all owners, the design uses multi-phase restore by schema/owner (for example: Phase 1 non-Outbox/global objects/extensions/migrations; Phase 2 Outbox schema). Each phase is its own single transaction with `--single-transaction` (implies `--exit-on-error`), boundary recorded; there is no atomicity across phases. A failure in Phase 2 leaves Phase 1 committed; DB is incomplete, gate stays closed, incident blocked, no partial acceptance; retry/rebuild is defined in §18, §20.
- `--role=outbox_owner` is strictly forbidden in Path A. If a phase restores Outbox objects, that phase is Path B (Outbox TOC) and follows §6.
- `--create` is not used (creates/drops DB outside transaction; requires privileges; not in-place). `--jobs` is not used with single transaction; parallel restore forbidden for safety.
- Preflight refuses if archive TOC contains superuser-only/superuser-requiring items that the restore identity cannot execute; fail closed rather than silently skipping (`--no-owner`/`--no-privileges` forbidden).

### 5.4 Path A status

| Dimension | Status |
|---|---|
| Design | DESIGN READY (conditional; no definitive Production command) |
| Local validation | LOCALLY VALIDATABLE: disposable PG18 + role fixtures + full archive (future test; not run here) |
| Aiven Production | **BLOCKED / UNVERIFIED EXTERNAL DEPENDENCY**: ownership/membership graph, extension restore, superuser-requiring TOC items, and role grants not proven; no production restore command authorized |
| Current archive TOC/owner list | UNVERIFIED (no backup file/B2 access) |

---

## 6. Outbox Schema Restore Design

### 6.1 When Path B is allowed

Path B is allowed ONLY if one of these is true:

1. The archive was produced as Outbox-only with a future `pg_dump --schema=outbox -Fc` backup (script does not exist today; design requirement), or
2. A full archive has an inspected TOC list (`pg_restore --list`) filtered to exactly the Outbox objects plus required schema/owner/ACL entries, recorded and hash-verified before use.

A full archive MUST NOT be passed as Outbox-only without that TOC validation. `--schema=outbox` on restore alone is not proof that the archive is Outbox-only; it is only an additional filter after TOC verification.

### 6.2 Archive/TOC selection

- Separate Outbox archive: `pg_dump --schema=outbox -Fc` using the dedicated backup identity/role; manifest generated/verified/registered as immutable (§10–§13); restore manifest preflight requires it.
- TOC selection from full archive: run `pg_restore --list` on the verified archive; parse entries by namespace/schema `outbox`; include schema object `outbox`, all Outbox tables, sequences, indexes, constraints, triggers, functions, ACLs, comments/owner entries required for those objects. Exclude all public/global objects and extensions unless independently required and approved. Record original TOC hash and filtered list hash in incident ledger. Reject if an entry is ambiguous, belongs to another schema, or dependency analysis shows missing required dependency.
- Dependencies: Outbox functions/objects must not assume extension objects not present in target unless preflight confirms they exist in target DB (or an explicitly approved separate extension step runs before Path B with its own transaction/evidence). If Outbox objects have cross-schema FK/type/function dependencies (not verified in B-1H.3), the dependency must be listed and handled before restore; otherwise block. Do not silently restore public objects in Path B.
- `pg_restore --use-list=<filtered.toc>` is authoritative; `--schema=outbox` MAY be added only after local test confirms it does not remove required schema/ACL/owner entries (docs: `-n` with `-L` further restricts). Do not rely on `-n` alone to filter an unfiltered full archive.

### 6.3 Path B restore command shape (proposal, not executed)

```text
# Only after TOC verification, manifest/hash preflight, gate closed, ledger/quiescence:
pg_restore -d "$OUTBOX_RESTORE_DB_URL" \
  --use-list=outbox-only.toc \
  --clean --if-exists \
  --single-transaction --exit-on-error \
  --role=outbox_owner \
  <verified_archive_file>
```

- `--single-transaction` implies `--exit-on-error`; explicit `--exit-on-error` kept. Official PostgreSQL 18 docs: single transaction wraps commands in `BEGIN/COMMIT` and ensures all complete or none applied; not used with `-j/--jobs` or `--create`. Compatibility with `--clean --if-exists`, `--use-list`, `--role`, and Outbox schema must be proven in local disposable PG18 tests; not run in this phase.
- `--role=outbox_owner` only valid for Path B TOC, and only if login is member of `outbox_owner` with `SET TRUE` (or restore executor login); not valid for full DB.
- `--clean --if-exists` drops only objects in the selected TOC; since TOC is Outbox-only, public application tables are untouched. Verify locally that TOC exclusion works and no public object drop appears.
- `--no-owner`/`--no-privileges` forbidden; owners/ACL restored from TOC; roles pre-exist; `--jobs` forbidden; `--create` forbidden.
- Restore schema `outbox` only; do not restore `alembic_version` (migration state stays target DB's current state; preflight/post-verify migration compatibility; if backup Outbox schema corresponds to an older/newer Alembic revision, fail closed until migrations are reconciled by operator, not silently restore public migration table).
- Sequence state restored through sequence entries in TOC; sequence owner `outbox_owner`; verify last_value/ownership (no secrets).
- Functions restored with SECURITY DEFINER owner `outbox_owner`, `search_path`, and ACL; verify `prosecdef`, `proconfig`, `proowner`, EXECUTE grants.

### 6.4 Current full archive as Path B source

Using the existing full archive with a filtered TOC is a design-supported option only after local/Aiven-verified TOC inspection. Current archive TOC content is UNVERIFIED (no B2/file access). If TOC cannot be safely filtered or contains Outbox dependencies on omitted objects, Path B from the existing full archive is BLOCKED; in that case the future separate Outbox archive path or a verified full restore is required.

### 6.5 Path B status

| Dimension | Status |
|---|---|
| Design | DESIGN READY |
| Local validation | LOCALLY VALIDATABLE (disposable PG18 with Outbox fixture/archive and roles) |
| Aiven | UNVERIFIED (role/SET ROLE/ACL restore unproven) |
| Existing full archive TOC | UNVERIFIED; must be inspected before use |
| Separate Outbox backup script | NOT PRESENT in repo (VERIFIED IN CODE); future implementation gate |

---

## 7. Restore Path Comparison Matrix

| موضوع | Full DB Restore (Path A) | Outbox Schema Restore (Path B) |
|---|---|---|
| نوع Archive | Existing full `pg_dump -Fc` archive (all schemas) or future full archive with manifest | Outbox-only `pg_dump --schema=outbox -Fc` archive OR filtered TOC list from a verified full archive |
| محدوده اشیا | All database objects: public, outbox (if present), extensions, migrations, sequences, functions, ACLs | Only `outbox` schema objects: tables, sequences, indexes, constraints, triggers, functions, ACLs/owner entries; no public/global objects |
| نقش Restore | Dedicated full restore identity/admin capable of restoring every archived owner; `avnadmin` or dedicated role with all required memberships; NO `--role=outbox_owner` | `outbox_restore_login` member of `outbox_restore_executor`/`outbox_owner` (INHERIT/SET) with `--role=outbox_owner`; no full-DB role |
| مالکیت اشیا | Preserve archive original owners for each object; mixed owners possible; every owner role must pre-exist and be reachable by restore identity | `outbox_owner` for schema, tables, sequences, functions, triggers; owner role pre-exists; other owners not touched |
| ACL | Restore all archived ACL entries incl PUBLIC/grants; requires roles exist; `--no-privileges` forbidden | Restore Outbox ACLs only; worker/operator grants as archive; verify no direct worker table access/PUBLIC EXECUTE |
| Extension | Archive may include extension creation/objects; requires CREATE EXTENSION/availability; superuser-only extension items can block; pre-existing extension may need `--if-exists` handling | Outbox-only archive normally excludes extension; required extensions must pre-exist or separate approved step; do not create extension silently in Outbox phase |
| Sequence | All sequences restored incl state/owner; requires sequence privileges/ownership | Outbox sequences restored with state/owner; verify last_value/ownership |
| Function | All functions/definitions/SECURITY DEFINER owners/ACL restored; superuser-only functions can block | Only Outbox functions restored; owner `outbox_owner`; SECURITY DEFINER/search_path/ACL verified; PUBLIC EXECUTE revoked |
| Migration State | `alembic_version`/migration objects restored with archive (`--clean` drops archive objects; extra post-backup objects survive unless clean target) | `alembic_version` NOT restored; target DB migration state retained; preflight checks compatibility or blocks; Outbox schema objects provisioned/migrated separately if needed |
| گزینه‌های pg_restore | `-d` in-place; `--clean --if-exists`; `--single-transaction` + `--exit-on-error` only if one identity handles all owners; no `-j`, no `-C`, no `--no-owner`, no `--no-privileges`, no `--role=outbox_owner`; multi-phase possible with explicit boundaries | `-d`; `--use-list=outbox-only.toc`; `--clean --if-exists`; `--single-transaction --exit-on-error`; `--role=outbox_owner`; optional `--schema=outbox` only after local proof; no `-j`, no `-C`, no `--no-owner`/`--no-privileges` |
| محدودیت Aiven | **BLOCKED/UNVERIFIED**: non-superuser; ownership graph, memberships, extension restore, superuser-requiring TOC items unproven; no Production command | UNVERIFIED: role grants/SET ROLE/owner/ACL restore/extension dependencies unproven; no second DB/fork; requires non-Production B-1F |
| Post-Verification | All schema owners/ACL/functions/extensions/migrations/gate/epoch plus Outbox verification; counts critical records; any mismatch blocked | Outbox schema/objects/owners/ACL/functions/sequences/gate/epoch/migration compatibility; public untouched; any mismatch blocked |

Path status: Path A on Aiven **BLOCKED**; Path B on Aiven **UNVERIFIED**; both locally validatable in future tests only.

---

## 8. Restore Role and Ownership

### 8.1 Role prerequisites (common)

- Cluster roles are not stored in `pg_dump` archives. All owner/grantee roles referenced in archive TOC/ACL MUST exist before restore: for full DB, every archived owner and grantee (including existing application owner, extension owner, `outbox_owner`, worker/operator roles); for Outbox, `outbox_owner`, `outbox_worker`, `outbox_operator`, `outbox_backup_reader`, `outbox_restore_executor`, migration/operator logins as applicable.
- Missing role causes ownership/ACL failure; with `--no-owner` it would assign wrong owner, which is forbidden for live restore. Restore must fail closed and report missing role(s) without printing secrets.
- Role provisioning is owner/admin action; Aiven ability to create/grant these roles/memberships remains UNVERIFIED. No superuser is assumed.

### 8.2 Expected owner and privilege per path

| Object | Path A expected owner/ACL | Path B expected owner/ACL | Missing role/privilege behavior |
|---|---|---|---|
| Schema `public`/application tables | Preserved from archive (e.g., existing application owner; historical docs mention avnadmin; actual owner UNVERIFIED) | Not touched | Path A fails if restore identity cannot DROP/CREATE/ALTER OWNER; block |
| Schema `outbox` | `outbox_owner` (if exists in archive) | `outbox_owner`; schema created/restored by Outbox TOC | Fail closed; owner must pre-exist; `--role=outbox_owner` requires membership SET |
| Outbox tables/sequences/indexes/constraints | `outbox_owner` | `outbox_owner` | Fail closed; no direct runtime ownership |
| Outbox functions/triggers | `outbox_owner`, SECURITY DEFINER, safe `search_path` | Same | Fail closed; verify `proowner`, `prosecdef`, `proconfig`, EXECUTE grants |
| Extensions | Preserved/created per archive; extension owner/privilege may require superuser/CREATE EXTENSION (Aiven docs allow CREATE EXTENSION for avnadmin; actual behavior UNVERIFIED) | Not restored; must pre-exist if required by Outbox; else block | Fail closed; extension creation separate approved step if needed |
| `alembic_version`/migration objects | Restored with archive | Not restored; target migration state retained; compatibility check | Mismatch blocks Path B or requires operator migration plan |
| ACL entries | Restored from archive; roles pre-exist; `--no-privileges` forbidden | Outbox ACL restored; verify worker/operator grants and PUBLIC revokes | Wrong/missing ACL blocks |

### 8.3 Ownership transfer and restrictions

- `pg_restore` by default issues ownership-setting commands (`ALTER OWNER` or `SET SESSION AUTHORIZATION`). `--role=rolename` causes `SET ROLE rolename` after connect (PostgreSQL 18 `pg_restore` docs). Restore login must be able to set/act as required owner or have ownership-equivalent privileges for every object. `--role=outbox_owner` only works for Path B and only with proper membership; never for Path A.
- `--no-owner`/`--no-privileges` are forbidden for live restore in both paths: they hide missing roles/ACL and create wrong ownership/grants. They remain acceptable only in the throwaway restore drill (not live path).
- A normal application runtime role (`outbox_worker`/`DATABASE_URL`) MUST NOT be used to restore; `outbox_worker` remains without direct table SELECT/DML.
- Path A with mixed owners cannot be restored by a single ordinary role unless that role has all required ownership/membership privileges. If not proven, Path A is BLOCKED on Aiven.

### 8.4 Aiven limitations and unknowns

| Item | Fact / limitation | Class |
|---|---|---|
| Customer superuser | Aiven does not give customer superuser; B-1D historical `avnadmin` `rolsuper=false` | VERIFIED ON AIVEN (historical, B-1D) |
| `avnadmin` attributes | `rolcreaterole`, `rolcreatedb`, `rolreplication`, `rolbypassrls`; can create roles/DB, GRANT/REVOKE, CREATE EXTENSION per Aiven docs | VERIFIED IN DOCUMENTATION / historical read-only |
| Actual object owners in current DB | Not queried in this phase; historical docs mention avnadmin for public objects, but full ownership graph (tables/functions/sequences/extensions/outbox-none exist) is UNVERIFIED | UNVERIFIED |
| `avnadmin` membership in outbox_owner/SET ROLE | Not established; requires owner provisioning; no claim | UNVERIFIED |
| Drop/recreate objects owned by other roles under `--clean` | Requires ownership/member privileges; not proven on Aiven | UNVERIFIED |
| Extension restore / superuser-only TOC entries | Aiven non-superuser; archive may contain superuser-requiring items; not inspected | UNVERIFIED |
| Role creation/membership with `WITH INHERIT TRUE, SET TRUE` | B-1E local only (PG18.6); Aiven not tested | UNVERIFIED |
| `pg_restore --single-transaction --clean --if-exists` with Outbox TOC/roles | Official docs define single transaction semantics; actual schema/extension compatibility not tested | VERIFIED IN DOCUMENTATION for semantics; actual UNVERIFIED |
| Full restore production path | Cannot be proven with current evidence; no superuser, mixed owners, extension/ACL/role privileges unverified | **BLOCKED / UNVERIFIED EXTERNAL DEPENDENCY** |

No alternative paid fork/second service or superuser is assumed. If Path A cannot be proven on Aiven, it remains BLOCKED; Path B or future verified capability is required.

---

## 9. Aiven Limitations and Unknowns

- Full restore is **BLOCKED** on Aiven until a non-Production verification proves: restore login can connect; all owner/grantee roles exist; membership/SET ROLE for every archive owner that is not owned by restore login; drop/create/alter owner/ACL for all archive objects; extension creation/restoration; no superuser-only statements in TOC; single-transaction or approved multi-phase behavior; post-verification pass. No Production trial is permitted.
- Outbox Schema Restore on Aiven is **UNVERIFIED**: needs B-1F equivalent on non-Production Aiven for role creation, `WITH INHERIT TRUE, SET TRUE`, `SET ROLE outbox_owner`, global ALTER DEFAULT PRIVILEGES, restore ownership/ACL/functions/extension dependencies, and `pg_restore` option combination.
- B2 current account, bucket/key permissions, versioning/Object Lock/retention, capacity, and manifest/ledger storage capability remain **UNVERIFIED**. No 10 GB assumption; no Object Lock assumption.
- Current DB disk usage/size, object ownership graph, and TOC of current backups are **UNVERIFIED** (no DB/B2 access).
- GitHub workflow/log/artifact retention, branch protection, and variable permissions remain **UNVERIFIED** as stated in V8.2.
- No Aiven/B2/Production connection was made in B-1H.3; no SQL or tool option was executed. All behavior claims above are design/inference/documentation only.

---

## 10. Immutable Backup Manifest

### 10.1 Immutability rule

A manifest is **immutable after creation**. Once stored/registered, its bytes must not be edited to change backup status. V8.2 status-like fields (`pending_upload`, `uploaded_verified`, `valid`, `invalid`) are removed from the manifest content; backup status is represented only by append-only ledger events (§12). A new status never rewrites the manifest. If metadata changes (e.g., a correction), a new manifest version/new backup_id is created and old manifest remains; no in-place edit.

Manifest hash is not stored inside the manifest to avoid circular dependency; it is stored in a separate Envelope and in ledger events (§11).

### 10.2 Required manifest fields

| Field | Content | Notes |
|---|---|---|
| `manifest_version` | Manifest schema version, e.g., `1` | versioned contract |
| `canonicalization_version` | e.g., `json-c14n-v1` | determines hash bytes |
| `checksum_algorithm` | `sha256` | algorithm fixed for file/manifest |
| `backup_id` | Unique immutable ID, e.g., `bk-<UTC timestamp>-<random>` | matches object key/file/ledger |
| `created_at` | UTC backup creation/completion timestamp | no local timezone ambiguity |
| `database_identifier` | Logical service/database ID (service name + DB name or non-secret hash) | never DSN/password |
| `source_environment` | `production`/`staging`/`local`/`unknown` + source workflow/ref if known | current `backup.yml` does not set `APP_ENV`; record `unknown` if absent |
| `backup_format` | `pg_dump_custom` (`-Fc`) for current archive; future formats explicit | no ambiguity |
| `postgresql_major_version` | Server major version (e.g., 18) | compatibility check before restore |
| `backup_tool` | e.g., `pg_dump` | tool name |
| `backup_tool_version` | Exact `pg_dump` version string (postgres:18-alpine/PG18 client) | not just image tag |
| `backup_file_name` | Exact stored file name/object key | no path traversal; validate |
| `backup_file_size` | Bytes, integer | matches local/remote |
| `backup_file_sha256` | Lowercase hex SHA-256 of file bytes | computed over actual file bytes |
| `schema_version_metadata` | Alembic revision/catalog snapshot if extractable safely, else `{"status":"unknown","reason":"..."}` | do not invent; optional extraction must not mutate DB |
| `backup_created_by` | Workflow run ID/actor identity | no actor secret |
| `manifest_created_at` | UTC time manifest object created | separate from backup time |
| `manifest_created_by` | Actor/tool identity | |

No mutable `status`, `valid`, `invalid`, `upload_state` field is in the manifest. An immutable manifest can describe a dump that later became invalid; validity is determined by ledger events and read-back, not by editing manifest.

### 10.3 Envelope (optional separate object)

If a single registered object is desired, use a separate immutable Envelope that wraps manifest and hash; the envelope does not alter the manifest canonical bytes:

```json
{
  "envelope_version": 1,
  "backup_id": "bk-...",
  "manifest": { ...exact manifest object... },
  "manifest_sha256": "<lowercase hex>",
  "hash_algorithm": "sha256",
  "canonicalization_version": "json-c14n-v1",
  "registered_at": "<UTC>",
  "ledger_event_id": "<event id>"
}
```

`manifest_sha256` is computed only over the canonical manifest object without `manifest_sha256` (it is not in `manifest` at all). Envelope itself is immutable; its own hash may be recorded in ledger event hash; no circular dependency. If envelope fields are changed, it is a new registration event/new object, not an edit of manifest.

---

## 11. Manifest Canonicalization and Hash

### 11.1 Canonicalization `json-c14n-v1`

Versioned rule (to be implemented identically in backup and restore tools and verified locally):

- Input is the manifest JSON object without `manifest_sha256` (not present inside manifest).
- UTF-8, no BOM; object keys sorted lexicographically by Unicode code point (byte order of UTF-8); no duplicate keys; arrays preserve order; strings JSON-escaped minimally/standard (double quotes, backslash escapes, no unnecessary escaping, non-ASCII emitted as UTF-8 directly); booleans/null exact; numbers only integers for byte sizes/versions or decimal strings where precision matters; reject NaN/Infinity/floats where not explicitly allowed. No insignificant whitespace: separators `,` and `:` with no spaces.
- `canonical_bytes = UTF8(canonical_json(manifest))`; size in bytes used for hash.
- `manifest_sha256 = lowercase_hex(SHA-256(canonical_bytes))`.
- `backup_file_sha256 = lowercase_hex(SHA-256(exact backup file bytes))` (streamed hash, no newline conversion).
- Any change to manifest requires new manifest_version/canonicalization_version or new backup_id; hash mismatch means reject.
- Canonicalization example is not treated as normative if it conflicts with the above; test vectors must be fixed in implementation phase (not run here).

### 11.2 Hash registration (no circular dependency)

1. Build manifest object with all fields except hash (hash is never inside manifest).
2. Canonicalize per version; compute `manifest_sha256`.
3. Store manifest immutable; store Envelope or ledger record with `manifest_sha256`; hash of envelope/ledger event uses its own separate event hash rule (V8.2 ledger), never includes its own hash in its input.
4. Read back manifest bytes, canonicalize, recompute hash, compare constant-time; mismatch = invalid/blocked.

---

## 12. Backup Ledger Events

Backup state is derived only from append-only Backup/Incident Ledger events + independent Trust Anchor. The manifest is never edited to change state. Events use the V8.2 ledger event envelope (`event_id`, `event_seq`, `prev_hash`, `event_hash`, actor, time, evidence hashes, etc.) and are checkpointed.

| Event type | Required condition to append | State after event | Evidence fields | Failure behavior |
|---|---|---|---|---|
| `backup_created` | Dump command exit 0; file exists; size > 0; `pg_restore --list` exit 0 with non-empty TOC; no hash registration yet necessarily | `created` (not restorable) | backup_id, filename, size, DB identifier, PG/tool version, source env, list hash/count, actor/time | If any check fails → `backup_invalid`; no valid later |
| `backup_hash_verified` | SHA-256 computed over file bytes; local re-read from disk recomputed equals; size matches | `hashed` (not restorable) | backup_file_sha256, size, algorithm, actor | Mismatch/IO error → `backup_invalid` |
| `backup_upload_verified` (additional required event) | Upload object exists; remote size matches; remote read-back bytes recomputed SHA-256 matches manifest/file hash (not size-only) | `uploaded_verified` (not restorable yet) | object key, remote size, read-back SHA-256, provider/version, actor | Fail/mismatch → `backup_invalid`; no prune |
| `manifest_created` | Immutable manifest built with required fields; canonicalization/hash computed; stored to independent manifest store; read-back canonical hash matches | `manifest_created` | manifest object key, manifest_sha256, canonicalization_version, storage path, actor | Store/read-back/hash fail → `backup_invalid` |
| `manifest_registered` | Ledger append/read-back verified; manifest hash matches ledger; Trust Anchor checkpoint written/read back covering event (if required for restore proof) | `manifest_registered` | manifest_sha256, ledger event id/hash, anchor checkpoint seq/hash, actor | Ledger/anchor fail → `backup_invalid`/blocked; backup not valid |
| `backup_valid` | All prior events valid, manifest registered+anchored, file uploaded/read-back hash match, no invalid/conflict event for this backup_id, no open blocker | `valid` (restorable) | backup_id, file hash, manifest hash, ledger event id, anchor checkpoint, valid time, actor | Only this event makes backup restorable |
| `backup_invalid` | Any check failure at any stage, conflicting event, deletion, hash mismatch, manifest/ledger/anchor failure, invalid backup_id reuse | `invalid` terminal for this backup_id | reason, failed step, evidence hash, actor/time | Once invalid for backup_id, never restore that ID; new attempt needs new backup_id; restore preflight rejects |

Transitions: `created → hashed → uploaded_verified → manifest_created → manifest_registered → valid`; any step can go to `invalid`; `valid` may later get `backup_invalid` event if tamper/corruption discovered, which supersedes restorability (restore preflight must check latest state). No event edits/deletes; corrections append new events referencing prior event. If manifest created but ledger registration fails, backup remains not valid (invalid/blocked) and MUST NOT be restoreable.

Backup validity rule: restorable iff `backup_valid` event is the latest state for that backup_id in a valid ledger/anchored checkpoint AND immutable manifest bytes hash matches `manifest_sha256` AND file hash matches manifest AND restore preflight checks pass. Manifest alone, file alone, or size-only remote match is insufficient.

---

## 13. Read-back and Trust Anchor

Read-back means reading from a different storage boundary than the producer's local variable/memory, and verifying bytes/hash. It is mandatory at each step below.

| Target | Read-back source | What it proves | What it does not prove |
|---|---|---|---|
| Backup file (local) | Re-open file from filesystem after close/fsync and recompute size/SHA-256; do not hash only a memory buffer | File on disk has the claimed bytes before upload | Remote object integrity; DB semantic content |
| Backup file (remote) | Download/stream object from object storage after upload and recompute SHA-256/size; compare to manifest/local hash (provider checksum may corroborate, not solely relied) | Remote stored object matches file hash and manifest | Restore semantics; that object is still present later (retention checked at restore) |
| Manifest | Read immutable manifest bytes from independent manifest store, canonicalize, recompute manifest_sha256, compare to ledger/envelope | Stored manifest matches registered hash | Truth of metadata fields; DB content |
| Ledger | Read appended event via ledger `get/list` from durable store after write; recompute canonical event hash/chain; verify event fields match intended | Durable ledger accepted and returns the event; chain links valid | That ledger head is anchored unless checkpoint checked |
| Trust Anchor | Read checkpoint from separate independent store/authority; verify checkpoint record authenticity/hash and match `(incident_id/backup_id, seq, event_hash)` to ledger | Ledger head is anchored in an independent location not writable by event writer | Provider-specific immutability beyond verified controls; anchor store availability long-term |
| Restore-time revalidation | Repeat manifest/file/ledger/anchor read-backs independently at restore preflight, not trusting prior process flags | Current stored bytes/events still match and no tamper/deletion gap | Future changes after restore start |

If the backup file is re-read from remote and read-back fails/timeouts, backup is invalid/unverified; no restore. If manifest read-back fails, no restore. If ledger/anchor read-back fails, no restore. Reading back the same process's in-memory variable or local temp file alone does not satisfy remote/manifest/ledger/anchor proof.

Provider capability for independent storage (B2 Object Lock/versioning or protected Git checkpoint or another verified pair) remains **UNVERIFIED**; V8.2 dual-store requirement retained, no capability assumed.

---

## 14. Locking Protocol

### 14.1 Gate and send-authorization contract (carried from V8.2)

- `start_part_attempt` locks gate row id=1 `FOR SHARE`, re-reads `is_open`/current `publication_epoch_id` inside the transaction, then locks Delivery/Part, inserts started Part-Attempt, commits; commit is the send authorization point. HTTP runs outside transaction after confirmed commit.
- `close_delivery_gate` updates/locks the same gate row `FOR UPDATE`, increments `gate_generation`, sets closed, commits; commit is the close linearization point. Already-authorized start may still send and is handled by quiescence; result recording is allowed with closed gate via Part-Attempt token.
- `claim_delivery`/`create_delivery` take gate `FOR SHARE`; `open_delivery_gate`/`set_publication_epoch_id` take gate `FOR UPDATE` while closed. `record_part_result`, `finalize_delivery`, `mark_expired_delivery_unknown` do not lock/check gate; they lock Delivery/Part/Attempt rows.

### 14.2 Global lock order (proposed, kept unless conflict found)

1. Gate row id=1.
2. Delivery row (single by id; batch ascending id; claim uses `FOR UPDATE SKIP LOCKED`).
3. Part row(s) (ascending `part_index`, tiebreak id).
4. Attempt row(s) (ascending id).
5. Part-Attempt row(s) (ascending id).
6. Recovery/tombstone/archive rows (ascending id/key) when needed.

Compatibility check with existing functions:

- `create_delivery`: Gate → unique check/insert Delivery; tombstone lookup without locking (or lock tombstone key before insert); no Part locks until insert; order consistent.
- `claim_delivery`: Gate → candidate Delivery; no Part/Attempt lock; consistent.
- `start_part_attempt`: Gate → Delivery → Part → insert Part-Attempt; consistent.
- `record_part_result`: no Gate → Delivery → Part → Part-Attempt; a subset of the order, no cycle with Gate holders (they never wait on this function's reverse because result never waits on Gate).
- `finalize_delivery`: no Gate → Delivery → Parts/Attempts; consistent.
- `mark_expired_delivery_unknown`: no Gate → batch Deliveries ascending → Attempts/Part-Attempts; consistent.
- `recover_delivery`: if replacement Delivery creation is in same transaction, Gate `FOR SHARE` first → Delivery → Recovery/Decision/replacement; if no gate operation, no Gate lock, Delivery/Recovery order; consistent.
- `purge_part_image_bytes`: no Gate → bounded Deliveries ascending → Parts; consistent.
- Archive/prune: no Gate → bounded Deliveries ascending → children → tombstones; consistent.
- Batch functions MUST NOT lock rows in different orders in separate statements; use ascending id lists or `ORDER BY id LIMIT` with `SKIP LOCKED`.

No current Outbox tables/functions exist in code (Outbox is design-only); current public application code uses its own SQLAlchemy transactions outside this protocol. Future Outbox implementation must verify every function's actual lock acquisitions, including implicit locks from FK/unique/triggers, against this order.

### 14.3 Deadlock source analysis

| Source | Exists in current code? | Defined in Outbox design? | Can acquire additional locks? | Order defined? | Concurrency test required? |
|---|---|---|---|---|---|
| Gate row lock | No Outbox gate table yet (design only) | Yes: `FOR SHARE`/`FOR UPDATE` | Row lock waits; close waits for active start; open/close serialize | Yes (first) | Yes: start vs close, close vs close, open vs start |
| Delivery row lock | No Outbox table yet; SQLAlchemy app updates existing tables | Yes: claim/start/record/finalize/expiry/recovery/prune | Row locks, page locks, updates; dead tuples | Yes (second) | Yes: two workers same delivery, batch + worker |
| Part row lock | No Outbox table yet | Yes: start/record/finalize/purge | Row lock/update | Yes (third) | Yes: same part two workers, finalize vs start |
| Attempt row lock | No Outbox table yet | Yes: finalize/expiry | Row lock/update | Yes (fourth) | Yes: batch expiry vs finalize |
| Part-Attempt row lock | No Outbox table yet | Yes: start insert, record update, expiry | Row lock + unique constraint | Yes (fifth) | Yes: two starts same part, result vs expiry |
| Unique constraints/indexes | Existing public tables have constraints; Outbox future: gate singleton, delivery_key, (delivery_id,part_index), (attempt_id,part_id), recovery_request_key, tombstone key | Yes | Index insertion waits on concurrent insert of same key; speculative insertion/unique check locks; can contribute to deadlock if multiple keys inserted in different orders | Key insertion mostly single row; batch/tombstone insert order should be sorted | Yes: duplicate create/claim/recovery keys, concurrent prune/tombstone, multi-row inserts |
| Foreign keys | Outbox design has FK from children to parent; current public models have FKs | Yes | Insert/update child takes `FOR KEY SHARE` on parent; delete/update parent may conflict with child inserts | Lock parent before child inserts (Delivery→Part→Attempt); document for every FK | Yes: concurrent start vs delete/prune; foreign key checks ordering |
| Triggers | Existing app migrations may have triggers; Outbox design may use immutability/audit triggers | Future/Outbox design | Trigger can update other rows/sequences/tables, acquiring locks outside listed order | Must be inspected per trigger; no hidden external side effects | Yes: every trigger concurrency/order test |
| SECURITY DEFINER functions | Outbox future | Yes | Owner privileges do not remove row locks; nested SQL can lock in any order if written incorrectly | Must follow same order; review each function body | Yes: invoke as worker/operator roles under concurrency |
| Recovery operations | No Outbox code yet | Yes: operator decisions/replacement | Locks Delivery, Recovery, replacement Delivery/Part, possibly Gate if create | Gate first if needed; otherwise Delivery/Recovery sorted | Yes: concurrent recovery + worker/expiry; two recoveries |
| Batch operations (expiry, purge, archive, prune) | None Outbox; existing cleanup public tables | Yes | Multiple row locks, index maintenance, deletion/tombstone insert | Ascending id; bounded batches; `SKIP LOCKED` for claim/expiry optional | Yes: batch vs worker, batch vs batch, prune vs tombstone/create |
| DDL/migrations | Existing Alembic migrations; Outbox future migration | Migration role | Table/index locks (`ACCESS EXCLUSIVE` etc.) can block all | Migration is separate scheduled step, no concurrent Outbox worker expected; still lock_timeout | Yes: migration concurrent with app/batch (existing operational concern) |

---

## 15. Deadlock Scope and Limitations

### 15.1 Guarantee scope

V8.3 removes the overbroad V8.2 claim. The lock protocol guarantees ONLY that common lock ordering of the Gate row followed by Delivery (and child rows) removes the deadlock cycle that would arise from reversing the order of those two locks between `start_part_attempt`/`claim_delivery` and gate-close/open/recovery functions. It does NOT guarantee that all PostgreSQL deadlocks are impossible.

Other deadlock sources—unique index/constraint waits, FK key-share locks, triggers, SECURITY DEFINER internals, concurrent batch operations, recovery, future functions, DDL—must be evaluated by inspection and dedicated concurrency tests before implementation is accepted. No claim of universal deadlock freedom is made.

### 15.2 Required final statement

Design documents and code comments MUST use this limited wording:

> «پروتکل قفل‌گذاری، چرخه Deadlock ناشی از ترتیب معکوس Gate و Delivery را حذف می‌کند. سایر Deadlockها و رقابت‌های مربوط به Constraint، FK، Trigger و عملیات آینده باید با بررسی و تست رقابتی مستقل ارزیابی شوند.»

### 15.3 Test matrix (future, not run)

Local PostgreSQL 18 concurrent tests must cover: start vs close (both lock orders), close timeout retry, open vs start, two starts same Part, claim vs expiry, record vs expiry/finalize, recovery vs worker/expiry, prune vs create/tombstone, batch expiry vs batch archive, FK parent deletion vs child insert, unique key duplicate create, trigger lock acquisition, SECURITY DEFINER function concurrency, DDL/migration lock conflict. Each test asserts no lost update, no duplicate send authorization, no HTTP retry from DB retry, and expected SQLSTATE handling.

---

## 16. PostgreSQL Error Handling

### 16.1 SQLSTATE and retry policy

| Condition | SQLSTATE / source | Transaction result | Automatic DB retry? | HTTP allowed? | Notes |
|---|---|---|---|---|---|
| Deadlock detected | `40P01` (`deadlock_detected`) | PostgreSQL aborts transaction (one victim) | Bounded retry allowed only for DB-only transaction before commit; e.g., max 3 attempts, exponential backoff 100ms/200ms/400ms + jitter | HTTP only after a later start transaction commits; failed attempt sent nothing. Never retry HTTP from this loop. | Use lock order/short transactions; log victim/function. |
| Lock timeout | `55P03` (`lock_not_available`) from `lock_timeout` | Statement/transaction aborted | Bounded retry for close/start/claim/create? Close must be retried until confirmed; start retry safe before commit; respect operator/outer timeout | No HTTP on failed start; HTTP only after confirmed later commit | Choose lock_timeout ≤ request timeout; close timeout must not start restore until resolved/quiescence. |
| Serialization failure | `40001` (`serialization_failure`) if SERIALIZABLE/REPEATABLE READ used | Aborted | Bounded retry same as deadlock (DB-only) | No HTTP until commit; no HTTP retry | Current design uses READ COMMITTED with explicit locks; if isolation changes, test. |
| Statement timeout | `57014` (`query_canceled`) | Aborted | Retry only after inspecting cause; bounded/operator decision | No HTTP from timed-out start; verify attempt row absent/rolled back | Do not treat as success; do not send. |
| Unique violation | `23505` (`unique_violation`) on delivery_key/attempt/part etc. | Aborted | No blind retry; query existing row and apply idempotency/conflict rules (same fingerprint returns existing; different key conflict) | Only if a new start transaction later commits; no HTTP from failed insert | Never auto-create duplicate with new key. |
| Foreign key violation | `23503` (`foreign_key_violation`) | Aborted | No blind retry; logic/data error; investigate | No HTTP | Fail closed; recovery/operator. |
| Check/not-null/other integrity | `23xxx` | Aborted | No automatic retry; fix logic | No HTTP | Return typed error. |
| Connection exception / commit result unknown | `08xxx`, timeout during COMMIT | Unknown whether COMMIT persisted | Do not retry blindly. Query unique part-attempt/request key; if exists started, no HTTP by this uncertain worker; if rollback confirmed and no row, bounded retry of start may be allowed; if unknown, no HTTP; lease expiry may mark unknown | No HTTP under uncertainty | Fail closed; never treat disconnect as rollback. |
| Read-only/admin/cancel | `25006`, `42501`, `57P01` etc. | Aborted | No automatic retry; permission/operator error | No HTTP | Fix privilege/config; fail closed. |

### 16.2 Retry rules that protect Telegram

- Retry is permitted only inside a pure DB transaction that performs no HTTP and no external side effect. The retry loop wraps the DB transaction only; after it commits successfully, the worker leaves the loop and performs at most one Telegram HTTP call bound to that committed Part-Attempt.
- If a start transaction fails with deadlock/lock timeout/serialization error before commit, no Part-Attempt exists and no HTTP was sent; bounded retry may be safe (subject to gate/lease still valid). If a start transaction commit result is unknown, worker MUST NOT send HTTP and MUST query state; fail closed on uncertainty.
- Never retry a transaction after it committed: a retry must re-check idempotency keys and current state; unique constraint prevents duplicate Part-Attempt/attempt. Never automatically retry `create_delivery` with a mutated/new key.
- Side-effectful operations are never retried automatically as a whole: Telegram POST (exactly one call per started Part-Attempt), archive upload (idempotent object key but verify; no duplicate DB marking), prune (no auto retry), restore (operator decision only), gate open/close (idempotent via state/query, not blind).
- Backoff values are proposals: `lock_timeout` 5s (≤ request timeout), max 3 DB retries for `40P01`/`55P03`/`40001` with 100ms/200ms/400ms + jitter; no infinite retry; operator-visible after exhaustion. Lock/statement timeouts configurable at implementation; no production change here.
- Errors are logged with SQLSTATE/function/request key (no token/payload/secrets); HTTP result recording errors handled per V7/V8 unknown rules; a failed `record_part_result` retry is DB-only and must not resend HTTP.
- Deadlock/retry never weakens `unknown` rule: a timed-out/uncertain HTTP outcome stays `unknown`; no automatic resend.

---

## 17. Restore Options Compatibility Matrix

Legend: YES = compatible/required when conditions hold; NO = forbidden/incompatible; CONDITIONAL = only in named path with local proof; N/A = not used. PostgreSQL 18 `pg_restore` docs (https://www.postgresql.org/docs/18/app-pgrestore.html) are the basis for `--single-transaction` (implies `--exit-on-error`, all-or-nothing, cannot combine with `-j`; `--clean` drops archive objects; `--if-exists` only with `--clean`; `--role` issues SET ROLE; `--create` drops/recreates DB; `--no-owner`/`--no-privileges` skip ownership/ACL; `--schema` filters; `--use-list` selects TOC lines).

| Option / check | Path A: Full DB Restore | Path B: Outbox Schema Restore | Reason / notes |
|---|---|---|---|
| Archive integrity (manifest + SHA-256 + size) | Required before any command; archive is full `-Fc`; manifest must be full-dump manifest; actual current archive TOC UNVERIFIED | Required; Outbox-only archive or filtered TOC from verified full archive; manifest full or Outbox archive manifest hashes must match actual bytes | Both fail closed on mismatch; no trust in unverified current archive |
| Manifest integrity (immutable, ledger `backup_valid`, anchor) | Required; manifest hash/ledger/anchor read-back before restore | Required; same | V8.3 §10–§13; no restorable backup without valid event |
| `pg_restore --list` | Required; inspect full TOC (schema/owners/extensions/ACL/dependencies) before use; actual TOC not inspected here | Required; inspect full TOC and construct/verify Outbox-only TOC; reject non-Outbox entries/dependencies | `--list` is preflight read-only; no restore mutation |
| `--exit-on-error` | Required explicit; semantics: stop on first error but may leave earlier statements applied unless `--single-transaction` | Required explicit; with `--single-transaction` all-or-nothing | Never rely on default continue/ignore errors; never report exit 0 if errors |
| `--single-transaction` | CONDITIONAL: valid if one restore identity/transaction can restore all archive owners/objects/ACL/extensions in one transaction; no `-j`, no `-C`; actual multi-owner capability on Aiven UNVERIFIED/BLOCKED. Multi-phase fallback cannot be whole-DB single transaction | YES (proposed; local PG18 test required) with no `-j`, no `-C`; single Outbox schema scope small | Docs: wraps commands in BEGIN/COMMIT; all or none; implies `--exit-on-error`. Not compatible with `-j`; `-C` creates/drops DB outside transaction/not used |
| `--no-owner` | NO (live); only throwaway restore drill | NO (live); only throwaway drill | Would assign wrong owners and hide missing roles; verify ownership required |
| `--role` | NO `--role=outbox_owner`; a dedicated full-restore role via `--role` only if that role can own/restore all objects and memberships are proven (not currently proven on Aiven) | YES `--role=outbox_owner` once login member via restore executor with SET TRUE; no other role assumed | `--role` executes SET ROLE; wrong role leaves wrong ownership/fails |
| `--create` | NO (in-place target DB exists; would drop/create DB, needs privileges, outside single transaction; not current path) | NO (does not create DB/schema; schema `outbox` via TOC) | Avoid database-level drop/recreate; no second DB |
| `--clean` | YES with target in-place, drops archive objects only; post-backup extra objects remain (clean-target plan needed for exact state); requires drop privileges | YES with Outbox-only TOC; drops only Outbox archive objects; public/other schemas untouched; local test required | `--clean` is not "make DB identical to dump" for objects not in archive; verify TOC |
| `--if-exists` | YES only with `--clean` | YES only with `--clean` | Required to avoid missing-object errors on partial state; docs say not valid without --clean |
| `--jobs` | NO | NO | Docs: multiple jobs cannot be used with `--single-transaction`; concurrency increases lock/consistency risk; free-tier 1 CPU no need |
| `--schema` | NO (would omit objects; full restore needs all) | CONDITIONAL: `--schema=outbox` may be added only after local proof that it does not exclude required schema/ACL/owner entries; `--use-list` is authoritative TOC selection; never rely on `--schema` alone to filter an unfiltered full archive | Docs: filters such as `-n` restrict listing/restore; does not convert archive to Outbox-only by itself |
| TOC selection (`--use-list`) | NO (full TOC; editing out objects would make it not full restore) | YES/required for full archive→Outbox TOC; reject if any non-Outbox object/required dependency omitted | TOC list must be hashed/recorded; `pg_restore --list` output filtered; verify with local actual archive fixture |
| Output/stderr capture | Required redacted, hash recorded; no DSN/password | Required redacted, hash recorded | Evidence only; not success until exit code + post-verification |

Path A definitive Production command: NOT ISSUED (BLOCKED on Aiven). Path B command shape is in §6.3; still requires local test and Aiven UNVERIFIED.

---

## 18. Restore Failure Matrix

### 18.1 Failure handling rules (both paths)

- Gate stays closed throughout restore, ownership/ACL verification, epoch update, reconciliation, and reopen preparation. No failure path opens gate.
- Exit status/signal/timeout must be checked; `--single-transaction` failure on connection loss should rollback, but never assume: post-check determines DB state; uncertain state = `restore_failed`/`blocked`.
- No blind continuation on partial DB. If a multi-phase restore fails after Phase 1 committed, DB is incomplete; retry only via defined verified procedure from same backup, with explicit phases and verification, or operator-approved clean rebuild; no reopen until all phases and post-verification pass.
- No automatic restore retry; operator records new attempt/event. Backup validity rechecked at each attempt; failed backup marked invalid/blocked.

### 18.2 Crash matrix

| Failure point | DB state | Ledger state | Gate | Allowed next action |
|---|---|---|---|---|
| Before Preflight | Unchanged | Incident/quiescence/ledger secured events exist; no `restore_started` | Closed (or closed by protocol) | Fix preflight failure; no DB mutation; re-run preflight; no gate open |
| After Preflight | Unchanged (read-only preflight) | Preflight event + checkpoint recorded; backup ID/hash recorded | Closed | Start restore only if all preflight/quiescence still valid; otherwise abort/recheck |
| During Restore | With `--single-transaction`: uncommitted changes invisible/rollback on disconnect; without or multi-phase: possible partial; must inspect | `restore_started` event; no finished yet | Closed | Inspect exit/connection/DB; no gate open; determine rollback/partial; follow failure retry/rebuild; record |
| Before Commit | Uncommitted transaction; rollback expected on crash | `restore_started`; no finished | Closed | Treat as failed/unknown; verify DB old state; retry only from verified backup/preflight |
| After Commit | Restored data committed (or Phase committed in multi-phase); post-verification not done | Maybe `restore_finished` missing if crash; outcome uncertain | Closed | Verify schema/objects/post-verification; append event+checkpoint only with evidence; if complete & verified, continue to epoch/reconciliation; if not, `restore_failed`/blocked; never open gate |
| During Ownership Verification | Restored data present; owner checks maybe partial | Restore finished event maybe present; ownership event not | Closed | Complete read-only verification; mismatch/missing owner => blocked; no mutation via `--no-owner` |
| During ACL Verification | Restored data/owner present; ACL check partial | Ownership verified event maybe; ACL event not | Closed | Complete read-only ACL/grant checks; wrong/missing ACL => blocked; repair only with owner-approved DDL and ledger event, not silently |
| During Epoch Update | Gate closed; UUID might be not applied or applied partially/unknown | `epoch_created` possibly checkpointed; `epoch_applied` not or uncertain | Closed | Query gate publication_epoch_id; if matches ledger and gate closed, append/verify applied event; if not, retry same UUID apply or block; never new UUID |
| After Epoch Update and before result recording | Gate closed; DB epoch UUID applied | `epoch_applied` missing/uncertain | Closed | Read back gate epoch/UUID; compare ledger; record event/checkpoint; mismatch => blocked; no open |
| During Reconciliation | Gate closed; DB/epoch verified | Incident/candidate events partially appended; anchor maybe behind | Closed | Resume reconciliation from evidence; any unresolved => blocked; no gate open until all final + owner approval |
| During Reopen | Gate remains closed or open commit unknown; epoch UUID unchanged | Resume approval/events may be partially recorded; open event/checkpoint uncertain | Closed or unknown; if open commit uncertain query gate | Query gate state; if open with approved UUID/hash, verify and record/post-check; if not, keep closed; mismatch => force-close and blocked; no duplicate open/new UUID |

### 18.3 Retry/rebuild after failed restore

- If DB verified unchanged (single-transaction rollback/aborted before commit): rerun full preflight, append new attempt ID/event, restore from same verified backup; backup validity rechecked; no gate open until success.
- If DB partial/incomplete (multi-phase phase 1 committed, phase 2 failed; or single transaction not in effect): do not accept partial; determine exact phase state; retry remaining/whole restore from verified backup with single transaction per phase; if a clean consistent target state cannot be established within single-database/free constraints, mark incident `blocked`, keep gates closed, escalate owner; no second DB/service/superuser assumption; no `--no-owner` shortcut.
- If post-verification fails after restore: treat as failed/unverified; do not open; fix only through owner-approved re-restore or controlled DDL procedure with evidence; no silent patch; no auto retry.

---

## 19. Ownership and ACL Verification

### 19.1 Expected owner/ACL per path (summary; full matrix §8)

- **Path A:** owners are exactly those recorded/expected for each archive object; likely mixed (application/public owner(s), `outbox_owner` for Outbox if present, extension owners). Actual owner list UNVERIFIED; must be extracted from verified TOC/catalog before restore plan and compared after. `pg_restore` must not use `--no-owner`/`--no-privileges`. Restore login must be able to DROP/CREATE/ALTER OWNER/ACL for every object; missing privilege = BLOCKED.
- **Path B:** `outbox_owner` owns schema `outbox`, all Outbox tables, sequences, indexes, constraints, triggers, functions; ACLs restored only for Outbox objects; PUBLIC has no EXECUTE on Outbox functions, no schema/table/sequence access; `outbox_worker` has EXECUTE on approved functions only (no direct SELECT/DML); `outbox_operator` limited; `outbox_backup_reader` SELECT only (not changed by restore); restore executor not runtime. Public/other schemas untouched.

### 19.2 Role existence and ACL timing

- All roles referenced by archive grants/owners must exist before restore (cluster-level; not in dump). If absent, restore fails closed; no `--no-owner` fallback. Role provisioning and membership (`WITH INHERIT TRUE, SET TRUE`) pre-provisioned by owner; Aiven behavior UNVERIFIED.
- ACLs are restored as part of `pg_restore` archive commands; after restore, verify all grants/revokes, including `PUBLIC` defaults and default privileges (`ALTER DEFAULT PRIVILEGES` state). Missing grant or wrong PUBLIC privilege is a failure; do not "fix" silently by broad grants. Any corrective DDL must be owner-approved, recorded, transactional, and re-verified; if it cannot be done safely, block.
- `GRANT/REVOKE` to roles missing/inactive or grantor mismatch causes restore error or missing ACL; detect via catalog comparison expected vs actual.

### 19.3 Verification queries/checks (future, design only)

| Check | Method (read-only) | Failure action |
|---|---|---|
| Schema owners | `pg_namespace.nspname/nspowner` join `pg_roles` for `public`, `outbox` | Mismatch blocks |
| Table/sequence/index owners | `pg_class.relname/relkind/relowner` by namespace; include partition/TOAST? Verify user tables/sequences | Mismatch blocks |
| Function owners/security | `pg_proc.proowner/prosecdef/proconfig/prosrc`, EXECUTE ACL via `proacl`/`has_function_privilege`; check `search_path` setting | Mismatch/wrong security definer blocks |
| Trigger/constraint ownership/status | `pg_trigger`, `pg_constraint` for Outbox; enabled/valid; owner via table | Missing/disabled blocks |
| ACL grants | `information_schema.role_table_grants`, `has_schema_privilege`, `has_table_privilege`, `has_sequence_privilege`, `has_function_privilege` for worker/operator/backup/restore/PUBLIC | Missing/extra privilege blocks |
| Default privileges | `pg_default_acl` for `outbox_owner` global function revoke / backup default if configured | Wrong default blocks |
| Extensions | `pg_extension` names/versions/owners; required Outbox dependencies present (if any) | Missing/old/mismatch blocks |
| Migration state | `alembic_version` and expected tables/migration revision; Path B does not restore it, compare target state vs Outbox schema expectations | Mismatch blocks; no silent migration |
| Membership/SET ROLE | `pg_has_role(login, role, 'MEMBER'/'SET')`, `pg_auth_members` options; no worker membership in owner | Missing membership blocks restore (not forge) |
| Gate/epoch | gate row single, `is_open=false`, active incident, `publication_epoch_id` matches ledger-approved UUID, generation | Mismatch blocks; force-close/provision only under protocol |
| Critical Outbox records | counts/status summary for deliveries/parts/attempts/part-attempts/recoveries/tombstones/gate; no row content/secret printed; candidate inventory | Unexpected state/ambiguity blocks until reconciled |

No verification query was run against any DB in this phase. All checks are design requirements; Aiven catalog/role outcomes remain UNVERIFIED.

---

## 20. Updated Recovery Runbook

1. **Detect incident, disable external switch, stop new starts.** Record incident; append `incident_detected` to durable ledger (if unavailable, gates closed and incident blocked; restore forbidden).
2. **Secure ledger + Trust Anchor.** Verify append/read-back/checkpoint; append `ledger_secured`; if unavailable/invalid → BLOCKED, gates closed.
3. **Stop workflows/legacy/out-of-scope Telegram paths.** Disable `cron.yml`, `daily_card_test.yml`, manual/local senders, shared external fence for all in-scope paths, explicit disable of out-of-scope Telegram/Telegraph publication; record run IDs/times.
4. **Quiesce runners/processes and close DB gate.** Cancel/wait active runs; terminate/verify local senders; close gate (`FOR UPDATE`, `synchronous_commit=on`), confirm commit. Inventory started Part-Attempts and wait request timeout+lease; prove no authorized sender remains; lease expiry alone is not proof. Record quiescence event + checkpoint. If unproven → BLOCKED; no restore.
5. **Select restore path (A vs B) and verify archive/manifest/ledger.**
   - Path A only if full restore identity capabilities can be proven; otherwise mark Path A BLOCKED and use Path B only if an Outbox-only archive or validated Outbox TOC is available. Full archive is never treated as Outbox-only without TOC inspection.
   - Revalidate ledger/anchor; read immutable manifest (canonical hash), file size, file SHA-256 from downloaded object; `pg_restore --list`; verify TOC/owners/dependencies/DB identifier/PG major/tool compatibility; verify `backup_valid` latest ledger state anchored.
6. **Record preflight + restore start.** Append `restore_preflight` and `restore_started` events with backup ID/hash/manifest hash/path/options/operator; checkpoint. Any failure → abort/BLOCKED.
7. **Restore with path-specific options.** Path A: no `--role=outbox_owner`, no `--no-owner`/`--no-privileges`, no `-j`, no `-C`; single-transaction if single identity proven, otherwise explicit multi-phase with gate closed and failure plan; Path B: validated Outbox-only TOC/archive, `--use-list`, `--clean --if-exists`, `--single-transaction --exit-on-error`, `--role=outbox_owner`; no `-j`/`-C`; local compatibility test proven before use. Gate stays closed.
8. **Verify restore outcome/post-restore.** Check exit/signal/timeout; on failure/uncertainty follow §18 (single-transaction rollback/clean restart; no blind continuation). Append `restore_finished`/failure event with redacted output hash. Provision/verify schema, gate closed, ownership/ACL/functions/sequences/extensions/migration/roles (§8, §19); record events.
9. **Apply new UUID epoch while closed.** Validate ledger/anchor; generate fresh CSPRNG UUID; append `epoch_created` + checkpoint; apply `set_publication_epoch_id` to gate closed; read back compare; append `epoch_applied` + checkpoint; old claims/leases fail; retry same UUID only.
10. **Complete post-restore verification.** §19 checks and V8.2 post-restore checks; any failure → `restore_failed`/blocked; no reopen.
11. **Collect evidence and reconcile candidates.** Harvest external evidence into ledger; build candidates incl missing Deliveries/per-part; apply V8.2 §15 matrix; no auto resend; any unresolved → blocked; owner may quarantine (not proof of not-sent); risk acceptance cannot resolve.
12. **Resolve incident and get separate owner resume approval.** `resolved` only when zero unresolved/final evidence/epoch/ledger/anchor valid/no open recovery; append separate `resume_approved` with owner identity/role/approved epoch; checkpoint.
13. **Open gate and enable external switch.** Call `open_delivery_gate` with approved UUID/approval hash while closed; verify read-back; enable `OUTBOX_PUBLISH_ENABLED`; record events/checkpoint; run bounded post-resume check. Any anomaly: disable external, close gate, blocked.

Fail-closed: ledger/anchor unavailable, gate not confirmed closed, quiescence unproven, manifest/hash/TOC/preflight failed, restore failed/unverified, epoch mismatch, or any unresolved candidate → no restore/reopen; no legacy fallback; no auto retry; preserve evidence.

---

## 21. Security Implications

- **Function-only runtime unchanged:** `outbox_worker` never receives direct table/sequence SELECT; backup uses `outbox_backup_reader`+dedicated login; restore uses `outbox_restore_executor`+dedicated login; migration pre-provisioned. Full restore admin identity is separate and not used for runtime/backup.
- **Full restore path is blocked on Aiven** until ownership/membership privileges are proven; do not grant `outbox_owner`/admin broadly to runtime or backup; do not use superuser as an everyday path.
- **Manifest immutability:** no mutable status/grant in manifest; hash registered in ledger/envelope; backup validity only via ledger event + anchor + file/manifest read-back. Tampering/corruption detectable; manifest store must be restricted/immutable-by-policy or failure blocks.
- **Ledger/anchor:** V8.2 dual-store requirements remain; writer cannot rewrite anchor; event schema hash chain + anchor; no secrets/payload bodies in ledger; evidence hashes only. Provider capability UNVERIFIED; no Object Lock/versioning assumption for B2; no Git force-push assumption.
- **Locking/error handling:** limited deadlock guarantee documented; lock order Gate→Delivery→Part→Attempt→Part-Attempt; retries bounded and DB-only; no retry that could repeat Telegram POST; commit-unknown fails closed; no universal deadlock claim.
- **Restore failure:** gate closed across all stages; no `--no-owner`/`--no-privileges` live; missing roles/ACL mismatch block; partial restore never accepted; gate reopen only after verified restore + epoch + reconciliation + owner approval; no legacy publisher on failure.
- **Scope/privacy:** no deletion of `original_text` or `ai_payload`; no secret/DSN printed; restore logs redacted and hashed; PII/raw evidence restricted; no new paid service; no 2PC/single DB preserved.
- **Aiven/B2 unknowns:** all provider capabilities remain UNVERIFIED; design does not claim production behavior without non-Production evidence.

---

## 22. Preserved Decisions

Preserved without change: Single Database Outbox; no 2PC/Prepared Transactions; B-1C scope (Immediate public, Immediate admin_preview, Daily Report channel, Daily Report admin_summary, Scheduled Slot channel, Slot admin report, Scheduled Daily Card, Flag Alert after Stable Batch ID); out-of-scope Admin Operational Alerts, Dev/Test Alerts, Test/manual Daily Card scripts, Telegraph creation, News collection, AI analysis; no automatic retry for `unknown`; ambiguous fails closed; no exactly-once claim; Evidence preserved; `original_text` and `ai_payload` never deleted; no paid service/trial/plan change; B2 only existing unverified free capacity; no unverified Aiven/B2 capability assumed; function-only runtime and separated roles; `synchronous_commit=on` for Outbox boundaries; V8.2 UUID epoch, incident/candidate semantics, quiescence, ledger/anchor, gate lock contract.

No decision OD-1..OD-32 is changed by V8.3. New decisions are only OD-33 onward (§23). Any conflict with earlier decisions is resolved in favor of preserving them unless the four V8.3 corrections explicitly refine them (restore path separation, immutable manifest, limited deadlock claim, ownership/ACL failure handling).

---

## 23. Owner Decisions

New decisions only (OD-33+), distinct from OD-1..OD-32. Status values: DESIGN DECIDED, OWNER APPROVAL REQUIRED, UNVERIFIED EXTERNAL DEPENDENCY, BLOCKED.

| Decision ID | موضوع | تصمیم پیشنهادی | دلیل | اثر بر امنیت/دسترس‌پذیری | وابستگی به شواهد بیرونی | وضعیت |
|---|---|---|---|---|---|---|
| OD-33 | Full Database Restore production eligibility on Aiven | Do not issue a definitive Production full-restore command. Mark Path A AIVEN **BLOCKED** until ownership/membership/extension/superuser-item proof exists; use Path B only with Outbox-only archive/TOC when applicable | Full archive mixed owners; Aiven no superuser; restore identity privilege unproven; wrong command risks wrong owners/ACL or silent skip | Security: prevents wrong-owner/unsafe live restore. Availability: full DR path unavailable until evidence; incident can remain blocked | B-1F non-Production role/ownership/extension tests; actual object owner graph; current archive TOC | **BLOCKED / UNVERIFIED EXTERNAL DEPENDENCY** |
| OD-34 | Outbox schema archive strategy | Support two inputs: future Outbox-only `pg_dump --schema=outbox -Fc`, and verified filtered TOC from full archive; never treat full archive as Outbox-only without TOC inspection; current `backup_outbox.sh` absent | Path B needs exact Outbox scope; full archive would touch public objects or fail dependencies | Security: avoids wrong-scope restore. Availability: needs TOC tooling/test; new separate Outbox archive requires backup script/role provisioning | Local PG18 test with actual archive fixture; Aiven role/ACL restore unproven | **OWNER APPROVAL REQUIRED** (implementation/path use); design method DESIGN DECIDED |
| OD-35 | Restore path selection rule and multi-phase failure policy | Choose Path A vs B explicitly in incident record; if Path A single-session single-transaction cannot be proven, multi-phase is allowed only with explicit transaction boundaries, gate closed, no partial acceptance, verified retry/clean-state plan; otherwise BLOCKED | Prevents blind continuation on partial DB | Security: fail closed. Availability: multi-phase extends outage; blocked if clean state impossible under free single DB | Actual Aiven/TOC/role test; local phase compatibility | DESIGN DECIDED (procedure); AIVEN UNVERIFIED |
| OD-36 | Immutable manifest content and Envelope | Manifest immutable; no status fields inside; required fields per §10.2; optional separate immutable Envelope with `manifest_sha256`; corrections/new status only via ledger events/new backup_id | Mutable manifest breaks hash/evidence; status belongs in append-only ledger | Security: integrity/circular-free hash. Availability: no manifest rewrite required; new registration overhead | Manifest storage capability (B2/Git) UNVERIFIED | DESIGN DECIDED |
| OD-37 | Manifest canonicalization and hash algorithm | `json-c14n-v1` as specified; SHA-256; `manifest_sha256 = SHA-256(canonical_manifest_without_manifest_sha256)`; `backup_file_sha256 = SHA-256(file bytes)`; test vectors recorded in implementation | Deterministic cross-tool hash; no circular dependency | Security: detects manifest/file tamper. Availability: canonicalization implementation must match both backup/restore tools | Local cross-tool test vectors; no external dependency | DESIGN DECIDED |
| OD-38 | Backup validity event chain | Required ledger events: backup_created → backup_hash_verified → backup_upload_verified → manifest_created → manifest_registered → backup_valid; any failure → backup_invalid; validity only from latest valid event + manifest/file/anchor match; manifest-created-but-unregistered is not valid | Single authoritative truth; avoids trusting mutable flag | Security: no unregistered/invalid backup restore. Availability: more steps/read-backs may fail backup; fail closed | Ledger/anchor provider availability/permissions UNVERIFIED | DESIGN DECIDED |
| OD-39 | Read-back source contract | Local disk re-read of file, remote object read-back hash, immutable manifest read-back canonical hash, ledger get/list hash-chain read-back, independent anchor checkpoint read-back; no memory/local-variable-only proof; repeat at restore preflight | Ensures evidence from durable storage, not process state | Security: detects upload/store tamper. Availability: read-back time/egress; B2 zero egress unverified/free limits | B2/Git storage capability/egress/capacity UNVERIFIED | DESIGN DECIDED (contract); provider UNVERIFIED |
| OD-40 | Locking guarantee scope | Only guarantee: common Gate→Delivery(→Part→Attempt→Part-Attempt) order removes reverse-order Gate/Delivery deadlock cycle; all other deadlocks (unique/FK/trigger/SECURITY DEFINER/recovery/batch/DDL) require independent analysis and concurrency tests; use approved limited wording in docs/comments | Avoid overclaim; reality includes many lock sources | Security: accurate risk. Availability: retries/timeouts for residual deadlocks; no universal freedom claim | Local concurrency tests future; PG behavior documented | DESIGN DECIDED |
| OD-41 | DB error/retry policy | `40P01`/`55P03`/`40001`: bounded DB-only retry (proposal max 3, 100/200/400ms + jitter, lock_timeout ≤ request timeout); `57014` inspect/limited; `23505`/`23503` no blind retry; `08xxx`/commit unknown query state and fail closed; no retry repeats HTTP or side-effect operations; start commit = authorization | Prevents duplicate Telegram caused by transaction retry; bounded handling | Security: protects duplicate boundary. Availability: some failures surface after 3 retries; operator visible | Local error-injection/concurrency tests future | DESIGN DECIDED |
| OD-42 | Restore option lock-down | Enforce per-path options: Path A no `--role=outbox_owner`, no `--no-owner`/`--no-privileges`, no `-j`, no `-C`; Path B requires validated Outbox TOC, `--clean --if-exists`, `--single-transaction --exit-on-error`, `--role=outbox_owner`, no `-j`/`-C`; single-transaction scope only where compatible/proven | Avoid generalized command and partial/wrong restore | Security: prevents wrong owner/partial restore. Availability: Path A blocked; Path B depends on local compatibility test | PG18 local compatibility test not run; Aiven option behavior UNVERIFIED | DESIGN DECIDED (option rules); LOCAL TEST PENDING |
| OD-43 | Ownership/ACL post-restore acceptance | Any owner/ACL/extension/migration mismatch blocks; no `--no-owner`/`--no-privileges` live; missing roles block; corrective DDL needs owner approval/ledger; worker no direct SELECT; PUBLIC revokes verified | Wrong owner/ACL breaks security boundary and could grant runtime too much | Security: enforces least privilege. Availability: strict checks may block restore until role provisioning fixed | Actual Aiven object owner graph/membership/ACL UNVERIFIED | DESIGN DECIDED; AIVEN UNVERIFIED |
| OD-44 | Manifest/ledger provider and retention | Retain V8.2 dual-store requirement; verify provider controls/capacity before any use; manifest/ledger/evidence retention independent of DB backup prune; no assumption B2 10GB/Object Lock or Git force-push disabled | Provider controls are unproven; deleting evidence invalidates restore | Security: audit durability. Availability: storage outages block backup validity/restore | B2 and GitHub capability/capacity/retention settings | UNVERIFIED EXTERNAL DEPENDENCY |

---

## 24. External Dependencies

| ID | Dependency | Current status | Required verification |
|---|---|---|---|
| E-01 | Actual Aiven object ownership graph (public tables/functions/sequences/extensions/owners) and TOC of current full backups | UNVERIFIED (no DB/B2 access) | Owner-approved read-only catalog/TOC inspection on non-Production or by owner; no secret output |
| E-02 | `avnadmin` or dedicated restore identity ability to DROP/CREATE/ALTER OWNER/restore ACL for every archive object owner; SET ROLE memberships | UNVERIFIED; no superuser | Non-Production Aiven B-1F role/restore test; no Production trial |
| E-03 | Extension creation/restore and superuser-requiring TOC entries under Aiven | UNVERIFIED | Inspect archive TOC + non-Production test; if unavoidable superuser item → Path A BLOCKED |
| E-04 | `pg_restore --single-transaction --clean --if-exists --use-list/--role` compatibility with actual schema/extension/triggers and Postgres 18 custom archive | VERIFIED IN DOCUMENTATION for single-transaction semantics; actual compatibility NOT TESTED | Local disposable PostgreSQL 18 implementation test; then non-Production Aiven; never Production trial |
| E-05 | Outbox roles (`outbox_backup_reader`, `outbox_restore_executor`, dedicated logins, `outbox_owner`) creation/membership/SET ROLE on Aiven | UNVERIFIED | B-1F non-Production |
| E-06 | B2 account/bucket/key permissions, versioning/Object Lock/retention if used, current capacity/retention, read/write for manifest/ledger/backup | UNVERIFIED | Owner console/API check, no secrets printed |
| E-07 | Manifest/ledger independent storage provider pairing capability and durability across crash/runner loss | UNVERIFIED external | Owner selects/verifies pairing; non-Production test |
| E-08 | Real identity of `DATABASE_URL` (backup/restore/app/migration) and privilege boundary | UNVERIFIED | Owner checks secret role without sharing value; B-1F |
| E-09 | Current DB size/disk free/WAL/TOAST/bloat and Aiven Free retention/PITR | UNVERIFIED | Owner-approved read-only measurement / Console/Support |
| E-10 | GitHub repository variable/branch/environment/audit/log retention settings for shared fence and ledger anchor if Git used | UNVERIFIED | Owner checks repo settings |
| E-11 | Telegram transport hidden retries in pinned aiogram/aiohttp | UNVERIFIED (B-1B code audit only) | Non-Production transport test |
| E-12 | Actual `synchronous_commit` live value and permissions/reloptions on Aiven | UNVERIFIED | Owner-approved read-only query or B-1F |

Restore cannot be claimed verified while E-01..E-08 relevant prerequisites remain unproven. Path A specifically stays BLOCKED; Path B remains AIVEN UNVERIFIED.

---

## 25. Acceptance Criteria

V8.3 can take status `DESIGN REVISION COMPLETE` when all are true:

1. Full Database Restore and Outbox Schema Restore are fully separated; Path A forbids `--role=outbox_owner`; Path B requires Outbox-only archive or validated TOC; full archive not treated as Outbox-only without TOC inspection.
2. Restore command has no ownership/scope ambiguity; Path A has no definitive Production command and is explicitly BLOCKED/UNVERIFIED on Aiven; Path B command flags/role/TOC/scope defined.
3. Current project archive (`pg_dump -Fc` full) is matched to Path A; Path B use of current full archive requires TOC validation and is UNVERIFIED until inspected; missing `backup_outbox.sh` reported.
4. Aiven limitations explicitly recorded: no superuser, `avnadmin` attributes, ownership/membership/extension/ACL prerequisites, actual owner graph UNVERIFIED, no Production test.
5. Manifest is immutable; status not stored by rewriting manifest; required fields defined.
6. Manifest hash defined without circular dependency: versioned canonicalization, hash over canonical manifest without its own hash, value in Envelope/ledger; file hash over exact bytes.
7. Backup validity established only via valid ledger event chain + anchor + manifest/file read-back; manifest created but unregistered is not valid; invalid backup not restorable.
8. Read-back has explicit source and proof target for backup file, manifest, ledger, Trust Anchor; no memory-only proof.
9. Deadlock claim limited exactly to Gate/Delivery reverse-order cycle; other deadlock sources (constraint/FK/trigger/SECURITY DEFINER/recovery/batch/DDL) documented and require concurrency tests; approved limited wording included.
10. SQLSTATE `40P01`, lock timeout (`55P03`), serialization (`40001`), commit-unknown behavior, bounded retry/backoff, and no HTTP retry from DB retry defined; side-effect operations not retried.
11. Restore failure never opens gate; single-transaction/multi-phase boundaries, crash matrix, no blind continuation/partial acceptance, verified retry/rebuild plan defined.
12. Ownership and ACL defined separately for both paths, including expected owners, role existence, ownership transfer limits, ACL timing, missing-role behavior, verification methods.
13. Option compatibility matrix covers archive/manifest/list/exit-on-error/single-transaction/no-owner/role/create/clean/if-exists/jobs/schema/TOC for both paths; PG18 docs basis recorded; `--single-transaction` not generalized beyond compatible paths.
14. No unverified Aiven/B2/GitHub capability claimed verified; external dependencies listed with statuses.
15. OD-1..OD-32 preserved; new decisions OD-33+ recorded with allowed statuses; B-1C scope and preserved constraints unchanged; no auto-retry of unknown; original_text/ai_payload preserved; no paid service/2PC/single DB violations.
16. Only V8.3 new file created; V8/V8.1/V8.2 and other files unchanged; `phase_a_evidence.patch` unchanged; no commit/push in this phase; no code/SQL/DB/Aiven/Telegram/backup/restore/prune action.
17. Final status explicit; Full Restore Aiven status BLOCKED, Outbox Aiven status UNVERIFIED, B2/provider statuses UNVERIFIED, design status DESIGN REVISION COMPLETE.

---

## 26. Final Status

**Overall: DESIGN REVISION COMPLETE** for the bounded V8.3 corrections.

Status by area:

| Area | Status |
|---|---|
| V8.3 document design (four corrections) | DESIGN REVISION COMPLETE |
| Full Database Restore on Aiven | **BLOCKED / UNVERIFIED EXTERNAL DEPENDENCY** — no Production command |
| Full Database Restore overall | DESIGN READY (conditional); LOCALLY VALIDATABLE |
| Outbox Schema Restore | DESIGN READY; LOCALLY VALIDATABLE; AIVEN UNVERIFIED |
| Immutable Backup Manifest | DESIGN READY; provider storage UNVERIFIED |
| Deadlock/Locking | DESIGN READY with limited claim; local concurrency tests required |
| Restore failure/ownership/ACL | DESIGN READY; AIVEN UNVERIFIED |
| B2/Aiven/GitHub/DB external facts | UNVERIFIED EXTERNAL DEPENDENCY |

No implementation or Production change is authorized by this document. `phase_a_evidence.patch` remains untracked and unchanged; no Git commit/push was performed.
