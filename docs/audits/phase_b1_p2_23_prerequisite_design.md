# P2.23 — Prerequisite Design (Read-Only)

## 1. Executive Summary

This report designs the remaining prerequisites for the Option C (Maintenance Window Restore) test matrix. It is read-only: no tests are executed, no environment is accessed, no workers are stopped, no databases or publication destinations are created. Candidate C remains BLOCKED. Option C remains RECOMMENDED WITH CONDITIONS.

Two workstreams are covered: (A) non-production worker identification and drain evidence, and (B) a safe, independent publication destination for Outbox/publish tests. A prerequisite matrix (Workstream C) classifies each remaining test item as AVAILABLE, MISSING, NEEDS APPROVAL, or UNVERIFIED.

## 2. Evidence Sources Reviewed (Read-Only)

| Source | Role |
|---|---|
| `app/main.py` | Single-process application entrypoint; scheduler lifecycle |
| `app/scheduler/jobs.py` | Job definitions, scheduling, recovery, cleanup |
| `app/telegram/publisher.py` | Telegram publication, idempotency, retry, dry-run |
| `app/config.py` | Environment settings (app_env, database_url, telegram_channel_id, telegram_admin_chat_id, immediate_publish_dry_run) |
| `app/database/connection.py` | Session factory bound to settings.database_url |
| `docs/audits/phase_b1_p2_22_consolidated_maintenance_proof.md` | P2.22 results and gaps |
| `docs/audits/phase_b1_p2_21_maintenance_window_proof.md` | Test matrix TM-01..TM-12 |

## 3. Workstream A — Non-Production Workers

### 3.1 Worker inventory

The application runs as a single Python process:

- Entrypoint: `python app/main.py` (or `python -m app.main`).
- Startup sequence (`app/main.py`): `sync_sources()`, `reconcile_interrupted_jobs()`, `collect_and_process()`, then `build_scheduler()` and `scheduler.start()`.
- Scheduler jobs (APScheduler, `AsyncIOScheduler`):
  - `hourly_collection` — interval (collection + AI processing).
  - `daily_report` — cron at report slot hours (Telegraph + Telegram publication).
  - `cleanup_gemini_request_log` — daily 03:00.
  - `cleanup_heavy_columns` — daily 03:30.
- There is no separate worker binary or queue consumer. One process hosts ingestion, processing, scheduling, and publication.

### 3.2 Runtime and environment settings

- Database target: `settings.database_url` (asyncpg DSN). In production this points to `defaultdb` on Aiven.
- Environment selector: `settings.app_env` (`development` default, `test`, `production`).
- Collection interval: `settings.collection_interval_minutes`.
- Timezone: `settings.timezone`.
- The process connects to the database named in `DATABASE_URL`. Changing the database target requires a separate environment/configuration, not a code change.

### 3.3 Distinguishing non-production workers from production workers

A worker is non-production only if all of the following are verified:

1. Process command line identifies the application (`app.main` or `app/main.py`).
2. `APP_ENV` is not `production`.
3. `DATABASE_URL` points to a database other than `defaultdb` (i.e., an independent test database).
4. The connected database identity (`SELECT current_database()`) is the test database, not `defaultdb`.
5. The process is running on a non-production host or container, not the production deployment.

Process name or counter stability alone is NOT sufficient. Environment identity must be confirmed by querying the database the process actually uses.

### 3.4 Required evidence for TM-01 (Write Cessation)

All of the following must be captured with raw output:

1. Pre-test baseline: list of worker processes (PID, command line, start time).
2. Pre-test write counter: pending article count (`status='collected'`) or equivalent application write counter, plus `JobLog` latest entry timestamp.
3. Worker stop action: which PIDs were stopped and how (signal, command).
4. Post-stop process list: stopped workers absent.
5. Post-stop database check: no active sessions from the application user in `pg_stat_activity` for the test database.
6. Write counter unchanged for the observation period (e.g., 60 seconds), with before/after values and timestamps.
7. Application audit log (if available) showing no new writes during observation.
8. Worker restart: processes reappear; write counter increments or next scheduled job runs.

### 3.5 Required evidence for TM-02 (Drain Verification)

Drain must be attempted first by graceful worker shutdown. Only if graceful shutdown leaves identifiable test-worker sessions may those specific sessions be terminated. `pg_terminate_backend` is not the default drain mechanism.

All of the following must be captured:

1. `pg_stat_activity` snapshot before drain, scoped to the application user and test database.
2. Evidence of graceful worker shutdown (process stop, scheduler shutdown log).
3. `pg_stat_activity` snapshot after graceful shutdown: no active or idle-in-transaction sessions for the application user in scope.
4. If explicit session termination is used: list of terminated session IDs (only explicitly identified test-worker sessions). No administrative, monitoring, or unrelated sessions may be terminated.
5. `pg_prepared_xacts` check scoped by restore-operation identifier, database, owner, and time window (not global emptiness).
6. Write counter unchanged during drain.
7. No administrative, monitoring, or unrelated sessions terminated.

