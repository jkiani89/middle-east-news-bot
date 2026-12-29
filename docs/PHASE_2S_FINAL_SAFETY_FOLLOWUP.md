# Phase 2S — Final Safety Follow-up

Scope: three changes on a separate branch, on top of PR #45. No merge, no deploy, no
production write, no migration, no Telegram or Telegraph request.

## 1. Branch and commits

| Item | Value |
|---|---|
| Parent SHA | `d3fafb9b811939b9140b9a6d76cd5185272c931d` (verified PR #45 head) |
| Branch | `phase-2s-final-safety-followup` |
| PR #45 | not changed, still open |
| Working tree before the work | clean (0 modified files) |
| Working tree at the end | clean (0 modified files) |

## 2. Files changed

| File | One-line change |
|---|---|
| `scripts/run_once.py` | `--report-date` / `REPORT_REPORT_DATE`, strict parsing, validation, and a direct historical publish path |
| `.github/workflows/cron.yml` | `report_date` input for `workflow_dispatch` and its env mapping |
| `app/reports/telegraph_pagination.py` | `part_content_hash` (rendered-field fingerprint of one part) |
| `app/reports/telegraph_report.py` | content-hash stored per part, fail-closed preflight, `content_mismatch` status |
| `app/scheduler/jobs.py` | the guard is switched on only for a repair of a delivered slot |
| `tests/test_report_date_input.py` | new, 15 tests for the date input |
| `tests/test_telegraph_content_protection.py` | new, 8 tests for the content guard |
| `tests/test_slot_bulletin.py` | 1 new test, 2 assertions that the guard is on only for a repair |
| `docs/PHASE_2S_RELIABILITY_REPORT.md` | corrected PR head, run numbers, migration and repair status |
| `docs/PHASE_2S_FINAL_SAFETY_FOLLOWUP.md` | this report |

## 3. What each change does

### 3.1 Historical report date

- `--report-date YYYY-MM-DD` and `REPORT_REPORT_DATE` name the date of a historical slot.
- Parsing is strict: only `YYYY-MM-DD` is accepted. `20261228`, `2026-13-01`, `2026-2-3`
  and a full timestamp are rejected before any work starts (exit code 2).
- An empty value keeps today's behaviour byte for byte.
- A date without a slot hour is rejected. A date with an hour outside the configured
  briefing slots (8 and 20) is rejected.
- The chosen date travels to `daily_report(slot_hour=..., report_date=...)` and is used for
  the window, the claim and the stored row.
- `force_daily_report` is never needed and never switched on by the date. The normal
  scheduled decision (`should_run_daily_report`) is skipped for an explicit date, because
  its window check answers for today.
- The daily card is never sent on an explicit-date run, even with `force_daily_card=true`.
- Recovery (`run_scheduled_briefings`) never runs on an explicit-date run.
- `dry_run` keeps its meaning on this path: nothing is sent.

### 3.2 Content protection for a repair

- Every published part now stores `content_hash`: a SHA-1 over the rendered fields of its
  items (identity, headline, summary, source, URL, countries, actors, timestamps).
  `layout_hash` answers "same items"; `content_hash` answers "same page text".
- Every topic is planned before the first write, so a conflict in the last topic is found
  while nothing has been published.
- With `protect_published_content=True`, the run compares every expected part with the
  stored hash. Any conflict stops the whole run before the first `create_page` or
  `edit_page` call, stores status `content_mismatch`, and records the topic key, topic name,
  part number and reason in `error_message`. No secrets, URLs or item text are recorded.
- An online page without a stored hash is a conflict too ("manual review needed"). Historic
  pages written before this change are therefore never rewritten automatically.
- A topic with no page yet is created normally: creating it changes nothing a reader
  already saw.
- The guard is switched on only when the slot was already delivered and is being repaired
  (`repairing_published_slot`). A normal publication and a same-day retry keep editing
  their own pages, so a partial slot can still be completed.
- Phase 2S logic is untouched: the repair claim with `allow_published=True`, the 15-minute
  claim timeout, "notification already sent" deduplication, full `message_ids`
  preservation, the safe restore after a failed repair, `telegraph_partial` detection, and
  the difference between "read failed" and "row missing".

## 4. New tests

`tests/test_report_date_input.py` (15):

- valid date, leading/trailing spaces, invalid date forms, empty input
- date without a slot, date with an unknown slot, accepted slots 8 and 20
- the date reaches `daily_report` with its slot
- no daily card on a historical run, even with `force_daily_card=True` and
  `scheduled_briefings=True`
- dry run stays dry
- without a date the scheduler decision and the card check still run
- CLI flag, environment variable, invalid date stops before the pipeline, empty date keeps
  the scheduler path, date without slot stops before the pipeline

`tests/test_telegraph_content_protection.py` (8):

- equal hashes: the repair proceeds and rewrites only the index
- one different hash: zero create and zero edit calls, status `content_mismatch`
- online page without a hash: fail closed, reason names manual review
- new topic without a page: created normally, its hash stored
- last topic conflicts: found before the first write
- one conflicting page blocks the repair of the missing one
- without the flag, same-day editing in place still works
- the conflict record names the topic and part, and carries no item text

`tests/test_slot_bulletin.py`: the guard is `True` on a published-slot repair and `False`
on a fresh publication.

## 5. Test results (raw)

Local server: the disposable `pgserver` binary shipped with the virtual environment,
**PostgreSQL 16.2**, loopback only, database `newsbot_test`. CI uses the service container
`postgres:18-alpine`. No test used production PostgreSQL 18.7.

```
tests/test_report_date_input.py + tests/test_telegraph_content_protection.py
23 passed, 1 warning in 6.82s

tests/test_slot_bulletin.py
29 passed, 1 warning in 6.34s

python -m pytest -v            # whole project, local PostgreSQL 16.2
================= 1560 passed, 18 warnings in 82.37s (0:01:22) =================

python -m pytest -q --cov=app --cov-report=term-missing
TOTAL                                   8794   1156    87%
1560 passed, 18 warnings in 135.39s (0:02:15)
```

Counts: **1560 passed, 0 failed, 0 skipped**. Two test files did not exist before this
branch; no existing test was removed, skipped or weakened.

PostgreSQL-backed files (all passed): `test_bulletin_slots_pg.py` (4),
`test_daily_report_blocked_events_pg.py` (3), `test_pipeline_detector_exception_pg.py` (2).

## 6. Lint

```
ruff check app scripts tests
All checks passed!
```

## 7. No real message was sent

- No test reaches the network: the Telegraph client is a local fake that records calls, and
  the Telegram publisher is mocked or in dry-run mode.
- No `create_page`, `edit_page`, `sendMessage`, `sendPhoto` or Telegraph token exchange ran
  against a real service.
- No secret or DSN value is printed in this report or in the test output.

## 8. No write access to production

- No production `DATABASE_URL` was used. Every database test ran against the local
  disposable server.
- No migration was executed anywhere; `alembic` checks are part of the local test suite.
- No workflow was dispatched, no environment variable was changed, no secret was read.
- The only GitHub calls were read-only reads of PR #45, the branch, and workflow runs.

## 9. Remaining limits

1. The 2026-12-28 20:00 slot is still half-published. Nothing was repaired.
2. The repair logic is not in production: `main` is `bd4d5e9`, which has none of the Phase
   2S commits. Merge of PR #45 would put it there on the next scheduled run.
3. The first protected repair will stop with `content_mismatch` on pages written before
   content hashes existed. Someone must review those pages by hand first; this is the
   intended fail-closed behaviour, not a bug.
4. Seed data for the historical slot is not verified here: whether the stored articles
   still rebuild the same 141 items can only be checked read-only in production.
5. The date input also collects articles and runs maintenance in that run, because it uses
   the same pipeline. A repair run therefore costs a normal batch run; no extra cost was
   added.
6. Aiven connection instability is unchanged; the read-failure propagation from round 3
   makes it visible as a failed job instead of a silent skip.

## 10. Branch and commit status

- Branch pushed; no pull request opened for it.
- PR #45 unchanged, still open and mergeable.
- No merge, deploy, migration or historical repair was performed.
