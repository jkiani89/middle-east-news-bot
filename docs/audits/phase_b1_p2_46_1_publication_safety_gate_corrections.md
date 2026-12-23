# P2.46.1 — Publication Safety Gate Design Corrections

Status: Read-only design correction (no code, migration, database connection, Worker, Telegram, or Telegraph action performed)

Date: 2026-12-23

## 1. Verified Git baseline

Baseline was verified before any change:

| Item | Observed |
|---|---|
| Source branch | `review/phase-b1-p2-30-safe-test-mode` |
| Source HEAD | `bb8a6fde3a1fb7702f067036aeccc36d24f364b6` |
| Match with expected baseline | Yes |
| Tracked modifications before this report | None |
| Untracked files before this report | `b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch` |
| Report branch created | `review/phase-b1-p2-46-1-publication-gate-corrections` |
| Report branch base | `bb8a6fde3a1fb7702f067036aeccc36d24f364b6` |

Only this report file is added on the report branch. No other tracked or untracked file is changed.

## 2. Corrections and rationale

P2.46 proposed four gate states and a review table inside the application database. Four defects are corrected here:

1. **Durable control outside the restored database.** A review table in the application database is rolled back by restoring an older backup. The gate state, incident record, approval, and unresolved review items must live outside that database.
2. **One shared enforcement point for all processes.** An environment variable read at startup does not stop a process that is already running, and manual scripts or other entry points can ignore it. Every external side effect must verify the current shared gate state immediately before it happens.
3. **Two states only.** `RESTORE_HOLD`, `RECONCILIATION_REQUIRED`, and `MANUAL_REVIEW_REQUIRED` all have the same enforcement behavior: publication is blocked. Multiple closed states add configuration drift and do not add safety. The gate has only `CLOSED` and `OPEN`; reason, incident identity, approvals, and review outcomes are durable audit fields.
4. **Mandatory restore-to-release sequence.** Closing the gate, stopping publishers, backup, restore, verification, reconciliation, human decisions, and approval are ordered steps. Any interruption keeps the gate `CLOSED` until the missing checks are completed.

## 3. Selected durable storage architecture

### 3.1 Alternatives considered

| Option | Assessment |
|---|---|
| Independent control database (separate PostgreSQL database/service) | Strong transactional primitives, but adds a new database/service and credentials, needs availability and backup of its own, and on the current provider the same project administration could affect both databases. Not the smallest viable option. |
| External object store (for example the existing backup bucket) | Independent from the application database, but atomic compare-and-swap for a review ledger depends on conditional-write support that is not verified for the configured bucket. Recovery and concurrency semantics would need separate proof. |
| **Control document in Git (selected)** | Independent of the PostgreSQL restore target, already reachable from GitHub Actions and operator tooling, every change is a signed commit with author and timestamp, and a single file update has conditional concurrency control through the Git blob SHA. Smallest option that is durable and auditable. |

### 3.2 Selected design

- **Location:** a dedicated control branch `publication-control` in the same repository, containing only control data (no application code). The branch is separate from application branches, so normal code merges and deploys cannot delete or overwrite the review ledger.
- **Single control document:** `gate-state.json` on that branch. One document holds the current gate state, the current incident, the approval, and all review items. One commit is one atomic state transition; readers never see a half-written multi-file state.
- **Schema (conceptual):**
  - `schema_version`, `epoch` (monotonic integer), `status` (`CLOSED` or `OPEN`)
  - `incident`: `incident_id`, `type` (`restore` or other), `reason`, `opened_at`, `opened_by`, `restore_evidence_ref`, `backup_ref`, `target_db`
  - `approval`: `null` or `{incident_id, epoch, approved_by, approved_at, evidence_ref}`
  - `review_items`: list of `{item_id, incident_id, path, candidate_key, local_state, external_evidence, ambiguity, status: unresolved|resolved, decision, decided_by, decided_at, evidence}`
- **Where current gate state lives:** `gate-state.json` on `publication-control`. Workers never write it; only the restore/release operator procedure writes it.
- **Where unresolved review items live:** in the same document (`review_items`), so the unresolved set and the `OPEN` decision are validated and committed together.
- **Survives application database restore/rollback:** restoring PostgreSQL does not touch the Git control branch. A restored old database cannot change the gate state, incident identity, approval, or review items.
- **Concurrent updates and stale approvals:** every write uses the GitHub Contents API with the current blob `sha`. A write with an old `sha` is rejected (conflict) and must be re-read and retried by the operator with a fresh `sha`. The `epoch` and `incident_id` in the document are monotonic and unique per incident. A worker only accepts a document where `status == OPEN`, `approval` exists, `approval.incident_id == incident.incident_id`, `approval.epoch == epoch`, and every review item is resolved.
- **Unavailable or inconsistent store:** unreadable store, timeout, non-200 response, malformed JSON, unknown schema version, missing fields, or mismatched incident/epoch all evaluate to `CLOSED`. The worker does not publish. There is no local fallback to an older `OPEN`.
- **Backup and recovery of the control store:** every state change is a Git commit, so the branch history is the audit log and the recovery source. Operator tooling restores the latest verified commit of `publication-control` if the file is lost. Recovery must not reconstruct gate state from the application database. If the branch or file cannot be read, the system stays `CLOSED`.
- **Access control:** workers need read-only access to the control file. Write access is limited to the designated operator/approver credential. The existing backup bucket and database credentials do not grant control-store write access.

