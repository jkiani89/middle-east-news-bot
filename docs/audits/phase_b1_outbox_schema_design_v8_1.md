# Phase B-1 — Telegram Outbox Design V8.1 (Restore Incident Recovery, Backup/Restore Security, Publication Fencing)

Status: Design revision — replaces V8 for architecture review; NOT implementation authorization
Repository: jkiani89/middle-east-news-bot
Branch: phase-a-atomic-article-claim
HEAD expected and observed at B-1H.1 start: 488a62c120949ab1dcaf7b74f84f85a12c6847cb
V8 parent: 5e49bb28993bd333340a24f30980959fb009d343
V8 file: docs/audits/phase_b1_outbox_schema_design_v8.md
Source baseline: V7 (`phase_b1_outbox_schema_design_v7.md`) and V8 (`phase_b1_outbox_schema_design_v8.md`)
Review date: 2026-12-22
Scope: Design only. No code, SQL, migration, database connection, Aiven change, Telegram send, backup, restore, prune, package change, Git commit, push, PR, merge, or deployment.

Evidence convention used in this document. Every material claim carries one of:
VERIFIED IN CODE, VERIFIED IN DOCUMENTATION, VERIFIED LOCALLY, VERIFIED ON AIVEN, INFERRED, UNVERIFIED.

- VERIFIED IN CODE means the cited repository file at the baseline shows it. It does not prove a secret value or a running identity.
- VERIFIED IN DOCUMENTATION means a repository document or the cited official PostgreSQL/Aiven/GitHub page states it.
- VERIFIED LOCALLY means a local command observed it in this workspace. No local PostgreSQL cluster was started or queried in B-1H.1.
- VERIFIED ON AIVEN is used only for cited B-1D read-only historical facts. No Aiven connection was made in B-1H.1.
- No exactly-once guarantee for Telegram delivery is claimed.

---

## 1. Executive Summary

V8.1 keeps the V7/V8 function-only Outbox model, single-database design, retry contract, and B-1C business scope. It corrects three architecture defects and two contradictions found in V8:

1. **Restore Incident Recovery.** A restore to backup time T deletes every Delivery, Part, Attempt, Part-Attempt, Recovery, Idempotency key, and Fingerprint created after T. A query on the restored database cannot reconcile them. V8.1 adds an independent `RESTORE_INCIDENT` model, an external append-only evidence ledger, an incident state machine, a reconciliation matrix, and fail-closed rules for missing or ambiguous deliveries.
2. **Backup and Restore Security.** The backup workflow uses the same repository secret `DATABASE_URL` as the application. The real runtime role of that secret is UNVERIFIED. The V8 statement that `pg_dump` runs as `avnadmin` is not proven by code. V8.1 separates three identities: a read-only Outbox backup identity, an Outbox restore identity, and the existing full-database operation; it never grants direct table SELECT to `outbox_worker`.
3. **Publication Fencing.** V8's DB gate only covers future Outbox functions; today all Telegram paths are legacy and do not check any Outbox gate. V8's external repository variable is read only when a job starts and cannot stop an active run. V8.1 defines a shared external kill switch, runner quiescence, in-flight drain, DB gate with epoch/generation fencing, and explicit treatment of legacy and out-of-scope Telegram paths.

Corrections to contradictions:

4. **`synchronous_commit`.** V8 used MUST for most boundary statements and SHOULD for `claim_delivery`. V8.1 makes every Outbox state-changing boundary MUST use `SET LOCAL synchronous_commit = on` in both the function body and the caller transaction. No Outbox state-changing function is exempt.
5. **Retention and capacity.** V8 kept all failed rows forever in one section but allowed terminal failed rows into archive in another, and used a fixed 12-month window. V8.1 provides a complete state-by-state retention matrix and replaces fixed TTL-like retention with capacity-driven thresholds. Ambiguous state is never deleted or auto-retried.

Publication Fencing model in one line: external switch off → stop new runs → quiesce runners → drain/record in-flight requests → close DB gate and bump generation → restore → provision gate closed → verify roles/ACL → collect external evidence → reconcile → operator approval → open DB gate (new publication epoch) → enable external switch → post-resume check. Any failed step leaves both gates closed.

Final status of this revision: see §22–§26. Owner decisions remain open and Aiven-specific behavior remains UNVERIFIED until a real non-Production Aiven test (B-1F) exists. Status: **PARTIAL — OPEN DECISIONS**.

---

## 2. Baseline and Scope

### 2.1 Baseline record (VERIFIED LOCALLY)

Recorded before creating this file:

| Item | Observed value |
|---|---|
| Branch | `phase-a-atomic-article-claim` |
| HEAD | `488a62c120949ab1dcaf7b74f84f85a12c6847cb` |
| HEAD parent | `5e49bb28993bd333340a24f30980959fb009d343` |
| Tracked modified files | none (`git diff --name-only` empty) |
| Staged files | none (`git diff --cached --name-only` empty) |
| Untracked files | `phase_a_evidence.patch` only before this document |
| `phase_a_evidence.patch` status | untracked, unchanged |
| `phase_a_evidence.patch` SHA-256 | `f33464e6c9184377d82f9442f63640e4cffd08f585cd15f9709ad63031ca1c3c` |
| V8 file state | tracked at HEAD, unchanged (`docs/audits/phase_b1_outbox_schema_design_v8.md`) |

The HEAD matches the requested baseline. No Git state repair was needed.

### 2.2 Files inspected

- `docs/audits/phase_b1_outbox_schema_design_v8.md` (full)
- `scripts/backup.sh`, `scripts/restore.sh`, `scripts/restore_drill.sh`, `scripts/resolve_backup_storage.sh`, `scripts/prune_backups.sh`, `scripts/migrate_with_backup.sh`
- `.github/workflows/backup.yml`, `.github/workflows/restore-drill.yml`, `.github/workflows/cron.yml`, `.github/workflows/daily_card_test.yml`
- `docs/BACKUP_RESTORE.md`, `docs/DEPLOYMENT.md`
- Telegram paths: `app/telegram/publisher.py`, `app/notifications/alerts.py`, `app/processors/pipeline.py`, `app/scheduler/jobs.py`, `scripts/run_once.py`, `scripts/dev_only/send_daily_card.py`, `scripts/dev_only/send_test_alert.py`
- `app/database/connection.py`, `app/config.py` (where referenced)
- Secret usage was inspected by name only in workflows and docs. No secret value, DSN, token, or `.env` content was read or printed.

### 2.3 Scope (B-1C, unchanged)

Inside Outbox:

1. Immediate public delivery
2. Immediate `admin_preview` delivery
3. Daily Report channel delivery
4. Daily Report `admin_summary` delivery
5. Scheduled slot channel delivery
6. Slot admin report delivery
7. Scheduled Daily Card delivery
8. Flag Alert delivery after a stable batch identity exists

Outside Outbox (unchanged):

- Admin Operational Alerts (`app/notifications/alerts.py`)
- Dev/test alerts (`scripts/dev_only/send_test_alert.py`)
- Manual/test daily card (`scripts/dev_only/send_daily_card.py`)
- Telegraph page creation
- News collection
- AI analysis

Out-of-Outbox does not mean "allowed to bypass an incident fence". It means these paths do not become Outbox Deliveries. During a Restore Incident they MUST be stopped by the shared external switch or explicitly disabled and recorded in the incident ledger (§8, §13).

### 2.4 Non-goals and prohibitions for B-1H.1

- No modification of V8 or any existing file.
- No code, migration, test, script, workflow, role, schema, table, function, or SQL execution.
- No database connection, Aiven connection, secret read/print, backup, restore, prune, package install, or Telegram send.
- No automatic resend of an ambiguous message.
- No exactly-once claim.
- No paid plan, second PostgreSQL, new paid service, or trial.

---

## 3. V8 Findings

Severity: HIGH = can cause duplicate/lost evidence or unlock publication after restore; MEDIUM = security/operational gap; LOW = clarity/consistency.

| ID | V8 location | Finding | Class | Severity | V8.1 correction |
|---|---|---|---|---|---|
| F-01 | §10.5, §11.3 | Reconciliation assumes restored DB rows exist. Deliveries/Attempts created after T vanish on restore and are never enumerated. | VERIFIED IN DOCUMENTATION (V8 text) | HIGH | Independent Restore Incident model; external evidence required; no DB-only reconciliation (§4–§7). |
| F-02 | §11 | No external evidence model, no incident record outside DB, no state machine, no per-state reconciliation decision. | VERIFIED IN DOCUMENTATION | HIGH | Append-only external incident ledger and state machine (§5–§6). |
| F-03 | §11.2 | "Legacy paths are not gated by the Outbox gate" makes the gate bypassable while legacy paths are the only live paths. | VERIFIED IN DOCUMENTATION + VERIFIED IN CODE (all current send paths are legacy) | HIGH | Shared external publication kill switch for all in-scope Telegram paths; out-of-scope paths stopped by shared switch or explicit disable; one-owner cutover (§13). |
| F-04 | §11.2 | GitHub repository variable is read by a job at start; changing it does not stop a running job or cancel an active run. | VERIFIED IN DOCUMENTATION (GitHub Actions behavior) + workflow inspection | HIGH | Do not rely on live variable for active runs; quiesce/cancel runs, stop new starts, then gate DB (§8, §14). |
| F-05 | §11.2, §14 | `OUTBOX_PUBLISH_ENABLED` does not exist in current workflows or code; no path checks it. | VERIFIED IN CODE (repository search returned no match) | HIGH | Implementation gate to add shared check; currently gate coverage is zero (§13–§14, §24). |
| F-06 | §11.2 | DB gate has no epoch or generation. After close/reopen an old worker with an old lease can pass an `is_open=true` check and start a new send. | VERIFIED IN DOCUMENTATION | HIGH | `publication_epoch`, `gate_generation`, lease token, attempt generation, incident ID; start vs result-recording authorization separated (§15–§16). |
| F-07 | §10, §13 | V8 says `pg_dump` runs as `avnadmin`, but code only shows `secrets.DATABASE_URL`. Actual role is not proven. | VERIFIED IN DOCUMENTATION (docs example/history) vs VERIFIED IN CODE (secret name only); live identity UNVERIFIED | HIGH | Mark Backup Identity UNVERIFIED; design dedicated backup identity (§9–§10). |
| F-08 | §13 | No backup role. Runtime `outbox_worker` has no direct SELECT; no read-only identity exists for Outbox backup. | VERIFIED IN DOCUMENTATION | HIGH | `outbox_backup_reader` (NOLOGIN) + dedicated login membership; SELECT on Outbox tables/sequences only; no worker SELECT (§10, §12). |
| F-09 | §10.2 Q5, §13 | No restore role/ownership model. `scripts/restore.sh` uses shared `DATABASE_URL` and `--clean --if-exists`; ability to drop/recreate `outbox_owner` objects is UNVERIFIED. | VERIFIED IN CODE + UNVERIFIED ownership behavior | HIGH | `outbox_restore_executor` membership with `outbox_owner`; split schema restore; no `--no-owner`; fail closed; test matrix (§11, §24). |
| F-10 | §11.1–§11.3 | Runbook lacks active-run identification, quiescence, in-flight HTTP handling, role/ACL verification, crash continuation, and post-resume check. | VERIFIED IN DOCUMENTATION | HIGH | Complete 15-step runbook with evidence and crash rules (§8). |
| F-11 | §11.3 | Missing Delivery after T has no decision. "Reconcile old Deliveries" is undefined when rows are gone. | VERIFIED IN DOCUMENTATION | HIGH | Missing candidate is unresolved by default; no same-key recreate; no automatic send; owner/operator decision (§4, §6, §7). |
| F-12 | §8.2, §11 | Image after `unknown`: V8 says bytes are kept, but no explicit rule for operator-approved resend after purge or missing bytes. | VERIFIED IN DOCUMENTATION | MEDIUM | Recovery must first confirm original Delivery outcome; new send is always a new Delivery with new key and fresh bytes; if original bytes missing, old Delivery can never be claimed/started; fail closed (§4.4, §7, §18). |
| F-13 | §8.2 | V8 says image bytes kept while `unknown`; retention section says archive only terminal non-unknown. No state matrix for all states. | VERIFIED IN DOCUMENTATION | MEDIUM | Full Retention State Matrix; unknown never pruned/archived for prune; image purge only terminal + grace + no open incident/recovery (§18). |
| F-14 | §6.3 | `claim_delivery` is SHOULD while `start_part_attempt` is MUST; claim issues lease authority. | VERIFIED IN DOCUMENTATION | MEDIUM | All Outbox state-changing boundary commits are MUST `synchronous_commit=on`; table in §17. |
| F-15 | §9.2 vs §9.3, §16 | V8 keeps all failed rows in one place but permits failed permanent archive elsewhere; fixed 12 months conflicts with High 730 MiB/year on 1 GB disk. | VERIFIED IN DOCUMENTATION | HIGH | Capacity-driven thresholds; failed permanent eligible only after retry window + grace + verified archive; no fixed timer alone (§18–§19). |
| F-16 | §1, §9.2, §10.1, §12 | V8 treats B2 10 GB as known free capacity and says daily backup to B2; docs/workflow show resolver may choose R2, credentials are secrets, real bucket/use UNVERIFIED. | VERIFIED IN DOCUMENTATION (repo docs) vs UNVERIFIED live account | HIGH | Claims split by source; B2 availability/capacity UNVERIFIED; no design assumes 10 GB proven; archive deferred (§20). |
| F-17 | §10.1, §23 OD-5 | V8 says prune default 8 days as if active. No workflow invokes `prune_backups.sh`; only manual `--yes`. | VERIFIED IN CODE | HIGH | Actual retention is UNVERIFIED/manual; no automatic 8-day deletion; prune is forbidden during incident and before archive verification (§20). |
| F-18 | §10.1 | `docs/DEPLOYMENT.md` says backup 02:00 UTC, `backup.yml` schedule is 01:00 UTC; docs also mention older PostgreSQL 16. | VERIFIED IN CODE + DOCUMENTATION | LOW | Record as documentation drift; use workflow code for current schedule; no change to docs in this phase. |
| F-19 | §11.2 | No record who opened/closed gates, no external audit of gate changes, no incident approval history. | VERIFIED IN DOCUMENTATION | MEDIUM | Gate transition evidence in incident ledger, operator identity, approval event; DB gate fields; hash chain (§5, §8, §14–§15). |
| F-20 | §6.2 | V8 says both function body and application wrapper use `SET LOCAL`; needs explicit rule that no later statement in same transaction resets it and no transaction spans HTTP. | VERIFIED IN DOCUMENTATION (V8 rule) / implementation gap | MEDIUM | Same-transaction override forbidden; wrapper and function both set; test checks `current_setting`; no network I/O in open transaction (§17). |
| F-21 | §10.4, §11.3 | No rule that daily full dump may be deleted by prune before Outbox archive/incident completes. | VERIFIED IN CODE (prune scope) | HIGH | Prune freeze during incident and until archive/evidence verified; owner decision on dump retention (§20, §25). |
| F-22 | §11.2 | GitHub Actions logs/artifacts could be mistaken for durable evidence; repo uploads only `dry-run-briefing` with 7-day retention. | VERIFIED IN CODE | MEDIUM | Logs/artifacts are short-lived secondary evidence only; no guarantee; external ledger required (§5). |
| F-23 | §13.2 | V8 requires `ADMIN TRUE` for migration membership; this lets migration grant `outbox_owner` to others. | VERIFIED LOCALLY (B-1E) + V8 text | MEDIUM | Keep V8 membership as baseline but record residual risk and owner decision on removing `ADMIN TRUE` after pre-provisioning (§12, §25). |
| F-24 | §15, §16 | No explicit logging requirement for delivery key/attempt/destination/message ID outside DB, needed when DB rows are lost. | VERIFIED IN CODE (current logs incomplete for this) | HIGH | Future Outbox must emit key/attempt/destination/result events suitable for external evidence; no payload/secrets; implemented only in future phase (§5.3). |

Findings still open after V8.1 (cannot be closed by design alone):

- Real identity of `DATABASE_URL` at runtime: UNVERIFIED (no secret read).
- B2 account active, bucket, credentials, write permission, current usage/free space, retention: UNVERIFIED (no external connection).
- Aiven ability to create dedicated roles, grant `WITH INHERIT TRUE, SET TRUE`, `SET ROLE outbox_owner`, global `ALTER DEFAULT PRIVILEGES`, drop/recreate `outbox_owner` objects under restore: UNVERIFIED (no non-Production Aiven).
- Free plan backup retention/PITR/restore options: UNVERIFIED.
- GitHub repository variable permissions, audit log retention, log/artifact retention configured for this repository: UNVERIFIED.
- Existing DB size/disk free, WAL/TOAST/bloat contribution: UNVERIFIED.

---

## 4. Restore Incident Model

