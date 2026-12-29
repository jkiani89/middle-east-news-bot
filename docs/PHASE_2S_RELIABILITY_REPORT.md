# Phase 2S — Critical Reliability Investigation & Remediation

Status: **proposal for owner review (review round 3)**. No deployment, no merge, no
production write, no production migration, no publication-gate change, no
Telegram/Telegraph test message.

Review round 2 answered the owner's three open items: a claim before a repair, no duplicate
admin report, and wider tests for the migration gate and the database failure path. Review
round 3 fixed two more things: a failed read of the stored Telegraph state no longer looks
like a complete report, and the CI trigger list now names the manual run.

**Final safety follow-up (branch `phase-2s-final-safety-followup`)** adds three things on
top of PR #45: a historical `report_date` input, a content-hash guard that stops a repair
before it rewrites an online page, and this report's corrections. Its own evidence is in
`docs/PHASE_2S_FINAL_SAFETY_FOLLOWUP.md`. The test counts below are the latest verified
run on that branch: **1560 passed, 0 skipped, 0 failed** against a disposable local
PostgreSQL 16.2 server. Earlier runs (1511 without PostgreSQL, 1536 on the round-3 head)
are history, kept only where the text says so. The 2026-12-28 20:00 Telegraph slot is
still half-published: the historical repair has **not** been run.

## 1. Verified baseline