## 4. Shared runtime enforcement design

- **One module, no process-local source of truth:** add one publication-gate module that fetches `gate-state.json` from the control store on demand. No process may treat an environment variable or in-memory flag as permission to publish.
- **Check immediately before every external side effect:** the gate is checked immediately before each Telegram API call (`send_message`, `send_photo`, direct `sendMessage` HTTP calls) and before each Telegraph side effect (`create_page`, `edit_page`, `createAccount`). For multi-chunk sends, the check is repeated before each chunk. The only exception is pure dry-run paths that make no network call.
- **How every process is blocked from starting during closure:** startup checks in `scripts/run_once.py`, `app/main.py`, scheduler jobs, and operator scripts skip publication steps when the gate is not `OPEN`. GitHub Actions workflows add a pre-publication gate check; they still start normal collection/processing only if that is explicitly allowed, but no publication step runs.
- **How already-running processes observe closure:** the next external side effect calls the live gate check and fails closed. Changing a GitHub variable or editing the control file does not cancel an HTTP request that is already in flight; therefore the operational procedure must stop/cancel publication-capable workflows and wait for in-flight requests to finish or time out before starting a Restore. The gate does not guarantee recall of an already-sent Telegram/Telegraph request.
- **Stale cache and concurrent changes:** `OPEN` is never cached. Every external side effect performs a fresh read. If a read fails, the decision is `CLOSED`. The gate document's `epoch` and `incident_id` are checked on every read. A previously read `OPEN` document from an older epoch cannot authorize work after a new incident.
- **Direct external paths covered:** every path listed in section 7 gets a guard at both the job/entry level and the final network call.
- **Known limit (TOCTOU):** there is a short interval between the fresh read and the network call. Closure cannot stop a request that is already on the wire. This does not permit stale `OPEN` use, but it is why the restore procedure requires stopping workers and waiting before restoring.

## 5. Two-state Gate model and authorization rules

States:
- `CLOSED`: all external Telegram and Telegraph publication is prohibited.
- `OPEN`: publication is permitted only if all checks in the control document are valid.

Audit data (separate fields, not states): closure reason, incident/restore identity, epoch, backup/restore evidence reference, approver identity, approval timestamp, approval evidence, review items with per-item decisions.

Authorization rules:
- **Who may close:** the operator performing the Restore, an incident operator, or the automated restore runbook. Closing is always allowed and must be possible without approval.
- **Who may approve opening:** the designated release approver (repository/deployment owner role). For a Restore incident, the approver must be different from the actor who closed the gate/performed the restore. The same actor cannot both close and open a Restore incident. If no independent approver is available, the gate stays `CLOSED`.
- **Old approval invalidation:** each new Restore or incident creates a new `incident_id` and increments `epoch`, sets `status = CLOSED`, and clears `approval`. An approval from an earlier incident cannot match the new `incident_id`/`epoch` and is rejected by both the operator validation and the worker evaluation.
- **Unresolved items:** an item stays `unresolved` until a human records an explicit decision and evidence. Automation may add unresolved items; it may not resolve them. No item is automatically changed to resolved.
- **Atomic OPEN validation:** opening is a single commit to the single document. The writer validates, in that same document version: no `unresolved` review items for the current incident, `approval.incident_id == incident.incident_id`, `approval.epoch == epoch`, and required decision fields present. The worker re-validates the same invariants after reading. If any invariant fails, the effective behavior is `CLOSED` (the worker never treats a malformed OPEN document as permission).
- **Reconciliation outcome:** recorded in the review items and incident fields before the approval is written.

## 6. Restore-to-release sequence and interruption recovery

Mandatory sequence:
1. Close the Gate (`CLOSED`, new incident/epoch).
2. Confirm publication-capable workers and workflows are stopped or blocked; wait for any in-flight external request to finish or time out.
3. Take the required pre-Restore safety backup.
4. Perform Restore.
5. Verify the restored database and application compatibility.
6. Reconcile local publication records against available external evidence.
7. Record every ambiguous case as an `unresolved` item in the control document.
8. Complete required human review and record per-item decisions.
9. Verify no unresolved item remains and the approval belongs to the current Restore/incident and epoch.
10. Open the Gate with one explicit audit commit.

Interruption recovery:

| Stage interrupted | Required behavior |
|---|---|
| Before or during close | Gate remains `CLOSED` or is closed again; do not start Restore on an unreadable control store |
| Stopping workers | Gate stays `CLOSED`; do not proceed to Restore until stop/wait is complete |
| Pre-Restore backup | Gate stays `CLOSED`; restart from the backup step |
| During Restore | Gate stays `CLOSED`; verify restored database state with a new connection before any retry or next step |
| Post-Restore verification | Gate stays `CLOSED`; repeat verification |
| Reconciliation or review | Gate stays `CLOSED`; review items remain durable; resume from the recorded items |
| Before/while opening | If commit result is unknown, re-read the control document. Only an independently verified `OPEN` document with matching approval and no unresolved items permits publication; otherwise `CLOSED` |

No stage automatically closes or opens the gate based on the application database. Absence of a local publication record is never proof that no external message was sent.

## 7. Updated publication-path coverage matrix

| Publication path | Entry point | Final external call | Gate check location | Behavior when CLOSED |
|---|---|---|---|---|
| Immediate public Telegram | `pipeline._publish_immediate_safely` | `publish_immediate_analysis` → `send_telegram_message_resilient` | pipeline entry + before each Telegram send | No call; result recorded as held, not published |
| Daily report channel/admin summary | `jobs.daily_report` → `publish_report` | `send_telegram_message_resilient` | job entry + before each send | No send, no status update to published |
| Scheduled bulletin slot notification | `jobs.publish_slot_briefing` → `publish_report` | `send_telegram_message_resilient` | before `claim_slot`, before generation, before each send | No claim, no `release_slot`/`mark_slot_published`, no send |
| Slot admin report | `publish_slot_briefing` → `publish_admin_report` | `send_telegram_message_resilient` via chunks | before each chunk | No send |
| Daily card | `daily_card_job`, `scripts/dev_only/send_daily_card.py` | `publish_daily_card_photo` → `bot.send_photo` | job/script entry + before each photo | No photo |
| Flag alert | `pipeline.py` → `publish_flag_alert` | `send_telegram_message_resilient` | before each chunk | No alert |
| Admin operational alert | `run_once.py` → `maybe_send_admin_alert` | `notifications.alerts._send_telegram_message` direct HTTP | before HTTP call | No alert |
| Dev test alert | `scripts/dev_only/send_test_alert.py` | direct HTTP `sendMessage` | before HTTP call (and script entry) | No send |
| Telegraph create page (including index) | `publish_telegraph_report` | `TelegraphClient.create_page` | before each create | No page |
| Telegraph edit / continue incomplete pages | `publish_telegraph_report` | `TelegraphClient.edit_page` | before each edit | No edit |
| Telegraph orphan recovery | `_recover_pending_page` | page list/get plus later create/edit | before entering recovery and before write | No recovery write |
| Telegraph account creation | `TelegraphClient.ensure_token` | `createAccount` | before account creation | No account |
| Missed briefing recovery | `recover_missed_briefings` | `publish_slot_briefing` | before reading/claiming candidate slot | No auto recovery |
| Manual Telegram/Telegraph UI actions | outside code | human operator | procedural control only | Operator must not publish while `CLOSED`; code cannot enforce this |

## 8. Remaining limitations and UNVERIFIED items

- Telegram Bot API cannot retrieve historical channel message history for reconciliation. Automatic reconciliation of past Telegram messages is not possible. `telegram_message_ids` are local evidence only and do not prove complete external history. No exactly-once guarantee is claimed.
- Ambiguous Telegram outcomes must remain unresolved and must never be automatically retried or converted to pending/resolved.
- Telegraph orphan recovery is usable only when account identity, token access, complete page listing, and page identity are established. Otherwise the case remains unresolved and the gate stays `CLOSED`.
- UNVERIFIED:
  - GitHub permissions for creating/protecting the `publication-control` branch and limiting write access to the approver credential.
  - Available GitHub API rate limits for a fresh gate read before every external side effect.
  - Conditional write (`sha`) conflict behavior in the current repository tooling.
  - Availability of a second independent approver for Restore incidents.
  - GitHub availability during an incident; if unavailable, the gate stays `CLOSED`.
  - Whether every production publication is performed only through the reviewed repository code, and whether any manual channel/Telegraph publication exists outside it.
- The TOCTOU gap between the last fresh gate read and the network call remains; the stop-and-wait step of the Restore sequence is required to bound it.

## 9. Final decision

**DESIGN READY WITH CONDITIONS**

Conditions:
1. Approve the Git control branch/document as the durable control store and provide write access only to the designated approver/operator role.
2. Require an approver distinct from the Restore/closure actor for opening after a Restore incident.
3. Implement the shared gate enforcement at every boundary in section 7 before the next real Restore attempt.
4. Preserve the mandatory sequence and fail-closed interruption behavior, including stopping and waiting for in-flight publication before Restore.

This report is design-only. It does not implement the gate, authorize a new implementation phase, or authorize a Restore. Candidate C remains BLOCKED.