### 4.1 Mandatory scenario

1. Last usable backup was taken at time T.
2. After T, new Deliveries and Attempts were created.
3. Some of them were sent to Telegram.
4. The database failed and was restored from backup T.
5. All rows created after T are absent. Telegram has no rollback.

This includes Deliveries, Parts, Attempts, Part-Attempts, Recoveries, idempotency keys, fingerprints, and possibly Article/JobLog rows.

### 4.2 Core rule

A Restore Incident MUST be detected and recorded outside the database before the restore proceeds. Reconciliation MUST not depend on the existence of a Delivery row in the restored database.

The incident record MUST survive the restore. It is not stored only in the database being restored.

### 4.3 Incident identity and evidence requirements

Every incident MUST have:

- `incident_id`: unique, human-readable UTC-based ID (for example `RI-<UTC timestamp>-<short random>`), immutable.
- `incident_created_at`: UTC timestamp.
- `backup_identifier`: object key/filename of the chosen dump.
- `backup_timestamp`: UTC dump timestamp derived from filename and verified object metadata where possible.
- `restore_timestamp`: UTC time restore started/finished.
- `affected_time_window`: `[backup_timestamp, restore_timestamp]` plus a safety margin; listing of all known events after T.
- `known_delivery_keys`, `known_part_attempts`, `known_destinations`, `known_message_ids`, payload/manifest fingerprints: collected from external sources (§5).
- `evidence_source`, `evidence_hash`: for each piece of evidence.
- `operator_identity`: GitHub actor and/or operator identifier; DB `session_user` where applicable.
- `reconciliation_decision`, `unresolved_reason`, `approval_history`: append-only events.

If any required field is unknown, it MUST be recorded as `unknown`, not omitted or guessed.

### 4.4 Missing Delivery after restore: mandatory decision

If a Delivery existed after T (known from logs/evidence) but has no row in the restored database:

1. It MUST NOT be silently recreated.
2. It MUST NOT be recreated with the same `delivery_key` automatically. The unique key may have been sent and its tombstone/row is gone with the dump.
3. It is a **Restore Incident Candidate** with state `unresolved` by default, regardless of whether the operator suspects it was sent.
4. It MUST NOT be sent automatically. No automatic path may publish it.
5. The operator MUST collect evidence from Telegram destination, workflow logs, application logs, and any external note/artifact from before restore.
6. If evidence proves it was sent: record `confirmed_sent` and do not resend.
7. If evidence proves it was not sent: record `confirmed_not_sent`; sending is allowed only by an explicit operator decision after approval, as a **new Delivery with a new key** (never the old key), subject to duplicate-risk acknowledgement and the normal Outbox protocol. Even then, absence of logs alone is not proof of non-send.
8. If evidence is missing, incomplete, or contradictory: record `unresolved`; keep publication gates closed; do not send. The owner/operator may choose to abandon publication of that candidate. Abandoning means "do not send"; it never means "send now".
9. If the candidate's `delivery_key` is not recoverable from any external source, it cannot be checked against a tombstone. It stays unresolved; no automatic publish. A new send would need a new operator-generated key and explicit approval.

Who decides: the operator may collect evidence and record decisions; the owner (or explicitly named approver) must approve resumption of publication and any new send for a candidate from an incident. A single developer cannot both declare an incident resolved and reopen the gate without the recorded approval event.

### 4.5 Image bytes in a Restore Incident

- V8 Option A stores image bytes only while a Delivery is non-terminal. If a photo Delivery was created/sent after T and vanishes on restore, its bytes are gone.
- If a photo Delivery exists in the restored DB in `unknown` or non-terminal state, the evidence must show whether bytes exist. If bytes are missing (`image_bytes IS NULL` with `image_sha256 IS NOT NULL`), `claim_delivery`/`start_part_attempt` MUST fail closed; no send occurs.
- Operator approval to re-send a card after an incident requires fresh rendered bytes and a **new Delivery with a new key**. The old Delivery cannot be repaired by supplying new bytes; its `manifest_fingerprint` is frozen.
- If the operator confirms the old card was not sent, the new send must still record the old candidate decision and duplicate-risk acknowledgement. If the operator cannot access the old bytes or destination evidence, the candidate stays unresolved.

### 4.6 Restore target and schema provisioning

- Restore is into the existing free database via `pg_dump`/`pg_restore` path; no second database, no fork to paid plan.
- After restore, `outbox` schema, gate row, roles, functions, ACLs, ownership, and triggers MUST be verified before any runner starts.
- If the backup predates `outbox`, the restore does not create Outbox objects. Provisioning MUST run operator-only with migration/owner credentials and MUST insert the gate row as `is_open=false`. Provisioning itself is a state change that must be durable (`synchronous_commit=on`).
- If the gate row exists in the backup and says `is_open=true`, it MUST NOT be trusted. The runbook MUST call an operator-only `force_close_delivery_gate`/`close_delivery_gate` (idempotent, increments generation) before any runner starts. A restore never reopens a gate.

---

## 5. External Evidence Model

### 5.1 Source evaluation

| Source | What it can contain | Outside DB? | Accessible after restore? | Trust level | Can be incomplete? | Proves sent? | Proves not sent? |
|---|---|---|---|---|---|---|---|
| GitHub Actions workflow runs | Run IDs, actor, event, start/end, conclusion, job status | Yes | Yes while run retained; retention UNVERIFIED | Medium (platform record) | Yes: cancelled/missing/failed runs, no row-level attempt state | No, unless logged confirmed message ID/outcome | No |
| GitHub Actions job logs | Publisher logs, chat IDs, message IDs, some status lines, errors | Yes | Yes while logs retained; default/config UNVERIFIED; artifacts 7 days in cron.yml only for dry-run | Medium-low (not tamper-evident for delivery proof; logs can truncate) | Yes; current paths do not log every part/attempt; no Outbox yet | Only if explicit successful Telegram response/message ID is logged and attributable | No; absence of a log line is not proof |
| Application logs (stdout/stderr in Actions) | Same as job logs; no separate long-term store in repository | Yes (only as workflow logs) | Only while GitHub retention keeps them | Low-medium | Yes | Same as job logs | No |
| Backup metadata / dump | Snapshot at T; object name, size, optional hash/list | Yes (object storage) | Yes if object exists and not pruned; B2 access UNVERIFIED | High for state at T; irrelevant for after-T sends | Snapshot excludes post-T and uncommitted | No (cannot show after-T Telegram receipt) | No (only shows state at T) |
| B2 object metadata / archive | Dump list, size, future Outbox archive/incident objects | Yes | Yes only if B2 accessible; UNVERIFIED | Medium; object existence/size not send proof | Yes if archive never built or objects pruned | No by itself | No |
| Future Outbox export/archive | Frozen manifest, fingerprints, keys, message IDs | Yes if exported before restore | Yes if stored outside DB | High if hash-verified | Archive is deferred/not built | Yes for exported terminal records | Only for covered records |
| Operator check of Telegram destination | Visible messages, message IDs, timestamps, chat, screenshots/export | Yes (human) | Yes | Medium; depends on operator care | Yes; similar messages, deleted/edited messages, hidden admin chat, wrong timezone | Yes if message ID/chat/content match is recorded with hash | Weak; absence of visible message is not proof of non-send to a different chat or a deleted message |
| External evidence recorded before restore | Saved logs, incident notes, message IDs, hashes in ledger/issue | Yes | Yes | Medium-high if hashed and attributed | Yes if collection was incomplete | Yes when it contains attributable message ID/outcome | No, unless exhaustive and trusted |
| GitHub issue/PR comments (if used as ledger index) | Human notes, links, timestamps | Yes | Yes; editable/deletable by repo users, audit trail limited | Low-medium unless hash-chained | Yes | No by itself | No |

No source in this table proves non-send by being empty. A negative conclusion requires a positive, documented check of the destination and all possible send paths for the exact affected window, plus corroborating operational evidence. If that cannot be obtained, the candidate is `unresolved`.

### 5.2 GitHub Actions logs/artifacts as permanent evidence

- GitHub Actions logs and artifacts have retention limits. V8.1 does not assume a specific number of days is guaranteed.
- In this repository, `.github/workflows/cron.yml` uploads `scratch/` as artifact `dry-run-briefing` with `retention-days: 7` and `if-no-files-found: ignore`; it is not a production delivery ledger and is absent when there is no dry-run output. VERIFIED IN CODE.
- Workflow runs and logs are not a substitution for an append-only incident ledger. Treat them as secondary evidence: harvest and hash them into the ledger during `evidence_collection`.
- If a required log has already expired, the gap MUST be recorded as `unresolved_reason: evidence_expired`; the incident stays open.

### 5.3 Future Outbox evidence emission (design requirement, not implemented)

To make restore reconciliation possible, the future Outbox implementation MUST emit machine-readable, non-secret events outside the DB (workflow log lines at minimum; exported to incident ledger on detection) for:

- `create_delivery`: `delivery_key`, destination identifier, payload/manifest fingerprint, part count, image hash/size.
- `claim_delivery`/`start_part_attempt`: delivery key, part index, attempt/part-attempt identifier, destination, timestamp, `publication_epoch`, `gate_generation`, outcome of start commit.
- One HTTP outcome line per Part-Attempt: definite accepted (message ID), definite rejected (HTTP code/class), or ambiguous (`unknown`). Never log tokens, full DSNs, payload secrets, or raw HTML that contains sensitive data; use hashes/IDs where needed.

No such logging exists today; current legacy paths do not provide delivery keys or a guaranteed per-attempt record. This is a design requirement for implementation and an open evidence gap for the cutover period.

### 5.4 Out-of-DB append-only ledger

An **Incident Evidence Ledger** MUST exist outside the database before restore starts.

Requirements:

- Append-only: entries are never edited or deleted; corrections append a new event that references the prior event.
- Tamper-evident: each event has `event_seq`, `event_id`, `recorded_at`, `recorded_by`, `prev_hash`, and `event_hash = SHA-256(canonical JSON of event payload without event_hash)`. Canonical JSON uses sorted keys, UTF-8, no NaN/Infinity.
- Durable and accessible after restore: it must not reside only in the Application Database. Candidate stores using existing $0 infrastructure are: (a) the existing B2 bucket under a dedicated prefix, or (b) a Git-backed file in the repository plus commit history. Both depend on unverified availability/capacity; the owner must choose. No new paid service is allowed.
- Fail closed: if the ledger store is unavailable, the incident cannot be recorded as resolved or approved; gates stay closed. If the ledger is unavailable at incident detection, the operator records locally with hash and appends later only when the original hash and timestamp are preserved; the gap is recorded.
- The ledger contains metadata, hashes, IDs and decisions. It must not contain secrets, credentials, DSNs, tokens, or full sensitive message bodies.
- DB mirror (optional future table) may store `incident_id`, gate linkage, and event hashes for DB-enforced checks; the external ledger is authoritative across restore.

Event schema fields (all events may carry the required incident fields; unknown as explicit `unknown`):

```text
event_id, event_seq, event_type, incident_id, incident_created_at,
recorded_at, recorded_by, prev_hash, event_hash,
backup_identifier, backup_timestamp, restore_timestamp, affected_time_window,
known_delivery_keys[], known_part_attempts[], known_destinations[],
known_message_ids[], payload_fingerprints[], manifest_fingerprints[],
evidence_source, evidence_hash,
operator_identity, reconciliation_decision, unresolved_reason, approval_history[]
```

Event types SHOULD include at least: `incident_detected`, `gate_external_closed`, `runs_quiesced`, `restore_started`, `restore_finished`, `gate_db_closed`, `schema_acl_verified`, `evidence_item_added`, `candidate_added`, `candidate_decision`, `incident_unresolved`, `incident_resolved`, `resume_approved`, `gate_db_opened`, `gate_external_opened`, `post_resume_check`.

---

## 6. Restore Incident State Machine

### 6.1 States

`incident_detected` → `publishing_disabled` → `runners_quiesced` → `restore_in_progress` → `restored` → `evidence_collection` → `reconciliation_pending` → `reconciliation_in_progress` → (`resolved` | `unresolved`) → `approved_to_resume` → `publishing_resumed`.

`unresolved` can return to `reconciliation_in_progress` only with new evidence; `resolved` can return to `evidence_collection`/`reconciliation_in_progress` if new evidence appears (append-only; no gate reopen without new approval). `publishing_resumed` can return to `publishing_disabled` on a new incident or suspected problem.

### 6.2 Transition table

| From → To | Allowed actor | Required evidence | Condition | Action | Reversible? | Crash behavior |
|---|---|---|---|---|---|---|
| none → `incident_detected` | Owner/operator (or monitoring alert) | Detection reason, UTC time, observed DB/restore symptom | Any suspected restore/rollback/inconsistency | Create incident ID; append `incident_detected`; immediately proceed to disable external switch | No; incident is permanent record | If crash before append, no record; operator must retry; do not restore until recorded. If append exists, resume at `publishing_disabled`. |
| `incident_detected` → `publishing_disabled` | Owner/operator | External switch change evidence (variable name, old/new state, GitHub actor/time) | External switch set to disabled/unset (fail-closed value) | Disable `OUTBOX_PUBLISH_ENABLED` and disable workflow triggers/active publication paths; append event | Re-enable only by approval | If crash, switch may be half-disabled; re-check and keep disabled; incident stays open. |
| `publishing_disabled` → `runners_quiesced` | Owner/operator | List of workflow runs/jobs; no active `cron.yml`/`daily_card_test.yml`/manual publisher; connection/quiescence check if DB reachable | Zero active sending runs; any cancelled run waited to end; in-flight DB leases identified or accepted as will-expire | Stop new workflow starts; cancel/wait active runs; prevent manual dispatch from sending; record run IDs and times; append event | No automatic reversal; new run needs approval | If crash, assume runners may still be active; do not restore; repeat quiescence check. |
| `runners_quiesced` → `restore_in_progress` | Owner/operator | Backup object key, size/hash, backup timestamp T; quiescence proof; DB gate closed if DB reachable | Both gates closed/fail-closed; all runners quiesced; restore operator authorized | Record pre-restore in-flight state where DB is still reachable; close DB gate if reachable; start `scripts/restore.sh` or approved restore procedure | Restore itself is destructive/irreversible; no "undo restore" | If crash during restore, DB may be partially restored. Stay in `restore_in_progress`; gates remain closed; rerun restore from verified backup only after verifying partial state. |
| `restore_in_progress` → `restored` | Owner/operator | Restore command exit status; dump identity/hash; restore start/end UTC | Restore completed without errors | Verify DB connectivity and baseline schema; append event | No undo | If crash after restore before event, operator re-verifies and appends event; no runner starts. |
| `restored` → `evidence_collection` | Owner/operator | Restore event; schema/role/ACL check results; gate-provision result | DB gate verified closed; `outbox_owner` roles/functions/ACL/ownership verified or provisioning completed with gate closed | Provision Outbox schema/objects if absent; force gate closed/idempotent; verify roles, ownership, ACL, `SECURITY DEFINER`, `search_path`; append `gate_db_closed` and `schema_acl_verified` | No automatic reversal; gate stays closed | If crash after restore before DB gate closed/provisioned: do not start runners; resume at this step; treat gate as closed/unknown and run force-close. |
| `restored` → `incident_unresolved` allowed? | Owner/operator | Failed verification/provisioning evidence | Verification failure cannot be repaired safely | Record `unresolved_reason`; keep gates closed | Re-enter evidence/reconciliation if fixed | Incident stays open; no publish. |
| `evidence_collection` → `reconciliation_pending` | Owner/operator | Evidence inventory (sources checked, hashes, gaps); candidate list | Evidence collection pass completed or declared incomplete; all gaps recorded | Harvest logs/runs/artifacts/B2 metadata/operator Telegram checks; append evidence items; build candidate list | New evidence can be appended later | If crash, resume collection; do not mark complete without inventory. |
| `reconciliation_pending` → `reconciliation_in_progress` | Owner/operator | Candidate list with keys/parts/destinations/unknowns | At least one candidate and assignment to operator | Begin per-candidate reconciliation against §7 matrix | Yes, back to pending if new candidates found | If crash, candidates remain unresolved; gate closed. |
| `reconciliation_in_progress` → `resolved` | Owner/operator + owner approval for any resend/resume | Decision for every candidate; evidence hash; no candidate left silently unknown | Every candidate has a documented decision (confirmed_sent, confirmed_not_sent/abandoned, or explicit unresolved-acknowledged block); no automatic resend pending; all `unknown` resolved or blocked; no open recovery | Append decisions; append `incident_resolved`; if any unresolved candidate exists, use `unresolved` instead of `resolved` unless owner explicitly accepts blocking publication and records it | Yes, resolved may reopen evidence | If crash before append, no resolution; gates closed. |
| `reconciliation_in_progress` → `unresolved` | Owner/operator | List of unresolved candidate(s), missing/contradictory evidence reasons | Evidence insufficient, contradictory, or dispatch absent for a potentially sent part | Append `incident_unresolved`; gates stay closed; no send | Can return to reconciliation_in_progress with new evidence | Safe state; gate closed. |
| `unresolved` → `reconciliation_in_progress` | Owner/operator | New evidence or explicit owner direction to re-check | New evidence added | Append evidence; re-evaluate affected candidates | Yes | Gate remains closed. |
| `resolved` → `approved_to_resume` | Owner (or named approver), not only the operator who performed reconciliation | Incident resolved event; complete decision list; confirmation that no ambiguous/new sends exist; DB gate closed | Owner approval event recorded with identity/time/reason; any new candidate sends explicitly approved with new key and duplicate-risk acknowledgement | Append `resume_approved`; record target `publication_epoch` to be issued | Approved state is not publication yet; can be withdrawn by append + close | If crash before open, gate stays closed; approval is reusable only if incident still resolved and no new evidence. |
| `approved_to_resume` → `publishing_resumed` | Owner/operator | DB gate open result with new `publication_epoch` and `gate_generation`; external switch enabled evidence; post-resume check plan | DB gate opened with approval reference; external switch enabled only after DB gate is open; post-check passes | Open DB gate (increments epoch/generation); enable external switch; run one bounded post-resume check; append `gate_db_opened`, `gate_external_opened`, `post_resume_check` | Can immediately close gates again (new incident/event); any restart requires new approval | If crash after DB open before external enable: external stays closed; finish check or force close and resume approval. If crash after external enable, post-resume check must be run; if failed, disable external and close DB gate, return to `unresolved`/`publishing_disabled`. |
| `publishing_resumed` → `publishing_disabled` | Owner/operator | New incident/suspicion evidence | Suspected duplicate/missing/incorrect outcome | Disable external switch, quiesce, close DB gate (new incident id or reopen same with event) | Yes (back to closed) | Gates default closed; no auto-reopen. |