| Item | Value |
|---|---|
| `main` SHA | `bd4d5e9468f47ac4f79df14d358b24df6d58c6a0` (`2026-12-25T12:30:58Z`) |
| Working branch at the start | `freebuff/d89c05101413d32b0786bc4d` |
| HEAD at the start | `bd4d5e9` (same as `main`) |
| Delivery branch | `phase-2s-reliability-remediation` |
| Code commit of this phase (round 1) | `54e6565227281add7395b992f8013009f8da329d` |
| Code commit of this phase (round 2) | `9a7968f098c75f802f3f41175007356a3588c54a` |
| **Verified PR #45 head** (from the GitHub API) | `d3fafb9b811939b9140b9a6d76cd5185272c931d` |
| Follow-up branch (this report's branch) | `phase-2s-final-safety-followup`, parent `d3fafb9` |
| History — earlier heads | `521c4eb` (report update), `b90d5da` (round-3 fix), superseded by `d3fafb9` |
| Open PR #44 | head `585219ab`, base `67bb9658` (`main`) — not changed by this phase |
| Open PR #43 | head `d1c9f475`, base `67bb9658` — not changed by this phase |
| Open PR #42 | head `a12968fb`, base `67bb9658` — not changed by this phase |

No open PR touches the five files changed here, so there is no textual conflict. PR #42
changes the JSONB-nulling SQL of `cleanup_heavy_columns`; this phase does not change that
statement. PR #44 adds a migration ledger; this phase changes no migration file.

Relevant workflows: `.github/workflows/cron.yml` (Scheduled Batch Runner),
`.github/workflows/ci.yml`, `.github/workflows/backup.yml`,
`.github/workflows/keepalive.yml`.

## 2. Issue A — partial Telegraph publication was finalized

### Evidence

Run [52358620518](https://github.com/jkiani89/middle-east-news-bot/actions/runs/52358620518)
(2026-12-28, log clock 18:38–18:40):

```
[INFO] app.reports.daily_report: Briefing 20:00 for 2026-12-28 generated: 317 events in 9 section(s).
[INFO] app.reports.telegraph_report: Telegraph report 20:00 for 2026-12-28: telegraph_partial
       (7 created, 0 updated, 0 reused, 0 recovered, 3 failure(s), 128/141 item(s) published on 9 page(s), max 59988 bytes).
[INFO] app.scheduler.jobs: Briefing 20:00 for 2026-12-28: 341 event(s) in 9 section(s),
       telegraph=telegraph_partial, telegram=sent.
```

Every later run of that slot reported it as delivered:

- [52369132095](https://github.com/jkiani89/middle-east-news-bot/actions/runs/52369132095) 19:34 — `Briefing 20:00 for 2026-12-28 was already delivered; skipping.`
- [52379536748](https://github.com/jkiani89/middle-east-news-bot/actions/runs/52379536748) 20:35 — same line.
- [52389689292](https://github.com/jkiani89/middle-east-news-bot/actions/runs/52389689292) 21:36 — same line.
- [52491628549](https://github.com/jkiani89/middle-east-news-bot/actions/runs/52491628549) 2026-12-29 09:35 — the 08:00 slot went the same way.

The code path:

- `app/scheduler/jobs.py` (`publish_slot_briefing`): after the Telegram send,
  `if telegram_status == TELEGRAM_SENT: ... await mark_slot_published(...)`. The Telegraph
  status is never consulted.
- `app/reports/telegraph_report.py`: `notification_ready()` accepts `telegraph_partial`
  (`_TELEGRAPH_FINAL_STATES`), so a partial report is notified as if it were whole.
- The next run's only gate is `state.get("status") == SLOT_PUBLISHED`, so the slot is
  never re-entered and the missing pages are never repaired.

### Root cause — confirmed

A successful Telegram notification is treated as proof that the whole slot was published.
The two channels are stored independently (`TelegraphReport.status`,
`TelegraphReport.telegram_status`) but the slot state collapses them into one.

### Minimal patch

- `app/scheduler/jobs.py`: a slot is marked `published` only when the notification was
  sent **and** Telegraph is `telegraph_completed` (or `telegraph_disabled`, the operator
  switch). A partial report records `telegram_status=sent`, releases the claim, and logs
  `published/planned` counts.
- The repair run reads `TelegraphReport.telegram_status`; when it is `sent` no second
  notification is posted, the original `message_ids` are kept, and the admin report is not
  sent again.
- A slot already recorded `published` while its Telegraph row is `telegraph_partial` is
  resumed instead of skipped, and **claimed** first: `claim_slot(allow_published=True)`
  reopens a delivered slot only for a repair, under the same 15-minute timeout. Two
  repairs of one slot therefore cannot run at the same time. If the repair fails, the
  slot is put back to `published` with its original ids, never left `in_flight`.
- No new table, column, outbox or state model.

### Required-behaviour check

| Requirement | Where it is met |
|---|---|
| channels independent | `_TELEGRAPH_DELIVERY_COMPLETE` gate + `record_telegram_status` |
| partial stays recoverable | claim released, slot `pending` |
| successful pages not duplicated | existing identity/`layout_hash` recovery, unchanged |
| ambiguous pages not blindly republished | `_recover_pending_page` + `AmbiguousOrphanError`, unchanged |
| retries keep idempotency | same per-page commit/reuse path |
| notification success cannot block recovery | new gate and stored-send check |
| complete slot protected | `published` + completed still returns `skipped: published` |
| no parallel repair | `claim_slot(allow_published=True)` + timeout; a second repair returns `in_flight` |
| no duplicate admin report | admin send is skipped when the notification was already sent |

### Round-3 review: a read failure is not a missing record

`_stored_telegraph_row` used to catch every read error and return `None`. Both call sites
read `None` as "no record", and the published-slot guard turned that into "already
delivered, skip". A database error therefore removed the broken slot from the repair path
at the moment the repair was most needed. The helper now propagates the error. `None` again
means only one thing: no row exists, and that keeps the old skip. The job wrapper already
catches exceptions and records `failed` in `JobLog`, so the error is visible, not lost.
Two tests cover both cases: `test_a_read_failure_never_treats_a_published_slot_as_complete`
and `test_a_missing_row_still_skips_a_published_slot`.

## 3. Issue B — PostgreSQL transaction/session reliability

### Evidence

Run [52337352351](https://github.com/jkiani89/middle-east-news-bot/actions/runs/52337352351)
(2026-12-28 16:30, `PendingRollbackError`):

```
16:34:19  Timeout (0:03:00)!            (faulthandler; coroutine parked in is_duplicate_article -> asyncpg prepared_stmt.fetch)
16:36:02  Timeout (0:03:00)!
16:38:02  Timeout (0:03:00)!
16:39:51  [WARNING] app.processors.event_matcher: Failed to batch-fetch candidate summaries:
16:39:57  [ERROR] run_once: Error during news collection and processing:
          Can't reconnect until invalid transaction is rolled back.
          ... run_once.py:303 collect_and_process -> pipeline.py:1760 -> pipeline.py:1534
              matcher.match_or_create_event -> event_matcher.py:464 hist_events = ...
          sqlalchemy.exc.PendingRollbackError
```

Run [52257192314](https://github.com/jkiani89/middle-east-news-bot/actions/runs/52257192314)
(2026-12-28 08:30) shows the same shape from the connecting side: a `CancelledError` became
a `TimeoutError` while asyncpg was creating the TLS connection, then the same
`PendingRollbackError` chain, and the admin alert hit the same connect timeout.

`cleanup_heavy_columns` did time out repeatedly in these logs, but it runs in step 4/4 with
its own `SessionLocal`, after the batch has committed, so it is not the cause of the
processing failure.

### Earliest identifiable database exception

The swallowed error inside `_fetch_candidate_summaries`
(`app/processors/event_matcher.py`): `except Exception: logger.warning("Failed to
batch-fetch candidate summaries: %s", exc)` — with an empty message, which is why the log
line is blank. After that the session was reused and raised `PendingRollbackError`.

### Determination

| Question | Answer from the evidence |
|---|---|
| failed transaction reused without rollback? | **Yes** — confirmed |
| sessions shared across concurrent tasks? | No — one serial session; only network work is concurrent |
| timeout/cancellation leaves a session unusable? | **Yes** — the connect timeout leaves the transaction invalid; the code reused it |
| cleanup interferes with the primary transaction? | No — separate session, after the commit |
| connection instability / transaction misuse / locks? | Connection instability is the trigger (asyncpg connect and statement timeouts to Aiven); transaction misuse is what turned it into a batch-ending error. No lock-timeout or deadlock message appears |

### Minimal patch

- `app/processors/event_matcher.py`: the helper no longer swallows database errors; it
  logs `type(exc).__name__` + `repr(exc)` + traceback and re-raises, so a failed
  transaction is never used again.
- `app/processors/pipeline.py` (`collect_and_process`): the failure path rolls back, then
  writes the failed `JobLog` best-effort. If the session is unusable, the original error
  is still the one raised; the error text now carries the exception class, so an empty
  `CancelledError` is no longer logged as an empty message.
- `scripts/run_once.py`: both maintenance steps are isolated, so a cleanup failure or
  timeout cannot fail an otherwise successful run.
- Connection-pool settings are untouched: `pool_size=3`, `max_overflow=2`,
  `pool_recycle=300`, `pool_pre_ping=True`. No new connection is opened by this patch.

## 4. Issue C — Alembic diagnostic failure

### Evidence

Run [52348075685](https://github.com/jkiani89/middle-east-news-bot/actions/runs/52348075685)
(2026-12-28 17:30): the only line is

```
##[error]alembic current failed; cannot determine the schema revision.
```

`scripts/migrate_with_backup.sh` line 39 ran `alembic current 2>/dev/null`, so the reason
and the exit code were discarded.

### Root cause — confirmed

The gate discarded Alembic's stderr and kept only a generic message; the real exit code
was replaced by the gate's own `exit 1`.

### Minimal patch

- `run_alembic()` keeps stdout, stderr and the real exit code apart.
- The raw stderr is classified as `kind=connection`, `kind=migration-graph` or
  `kind=unknown`; the operator message carries the subcommand, the exit code and the kind.
- The printed stderr is sanitized first: any `postgresql://…`/`postgres://…`/`psycopg://…`
  URL becomes `<redacted-dsn>`, and `password=`/`passwd=`/`pwd=` values become
  `<redacted>`.
- The gate still exits non-zero with Alembic's own code, never takes a backup and never
  runs `alembic upgrade head` when revision detection fails. No migration file changed.

## 5. Files changed

| File | One-line change |
|---|---|
| `app/reports/daily_report.py` | `claim_slot(allow_published=…)` reopens a delivered slot for one repair under the existing timeout |
| `app/scheduler/jobs.py` | publish only on notification **and** complete Telegraph; claim the repair; skip a duplicate notification and admin report; resume a published-but-partial slot |
| `app/processors/event_matcher.py` | stop swallowing database errors in `_fetch_candidate_summaries` |
| `app/processors/pipeline.py` | roll back before reuse and never mask the original batch error |
| `scripts/run_once.py` | isolate maintenance failures from the batch outcome |
| `scripts/migrate_with_backup.sh` | keep, classify and sanitize Alembic stderr; keep its exit code |
| `tests/test_slot_bulletin.py` | partial/retry/published-partial/complete-protection tests |
| `tests/test_phase2s_reliability.py` (new) | failed-transaction, rollback, masking and cleanup-session tests |
| `tests/test_migration_backup_gate.py` | stderr, classification, redaction, exit-code tests |
| `tests/test_event_matcher.py` | one existing test updated to the new contract (see §8) |

## 6. Test commands and results (raw counts)

```bash
python -m pytest tests/test_slot_bulletin.py tests/test_phase2s_reliability.py \
                 tests/test_migration_backup_gate.py -q
# 54 passed, 1 warning in 13.68s

python -m pytest -q tests/test_pipeline.py tests/test_pipeline_integration.py \
    tests/test_pipeline_resilience.py tests/test_event_matcher.py \
    tests/test_telegraph_report.py tests/test_telegraph_multipart.py \
    tests/test_bulletin_integrity.py tests/test_scheduler_contracts.py \
    tests/test_bulletin_slots_pg.py
# 188 passed, 9 warnings in 16.09s

python -m pytest -q            # foreground run, follow-up branch, local PostgreSQL 16.2
# 1560 passed, 0 skipped, 0 failed in 82.37s

python -m pytest -q --cov=app --cov-report=term-missing
# TOTAL 8794 statements, 1156 missed, 87%
# app/processors/event_matcher.py  290  14  95%
# app/processors/pipeline.py       697  52  93%
# app/reports/daily_report.py      681  96  86%
# app/scheduler/jobs.py            430 117  73%
# 1560 passed, 0 skipped in 135.39s

ruff check app scripts tests
# All checks passed!

ruff check app/scheduler/jobs.py app/reports/daily_report.py \
           app/processors/event_matcher.py app/processors/pipeline.py \
           scripts/run_once.py tests/test_phase2s_reliability.py \
           tests/test_slot_bulletin.py tests/test_migration_backup_gate.py \
           tests/test_event_matcher.py
# All checks passed!

bash -n scripts/migrate_with_backup.sh
# no output (syntax OK)
```

### The earlier `test_sigint_exits_non_zero_and_cleans_up` failure — cause found

Round 1 reported it as an order-dependent flake. That was wrong. The real cause is how the
suite was started: a shell background job (`nohup … &`) starts the process with SIGINT
ignored, the drill's `bash` inherits SIG_IGN, and bash cannot trap a signal that was
ignored at entry. The probe showed `SigIgn: 0000000000000007` on the drill shell. Started
in the foreground, the same full suite is green (1511 passed then, 1534 after the
PostgreSQL run). No test was changed; the
temporary 8-second sleep experiment was reverted.

PostgreSQL state: **executed on a disposable local server**.

```bash
# PostgreSQL 16.2, loopback only, database newsbot_test, user newsbot
$ postgres -D /tmp/pg2s -p 5432 -h 127.0.0.1
$ python -m pytest -q -rs
# 1536 passed, 0 skipped, 0 failed in 80.21s

$ python -m pytest tests/test_bulletin_slots_pg.py -v
# test_concurrent_slot_claim PASSED
# test_published_slot_cannot_be_claimed_again PASSED
# test_unique_constraint_protects_the_slot PASSED
# test_published_slot_reopens_only_with_the_repair_override PASSED
# 4 passed

$ python -m pytest tests/test_daily_report_blocked_events_pg.py \
                     tests/test_pipeline_detector_exception_pg.py \
                     tests/test_postgres_adapter.py -q
# (together with the slot file) 27 passed
```

The four PostgreSQL files run against real SQL and real asyncpg. The 22 tests that were
skipped in round 1 now run. The new test
`test_published_slot_reopens_only_with_the_repair_override` proves the repair claim on real
SQL: a published slot refuses a normal claim, accepts `allow_published=True` when the
previous claim is stale, keeps `message_ids = [7, 8]`, and refuses a second repair while
the claim is live. The local server was loopback-only and is stopped; no production
database was contacted.

### Test server vs production server

| | Version | How it is used |
|---|---|---|
| Local test server (this phase) | PostgreSQL 16.2 | Disposable, loopback only, stopped after the run |
| Production server | PostgreSQL 18.7 (owner-confirmed; repo docs record 18.6) | Aiven, read-only in this phase |
| CI service container | `postgres:18-alpine` | Runs on `main` pushes, pull requests, or manual dispatch |

The versions are not identical, and that gap is real. The SQL this phase touches is
portable between majorship 16 and 18: one `UPDATE … RETURNING` with a boolean cast, JSONB
arrays, and `interval` arithmetic. The version-sensitive risk in this project is the dump
and restore tooling (`pg_dump`/`pg_restore` must match the server major), and the workflows
already use `postgres:18-alpine` for that. No production-only SQL feature is used here. The
CI service is the authoritative 18.x check and will run when a pull request is opened; it
does not run for a push to a feature branch. Its other trigger is a manual run
(`workflow_dispatch`), so a maintainer can also start it by hand.

## 7. Resource and cost impact

- No new package, service, database or connection.
- Pool limits unchanged (3 + 2 overflow, recycle 300 s).
- One extra small read per publication decision (`get_report_row`, already indexed by the
  unique `(report_date, slot_hour)` constraint).
- No extra Telegraph or Telegram call: the repair run is the call that already ran; it no
  longer posts a second notification.
- Free Aiven tier only; nothing paid was added.

## 8. Remaining risks and open items

1. **R-09 approval is limited to one test change.** The owner approved one change on
   2026-12-29: the `tests/test_event_matcher.py` contract change. A temporary change to the
   restore-drill helper was made and then reverted, because it was not needed; it was never
   an owner-approved test change and is not counted here. No other existing test was
   changed, skipped or removed; the round-3 tests are additions only.
2. **The 2026-12-28 20:00 slot is still half-published in production.** The patch stops
   recurrence and can self-heal any slot that is retried, but the scheduler only looks at
   due/recent slots. Repairing that specific historical slot needs one manual run
   (`--slot-hour 20` for 2026-12-28) after owner approval. No production write was made.
3. **A failed admin delivery is not retried.** The admin report is skipped on a repair
   because it went out with the first notification. If that first admin send failed, the
   repair does not retry it. This matches the existing rule that an admin failure never
   affects the public channel; a retry would need its own stored state.
4. **A repair holds a 15-minute claim.** If a repair process dies mid-way, the slot stays
   `in_flight` until the claim times out, exactly like a normal delivery run. The next run
   after that resumes it.
5. **Connection instability itself is not fixed.** The patch makes a database failure
   clean and diagnosable, but Aiven connect/statement timeouts can still interrupt a run.
   The next hourly run retries; commits are per article, so finished work is kept.
6. **The notification is not repeated after a repair.** The Telegram message links the
   index page, which serves the repaired parts, so a second message adds no information.
7. **`cleanup_heavy_columns` still exceeds 60 s on a large backlog.** Its timeout is now
   explicitly isolated. Making it finish faster (smaller batches, resume marker) is a
   separate change.

## 9. Status per issue

| Issue | Status |
|---|---|
| A — partial publication finalized | **Resolved in code** (tests pass; not deployed, not verified against production) |
| B — failed transaction reused | **Partially resolved**: the session is no longer reused and the cause is no longer hidden; the underlying Aiven connection instability remains |
| C — Alembic diagnostics | **Resolved in code**: stderr, class and exit code are kept, DSNs are redacted, behaviour still fails closed |

## 10. Verification still needed (owner approval)

1. ~~PostgreSQL-backed run of the new tests~~ — done on a disposable local PostgreSQL
   16.2 (1560 passed, 0 skipped). CI runs the same tests against `postgres:18-alpine`.
   No test ran against production PostgreSQL 18.7.
2. One manual repair run for the 2026-12-28 20:00 slot, in a controlled window. **Not
   done.** The repair logic is not in production yet: `main` is `bd4d5e9`, which has none
   of the Phase 2S commits.
3. A live check that the migration gate prints `kind=…` on the next real failure.
4. Migrations: every migration check here is a **local test** (`test_migration_backup_gate.py`
   against the disposable test database). No migration ran on production.
5. The first protected repair of a historical slot will fail closed with
   `content_mismatch` on pages written before content hashes existed. Those pages need one
   manual review before any automatic repair can touch them.

## 11. Resulting HEAD

Verified through the GitHub API on 2026-12-29:

| Item | Value |
|---|---|
| PR #45 | open, mergeable, base `main` |
| PR #45 head | `d3fafb9b811939b9140b9a6d76cd5185272c931d` |
| CI run for that head | `52532953910`, event `pull_request`, conclusion `success` |
| Earlier CI run | `52530189711`, event `pull_request`, head `b793dff`, `success` (history) |

The three compatibility checks and both test jobs passed in `52532953910` (ruff 3.12 and
3.15, pytest 3.12 and 3.15 on the CI service container `postgres:18-alpine`, docs check).

History, not current state: `521c4eb` was the head when the report was first reconciled,
`b90d5da` was the read-failure fix, and `d3fafb9` corrected the review round and the R-09
scope. Pushes to a feature branch start no CI run; only pull requests do.

The follow-up work in this report's text lives on `phase-2s-final-safety-followup`, whose
parent is `d3fafb9`. No pull request was opened for it, so it has no CI run. PR #45 itself
was not changed. Nothing was merged or deployed.