### 3.6 Connecting a test worker to an independent database

To run TM-01/TM-02 against an independent test database:

1. Provision a non-production environment with its own `DATABASE_URL` pointing to the test database (never `defaultdb`).
2. Set `APP_ENV` to a non-production value (e.g., `development` or `test`).
3. Start the application process in that environment.
4. Verify identity: `SELECT current_database()` returns the test database name.
5. After the test, stop the worker and confirm the test database is dropped and `defaultdb` is unchanged.

### 3.7 Limitations

- Stopping the application process stops all scheduling and collection, not just writes. This affects test-environment ingestion during the test window.
- `APP_ENV=test` disables some cleanup jobs and changes AI behavior; this may affect realism.
- No evidence exists yet that a non-production deployment with an independent database is available. This is the primary gap.

## 4. Workstream B — Safe Publication Destination

### 4.1 Feasibility of an independent Telegram test destination

Yes, it is feasible to create an independent test destination without touching production:

1. Create a separate Telegram Bot via BotFather (distinct token from production).
2. Create a private Telegram channel and a private admin chat (or group) for test use only.
3. Add the test bot as administrator of the test channel.
4. Configure `TELEGRAM_CHANNEL_ID` and `TELEGRAM_ADMIN_CHAT_ID` in a non-production environment to point to the test destinations.
5. Set `APP_ENV` to non-production and `IMMEDIATE_PUBLISH_DRY_RUN` as needed.

No production channel or bot is involved. No real users are reached.

### 4.2 Required settings and permissions

| Setting | Purpose |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Test bot token (separate from production) |
| `TELEGRAM_CHANNEL_ID` | Test private channel ID |
| `TELEGRAM_ADMIN_CHAT_ID` | Test admin chat ID |
| `APP_ENV` | Non-production (`development` or `test`) |
| `DATABASE_URL` | Test database (not `defaultdb`) |
| `IMMEDIATE_PUBLISH_DRY_RUN` | `true` for dry-run evidence without real sends |

Permissions needed: bot must be admin in the test channel with send-message rights. The test channel must be private (not discoverable).

### 4.3 Test publication isolation (initial practical testing)

Initial practical testing may use only a separate test Bot and a private test channel. Production credentials and destinations must be excluded. Telegraph publishing is out of scope for this initial test. Only Telegram message IDs from the test destination may be recorded.

### 4.4 Recording and matching external publication history

The application records publication state in two places:

1. `DailyReport` table: `status`, `published_at`, `telegram_message_ids`, `content`.
2. `JobLog` table: job name, status, processed count, timestamps.

For TM-05/TM-06, the external publication history must be captured independently:

1. After a test publication, record the Telegram message IDs returned by the API.
2. (Out of scope for initial test: Telegraph index URL and page URLs. Telegraph publishing is not part of the initial practical test.)
3. Store these in a test-scoped log or file (not in production tables).
4. After restore, compare the restored `DailyReport.telegram_message_ids` against the external log.
5. Every published event in the restored Outbox/DailyReport must have a matching external record (IC-2).
6. No duplicate message IDs may appear (IC-3).
7. No event may be missing from the external record (IC-4).

### 4.5 Required test scenarios

For TM-05 and TM-06, the following scenarios must be covered:

1. **Success:** Publish succeeds; external message IDs match restored records.
2. **Retry after failure:** A failed publication is retried; no duplicate message is sent; idempotency via `telegram_message_ids` resume works.
3. **Duplicate prevention:** Re-enabling workers after restore does not re-publish already-published events.
4. **Lost event detection:** An event present before restore but absent after restore is detected as lost.
5. **Dry-run:** Publication is simulated; no real message is sent; evidence is captured in logs.

Each scenario must be measured with separate, quantifiable criteria for duplicate and lost publication.

### 4.6 Duplicate delivery ambiguity (must be documented)

Persisted `telegram_message_ids` supports partial-delivery resume but does not prove exactly-once delivery. A known ambiguous case: Telegram accepts a message but the HTTP response is lost; the client retries and sends a second message with a new ID. In this case `telegram_message_ids` may contain both IDs, or only the second, and duplicate publication cannot be ruled out by the stored list alone. Duplicate prevention remains UNVERIFIED until tested with idempotency evidence.

### 4.7 Required evidence for IC-2, IC-3, IC-4 and TM-05/TM-06

- External publication log (message IDs, timestamps, destination).
- Restored Outbox/DailyReport state (event IDs, statuses, message IDs).
- Comparison report (matched, missing, duplicate).
- Worker stop/restart timestamps.
- Observation period duration and outcome.