### 6.3 State machine invariants

- The external switch MUST be disabled before any restore; the DB gate MUST be closed (or proven absent and provisioned closed) before any runner starts after restore.
- No state after `incident_detected` may auto-send anything.
- State transitions are recorded in the append-only ledger before or with the action; an action whose result is uncertain leaves the incident in the earlier fail-closed state.
- A crash never implies success. Any uncertain transition is retried idempotently while both gates remain closed.
- `publication_resumed` is the only state in which new sends are allowed; even then only via the Outbox protocol with the current epoch.

---

## 7. Reconciliation Matrix

Legend:

- Final outcome is the candidate's recorded decision/status.
- "Retry allowed" means automatic/ordinary retry under Outbox after evidence resolution; never during incident.
- "Operator" = named operator; owner approval required for resumption or new key send.
- "Duplicate risk" is residual risk after the decision, not a guarantee.
- Evidence required is the minimum to move from `unresolved`; if absent, state stays `unresolved` and gates stay closed.

| # | Condition | Final outcome | Retry allowed | Operator needed | Duplicate risk | Evidence required |
|---|---|---|---|---|---|---|
| 1 | Valid message ID in evidence, matching destination and content/fingerprint | `confirmed_sent`; no resend | No | Yes: record and verify attribution | None for this part if match is exact; record residual if content similarity only | Telegram message ID + chat/destination + timestamp + evidence source/hash; compare to manifest/chunk hash where available |
| 2 | Telegram confirms receipt with reliable evidence | `confirmed_sent`; no resend | No | Yes: record confirmation | None if exact message/chat matched; residual for unlogged parts | Reliable Telegram-side evidence (message export/link/operator record with ID/chat/time/content hash) |
| 3 | Reliable evidence proves not sent (request never started or Telegram rejected) | `confirmed_not_sent`; may send only as new Delivery after approval | Only via new operator-authorized new-key Delivery; no automatic retry of old candidate | Yes; owner approval for new send | None if proof is complete; otherwise treated as unresolved | Destination check for full window + logs showing no request started/rejection + corroborating evidence; absence of logs alone insufficient |
| 4 | HTTP request started, result not recorded | `unknown` → `unresolved`; no resend | No | Yes | High: Telegram may have received it | Proof of `start_part_attempt`/HTTP start (log/attempt row), destination, window, Telegram check; if cannot prove either outcome, stays unresolved |
| 5 | HTTP request not started, but start itself not provable | `unresolved` (treated as possible send); no resend | No | Yes | Unknown/high | Attempt start proof is missing; check lease/attempt/part state if present + logs + Telegram; if still unprovable, stay unresolved |
| 6 | Delivery absent from restored DB (created after T or unknown) | `unresolved` candidate; no automatic recreate | No automatic; new key only after approval and proof of not sent | Yes + owner | Unknown; old key/tombstone lost with DB | Pre-restore evidence (logs, run IDs, message IDs, operator notes) + Telegram destination check; key only if recoverable from evidence |
| 7 | Evidence incomplete or contradictory | `unresolved`; no resend | No | Yes; collect more | Unknown/high | Record exact gaps/contradictions; only append new evidence; never resolve by assumption |
| 8 | Multiple similar-content messages at destination | `unresolved` unless one message can be attributed uniquely (ID/chat/time/hash/order) | No until unique attribution or confirmed-not-sent | Yes | High (false attribution or resend) | Message IDs, exact chat IDs, timestamps, content hashes/manifests, per-part order; if ambiguous, remain unresolved |
| 9 | Message sent to wrong destination | `confirmed_sent_wrong_destination`; incident decision; no automatic resend to correct destination | New send to correct destination only as new Delivery after approval and duplicate-risk check | Yes + owner | Low for correct destination if never sent there; residual if destination overlap/unknown | Evidence of wrong chat and message ID; check correct destination for any duplicate; new key if approved |
| 10 | Some Parts of one Delivery sent, rest unknown | Per-Part decisions; sent Parts `confirmed_sent`; unknown Parts `unresolved`; Delivery remains `partial/unknown` | Sent Parts never retried; unknown Parts no retry | Yes | Duplicate risk only for unresolved Parts; must not resend sent Parts | Per-Part Part-Attempt evidence, message IDs, order, destination, manifest/chunk hashes; each unknown part individually resolved or blocked |

Matrix rule: ambiguous state NEVER becomes an automatic retry. "Resolved" does not mean "resend"; it means a recorded decision. "Unresolved" always keeps publication gates closed. Any resend from an incident is a new Delivery with a new key and explicit owner approval.

---

## 8. Recovery Gate and Runbook

### 8.1 Two gates and their relationship

- **External Gate:** repository variable `OUTBOX_PUBLISH_ENABLED` (external to DB). Default disabled when absent, empty, unreadable, or not exactly `true`. It is not changed by `pg_restore`. It also serves as the shared Telegram publication kill switch: every in-scope Telegram send path must check it before any HTTP call, and out-of-scope Telegram paths must either check it or be explicitly disabled and recorded during an incident.
- **Internal DB Gate:** singleton row in `outbox.telegram_delivery_gate`, default `is_open=false` on fresh provisioning. It blocks `create_delivery`, `claim_delivery`, `start_part_attempt` and any future function that authorizes a new send. It does NOT block `record_part_result`, `finalize_delivery`, `mark_expired_delivery_unknown`, `recover_delivery`, incident/reconciliation functions, or reading gate state.
- **Relationship:** external gate is the first barrier and survives DB restore; DB gate is the last barrier before any Outbox send and is enforced inside the DB transaction. Neither alone is sufficient. External off + DB closed = publish disabled. Open requires both, in order: DB gate first with a new epoch, external second.

### 8.2 Mandatory runbook order

1. **Disable external publishing switch.** Set `OUTBOX_PUBLISH_ENABLED` to unset/`false`; disable scheduled workflows/triggers that could start a batch (or rely on workflow gate check that must exist before implementation); record actor/time.
2. **Stop new workflow starts.** Prevent manual dispatch, cron-job.org dispatch, and any local/manual send script from starting a new publication run. Record disabled triggers/manual instructions.
3. **Identify active runners.** List all active GitHub Actions runs/jobs (`cron.yml`, `daily_card_test.yml`, any manual publisher) and local/operator processes with Telegram credentials. Record run IDs/actors/start times.
4. **Quiesce/cancel active batch runners and wait.** Cancel or wait for all sends to stop. GitHub concurrency `cancel-in-progress: false` does not stop active runs; cancellation/termination may still leave an in-flight HTTP request ambiguous. Record cancellation time and final run conclusions.
5. **Resolve in-flight HTTP requests.** Wait at least the configured request timeout and lease duration after the last runner is stopped; for any request that may have started, assume ambiguous (`unknown`) unless response/message ID was recorded. Do not send anything to "test" status.
6. **Record in-flight Delivery state while DB is reachable.** Where possible, use operator read-only/controlled function to record `sending`/`started`/`unknown` state or export candidate keys/attempt IDs to the incident ledger. If DB is unavailable, record the gap; do not wait for DB if restore is needed.
7. **Start restore.** Verify backup identifier/hash/timestamp T; close DB gate first if DB reachable (commit durable). Run approved restore procedure. Record exact command outcome and time.
8. **Close/provision DB gate and verify schema.** After restore: if Outbox schema/gate absent, provision controlled with gate closed; if gate row present (even `is_open=true` from backup), force close with generation increment. Never trust restored gate state. Verify roles, functions, ownership, ACL, `search_path`, triggers, constraints. If verification fails, stay closed and mark incident unresolved.
9. **Verify DB roles/functions/ACL/ownership.** Check `outbox_owner` ownership, `outbox_worker`/`outbox_operator` function-only privileges, no PUBLIC EXECUTE, migration/default privileges, gate row closed, current epoch/generation. Record checks and hashes/versions.
10. **Collect all external evidence.** Harvest GitHub workflow runs/logs (before retention expires), artifacts, operator Telegram checks, pre-restore notes/downloads, backup metadata, B2 object listing (if accessible). Hash each item into the append-only incident ledger. Record gaps as `unresolved_reason`.
11. **Reconcile.** Build candidate list (including missing Deliveries and per-part candidates) and apply §7 matrix. Record every decision; no automatic resend.
12. **Resolve or keep blocked.** If any candidate is ambiguous/contradictory/missing evidence, state `unresolved` and keep both gates closed. Only when every candidate has a documented safe decision can the incident be `resolved`.
13. **Open DB gate.** After owner approval event, call operator-only `open_delivery_gate` with incident evidence/hash and approval identity. It increments `publication_epoch` and `gate_generation`; records opened_at/by; durable commit (`synchronous_commit=on`). Old worker leases from the prior epoch are invalid for new starts.
14. **Enable external publishing switch.** Set `OUTBOX_PUBLISH_ENABLED` to `true` only after DB gate is open and recorded. Record actor/time. New workflow runs/jobs may start.
15. **Post-resume check.** Run one bounded, non-destructive check: gate open/epoch matches, no old-epoch claim accepted, no unexpected sends, logs/ledger consistent, no duplicate observed. If any anomaly: disable external switch first, quiesce, close DB gate, reopen incident.

### 8.3 Race condition analysis (required scenario)

Scenario: Worker already has send permission → `start_part_attempt` committed → HTTP request is in flight → Operator closes the gate.

- Closing the DB gate cannot cancel an HTTP request already sent. The request is outside PostgreSQL; the gate changes only future authorization. The message may still be accepted by Telegram after the gate closes.
- If the HTTP response arrives and `record_part_result` is called, it MUST be allowed to record the result for that already-started Part-Attempt even though the gate is closed and/or the epoch changed. Otherwise the outcome would be lost and later misclassified.
- If the worker crashes or lease expires after HTTP, `mark_expired_delivery_unknown` MUST run (allowed closed) so the Part becomes `unknown`; no automatic resend.
- To prevent a new send during restore, closing the gate alone is not enough. Required mechanisms together:
  - **Workflow concurrency**: current `scheduled-batch-runner` group serializes cron runs, but `daily_card_test.yml` has a separate group (`daily-card-test`), so it can run concurrently. Concurrency is not a fence and `cancel-in-progress: false` does not stop active work. Use only as one serialization aid.
  - **Runner quiescence**: stop new workflow starts; cancel/wait all active jobs; verify zero active senders before restore.
  - **Process termination**: kill/stop local/manual senders; a killed process cannot call new HTTP, but may leave its last request ambiguous. Record it.
  - **In-flight request drain**: wait request timeout + lease expiry; record started attempts; never assume a stopped process undid a send.
  - **Lease expiry**: ensure expired `sending`/`started` state becomes `unknown` via allowed DB function; this prevents automatic retry.
  - **External switch**: default-closed kill switch for new runs; it is read at job start, so it cannot stop an active process by itself. It protects new runs and manual dispatches only if every path checks it.
  - **DB gate**: blocks new `create/claim/start` inside the DB, including workers already running, but not an HTTP call already in flight.
- Order to minimize the window: disable external switch → stop/quiesce new starts → wait for active HTTP/leases to settle or record as unknown → close DB gate → restore. DB gate close should happen before restore if DB is reachable; external gate and quiescence remain required even if DB is not reachable.

### 8.4 Fail-closed rule

If any runbook step fails, is uncertain, or crashes:

- External gate stays disabled/unset.
- DB gate stays closed (or absent/unknown treated as closed; provision closed before use).
- No legacy publisher is re-enabled.
- No Outbox Delivery is created/claimed/started.
- The Restore Incident stays open.
- No automatic retry or automatic resumption.

### 8.5 Evidence collection checklist (outside DB)

At minimum record in the incident ledger: incident ID/time/reason; external switch state/actor; workflow run IDs/status; stopped/cancelled processes; backup filename, size, hash if available, T; restore operator/time/result; DB gate close/provision evidence; role/ACL check output hashes; log/artifact items with hashes and retention gaps; operator Telegram checks with destination/time/message IDs; candidate list; decisions; approvals; gate open evidence; post-resume check.

---

## 9. Backup Identity

### 9.1 Questions and answers

| # | Question | Answer | Class |
|---|---|---|---|
| 1 | Which workflow starts the backup? | `.github/workflows/backup.yml` on daily schedule `0 1 * * *` (01:00 UTC) and `workflow_dispatch`; also `cron.yml` calls `scripts/migrate_with_backup.sh` when a migration is pending, which calls `scripts/backup.sh`. | VERIFIED IN CODE |
| 2 | Which secret/variable is consumed? | `secrets.DATABASE_URL` for `pg_dump`; storage uses `secrets.B2_APPLICATION_KEY_ID`, `secrets.B2_APPLICATION_KEY`, `secrets.B2_BUCKET_NAME` or `R2_*` secrets, with optional `vars.BACKUP_STORAGE`. Names only were inspected. | VERIFIED IN CODE |
| 3 | Is `DATABASE_URL` shared with the application? | Yes by name: `cron.yml` passes `secrets.DATABASE_URL` to the app/migration job; `backup.yml`, `daily_card_test.yml`, and `audit-export-270.yml` also use `secrets.DATABASE_URL`. Whether the secret resolves to the same runtime login/role cannot be proven from code. | VERIFIED IN CODE (name sharing); identity UNVERIFIED |
| 4 | Does the workflow use the Production environment? | No `environment:` key exists in `backup.yml` or `cron.yml`; `cron.yml` sets `APP_ENV: production`, backup does not. `backup.yml` targets the same `DATABASE_URL` secret and has no protected environment. | VERIFIED IN CODE |
| 5 | Can the real identity be proven from code? | No. Code only proves the secret name and the command (`pg_dump -d "$SYNC_DB_URL" -Fc`). It does not read or reveal the username/role inside the secret. | VERIFIED IN CODE for code path; runtime identity UNVERIFIED |
| 6 | Does documentation name a separate backup credential? | No. `docs/DEPLOYMENT.md` shows an example `DATABASE_URL` using `avnadmin` and instructs saving it as the GitHub secret; historical `docs/DEVELOPMENT_LOG.md`/`G5_AUDIT.md` describe the application credential as `avnadmin`. These are documentation/historical statements, not proof of the current secret value. | VERIFIED IN DOCUMENTATION; current live identity UNVERIFIED |

Conclusion: **Backup Identity = UNVERIFIED.** V8's sentence "`pg_dump` runs as `avnadmin`" is downgraded to UNVERIFIED for the current runtime. It is plausible from docs/history but not proven in B-1H.1 because secret values are not read.

### 9.2 Consequences

- The current backup identity is shared and over-privileged for a backup-only job. It likely covers the application/migration role and therefore is not least privilege.
- The restore script also uses the same shared `DATABASE_URL`; there is no separate restore identity.
- The daily backup job itself has no `environment:` protection and can be dispatched manually from a branch that contains `backup.yml`; it still requires repository secrets.
- V8's backup design cannot rely on `avnadmin` privileges for Outbox backup or restore. A dedicated Outbox backup role and dedicated restore role are required (§10–§12).