### 4.8 Limitations

- Creating a test bot and channel requires manual action outside the repository (BotFather, Telegram client). This is not automated.
- Telegraph test pages would be created on the real Telegraph service; this is a side effect but not a production channel.
- No test bot, channel, or destination has been created. This is a prerequisite gap.

## 5. Workstream C — Prerequisite Matrix

| Test | Prerequisite | Evidence needed | Status | Dependencies | Action needed | Risk / Limitation |
|---|---|---|---|---|---|---|
| TM-01 | Non-production app instance with independent DATABASE_URL | Process list, env identity, DB identity, write counter, pg_stat_activity | MISSING | Non-prod environment | Provision non-prod instance with test DB | Worker identity uncertain blocks test |
| TM-01 | Write counter or audit log | Before/after counter values with timestamps | MISSING | App deployment | Expose or query write counter | Counter alone is insufficient (needs 4 evidence types) |
| TM-02 | TM-01 passed | All TM-01 evidence | MISSING | TM-01 | Execute TM-01 first | Strict dependency |
| TM-02 | pg_terminate_backend available to avnadmin | Session termination test on test DB | UNVERIFIED | Aiven permissions | Verify on non-prod instance | Terminating wrong sessions could disrupt monitoring |
| TM-03 | TM-01 and TM-02 passed | Drain evidence | MISSING | TM-01, TM-02 | Execute TM-01/TM-02 first | RPO cannot be measured without drain |
| TM-03 | Backup tooling and restore-point procedure | Backup timestamps, size, checksum | AVAILABLE | None | Use existing pg_dump | Backup succeeded in P2.22 |
| TM-03 | RPO acceptance threshold | Defined acceptable RPO value | MISSING | Stakeholder decision | Define RPO threshold | No threshold defined yet |
| TM-05 | Independent test publication destination | Bot token, channel ID, admin chat ID | MISSING | Manual Telegram setup | Create test bot and private channel | Side effects on real users if misconfigured |
| TM-05 | External publication log | Message IDs, timestamps, destination | MISSING | Test destination | Record during test publication | Log format not defined |
| TM-06 | TM-04 and TM-05 passed | Outbox preservation + publication log | MISSING | TM-04, TM-05 | Execute TM-04/TM-05 first | Strict dependency |
| TM-06 | Observation period definition | Duration and duplicate detection criteria | MISSING | Test design | Define observation period and criteria | Duplicate/lost criteria must be separate |
| TM-10 | Backup restoration scenarios (b)-(d) | Scenario logs, before/after state | MISSING | Test DB + backups | Execute scenarios on non-prod instance | Time and connection consumption |
| TM-11 | Accessible PITR or WAL replay method | PITR availability on Aiven | UNVERIFIED | Aiven plan/service | Investigate Path B or accept UNVERIFIED | May be unavailable on current plan |

## 6. Items Requiring Separate Approval

The following require explicit user approval before execution:

1. Provisioning a non-production Aiven instance or test database (if a new one is needed).
2. Creating a Telegram test bot and private channel (manual, outside repository).
3. Any operation that could incur cost (new Aiven service, fork, or storage).
4. Execution of TM-01 through TM-12 (separate from this design approval).
5. Any change to `APP_ENV`, `DATABASE_URL`, or publication settings in a deployed environment.

## 7. Minimal Recommendation for Next Practical Phase

To make progress with the least new infrastructure:

1. **First priority:** Obtain or confirm a non-production environment with an independent database. Without this, TM-01 and TM-02 cannot be executed.
2. **Second priority:** Define an acceptable RPO threshold (stakeholder decision, no infrastructure needed).
3. **Third priority:** Create a private Telegram test bot and channel (manual, no cost). This unblocks TM-05 and TM-06.
4. **Fourth priority:** Execute the remaining TM items (TM-01, TM-02, TM-03, TM-05, TM-06, TM-10 scenarios b-d, TM-11) on the non-production instance.

Items that can be addressed with current evidence only (no new infrastructure): RPO threshold definition, observation period definition, duplicate/lost publication criteria. All other items require new infrastructure or approval.

## 8. Limitations and UNVERIFIED Items

- No non-production application instance with an independent database has been confirmed available.
- No test publication destination exists.
- No RPO threshold has been defined.
- No observation period or duplicate/lost publication criteria have been defined.
- PITR/WAL replay availability on Aiven remains UNVERIFIED for Path A.
- Candidate C remains BLOCKED.
- Option C remains RECOMMENDED WITH CONDITIONS.
- No tests were executed in this phase.

## 9. Publication

Only `docs/audits/phase_b1_p2_23_prerequisite_design.md` is committed on branch `review/phase-b1-p2-23-prerequisite-design`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