---

## 10. Backup Role

### 10.1 What `pg_dump` needs (PostgreSQL 18 official documentation + INFERRED)

PostgreSQL `pg_dump` documentation: https://www.postgresql.org/docs/18/app-pgdump.html (and related `GRANT`, `ALTER DEFAULT PRIVILEGES` pages).

| Need | Required privilege | Class | Notes |
|---|---|---|---|
| Connect to database | `CONNECT` (allowed to PUBLIC in current Aiven baseline historically; still verify) | VERIFIED IN DOCUMENTATION + history UNVERIFIED on Aiven | Backup login must be able to connect; no superuser. |
| Dump Outbox table data | `SELECT` on every Outbox table included (`telegram_deliveries`, parts, attempts, part_attempts, recoveries, tombstones, archive_batches, gate, incident tables if present) | VERIFIED IN DOCUMENTATION (pg_dump needs read access) | No `INSERT`/`UPDATE`/`DELETE`/`TRUNCATE`. |
| Dump sequence state | `SELECT` on Outbox sequences (to read `last_value`/`is_called`); `USAGE` alone does not prove sequence-state read | INFERRED from pg_dump behavior; verify locally in implementation test matrix | Grant `SELECT` on all Outbox sequences. |
| Read schema/table/column/ACL/owner/function metadata | System catalogs are readable by default; schema `USAGE` on `outbox` for object lookup | VERIFIED IN DOCUMENTATION; Aiven behavior UNVERIFIED | `pg_dump --schema=outbox` reads catalog definitions; no EXECUTE on functions is needed to dump function definitions. |
| Dump function definitions | Read access to `pg_proc` catalog / `pg_get_functiondef`; no `EXECUTE` required | VERIFIED IN DOCUMENTATION / INFERRED | Do not grant `EXECUTE` to backup role. |
| Dump SECURITY DEFINER functions | Owner and `prosecdef` metadata are dumped; DEFINING role's EXECUTE privilege is not needed for dump; restore must recreate with owner `outbox_owner` | VERIFIED IN DOCUMENTATION; restore behavior UNVERIFIED on Aiven | Backup role does not `SET ROLE` and does not run functions. |
| Dump ACL/ownership | Catalog metadata readable; actual restore of ownership/ACL needs owner/admin privileges (restore role, not backup role) | VERIFIED IN DOCUMENTATION | Backup role is read-only and cannot restore ownership. |
| Large objects | If any large objects exist, `SELECT` on `pg_largeobject` (or appropriate large-object read privilege) is needed | VERIFIED IN DOCUMENTATION | Outbox design uses `BYTEA`, not large objects. If full-DB dump must include large objects, use the separate full-DB backup role, not `outbox_worker`. |
| Dump sequence `setval` | Requires SELECT on sequence for reading state; restore sequence ownership/privileges belongs to restore/migration | INFERRED | Verify with local test in implementation phase. |

`pg_dump` does not need `INSERT`, `UPDATE`, `DELETE`, `CREATE`, `DROP`, `ALTER`, `TRUNCATE`, `EXECUTE`, `CREATEROLE`, `CREATEDB`, `REPLICATION`, `BYPASSRLS`, or superuser. It must not be a member of `outbox_owner` and must not have `SET ROLE` to `outbox_owner`.

### 10.2 Proposed Outbox backup role model

- **`outbox_backup_reader`** — NOLOGIN group role; owned by administrator/owner, not `outbox_worker`/`outbox_operator`/`outbox_owner`.
  - `USAGE` on schema `outbox`.
  - `SELECT` on all Outbox tables and Outbox sequences (and any future Outbox views needed for dump; no views preferred).
  - No `INSERT`, `UPDATE`, `DELETE`, `TRUNCATE`, no schema `CREATE`, no function `EXECUTE`, no sequence `USAGE`/`UPDATE`, no DDL, no role membership in `outbox_owner`/`outbox_worker`/`outbox_operator`, no `SET ROLE`.
  - `ALTER DEFAULT PRIVILEGES FOR ROLE outbox_owner GRANT SELECT ON TABLES TO outbox_backup_reader` (and sequences) may be used so future Outbox tables are covered; migration must verify it. This does not violate function-only runtime; backup is a separate identity. No default privilege is granted to `outbox_worker`.
- **`outbox_backup_login`** — dedicated LOGIN role for the backup workflow only; member of `outbox_backup_reader` `WITH INHERIT TRUE, SET FALSE`; no other memberships; no ownership; no `BYPASSRLS`; no `CREATEROLE`/`CREATEDB`/`REPLICATION`; connection limit 1 (or small); password/credential stored in a new dedicated secret (for example `OUTBOX_BACKUP_DATABASE_URL`); used only by the backup workflow/job. The secret does not exist today and is not created in this phase.

### 10.3 Full-database backup vs Outbox backup

`outbox_backup_reader` can dump only the `outbox` schema (and only the Outbox objects granted). It cannot dump `public` tables. Therefore:

- **Outbox backup:** dedicated `scripts/backup_outbox.sh` (future implementation) using `outbox_backup_login` with `pg_dump --schema=outbox -Fc` (exact flags to verify in local test matrix), to a dedicated B2 prefix such as `outbox/backups/` (owner decision; B2 access UNVERIFIED). Restore is not the same as a full-DB restore.
- **Full-database backup:** remains a separate path and must not borrow `outbox_backup_login` or `outbox_worker`. It needs a separate full-DB backup identity (for example `db_backup_reader`/`db_backup_login` with read access to all application tables/sequences, or the existing `DATABASE_URL` identity until the owner replaces it). The full-DB credential is broader by nature; it must be isolated to backup jobs and its real identity must be verified by the owner. Creating that role is a future owner decision/provisioning task.
- V8.1 does **not** fix the existing full-DB backup identity by granting anything to `outbox_worker`. The runtime worker receives no SELECT privilege on Outbox tables.
- A separate `outbox_archive_uploader` identity for future archive writes is out of scope for this phase; if archive is built, it must be a separate write-limited identity to `outbox/archive/` and must not be the restore or runtime identity.

---

## 11. Restore Role and Ownership

### 11.1 Current restore inspected (VERIFIED IN CODE)

`scripts/restore.sh`:

- Downloads `<remote>:<bucket>/db/<filename>` if `/tmp/<filename>` is absent.
- Prompts for literal `yes`.
- Runs `postgres:18-alpine pg_restore -d "$SYNC_DB_URL" --clean --if-exists < "$TMP_PATH"` using `DATABASE_URL`, or local docker fallback with `POSTGRES_USER`.
- Deletes the temp file after restore.
- Does not set `--role`, `--no-owner`, or `--no-privileges`; does not record dump SHA-256; does not close a DB gate; has no incident ledger integration.

The restore drill (`scripts/restore_drill.sh`) restores into a throwaway local database with `--no-owner --no-privileges --exit-on-error`; it checks only `public` tables and does not check `outbox`. It is not a live restore path.

### 11.2 Required answers (ownership and roles)

| # | Question | Answer | Class |
|---|---|---|---|
| 1 | Can the current restore credential drop objects owned by `outbox_owner`? | Unknown. `restore.sh` uses `DATABASE_URL`; its role is UNVERIFIED. If it is a non-superuser that is not a member of `outbox_owner`, it cannot drop those objects. Aiven `avnadmin` is non-superuser per B-1D historical read-only evidence (A-19). | UNVERIFIED (current credential), INFERRED failure without membership |
| 2 | Can it create new objects with the correct owner? | Only if it can act as `outbox_owner` (membership with INHERIT/SET or appropriate role) or has superuser. Normal `pg_restore` without `--no-owner` attempts to set ownership/ACL from the dump; failure must abort. | INFERRED; Aiven behavior UNVERIFIED |
| 3 | Is `pg_restore --role` suitable for this model? | `--role=rolename` executes `SET ROLE rolename` before restoring (PostgreSQL 18 `pg_restore` docs: https://www.postgresql.org/docs/18/app-pgrestore.html). Suitable for a schema-scoped Outbox restore only if the login can `SET ROLE outbox_owner` and the archive contains Outbox objects. It is not correct for the whole database if public/application objects belong to other owners. Use schema/object selection or separate restore phases; verify exact pg_restore behavior locally and on B-1F. | VERIFIED IN DOCUMENTATION for `--role`; fit is INFERRED/UNVERIFIED |
| 4 | Can `avnadmin` `SET ROLE outbox_owner`? | Not proven. It requires membership with `SET TRUE` (and admin action to grant it). B-1D did not test it; creation of `outbox_owner` is not yet done. | UNVERIFIED |
| 5 | Is the destination role a restore prerequisite? | Yes. Roles are cluster-level; `pg_dump` does not dump `CREATE ROLE` (by design). `outbox_owner`, worker/operator/group roles, logins, and any role referenced by ownership/ACL MUST exist before restore. | VERIFIED IN DOCUMENTATION (pg_dump/pg_restore scope); Aiven UNVERIFIED |
| 6 | What happens if a role is missing from the backup? | Cluster roles are never in the backup. If the role does not exist in the cluster, restore fails on ownership/ACL or, with `--no-owner`, creates wrong ownership. `--no-owner` is forbidden for live restore. Restore must fail closed and report missing roles. | VERIFIED IN DOCUMENTATION / INFERRED; Aiven UNVERIFIED |
| 7 | Can restore run on an existing schema with objects owned by `outbox_owner`? | Yes only if the restore login has ownership-equivalent privilege (`outbox_owner` membership with SET/INHERIT, or superuser) for `DROP`/`CREATE`/`ALTER OWNER` and does not use `--no-owner`. Otherwise it fails. Use `--clean --if-exists` only after gates closed and backup verified. | INFERRED; Aiven UNVERIFIED |
| 8 | Can restore return ownership/ACL incompletely? | Yes: missing roles, `--no-owner`, `--no-privileges`, ignored errors, or partial restore can leave wrong owners/ACLs. V8.1 requires abort-on-error (`--exit-on-error` or equivalent), no `--no-owner`/`--no-privileges` for live restore, and post-restore verification of ownership, ACL, `SECURITY DEFINER`, `search_path`, triggers, constraints and gate closed. | VERIFIED IN DOCUMENTATION; operational requirement |
| 9 | Will extensions and functions be healthy after restore? | `pg_dump` includes extension definitions and function definitions; restore needs extension creation privilege/availability. `SECURITY DEFINER` owner and `SET search_path` are restored from definitions; `outbox_owner` must exist and functions must remain owned by it. Verify `CREATE EXTENSION`, function list, owners, `prosecdef`, `proconfig`, ACL. Aiven behavior is UNVERIFIED. | VERIFIED IN DOCUMENTATION for dump/restore content; Aiven UNVERIFIED |
| 10 | Is a limited independent restore identity feasible? | Yes for Outbox schema: `outbox_restore_executor` (NOLOGIN) with `outbox_owner` membership `INHERIT TRUE, SET TRUE`, and a dedicated login used only for restore. For public/application objects, a separate full-DB restore/admin identity is still required. Do not reuse `outbox_backup_reader` or `outbox_worker` for restore. | DESIGN / INFERRED; Aiven permissions UNVERIFIED |

Note: taking a dump and restoring a dump are different privileges. Backup read access never implies DROP/CREATE/ALTER OWNER; restore requires ownership or admin privileges and must be a separate path.

### 11.3 Proposed restore role model

- **`outbox_restore_executor`** — NOLOGIN group role; created by owner/administrator before restore.
  - Member of `outbox_owner` `WITH INHERIT TRUE, SET TRUE` (no need for runtime use; no membership in worker/operator/backup).
  - Privileges only for restore/DDL on Outbox schema/objects; can DROP/CREATE/ALTER objects owned by `outbox_owner` and `ALTER OWNER` where needed.
  - No access to non-Outbox tables; no query access granted by default beyond what ownership tooling needs; no role administration (no ADMIN unless explicitly required; prefer no ADMIN).
- **`outbox_restore_login`** — dedicated LOGIN role for the live restore procedure only; member of `outbox_restore_executor` `WITH INHERIT TRUE, SET TRUE`; no other memberships; no `outbox_worker`/`outbox_operator`/backup membership; credential in a dedicated secret (for example `OUTBOX_RESTORE_DATABASE_URL`), not the application secret; secret does not exist today and is not created in this phase.

Restore procedure split (design):

1. Pre-provision cluster roles and memberships out-of-band; fail if missing.
2. Restore the Outbox schema with the Outbox restore login, schema-scoped (`--schema=outbox --clean --if-exists --exit-on-error` proposal; exact flags verified in implementation local test), or in a controlled order that preserves application FK dependencies. The restore role or login must be able to `SET ROLE outbox_owner` (or be a member with INHERIT) so objects are owned by `outbox_owner`.
3. Restore non-Outbox/public objects using the separate full-DB restore identity/admin credential. If the existing `DATABASE_URL`/`avnadmin` is used for the full DB, the owner must accept that it may also be able to drop Outbox objects if granted membership; least privilege prefers a dedicated role. A single `pg_restore --role=outbox_owner` over the whole database is rejected because it would assign wrong ownership to non-Outbox objects.
4. On any restore error, stop; do not run `--no-owner`, do not ignore errors; keep gates closed; mark incident unresolved if state is uncertain.
5. Verify gate closed + epoch/generation state; verify ownership/ACL/functions/triggers afterward.

### 11.4 Ownership verification checklist (post-restore)

- `outbox` schema owner = `outbox_owner`; all Outbox tables, sequences, functions, triggers owned by `outbox_owner`.
- `outbox_worker` has only `USAGE` on schema + `EXECUTE` on approved functions; no table/sequence privileges; no membership in `outbox_owner`; no `SET ROLE` to owner.
- `outbox_operator` has only approved operator function EXECUTE (and approved read functions); no direct DML; no `INSERT` into recovery/incident tables.
- `outbox_backup_reader` has only `USAGE` + `SELECT` on Outbox tables/sequences; no EXECUTE; not member of owner.
- `outbox_restore_executor` is not usable by the runtime login and is not a member of `outbox_worker`/`outbox_operator`.
- `PUBLIC` has no EXECUTE on Outbox functions and no schema/table/sequence privileges.
- `default ACL` for `outbox_owner` (global revoke of PUBLIC EXECUTE on functions; backup reader SELECT default only if chosen by owner).
- `outbox.telegram_delivery_gate` exists, single row, `is_open=false`, `publication_epoch` and `gate_generation` known; no old worker lease can start.
- `alembic_version` and schema revision match expected state; if dump predates Outbox, provisioning has run and gate closed.

---

## 12. Role and Privilege Matrix

Conceptual roles. `*_login` names are placeholders for dedicated credentials; exact names are owner decisions. No role is created in this phase.

| Role | LOGIN | Memberships | `SET ROLE` | Allowed privileges | Forbidden | Responsibility |
|---|---|---|---|---|---|---|
| `outbox_owner` | NOLOGIN | none (is target of membership) | — | Owns `outbox` schema, tables, sequences, triggers, functions; can grant within owned objects per owner setup | LOGIN; runtime membership; direct use by worker | Object owner; SECURITY DEFINER execution identity; owner of gate/provisioning functions |
| `outbox_worker` | NOLOGIN | none in owner; granted to runtime login `WITH INHERIT TRUE` (SET false preferred) | No | `USAGE` on `outbox`; `EXECUTE` on approved worker functions only | Direct SELECT/INSERT/UPDATE/DELETE/TRUNCATE on Outbox tables; sequence access; schema CREATE; DDL; membership in `outbox_owner`; `CREATEROLE`/`BYPASSRLS` | Runtime application calls only through SECURITY DEFINER functions |
| `outbox_operator` | NOLOGIN | granted to operator login(s) | No for owner | `USAGE` on `outbox`; `EXECUTE` on approved operator/recovery/gate/incident/purge/archive/prune functions and approved read-only functions | Direct table DML; direct INSERT into Recovery/Incident tables; runtime send functions; ownership | Human/operator recovery, gate, incident, purge, archive/prune |
| `outbox_backup_reader` | NOLOGIN | granted to `outbox_backup_login` `WITH INHERIT TRUE, SET FALSE` | No (not member of owner) | `USAGE` on `outbox`; `SELECT` on Outbox tables and sequences; catalog metadata read | INSERT/UPDATE/DELETE/TRUNCATE; DDL; EXECUTE; sequence USAGE/UPDATE; owner/worker/operator membership | Read-only Outbox dump for backup |
| `outbox_backup_login` | LOGIN (dedicated) | `outbox_backup_reader` `INHERIT TRUE, SET FALSE` | No | Connect; SELECT via inherited reader | Any write/DDL/role admin; runtime use | Backup workflow/job only |
| `outbox_restore_executor` | NOLOGIN | member of `outbox_owner` `WITH INHERIT TRUE, SET TRUE`; no worker/operator/backup | Yes, to `outbox_owner` where required | Restore/DDL on Outbox objects owned by `outbox_owner` | Runtime use; non-Outbox data; role creation; ADMIN (preferred) | Outbox schema restore |
| `outbox_restore_login` | LOGIN (dedicated) | `outbox_restore_executor` `INHERIT TRUE, SET TRUE` | Yes, via executor/owner | Restore procedure only | Runtime use; backup use; app connection | Manual live restore only |
| `migration_role` | NOLOGIN group for migration login | V8 baseline: `outbox_owner` `WITH INHERIT TRUE, SET TRUE, ADMIN TRUE` (pre-provision; see OD-14) | Yes | DDL via `SET ROLE outbox_owner`; global default privilege setup; migrations | Runtime calls; backup/restore; data browsing outside migration | Alembic/DDL migrations |
| Runtime app login (`DATABASE_URL` current identity) | LOGIN (existing; role UNVERIFIED) | `outbox_worker` `INHERIT TRUE` (future); no owner | No | Existing application privileges on public tables; Outbox function EXECUTE via worker | Outbox direct table DML/SELECT; owner; backup/restore | Application connection for `run_once.py`/publisher |
| Operator login | LOGIN (dedicated human/operator) | `outbox_operator` | No owner | Operator functions and approved read functions | Runtime send functions; direct table DML; backup/restore unless separately authorized | Recovery/gate/purge/incident execution |
| Full-DB backup identity (existing shared `DATABASE_URL` or future `db_backup_reader`/login) | LOGIN | none in Outbox owner; broad read privileges on public/application objects | No | Read all application tables/sequences; dump full DB | Outbox worker; DDL; write except backup output | Full-database backup only; must be separated from Outbox backup role |
| Full-DB restore/admin identity (`avnadmin` or dedicated) | LOGIN (Aiven admin) | depends on owner provisioning; may need membership of owners for full restore | If granted | Drop/recreate/restore all DB objects; cluster role management | Runtime; Outbox worker; daily backup | Rare full restore/admin; not used for normal operation |
| `PUBLIC` | — | — | — | `CONNECT` where baseline allows; no Outbox EXECUTE; no schema/table/sequence privileges | Any Outbox object privilege | Default baseline; no Outbox access |

V8 B-1E local proofs retained: explicit `WITH INHERIT TRUE, SET TRUE` required for `SET ROLE`; global `ALTER DEFAULT PRIVILEGES FOR ROLE outbox_owner REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC` works while schema-scoped revoke was a no-op; runtime isolation PASS in local PG 18.6. Aiven behavior remains UNVERIFIED until B-1F.

---

## 13. Publication Fencing

### 13.1 Scope and current call graph (VERIFIED IN CODE)

B-1C scope is unchanged (§2.3). Current repository has no Outbox implementation; every Telegram send path is legacy. Observed call graph:

| Path | Entry | Publisher implementation | Telegram call |
|---|---|---|---|
| Immediate public / admin_preview | `cron.yml` → `run_once.py` → `pipeline.collect_and_process` (line ~431) | `publisher.publish_immediate_analysis` | `send_telegram_message_resilient` → `bot.send_message` |
| Daily Report channel + admin_summary | `cron.yml` → `run_once.py` → `jobs.daily_report` / `publish_slot_briefing` | `publisher.publish_report` (optional `send_admin_summary`) | `send_telegram_message_resilient` → `bot.send_message` |
| Slot admin report | same scheduled path | `publisher.publish_admin_report` | `send_telegram_message_resilient` → `bot.send_message` |
| Scheduled Daily Card | `cron.yml` → `run_once.py` → `jobs.daily_card_job` | `publisher.publish_daily_card_photo` | direct `bot.send_photo` (no resilient wrapper) |
| Flag Alert | `cron.yml` → `run_once.py` → `pipeline` (line ~2098) | `publisher.publish_flag_alert` | `send_telegram_message_resilient` → `bot.send_message` |
| Admin operational alert (out of Outbox) | `run_once.py` `finally` → `maybe_send_admin_alert` | `notifications.alerts._send_telegram_message` | direct `httpx` POST to Telegram Bot API |
| Card-only scheduled run | `cron.yml` `card_only` input → `send_daily_card.py --send` (out of Outbox as manual/test script, but can send production card) | `publisher.publish_daily_card_photo` | direct `bot.send_photo` |
| Daily Card Test workflow | `daily_card_test.yml` manual dispatch → `send_daily_card.py --send` | `publisher.publish_daily_card_photo` | direct `bot.send_photo` |
| Dev/test alert script (out of Outbox) | `scripts/dev_only/send_test_alert.py --send` | direct httpx or `publish_flag_alert` | direct POST / `send_telegram_message_resilient` |
| Publisher CLI | `publisher.py` `_run_cli_dry_run` | `publish_report(dry_run=True)` only per V8/current code path | dry run; no real send on that CLI path |
| Telegraph page creation (out of Outbox) | `jobs.publish_slot_briefing` → `publish_telegraph_report` | Telegraph HTTP client | `api.telegraph` (not Telegram; still publication) |
| News collection / AI | `cron.yml` → `run_once.py` | collectors/providers | No Telegram |

Key verified facts:

- `send_telegram_message_resilient` retries `TimeoutError`/`TelegramNetworkError` and FloodWait up to 3 times; it is a duplicate-risk legacy wrapper and MUST be bypassed by Outbox. VERIFIED IN CODE.
- `publish_daily_card_photo` calls `bot.send_photo` directly; `alerts._send_telegram_message` and `send_test_alert.py` call `httpx` directly to `api.telegram.org`. There is no single common choke point today. VERIFIED IN CODE.
- `cron.yml`, `daily_card_test.yml`, and scripts do not reference `OUTBOX_PUBLISH_ENABLED` or any publication fence. Repository search on 2026-12-22 found no match. VERIFIED IN CODE.
- `cron.yml` has `workflow_dispatch` inputs `force_daily_report`, `force_daily_card`, `slot_hour`, `card_only`; `card_only` invokes `send_daily_card.py --send`. Manual dispatch can bypass normal time-window checks. VERIFIED IN CODE.
- `cron.yml` has concurrency group `scheduled-batch-runner` with `cancel-in-progress: false`; `daily_card_test.yml` has a different group `daily-card-test`, so card tests can overlap a scheduled batch. VERIFIED IN CODE.
- Workflows have no `environment:` protection and no repository-variable change control in code. VERIFIED IN CODE.
- The owner has stated `OUTBOX_PUBLISH_ENABLED` is a repository variable; it does not appear in the current repository. This means the gate is a design requirement, not an implemented control. VERIFIED IN CODE (absence).

### 13.2 Design requirement: no bypass of publication fence

1. **DB gate:** only Outbox functions enforce DB gate. The DB gate cannot stop legacy publishers because they call Telegram directly; therefore while legacy paths are the active owner of any path (before cutover), the external/shared fence and workflow quiescence MUST stop them.
2. **Shared external publication fence:** all Telegram send paths inside B-1C scope MUST check the same external switch (`OUTBOX_PUBLISH_ENABLED`), default disabled, before any Telegram HTTP call, both while legacy is active and after Outbox cutover. This is a safety gate, not a scope change: it does not turn out-of-scope paths into Outbox Deliveries.
3. **Out-of-Outbox Telegram paths** (admin operational alerts, dev/test alerts, manual/test daily card script, `card_only` manual workflow use) MUST either honor the shared external fence or be explicitly disabled during an incident and recorded in the incident ledger. Explicit disable is not sufficient if a path can be triggered externally (cron-job.org dispatch or manual dispatch); workflow disable plus secret/permission control is required. `daily_card_test.yml` MUST be disabled or gated; it currently has direct Telegram access via secrets and a separate concurrency group.
4. **Telegraph creation:** out of Outbox; during a Restore Incident it MUST be explicitly disabled/not run if it would create new public pages or affect publication state. It does not send Telegram but is in the required out-of-Outbox list.
5. **News collection / AI:** may continue only if they do not call any Telegram/Telegraph publisher; the runbook may disable the whole `cron.yml` for simplicity. They must not trigger a publish path with stale state.
6. **One active owner per path (V7 cutover):** during rollout each path is either legacy or Outbox, never both. Before cutover of any path, legacy remains active and MUST be covered by the shared fence; after cutover, legacy for that path MUST be disabled/removed so the DB gate is the only authorization path (plus the shared fence). No automatic fallback to legacy on Outbox/gate failure.
7. **Central check point:** implementation SHOULD place the fence at the lowest outbound Telegram client layer (one wrapper used by all sends: text, photo, direct HTTP, alerts) and also check at workflow/job start. A check only at the top of one publisher is insufficient because there are multiple direct paths (daily card, alerts, test script).
8. **Fail-closed rule:** unknown, absent, empty, or unreadable switch = disabled. A check failure or exception MUST prevent the HTTP call, not allow it.

### 13.3 What the gate covers (table)

| Path | In B-1C scope? | DB gate coverage (future Outbox) | Shared external fence required during incident | Notes |
|---|---|---|---|---|
| Immediate public / admin_preview | Yes | Yes (`create_delivery`/claim/start) | Yes | Legacy currently calls resilient wrapper; must be fenced until cutover. |
| Daily Report channel / admin_summary | Yes | Yes | Yes | Legacy `publish_report` writes partial IDs after API call; not a durable send boundary. |
| Scheduled slot channel / slot admin report | Yes | Yes | Yes | Legacy `publish_slot_briefing` uses claim/status around sends. |
| Scheduled Daily Card | Yes | Yes (photo claim/start fails if bytes purged/missing) | Yes | Legacy direct `bot.send_photo`. |
| Flag Alert | Yes (after stable batch ID) | Yes | Yes | Legacy catches/swallows errors; must not run during incident. |
| Admin operational alerts | No | No (not Outbox) | Yes, shared fence, or explicitly disabled | Direct httpx; can fire in `run_once.py finally`. |
| Dev/test alerts / manual card script | No | No | Yes, shared fence, or explicitly disabled | Direct httpx/Bot; manual workflows and scripts. |
| Telegraph creation | No | No | Explicit disable required | Not Telegram, but publication side effect. |
| News collection / AI | No | No | No Telegram call; keep off any publish trigger during incident | Can be stopped with whole `cron.yml` if needed. |

---

## 14. External Gate

### 14.1 Mechanism and current status

- Repository variable name: `OUTBOX_PUBLISH_ENABLED` (design name; not present in current workflows/code). Default/unset = disabled.
- It is external to PostgreSQL and survives `pg_restore`. It is not a secret; it must not contain secrets.
- Current code: `cron.yml`, `daily_card_test.yml`, and all scripts ignore it. No workflow maps `vars.OUTBOX_PUBLISH_ENABLED` to an environment variable. VERIFIED IN CODE. The external gate is therefore **not currently active**; this is an implementation gate (§24).

### 14.2 Required behavior

| Question | Required answer / design | Class |
|---|---|---|
| Does a repository variable reach runtime? | Only if the workflow maps it (`env: OUTBOX_PUBLISH_ENABLED: ${{ vars.OUTBOX_PUBLISH_ENABLED }}`) or the process reads it from the environment. Today no workflow maps it. | VERIFIED IN CODE (absence); GitHub behavior VERIFIED IN DOCUMENTATION |
| Does changing it stop an already-running process? | No. A job receives its environment at start; changing the repository variable does not change an existing process environment and does not cancel a run. | VERIFIED IN DOCUMENTATION (GitHub Actions) / INFERRED process behavior |
| Does it stop an active GitHub Actions run? | No. It only affects jobs/steps that start afterwards and read it. Use run cancellation/quiescence or workflow disablement for active runs. | VERIFIED IN DOCUMENTATION |
| Race between jobs/workflows? | Yes. A job that started before the change keeps old value; a new job after the change sees new value. There is no cross-workflow atomic fence. Quiesce all runners and use DB gate for authoritative start check. | INFERRED / VERIFIED IN DOCUMENTATION |
| Can old workflows continue with old value? | Yes if already running. Old workflow files on another branch/ref also lack the check unless protected. `workflow_dispatch` can run a branch version; dispatch refs and workflow enablement are owner controls, not proven here. | VERIFIED IN DOCUMENTATION / UNVERIFIED repository settings |
| Can manual dispatch bypass the gate? | If a workflow or script does not check the gate, yes. Future implementation MUST check at job/step start and before every send; manual dispatch of a gated workflow while disabled must exit without sending. `card_only` and `daily_card_test.yml` are the known risky manual paths. | VERIFIED IN CODE (current bypass paths); future control design |
| Can a developer open the gate without an authorized operator? | GitHub repository variables are administrable by repository admins (GitHub docs); branch protections/environments/role assignments for this repository are not verified. A user with admin rights can change it. Do not claim enforcement beyond repository permissions and audit. Use owner-controlled account and record changes. | VERIFIED IN DOCUMENTATION for admin requirement; actual repo roles UNVERIFIED |

### 14.3 Control design

- **Default closed:** variable absent, empty, unreadable, or any value other than exact `true` (case-insensitive? choose exact `"true"` to avoid ambiguity) = disabled. A malformed value MUST NOT enable.
- **Who closes:** owner/operator on any suspected restore/rollback/duplicate/incident; closing should be immediate and does not require DB access.
- **Who opens:** only the owner or a named approver, after the Restore Incident state machine reaches `approved_to_resume` and the DB gate is open with a new epoch. A developer/operator can collect evidence and propose, not unilaterally reopen.
- **Recording:** every change records GitHub actor, timestamp, old/new value (do not print secrets), and approval/incident ID in the append-only incident ledger. GitHub's own audit log/run history is corroborating only; retention is UNVERIFIED.
- **Active workers:** because a running process keeps the old value, the only safe controls are workflow stop/quiescence, process termination, and waiting for in-flight HTTP/lease drain. The external switch alone is never sufficient.
- **Fail closed:** if the gate variable cannot be read or the check is not implemented for a path, the path MUST be treated as disabled. During implementation, all send paths must be tested for default-closed behavior.
- **Name scope:** `OUTBOX_PUBLISH_ENABLED` is the Outbox/publication switch; if the owner wants a separate global kill switch for out-of-scope alerts, use the same effective behavior in the central Telegram client check or document an equivalent; do not create multiple conflicting switches without a defined precedence (all must be disabled for publication).
- **Do not use** a B2 marker as the primary external gate unless B2 availability and client caching are proven; it adds a network dependency and failure mode and is not immediate for running jobs.

---

## 15. Internal Gate

### 15.1 Gate table

`outbox.telegram_delivery_gate` singleton row (id fixed, `CHECK (id = 1)`):

| Column | Type | Rule |
|---|---|---|
| `id` | smallint PK | always 1 |
| `is_open` | boolean not null default false | fresh provisioning = false; restored true is NOT trusted |
| `publication_epoch` | bigint not null default 0 | increments on each authorized open (new publication period) |
| `gate_generation` | bigint not null default 0 | increments on every gate transition (close or open) |
| `active_incident_id` | text null | set on incident close; must be null/incident resolved before open |
| `closed_reason` | text null | incident ID/reason |
| `closed_at` | timestamptz null | UTC |
| `closed_by` | text null | `session_user`/operator identity |
| `opened_at` | timestamptz null | UTC |
| `opened_by` | text null | `session_user`/operator identity |
| `open_evidence_hash` | text null | hash of incident approval event in external ledger |

### 15.2 Function behavior with gate closed

| Function | Gate closed behavior | Reason |
|---|---|---|
| `create_delivery` | MUST reject with `DeliveryGateClosed`; no row/sequence consumption | New publication intent |
| `claim_delivery` | MUST reject; no lease issued | Authorization to send |
| `start_part_attempt` | MUST reject; no `started` Part-Attempt, no token returned | Final boundary before HTTP |
| Any future function authorizing a new send or new claim/lease | MUST reject | Default rule; review every state-changing function |
| `record_part_result` | MUST remain allowed for an already-started Part-Attempt with valid token, even if gate closed/epoch changed | Preserve outcome of in-flight HTTP; do not lose result |
| `finalize_delivery` | MUST remain allowed when all Parts are sent or terminal; no new send | Keep state consistent |
| `mark_expired_delivery_unknown` | MUST remain allowed; marks expired `sending`/`started` as `unknown` | Stop automatic retry after crash/lease expiry |
| `recover_delivery` | MUST remain allowed to operator with evidence; may record replacement Delivery only per recovery rules, and create of replacement while gate closed is blocked unless explicit owner-approved new delivery path | Recovery decision is evidence, not automatic send |
| `purge_part_image_bytes` | MUST remain allowed for eligible terminal Delivery only; not for non-terminal/unknown/open recovery | Bound disk; preserves evidence metadata |
| `close_delivery_gate` / `force_close_delivery_gate` | MUST be allowed and idempotent; increments generation; records incident | Fail closed at any time |
| `open_delivery_gate` | Reject when incident not approved/resolved or evidence missing; require operator/admin authority | Only authorized resume |
| `create_restore_incident` / incident/reconciliation/approval functions | Allowed (state is closed by definition); durable commit | Incident handling must work while closed |
| `insert_archive_batch` / `mark_archive_verified` / `prune_terminal_history` | Allowed only for eligible terminal rows per §18–§19; prune never touches unknown/unresolved/open recovery; operator-only | Disk management without touching evidence |

### 15.3 Opening rule

`open_delivery_gate(p_reason, p_incident_id, p_approval_evidence_hash, p_operator_identity)` MUST:

1. `SET LOCAL synchronous_commit = on`.
2. Verify caller is member of `outbox_operator` and authorized approver (or a dedicated owner role/function); do not trust self-asserted operator identity; use `session_user` and verify role membership.
3. Lock gate row `FOR UPDATE`; require `is_open = false`; require a recorded incident in `resolved`/`approved_to_resume` with approval hash (DB mirror may verify; external ledger authoritative).
4. Increment `gate_generation` and `publication_epoch` (never reuse an epoch); set `is_open = true`, `opened_at`, `opened_by`, `open_evidence_hash`, clear `active_incident_id` only after recording history.
5. Commit; return new epoch and generation.

Close rule (`close_delivery_gate`/`force_close_delivery_gate`): `SET LOCAL synchronous_commit = on`, lock row, set `is_open = false`, increment `gate_generation` on every transition (or at least on open→closed), set `active_incident_id`/reason/closed fields, commit before any restore step continues. `force_close_delivery_gate` is operator-only and works even if the row said open from a restored dump; it must be safe to call repeatedly. If gate row is absent after restore, provisioning inserts `is_open=false, publication_epoch=0, gate_generation=0` in a durable transaction before any runner starts.

### 15.4 What the DB gate cannot do

- It cannot cancel an HTTP request already started (§8.3).
- It cannot stop legacy direct publishers that never call Outbox functions; external fence/quiescence covers them (§13).
- It cannot stop a restored snapshot's gate row from saying open; operator force-close/provision covers this.
- It cannot defend against a superuser or owner role misuse; role separation and owner control are required.

---

## 16. Epoch and Generation

### 16.1 Fields and ownership

| Field | Location | Purpose | Update rule |
|---|---|---|---|
| `publication_epoch` | gate row; copied to Delivery claim/lease and Part-Attempt start | Identifies publication period; prevents old workers from starting after reopen | Increments only on authorized `open_delivery_gate` (seed 0; first open = 1; never decreases/wraps; bigint) |
| `gate_generation` | gate row | Detects any gate transition; audit/fencing ordering | Increments on every close/open transition |
| `active_incident_id` | gate row | Links closed gate to incident | Set on incident close; cleared only on authorized open after approval |
| `processing_generation` (lease generation) | Delivery lease fields (`lease_generation`) | Rejects stale claim/lease holders | Increments each `claim_delivery` for that Delivery; old token fails |
| Lease token | Delivery fields (opaque random/hash) + Part-Attempt? | Authorizes claim/start for one Delivery | New token per claim; compare in `start_part_attempt`/claim updates; never log raw token |
| Attempt generation / Part-Attempt ID | Part-Attempt row (`part_attempt_id`, `attempt_generation`, `started_epoch`) | Authorizes result recording for one already-started HTTP call | Immutable per Part-Attempt; `record_part_result` checks this token/ID, not gate epoch |
| Recovery incident ID | Recovery/incident ledger and gate | Ties close/open/approval to incident evidence | Immutable ID; recorded in all incident events |

### 16.2 Fencing scenario resolution

Scenario: (1) Worker reads gate open. (2) Gate closes. (3) Old worker with a lease tries to continue. (4) New worker starts after reopen.

Rules:

- `claim_delivery` checks gate `is_open=true` inside a row-locked transaction; captures `publication_epoch` and returns a new lease token + `lease_generation`. It must not issue a lease while closed.
- `start_part_attempt` locks the Delivery/Part, checks: gate `is_open=true`; `gate.publication_epoch = delivery.claimed_epoch`; lease token matches and not expired; `gate.publication_epoch` equals the epoch stored with the claim; Part is eligible; no prior started Part-Attempt; bytes present. On close, `is_open=false` rejects; on reopen, new `publication_epoch` rejects the old claim/lease even though gate is open again. Old worker cannot start a new HTTP call.
- After close and reopen, a new worker gets a new claim with the new `publication_epoch` and a new lease token; `processing_generation` also increments. There is no path where the old token passes.
- **Result recording is separate authorization:** `record_part_result` does NOT require `gate.is_open=true` and does NOT require `publication_epoch` equality. It authorizes only the existing Part-Attempt by its `part_attempt_id`/token and `started` state, for the current lease/token rules. If the lease is still valid (or result arrives before expiration), it records `sent`/`failed`/`unknown`; if the lease already expired/was re-claimed, the stale result is rejected and expiry turns the Part `unknown` (V7 rule; no resend). Thus a gate close/epoch change never makes a legitimate in-flight result impossible to record solely due to the epoch.
- `mark_expired_delivery_unknown` and `finalize_delivery` do not check gate/epoch; they only settle existing state.
- `recover_delivery` is operator-authorized by role/evidence, not by `publication_epoch`; it may not create a new send while gate closed.
- Epoch is stored as `bigint`; no timestamp comparison is used for fencing. Clock skew or lease expiry alone cannot authorize a new send after reopen.

### 16.3 Crash behavior

- Crash after close commit: gate closed/generation advanced persists (`synchronous_commit=on`); workers reject starts. In-flight result recording remains allowed.
- Crash during open transaction: rollback; gate remains closed/old generation; no partial open.
- Crash after open commit before external switch: DB open, external closed; no new workflow starts; operator completes post-check or force-closes and re-approves.
- Crash after external enable: new workers start with new epoch; old workers still rejected; post-resume check required; if failed, close again.
- Restore from a dump with a higher/old epoch: never trust it as authorization; force-close increments generation; first approved open increments epoch from restored value (monotonic per restored history may be lower than pre-restore; old pre-restore leases/tokens are gone from DB anyway, and any surviving old process cannot start because gate is closed until new open; after open, old process has old epoch token which differs from the opened epoch as long as open increments from restored value). To avoid collision with a pre-restore epoch, `open_delivery_gate` MUST set `publication_epoch = greatest(restored_epoch, last_known_incident_epoch) + 1` or use a non-repeating UUID/incident-linked epoch; record the chosen rule. Owner decision: monotonic bigint vs UUID. Recommended: keep bigint and include the incident's last-known epoch in approval evidence; verify in local test. UNVERIFIED Aiven behavior.

---

## 17. Synchronous Commit Policy

### 17.1 V8 contradiction removed

V8 marked `claim_delivery` SHOULD and the other boundaries MUST. V8.1 defines one rule:

- **Every Outbox state-changing function that participates in duplicate prevention, send authorization, result recording, gate/epoch fencing, incident evidence, archive verification, or pruning MUST execute `SET LOCAL synchronous_commit = on` as its first statement and the caller MUST also set it in the same transaction wrapper.**
- A pure reporting/telemetry write outside Outbox that has no role in duplicate prevention/evidence may keep server default (`off` on Aiven by documentation, A5-15), but it must not be in the authorization chain. No current Outbox state-changing function qualifies for this exception.
- A function-level `SET synchronous_commit=on` clause in `CREATE FUNCTION` is not sufficient: it resets at function return before the caller's commit. Only `SET LOCAL` lasts to transaction end (PostgreSQL 18 `SET` docs: https://www.postgresql.org/docs/18/sql-set.html).
- MUST NOT issue permanent Aiven parameter changes. MUST NOT rely on a database/role default. No transaction may span a Telegram HTTP call (V7). MUST NOT override `SET LOCAL synchronous_commit=off` later in the same transaction; implementation tests must assert the final setting before commit.
- Application wrapper pattern: `BEGIN; SET LOCAL synchronous_commit = on; SELECT outbox.<function>(...); COMMIT;` or an equivalent SQLAlchemy transaction with the setting executing in that same transaction. Autocommit single-statement call is safe only if function body sets it and no subsequent statement in the same implicit transaction can reset it; implementation must verify.

### 17.2 Function-by-function table

| Function | Transaction type | Durability sensitivity | Policy | Reason | Crash behavior if off/prohibited | Commit with `synchronous_commit=off` |
|---|---|---|---|---|---|---|
| `create_delivery` | Short TX, before any send | Critical: durable unique key, manifest/fingerprint | MUST `SET LOCAL on` (function + wrapper) | Lost insert could allow same key recreated with different payload | Duplicate key/payload collision possible after OS/power loss | Prohibited; not authoritative |
| `claim_delivery` | Short TX before send | High: lease token, processing generation, epoch | MUST on (V8 SHOULD removed) | Lost claim/lease evidence; old/new worker state ambiguous; gate/epoch fencing weakens | Lease/generation loss after power failure could permit stale/new claim; Rediscoverable but evidence lost | Prohibited |
| `start_part_attempt` | Short TX before HTTP | Critical: committed send boundary | MUST on | Lost row turns sent Part into pending; duplicate resend risk (Case D-2) | Telegram accepted but DB appears pending → resend possible | Prohibited |
| `record_part_result` | Short TX after HTTP | Critical: durable sent/unknown/failed | MUST on | Lost sent result turns delivered Part into unknown; evidence lost; lost failure may hide state | Sent/unknown evidence lost after power loss; no auto retry safety evidence | Prohibited |
| `finalize_delivery` | Short TX after all Parts | High: terminal `sent` evidence | MUST on | Lost terminal state can leave delivery pending/unknown; affects retention/evidence | Evidence integrity lost; possible duplicate handling if state reverted | Prohibited |
| `mark_expired_delivery_unknown` | Short TX expiry | Critical: stops automatic retry | MUST on | Lost `unknown` transition after sending would leave retryable state | Duplicate risk returns | Prohibited |
| `recover_delivery` | Short TX operator | Critical: recovery decision, replacement key, duplicate-risk ack | MUST on | Lost recovery record could allow decision replay/re-send | Recovery proof lost; duplicate risk | Prohibited |
| `purge_part_image_bytes` | Short TX operator | High: purge metadata aligns with terminal/grace | MUST on | Lost purge/meta update could leave bytes or inconsistent evidence | Evidence/disk inconsistency | Prohibited |
| `close_delivery_gate` / `force_close_delivery_gate` | Short TX operator | Critical: fail-closed gate state | MUST on | Acknowledged close lost after power failure would leave gate open/old generation | New sends could be authorized after incident | Prohibited |
| `open_delivery_gate` | Short TX operator/approver | Critical: new publication epoch authorization | MUST on | Lost approval/open or epoch mismatch; could reopen at wrong epoch | Unauthorized/ambiguous publication period | Prohibited |
| `create_restore_incident` | Short TX operator | Critical: incident record/gate closure | MUST on | Lost incident could lose closure/evidence linkage | Incident not durable; fail closed requires retry | Prohibited |
| `transition_restore_incident` / `append_incident_event_mirror` | Short TX operator | High: state/approval history | MUST on | Lost transition/approval can lose audit trail | Incident state uncertain; remain closed | Prohibited |
| `record_reconciliation_decision` | Short TX operator | Critical: decision prevents resend | MUST on | Lost decision could allow resend/duplicate | Duplicate risk | Prohibited |
| `approve_publishing_resume` | Short TX owner/approver | Critical: authorization to reopen | MUST on | Lost approval or replay risk | Unauthorized open risk | Prohibited |
| `claim_archive_batch` / `insert_archive_batch` | Short TX operator | High: archive selection/claim | MUST on | Two workers/duplicate batch; prune ordering | Archive proof inconsistent | Prohibited |
| `mark_archive_verified` | Short TX operator | Critical: proof before prune | MUST on | Prune may run without verified archive | Evidence loss | Prohibited |
| `prune_terminal_history` | Short TX operator bounded batch | Critical: row removal + tombstone | MUST on | Lost prune/tombstone mismatch could permit key reuse or half-delete | Duplicate key reuse or partial prune | Prohibited |
| `insert_delivery_key_tombstone` (if separate) | Short TX | Critical: permanent key uniqueness | MUST on | Lost tombstone permits key reuse | Duplicate delivery | Prohibited |
| Archive upload (external B2) | Not a DB TX | External object durability | Not applicable to `synchronous_commit`; verify object hash/size before DB marking | B2 response may be lost; verify before marking | Must re-verify; never mark verified on uncertain upload | N/A |
| Reporting/telemetry outside Outbox | Separate non-authoritative TX | Low | MAY use server default; must not gate sends | Not duplicate/evidence boundary | Reporting loss acceptable | Allowed only outside authorization chain |

### 17.3 Implementation verification requirements (future, not run now)

Local PostgreSQL test matrix must prove: function body sets `SET LOCAL`; wrapper sets it; rollback resets setting; no later statement overrides to off; calling without explicit transaction works safely; all listed functions are covered; image purge and gate functions included; a test simulates crash before/after commit and verifies no resend path. Aiven live value remains UNVERIFIED (no query in B-1H.1).

---

## 18. Retention State Matrix

### 18.1 General rules

- No automatic TTL/trigger deletion. Runtime roles have no DELETE. Operator-only SECURITY DEFINER functions, bounded batches, with `synchronous_commit=on`.
- `unknown` never pruned/archived for prune until documented resolution. Open Recovery/Incident never pruned.
- Any row removal from active DB requires verified archive (if archive enabled) + no open reference/incident + tombstone for the logical key committed in the same transaction. If archive is not built, terminal rows are not pruned based on time alone; capacity-driven stop/archive required (§19).
- Tombstones (`telegram_delivery_key_tombstones.delivery_key`) are permanent in DB; never pruned; copied to archive only for completeness. `create_delivery` checks both active deliveries and tombstones.
- Evidence required before archive/prune: delivery key, manifest/payload fingerprints, image sha256/size, part/attempt/part-attempt history, message IDs/destinations, recovery decisions, archive batch object key/SHA-256/counts. Bytes may be purged only per §18.3.
- Who may prune/archive/purge: `outbox_operator` function EXECUTE only; owner approval for archive activation/retention policy; no runtime or backup identity.

### 18.2 State-by-state matrix

| State | Terminal? | Prunable from DB? | Archive required before prune? | Evidence that must remain | Tombstone required for key? | When allowed | Who |
|---|---|---|---|---|---|---|---|
| `pending` | No | Never | N/A | Delivery, parts, manifest/fingerprint, key | Not until pruned; must remain while pending | Never; not eligible | Operator functions only for inspection; no delete |
| `sending` | No | Never | N/A | Lease/epoch, attempts, part-attempts, started tokens | Not until pruned | Never; lease expiry → `unknown`/record result | Automatic expiry function allowed; no prune |
| `sent` | Yes | Yes, after all Parts sent and terminal + grace + verified archive + no open recovery/incident | Yes, if archive enabled; otherwise no prune | Full archive record + manifest/fingerprint + message IDs + hashes; DB tombstone of key | Yes (row must exist permanently in DB) | After grace (owner decision), capacity/archive conditions; no fixed TTL alone | Operator-only prune; owner approval |
| `failed_retryable` | No (retry window) | Never before retry window ends; after window and conversion/terminal handling only | Yes if later pruned | Error, retry_after, attempt history, key/fingerprint | Yes at prune | Keep until retry window ends; then treat as failed permanent/terminal per state machine or keep | Operator/expiry; no runtime delete |
| `failed_permanent` | Yes | Yes after grace + verified archive + no open recovery/incident | Yes if archive enabled | Error code/class, attempt history, hashes, key | Yes | After grace (owner decision) and archive/capacity; never while open incident | Operator-only prune |
| `unknown` | No (blocked) | **Never** until documented resolution via operator recovery | Never until resolved; then follow resolved state rules | All attempt/part-attempt/recovery evidence, bytes if present, key/fingerprint, message IDs if any | Yes when later pruned after resolution | Resolution must be explicit operator decision with evidence; unresolved → stays forever | Operator recovery; owner approval for resume |
| `lost_lease` (Attempt state) | Intermediate | Never while parent active/unknown | N/A | Attempt history, lease expiry, parent link | With parent at prune | Keep; contributes to parent `unknown`/recovery | Expiry/recovery functions only |
| `recovered` (Recovery/Decision record) | Terminal record only when closed | Open never; closed may archive/prune only with verified archive + no open incident | Yes if archive enabled; archive batch | Recovery row, operator identity, evidence ref/hash, previous/new state, duplicate-risk ack, replacement key/id | Tombstone for original logical key if delivery pruned; replacement new key | Closed recovery only after grace + archive; never delete open/disputed | Operator-only |
| `manually_resolved` | Yes | Yes after grace + verified archive + no open incident | Yes if archive enabled | Manual decision, approver, evidence hash, outcome, key/fingerprint | Yes | After grace and archive/capacity; no open incident | Operator + owner approval record |
| `cancelled/abandoned` (if added) | Yes | Yes after grace + archive | Yes if archive enabled | Reason, operator, key/fingerprint | Yes | Only after operator/owner decision; never automatic | Operator-only |

### 18.3 Photo byte purge (Option A, V8 choice retained)

- Bytes `image_bytes` kept while Delivery/Part is `pending`, `sending`, `failed` (retryable or awaiting correction), `unknown`, any open Recovery/Incident, or any started Part-Attempt.
- Purge only when: Delivery terminal (`sent` or permanent failure), all Parts terminal, no started Part-Attempt, no open Recovery/Incident, grace period since last update (V8 OD-2; default recommendation 14 days, owner decision), and operator-only `purge_part_image_bytes` call. Sets `image_bytes=NULL`, `image_purged_at`, keeps `image_sha256`, `image_size_bytes`, manifest/fingerprint. No TTL/trigger.
- `claim_delivery`/`start_part_attempt` fail closed if photo bytes are missing (`image_bytes IS NULL` and `image_sha256 IS NOT NULL`). Missing bytes in `unknown` Delivery stay missing; no send; operator must resolve old outcome and create a new Delivery with fresh bytes/new key if approved.
- No photo purge during Restore Incident; purge is allowed only after incident closed/resolved and no open recovery.

### 18.4 Tombstone and key reuse

- A logical `delivery_key` can never be reused after pruning: `create_delivery` checks active table and tombstones under a lock/unique constraint. Conflict returns existing/conflict, not a new Delivery.
- A tombstone row is committed in the same transaction as prune for every pruned Delivery; partial prune rolls back completely.
- Archive includes a tombstone copy for audit, but DB tombstone is never deleted.
- A `recovery_request_key` is similarly permanent/unique; closed Recovery rows may be archived only after verified archive, never reused.

---

## 19. Capacity-driven Retention

### 19.1 Assumptions and measurement limits

- Aiven Free plan documents 1 GB disk (A-01, VERIFIED IN DOCUMENTATION for plan; current DB size/free disk UNVERIFIED, no query made). 1 GB is a service limit, not all of it available to Outbox heap/index. System schemas, existing application tables, indexes, TOAST, WAL, temp files, bloat, backups/objects, and autovacuum overhead consume the same disk.
- V8 estimates: Low ~16 MiB/year, Normal ~98 MiB/year, High ~730 MiB/year Heap+Index (plus WAL ~1.4 GiB/year generated in High, recycled but transient disk pressure). These are INFERRED estimates, not measurements. High can consume most of 1 GB in about a year; a fixed 12-month retention is not a capacity guarantee.
- Measurement source: operator-only SECURITY DEFINER function returning `pg_database_size(current_database())` (permission/behavior on Aiven UNVERIFIED), table/index sizes for `outbox.*` (`pg_total_relation_size`), and Aiven console metrics for disk free if the owner can read them. WAL/temp use is not fully visible from `pg_database_size`; treat threshold calculation as conservative.
- Threshold percentages refer to total DB disk usage (or outbox share only if total disk free is known); absolute MiB figures assume 1 GB = 1024 MiB and are approximations. Owner confirms numbers (OD-12).

### 19.2 Thresholds (proposed, not proven Aiven facts)

| Threshold | Proposed criterion (assumption: 1 GB disk) | Measurement source | Required action | Authority | Behavior if storage measurement unavailable |
|---|---|---|---|---|---|
| Warning | ≥ 60% of 1 GB (~600 MiB) total DB usage, or Outbox estimate approaching it | Operator capacity query + Aiven console free disk | Operator reviews growth, verifies archive/B2 capacity, prepares eligible archive batch; no automatic delete; annotate incident/capacity log | Operator; notify owner | Do not assume capacity is free; set status `capacity_unknown`; no prune; operator must measure before growth; if last known ≥ Archive Required, apply Archive Required rules |
| Archive Required | ≥ 70% (~700 MiB) total DB usage | Same | Operator starts archive of eligible terminal rows (`sent` after all parts+grace, `failed_permanent` after retry window+grace, closed resolved records) to verified B2 object, verifies SHA-256/size, records batch, then prunes bounded batch with tombstones; unknown/unresolved/open recovery never touched | Operator with owner-approved archive policy | Archive cannot proceed if B2 unreachable/unverified; no prune; keep unresolved; if growth continues to Stop New Delivery, close publication gate |
| Stop New Delivery | ≥ 80% (~800 MiB) total DB usage, or writes approach disk-full | Same; also DB write errors | Close DB gate (`close_delivery_gate`) and disable external switch; `create_delivery`/`claim_delivery`/`start_part_attempt` reject; allow `record_part_result`, `finalize_delivery`, `mark_expired_delivery_unknown`, `recover_delivery` to settle in-flight state; do not delete unresolved/unknown; operator/owner intervention | Operator closes gate; owner notified; reopen requires capacity relief + approval | Fail closed: if cannot measure and last known/estimate ≥ 70%, treat as Stop New Delivery until measured; no risky cleanup |
| Critical / Operator Intervention | ≥ 90% (~900 MiB), free space < 100 MiB, or DB refusing writes/risk of data loss | Same + DB/Aiven alerts | Emergency operator action: keep gates closed; stop new deliveries; preserve unresolved/unknown evidence; recover/archive only eligible verified rows; expand free space is not available within policy → owner escalation; never delete ambiguous evidence to make room | Owner/operator; no automatic destructive action | Fail closed; gates closed; no auto-delete; incident/capacity event recorded outside DB if possible |

### 19.3 Capacity reaction rules

- Thresholds are triggers for human action + DB gate closure at Stop New Delivery; they are not automatic TTLs. No row is deleted by threshold alone.
- If B2/archive storage is unavailable: no archive verification, no prune; unresolved preserved; continue toward Stop New Delivery; close new delivery at threshold; in-flight results still recordable.
- If DB is already so full that a transaction cannot commit: no new sends; existing evidence must not be deleted to free space; recover by operator intervention (e.g., archive verified eligible rows only) and owner escalation; record capacity incident.
- WAL/TOAST/bloat: monitor as part of total usage; autovacuum reloptions per V8 §17 kept (SHOULD, Aiven permission UNVERIFIED); no reliance on WAL recycling to guarantee free space.
- Measurement failure is not free space. Do not guess; use last known measurement and fail closed at the higher applicable threshold.
- Capacity check can be called by operator function at batch start/end; if it returns `unknown`, log and alert; do not auto-prune.
- Reopening after Stop New Delivery requires verified free space below Stop New Delivery threshold (prefer below Archive Required), completed eligible archive/prune if needed, and a new incident approval/gate open epoch per §8/§16. Old gate epoch invalidated.

---

## 20. B2 and Backup Retention

### 20.1 Claim separation

| # | Topic | Finding | Class |
|---|---|---|---|
| 1 | Repository documentation | `docs/BACKUP_RESTORE.md` says Backblaze B2, free tier 10 GB storage, zero egress (up to 3× stored data/day), bucket-scoped keys; default is B2. `docs/DEPLOYMENT.md` lists B2 10 GB free and example bucket name. These are project docs, not account proof. | VERIFIED IN DOCUMENTATION |
| 2 | Workflow configuration | `backup.yml`: daily 01:00 UTC + `workflow_dispatch`; env `BACKUP_STORAGE: ${{ vars.BACKUP_STORAGE }}`, `B2_BUCKET_NAME`, `R2_*`, `RCLONE_CONFIG_B2_*` from secrets; runs `resolve_backup_storage.sh`; no prune step. `cron.yml` pre-migration backup uses same env/resolver. No `environment:` protection. | VERIFIED IN CODE |
| 3 | Resolver-selected backend | `resolve_backup_storage.sh`: `BACKUP_STORAGE` wins if set; else if `RCLONE_CONFIG_B2_ACCOUNT` is non-empty → `b2`, otherwise `r2`. For b2, it runs `rclone lsd b2:` and picks first bucket, falling back to `B2_BUCKET_NAME` or `newsbot-backups`. The resolver proves selection logic, not actual selected backend or bucket. | VERIFIED IN CODE (logic); runtime value UNVERIFIED |
| 4 | Available credentials | Secret names exist in workflow config; whether `B2_APPLICATION_KEY_ID`, `B2_APPLICATION_KEY`, `B2_BUCKET_NAME`, `DATABASE_URL` are populated, valid, or have read/write permission is UNVERIFIED (no secret read, no network). | UNVERIFIED |
| 5 | Actual B2 account | No B2 connection, no console access, no account check in B-1H.1. Active bucket, key scope, zero-egress terms, lifecycle rules: UNVERIFIED. | UNVERIFIED |
| 6 | Current used/free space | No B2 access; current bucket object count/bytes/free allowancenot measured. Existing daily dumps, old non-pruned objects, images/archive (none built) unknown. Do not assume 10 GB free. | UNVERIFIED |
| 7 | Prune policy | `prune_backups.sh` default retention 8 days, always keep newest 3 (`BACKUP_MIN_KEEP`), only top-level `newsbot-backup-*.dump` under `<remote>:<bucket>/db/`, dry-run default, `--yes` required, validates JSON/names/times; `backup.yml` never calls it. | VERIFIED IN CODE |
| 8 | Actual object retention | Because no workflow calls prune, 8-day deletion is not automatic; objects persist until a human runs `prune_backups.sh --yes`. Actual object ages/count and whether any manual prune ran: UNVERIFIED. | VERIFIED IN CODE (no call) + UNVERIFIED actual state |

### 20.2 Consequence for the design

- V8's phrase "daily pg_dump to Backblaze B2 (10 GB free tier)" is downgraded: the repository has a daily dump workflow with a resolver that can target B2 or R2; the real backend and free capacity are UNVERIFIED. A design decision MUST NOT depend on 10 GB being available until the owner verifies the actual bucket/account capacity and read/write permissions.
- Archive is deferred. If archive is later enabled, its storage is the same existing bucket within unverified capacity; before enabling, measure current bytes and projected Outbox archive bytes and confirm free capacity under the B2 free limit. If not verified, do not enable archive and do not prune Outbox rows; capacity thresholds apply.
- The existing full-DB dump includes Outbox data if the outbox schema exists, but it is a whole-database snapshot, not a selective archive; restore overwrites the DB and loses post-T rows. It cannot replace the external incident ledger or the archive.
- Prune risk: `prune_backups.sh --yes` can delete full dumps older than 8 days (beyond newest 3), and those dumps may be the only pre-restore copy of Outbox evidence/keys. No prune MUST run during an active Restore Incident or before the incident's evidence/archive requirements are satisfied. Prune only touches `db/newsbot-backup-*.dump`, so future `outbox/` archive prefix would not be deleted by this script; no outbox archive exists yet.
- The docs' backup time (02:00 UTC) differs from workflow (01:00 UTC); treat code as operational truth for now and record doc drift (no doc edits in this phase).
- B2 access for backup is not proven to be writable by the existing key; if the key is read-limited, upload fails (backup already fails closed). Archive/image options must fail closed if write permission is absent (V8 Option B deferred).

### 20.3 Owner verification checklist (future, not executed here)

- Confirm active backend from the resolver/run logs without printing secrets; verify bucket scope.
- Confirm B2 account tier/free allowance and current used bytes; compute headroom for dumps + projected archive.
- Confirm existing key read/write capability and retention/lifecycle rules; no lifecycle rule should silently delete evidence.
- Decide dump retention longer than 8 days or freeze policy; confirm prune never runs automatically; document manual approval.
- Confirm no actual objects were deleted during B-1H.1 (none were run).

---

## 21. Failure Scenarios

| Scenario | Required V8.1 behavior | Gate state / result |
|---|---|---|
| Telegram timeout after request start | `unknown`; no auto retry; gate stays closed if incident | No resend; operator |
| HTTP accepted; worker crashes before result | Lease expiry → `unknown`; evidence retained; no resend | Unknown |
| Power/OS failure after `start_part_attempt` commit | `synchronous_commit=on` makes row durable; expiry → unknown; no resend | Unknown; no duplicate |
| Power/OS failure with `synchronous_commit=off` | Prohibited; implementation must reject/misconfiguration test fails | Design violation |
| DB connection lost during HTTP | Outcome ambiguous; reconnect expiry → unknown; no resend | Unknown |
| Gate closes while HTTP in flight | Already-started result recording still allowed; no new start; lease expiry unknown | Closed, result preserved |
| Old worker after gate reopen | Old `publication_epoch`/lease token rejected for claim/start; cannot start new send | Fenced |
| Gate close commit lost under power failure | `synchronous_commit=on` commits close; if lost before commit, gate remains open and restore steps do not proceed (fail closed check) | Verified durable |
| Restore from old dump with post-T sends | External ledger candidates; no DB-only reconciliation; no same-key recreate; unknown candidates block; owner approval before reopen | Incident open, gates closed |
| Restore from dump with gate `is_open=true` | Force-close increments generation before any runner; never trust restored gate | Closed |
| Dump predates Outbox schema | Provision Outbox objects with migration/body under gate closed; gate row default false; verify ACL | Closed |
| Missing `outbox_owner` role at restore | Restore fails closed; pre-provision roles; no `--no-owner` fallback | Restore aborted |
| `avnadmin` lacks `SET ROLE outbox_owner` | Restore cannot own Outbox objects; use provisioned restore executor; if unavailable, fail closed/unresolved | Restore blocked |
| `outbox_worker` lacks direct SELECT | Normal; backup uses `outbox_backup_reader`, not worker; no privilege added to worker | Function-only preserved |
| B2 unavailable/unverified | No archive verification, no prune; capacity thresholds; close new delivery at Stop threshold; unresolved kept | Fail closed |
| Disk reaches Archive Required | Operator archive eligible rows to verified storage then prune with tombstones; unknown/open untouched | Capacity action |
| Disk reaches Stop New Delivery | Close DB gate + external switch; in-flight results allowed; no automatic deletion | Publication stopped |
| Device measurement unavailable | `capacity_unknown`; no prune; if last known/estimate ≥ Archive Required treat as Stop New Delivery; operator measures | Conservative fail closed |
| Prune attempted with unknown/open recovery/incident | Rejected; no row removed | Fail closed |
| Prune without verified archive/tombstone | Rejected; transaction rollback | Fail closed |
| Old logical key after prune | Tombstone conflict; cannot create Delivery with old key | Duplicate prevented |
| External variable changed while job running | Job keeps old environment; must quiesce/cancel; DB gate still blocks starts if closed | Quiescence required |
| Developer/unauthorized user changes repo variable | GitHub admin permission required; owner-controlled account; changes recorded; DB gate still closed during incident | Access risk UNVERIFIED |
| Manual dispatch `card_only` or `daily_card_test.yml` during incident | Must be blocked by fence/workflow disable/quiescence; legacy direct Bot send is a bypass if not fenced | Implementation gate |
| Out-of-scope admin alert fires in `run_once.py finally` during incident | Shared external fence or disable; direct httpx path must not bypass | Stop required |
| GitHub logs/artifacts expired before evidence collection | Record `evidence_expired`; incident unresolved unless other evidence proves outcome | Fail closed |
| `unknown` photo bytes present | Kept while unknown; not purged; claim/start fails if missing; operator resolves then new key send | Blocked |
| Telegram multiple similar messages | Cannot attribute uniquely → unresolved; operator checks IDs/content hash/time; no resend | Ambiguous |
| Message sent to wrong chat | Record confirmed wrong destination; no auto resend to correct chat; new Delivery only after approval/evidence | Incident decision |
| Migration role lacks SET TRUE | Migration fails closed; no runtime-owned fallback | Blocked |
| Aiven-specific privileges unknown | Remain UNVERIFIED; no production migration/cutover until B-1F or owner risk acceptance | Implementation gate |

---

## 22. V8 vs V8.1 Decision Matrix

Classification: MUST CHANGE, SHOULD CHANGE, KEEP, DEFER, UNVERIFIED.

| Topic | V8 | V8.1 | Reason | Residual risk |
|---|---|---|---|---|
| Restore Incident | Gate + DB query reconciliation; no incident model | Independent RESTORE_INCIDENT model, ledger, state machine, runbook | Rows after T vanish; DB-only reconciliation invalid | Ledger storage availability/capacity UNVERIFIED |
| Missing Delivery after Restore | Not addressed; assumes rows exist | Explicit unresolved candidate; no same-key recreate; no automatic send; owner approval for any new-key send | Cannot prove non-send from absence; duplicate risk | Missing key/evidence may block publication indefinitely |
| Evidence | Telegram manual reconciliation; no model | Append-only external ledger with hashes, required fields, source trust matrix; logs/artifacts secondary and short-lived | Must survive restore and be auditable | No durable ≥90d guarantee; B2/Git storage choice open |
| Backup Identity | Says `pg_dump` runs as `avnadmin` | UNVERIFIED; code proves only shared `secrets.DATABASE_URL`; no dedicated credential | Secret not read; docs/example not proof; shared over-privileged | Existing full-DB backup identity still broad until owner provisions |
| Backup Role | None; worker no SELECT | `outbox_backup_reader` + dedicated login; SELECT on Outbox tables/sequences only; no worker SELECT; full-DB role separate | Least privilege; pg_dump read needs; protect function-only runtime | Aiven role/grant/admin behavior UNVERIFIED |
| Restore Role | No restore role/ownership model; shared `DATABASE_URL`; `--no-owner` only in drill | `outbox_restore_executor` with owner membership; dedicated restore login; split schema restore; no `--no-owner` for live; fail closed | Restore needs DROP/CREATE/ALTER OWNER; dump read privilege not sufficient | Aiven `SET ROLE`/drop ownership/extension restore UNVERIFIED |
| Ownership | Precondition noted; `avnadmin` ability UNVERIFIED | Owner verification checklist; roles pre-provisioned; `--role` scoped; wrong ownership forbidden; post-restore ACL/owner verification | Correct owner required for SECURITY DEFINER and grants | Restore executor membership ADMIN? Owner provisioning required |
| Publication Gate | Two-layer gate implied only Outbox; legacy not gated | Shared external fence + DB gate + legacy/out-of-scope path coverage; one active owner per path; central outbound check | Current all-legacy paths bypass DB gate | Requires implementation/changes; current code ungated |
| External Gate | Repository variable; default closed; open after restore | Same variable concept, plus explicit semantics: job-start only, no active-run stop, exact-true, admin-only, recorded, shared kill switch | Running job keeps old env; variable absent today; manual dispatch bypass | Repo permission/audit retention UNVERIFIED; code not wired |
| Internal Gate | Single row `is_open`; no epoch; functions | Gate row extended with `publication_epoch`, `gate_generation`, incident ID, evidence hash; close/open rules; result recording still allowed | Old lease can start after reopen without fencing | Aiven function/trigger behavior UNVERIFIED; owner decisions |
| Epoch | Not present | `publication_epoch` + `gate_generation` + lease generation/token + Part-Attempt ID; separate start vs result authorization | Fence stale workers; preserve in-flight results | Epoch collision after restore rule open (monotonic vs UUID) |
| In-flight Requests | Gate checks; no drain/quiescence model | Runbook steps for runner quiescence, process termination, lease expiry, HTTP drain, result recording, `unknown` | Gate cannot cancel HTTP; active runs don't see variable change | Cancellation timing/unknown outcome; operator discipline |
| `synchronous_commit` | MUST except SHOULD claim; function+wrapper; no override rule | All Outbox state-changing boundary functions MUST on; table covers every function; no later override; wrapper same transaction; no network in TX | Contradiction; claim authority; power-loss duplicate risk | Aiven default `off` documented, live value UNVERIFIED; performance small |
| Retention | No TTL; fixed 12 months proposed; failed rows contradiction; unknown never pruned | Full state matrix; failed_retryable kept, failed_permanent eligible after retry window+grace+archive; unknown never pruned until resolution; tombstones permanent; fixed timer replaced by capacity-driven triggers | Contradiction and 1 GB risk; evidence preservation | Archive deferred; B2 capacity UNVERIFIED; owner grace/policy decisions |
| B2 | Assumes daily backup to B2 10 GB free | Split claims: docs vs workflow vs resolver vs credentials vs account vs usage vs prune vs actual retention; 10 GB not proven; archive deferred; no design relies on it | Resolver can choose R2; secret/account unverified | Actual backend/free space permission UNVERIFIED; verification needed |
| Capacity Thresholds | 10% warning, 60–70% review, 80% critical; fixed 12 months | Warning 60%, Archive Required 70%, Stop New Delivery 80% (gate close), Critical 90%/free<100 MiB; measurement source; behavior when storage/measurement unavailable; no auto-delete | High 730 MiB/yr + WAL/TOAST/bloat on 1 GB; fixed retention unsafe | Numbers are proposed assumptions, not Aiven measurements; current DB size/disk UNVERIFIED |
| Out-of-Outbox Paths | Listed as out of scope and not gated | Scope unchanged; but incident requires shared external fence or explicit disable; alerts/test/card/Telegraph must not bypass | V8 gate bypassable via direct paths | Multiple direct HTTP/Bot call sites; workflow controls not implemented |
| GitHub Logs as Evidence | Not evaluated | Explicitly secondary, retention-limited, not durable proof; ledger required; current 7-day dry-run artifact only | Absence of log not proof of non-send | Log retention settings UNVERIFIED; evidence gaps |
| Migration Role `ADMIN TRUE` | Required with INHERIT/SET/ADMIN | Retained as V8 baseline in matrix; residual risk noted; owner decision OD-14 to consider removing ADMIN if pre-provision works | ADMIN lets delegate owner membership | Requires owner decision; Aiven grant UNVERIFIED |

---

## 23. Unverified Items

| ID | Item | Why unverified | Future test |
|---|---|---|---|
| U-01 | Real runtime role/identity inside `secrets.DATABASE_URL` (backup, app, migration, restore, daily card) | Secret values not read; code shows only secret name | Owner checks secret identity without sharing value; B-1F equivalent |
| U-02 | `avnadmin` can create `outbox_backup_reader`, `outbox_restore_executor`, dedicated logins, and grant memberships on Aiven | No non-Production Aiven; B-1F blocked | B-1F on non-Production Aiven |
| U-03 | `GRANT ... WITH INHERIT TRUE, SET TRUE` and `SET ROLE outbox_owner` from restore/migration role on Aiven | Only PG 18.6 local B-1E evidence | B-1F + local role matrix |
| U-04 | `outbox_restore_login`/`avnadmin` can drop/recreate `outbox_owner` objects with `pg_restore --clean --if-exists`; `pg_restore --role` scoped behavior | Not tested on Aiven; local test not run in B-1H.1 | Local PG 18 with role fixtures, then B-1F; never Production |
| U-05 | Global `ALTER DEFAULT PRIVILEGES FOR ROLE outbox_owner ...` and default SELECT for backup reader on Aiven | B-1E local only; Aiven permission unknown | B-1F |
| U-06 | `SECURITY DEFINER` function, trigger, search_path, ACL/owner restore behavior on Aiven | B-1F blocked | B-1F |
| U-07 | Current live `synchronous_commit` and `max_prepared_transactions` on Aiven service | No Production connection in B-1H.1; B-1D did not record current values | Owner-approved read-only query or B-1F |
| U-08 | Free plan Aiven backup retention, PITR availability, restore option | Aiven docs retention table lacks Free; pricing wording only | Owner checks Aiven Console/Support, no purchase |
| U-09 | Aiven management connection count | Docs say "any number"; no fixed reserve documented | Observe connection stats during normal run |
| U-10 | Current database size, free disk, WAL/TOAST/bloat, threshold actual crossing | Not queried; no DB connection | Owner-approved read-only measurement later |
| U-11 | Actual B2 account active, backend selected (B2 vs R2), bucket scope, key read/write capability, current object bytes/free space, lifecycle rules | No B2/network check; secrets not read | Owner check or non-destructive review |
| U-12 | Actual object retention/age; whether any manual prune ran; actual 8-day policy effect | No B2 access; no workflow calls prune; actual state unknown | Owner bucket listing/summary (names/sizes only) |
| U-13 | GitHub repository variable admin roles, `OUTBOX_PUBLISH_ENABLED` existence, branch/environment protections, audit log retention, log/artifact retention configured for repo | Not available from code; no GitHub settings access | Owner checks repository settings; workflow-dispatch tests on non-production |
| U-14 | GitHub Actions logs retention/availability of old runs; content needed for reconciliation | Not queried; retention configurable; logs may be absent/incomplete | Owner checks retention; future evidence emission/log tests |
| U-15 | Telegram transport hidden retries in pinned aiogram/aiohttp | B-1B code audit only; no live test | Implementation transport test (non-production bot/chat) |
| U-16 | Per-table autovacuum reloptions and operator capacity query permission on Aiven from `outbox_owner` | Not tested | B-1F |
| U-17 | Current GitHub workflow secret names existence/values and whether `B2_APPLICATION_KEY_ID` is non-empty; resolver outcome in live run | Workflow config only; secrets not visible | Owner check via workflow preflight output (names only) |
| U-18 | Archive/incident ledger storage choice and capacity; Git vs B2 durability | Owner decision; B2 capacity unverified; no ledger built | Owner choice + storage check + local implementation test |
| U-19 | Actual Free Tier service behavior after inactivity/power-off/region change during restore | Documented possibility, not tested | B-1F / operational observation |
| U-20 | Whether a dedicated full-DB backup role (`db_backup_reader`) can be granted on Aiven and whether owner will replace shared `DATABASE_URL` | Design option; owner decision | Owner approval + B-1F |

---

## 24. Implementation Gates

No implementation is authorized by V8.1. Before implementation or cutover:

1. Owner resolves decisions in §25, including final V8.1 approval and OD-1..OD-14.
2. Real non-Production Aiven evidence (B-1F) exists, or the owner explicitly accepts each UNVERIFIED Aiven risk in writing; Production is never the test target.
3. Backup identity is verified: decide whether to replace shared `DATABASE_URL` in backup workflow with dedicated `OUTBOX_BACKUP_DATABASE_URL`; implement/verify `outbox_backup_reader` and login grants; no worker SELECT.
4. Restore identity is provisioned: `outbox_restore_executor` membership with `outbox_owner`, dedicated login, full-DB restore ownership path; verify on local PG 18 first, then B-1F.
5. Snapshots extended: future Outbox tables include gate columns (`publication_epoch`, `gate_generation`, incident ID, evidence hash), tombstones, incident/recovery evidence; gate seeded closed; force-close function idempotent.
6. Every state-changing function listed in §17 has `SET LOCAL synchronous_commit=on` in body and wrapper; no override; no transaction across HTTP; tests verify.
7. Publication fence implementation: shared external check default-closed at all outbound Telegram paths; workflow mapping `vars.OUTBOX_PUBLISH_ENABLED`; fail-closed when absent; legacy paths covered until cutover and disabled after; out-of-scope paths fenced or explicitly disabled.
8. Incident tooling: append-only external ledger (owner-chosen store), incident state machine events, reconciliation decision records, approval history; no secrets in ledger; fail-closed if store unavailable.
9. Restore procedure: updated runbook, gate close/provision before runners, ownership/ACL/function verification, no `--no-owner`/`--no-privileges`, abort on error, restore drill extended to check `outbox` schema/roles/functions/ACL in throwaway local DB.
10. Retention/capacity: implement operator capacity status query, thresholds and gate close at Stop New Delivery; archive/prune only with verified object + no open incident/recovery + tombstone; archive deferred until capacity/owner approval; B2 capacity measured.
11. Local PostgreSQL 18 test matrix (proposed only; NOT executed in B-1H.1):
    - Roles: backup reader cannot write/DDL/EXECUTE; worker no direct SELECT; restore executor can drop/recreate/add owned objects; wrong role fails; no owner membership for worker.
    - `pg_dump --schema=outbox` with backup login succeeds; without SELECT fails; sequence state dumped; function defs/ACL included; restore with correct owner succeeds; missing role fails.
    - Gate: default closed; create/claim/start reject closed; record/finalize/expiry/recovery still work closed; close/open increments generation/epoch; old lease/epoch rejected on start; in-flight result allowed after close/epoch change; restored open gate force-closed; schema absent provisioning.
    - `synchronous_commit`: function+wrapper on; later off override fails test; rollback resets; crash simulation boundaries.
    - Retention: every §18 state; unknown never pruned; open recovery/incident never pruned; failed_retryable kept; failed_permanent only after retry window+grace+archive; tombstone conflict; archive upload failure stops prune; partial prune rollback.
    - Fence: external default-closed; missing/invalid value blocks; all Telegram paths (legacy and future) tested with stub client; direct httpx paths included; workflow checks manual dispatch path.
    - Incident: state transitions/crash/restore with missing post-T rows; ledger append-only hash chain; evidence gaps → unresolved; approval identity; no auto-send; post-resume check.
12. No Production migration, Telegram send, backup change, restore, prune, or cutover without separate explicit authorization. B-1H.1 made no such changes.

---

## 25. Owner Decisions

| ID | Decision | Options | Effect / recommendation |
|---|---|---|---|
| OD-1 | Image storage primary | A: temporary DB BYTEA + purge (B deferred); B: B2 now; C alone | Keep A now, B deferred; B2 capacity unverified (V8 decision retained). |
| OD-2 | Photo purge grace | 7 / 14 / 30 days | Recommendation 14 days; more recovery window vs disk. |
| OD-3 | Active retention policy | Fixed window vs capacity-driven eligibility | V8.1 replaces fixed 12 months with capacity-driven thresholds + verified archive eligibility; owner confirms whether any fixed grace beyond archive is desired. |
| OD-4 | External gate control and name | Repository variable `OUTBOX_PUBLISH_ENABLED` (recommended); environment variable; B2 marker | Repo variable default closed; must be wired in workflows/code; running jobs require quiescence; no B2 dependency recommended. |
| OD-5 | B2 dump retention | Keep manual 8-day default; longer explicit retention; rely on DB retention only | No workflow prunes today; choose after measuring B2 usage/free space; prune frozen during incident; at least keep newest 3. |
| OD-6 | Archive build timing | Now; later when Archive Required threshold reached (recommended); never | Build complexity vs disk; no archive build in design phase; capacity fails closed. |
| OD-7 | Migration role provisioning | Pre-provision membership (recommended); migration self-grants | Pre-provision safer; migration fails closed if absent; Aiven ability UNVERIFIED. |
| OD-8 | Immediate Admin/PDF paths | Keep B-1C scope unchanged (recommended) | No scope change. |
| OD-9 | Incident Evidence Ledger store | Existing B2 prefix (unverified capacity/access); Git-backed file + commit history; both (hash-linked) | Must be append-only and survive DB restore; choose after storage verification; fail closed if unavailable. |
| OD-10 | Dedicated backup credentials | Create `outbox_backup_login`/secret for Outbox backup; separate full-DB backup role or keep existing `DATABASE_URL` for full DB | No worker SELECT; existing backup identity UNVERIFIED; replacing shared `DATABASE_URL` is a workflow/secret change requiring owner action. |
| OD-11 | Dedicated restore credentials and ownership | Provision `outbox_restore_executor`/login; full-DB restore owner handling | Required for `pg_restore --clean` on `outbox_owner` objects; Aiven grant/drop behavior must be verified in B-1F. |
| OD-12 | Capacity threshold numbers | Proposed 60/70/80/90% of 1 GB (or owner numbers) | Numbers are assumptions; measure actual DB disk first; ensure Stop New Delivery closes gate and preserves unknown. |
| OD-13 | Shared external kill-switch scope for out-of-Outbox paths | All Telegram paths honor shared switch (recommended) vs explicitly disabled per incident | Scope unchanged; prevents admin alert/test/card bypass; requires code/workflow changes in future phase. |
| OD-14 | Migration role `ADMIN TRUE` and epoch collision rule | Keep V8 ADMIN TRUE vs provision with only INHERIT/SET; monotonic bigint + incident last-known epoch vs UUID minted per open | V8.1 retains V8 baseline; owner may tighten ADMIN and choose epoch rule before implementation. |
| OD-15 | Capacity/recovery reaction when measurement unavailable | Conservative: last known ≥ Archive Required → Stop New Delivery (recommended) vs operator-only warning | Fail-closed preferred; must be accepted by owner. |

---

## 26. Explicit Non-Changes

- No code, migration, test, script, workflow, requirements, or environment file was changed.
- No connection was made to Aiven Production or any database; no SQL/DDL/DCL/DML was executed.
- No role, schema, table, function, trigger, or index was created, altered, or dropped.
- No Aiven setting or parameter was changed; no Free Tier plan change; no new service, trial, or paid resource.
- No backup, restore, restore drill, prune, or object deletion was run.
- No Telegram message was sent; no publisher, workflow job, or production job was run; no secret, DSN, token, password, or `.env` value was read or printed.
- No package was installed or removed.
- V7, V8, and all existing files were not modified.
- `phase_a_evidence.patch` was not modified; its SHA-256 remains `f33464e6c9184377d82f9442f63640e4cffd08f585cd15f9709ad63031ca1c3c`.
- No Git commit, push, PR, merge, reset, rebase, force push, or deploy was performed in B-1H.1.
- The only new file is `docs/audits/phase_b1_outbox_schema_design_v8_1.md`.
- No secret or sensitive value is included in this document.

Final status: **PARTIAL — OPEN DECISIONS**.
