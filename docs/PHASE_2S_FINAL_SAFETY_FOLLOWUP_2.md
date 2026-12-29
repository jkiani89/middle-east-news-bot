# Phase 2S — Final Safety Corrections (Round 2)

Scope: a separate branch on top of `84f4e15`. Three items: a repair path that is separate
from the batch workflow, an honest content guarantee based on the live page, and a
traceable CI run. No merge, no deploy, no production write, no migration, no real Telegram
or Telegraph request.

## 1. Branch

| Item | Value |
|---|---|
| Base SHA | `84f4e15c420b143f1a4d869ead03b7a6e4048f7d` |
| Branch | `phase-2s-final-safety-followup-2` |
| Working tree before the work | clean (0 modified files) |
| PR #45 | not changed |
| Previous follow-up branch | not changed |

## 2. Files changed

| File | Change |
|---|---|
| `.github/workflows/telegraph-historical-repair.yml` | new manual-only workflow: three inputs, no schedule, no migration, no backup, no ingestion |
| `scripts/repair_historical_telegraph.py` | new small repair entry point with strict validation and fail-closed checks |
| `app/reports/telegraph_report.py` | one render helper for every path, stored `content_hash`, live-page comparison, layout nodes excluded from the comparison |
| `tests/test_historical_repair_path.py` | new, 18 tests for the repair path and workflow |
| `tests/test_telegraph_content_protection.py` | 3 new tests for live-page differences and unreadable pages; the fake client now serves page bodies |
| `docs/PHASE_2S_FINAL_SAFETY_FOLLOWUP_2.md` | this report |

## 3. The separate repair path

### 3.1 Workflow

`.github/workflows/telegraph-historical-repair.yml`

- Trigger: `workflow_dispatch` only. No `schedule`, no `push`, no `pull_request`.
- Inputs: `report_date` (required, string), `slot_hour` (choice `8`/`20`), `dry_run`
  (boolean, default `true`).
- Concurrency group `telegraph-historical-repair`: one repair at a time.
- Permissions: `contents: read` only.
- Steps: checkout, Python 3.12, `pip install -r requirements.txt`, then one of two run
  steps: dry run or live run. Nothing else.
- Environment: `DATABASE_URL`, the four `TELEGRAPH_*` values and `TIMEZONE`. No Gemini key,
  no Telegram token, no backup or rclone credentials.

Proof that the batch workflow's pre-steps are absent:

- The batch workflow runs `scripts/resolve_backup_storage.sh`, then
  `scripts/migrate_with_backup.sh`, then `python scripts/run_once.py` (`cron.yml`
  lines 166-179).
- The repair workflow contains none of those strings, and a test asserts it
  (`test_the_repair_workflow_is_manual_only_and_runs_no_migration_or_backup`).

### 3.2 Script

`scripts/repair_historical_telegraph.py`

Order of operations:

1. Strict input check, before any connection: `YYYY-MM-DD` only; `slot_hour` required and
   one of the configured slots (8, 20). A bad value exits with code 2.
2. Read the slot row. Missing row, or a slot that is not `published`, exits with code 3.
   A repair never publishes a slot that was never delivered.
3. Read the Telegram record. `telegram_status` must be exactly `sent` and the slot must
   hold a non-empty `message_ids` list; otherwise exit code 4. This is the proof that no
   second notification can be produced by this path.
4. A slot whose Telegraph status is already `telegraph_completed` exits with code 0 and
   does nothing.
5. Live run only: claim the slot with `claim_slot(..., allow_published=True)`. Anything
   other than `claimed` exits with code 7.
6. Publish with `force=False`, `persist=not dry_run`, `protect_published_content=True`.
7. Completed: record the Telegraph status and rewrite the slot as `published` with the
   **full** original `message_ids`. Content mismatch: restore the slot unchanged and exit
   with code 5. Anything else: restore the slot and exit with code 6.

The script never imports or calls `publish_report`, `publish_admin_report`,
`collect_and_process`, `run_once`, `daily_card`, `run_scheduled_briefings`,
`migrate_with_backup`. A test asserts this by reading the source.

A dry run writes nothing: no claim, no `mark_slot_*`, `persist=False`, and no commit of the
status the publication step sets in memory.

## 4. Content guarantee: what is and is not proven

Three different things are now kept apart:

| Signal | What it covers | What it cannot cover |
|---|---|---|
| `layout_hash` | which news items, in which order, on which page | any text change |
| `content_hash` | the rendered database fields of every item (headline, summary, source, URL, countries, actors, timestamps) | a page edited outside this system |
| live page comparison | the actual body returned by `getPage` for every page online | a page whose body cannot be read |

A repair with `protect_published_content=True` now runs, for **every** topic and part,
before the first `create_page` or `edit_page`:

1. the stored `content_hash` must exist and must equal the hash of the rebuild;
2. the live page body must be readable and its digest must equal the digest of the body
   this run would write.

Comparison detail: navigation nodes are excluded on both sides. A node whose link points
to one of this report's own page URLs is dropped before hashing, because navigation depends
on which page URLs existed when the page was written, and that is layout, not content.
News-source links stay in the comparison.

Consequences that must not be overstated:

- A page body that cannot be read, has no comparable content, or has no stored hash stops
  the repair. The run reports `content_mismatch` and writes nothing.
- The comparison proves "the live page matches what this run would write", given the data
  in the database. It does not prove the database itself still holds the original 141
  items of 2026-12-28; only a read-only production check can show that.
- Pages published before this change carry no `content_hash`, so the first protected
  repair of the 2026-12-28 slot will stop with `content_mismatch` and needs a manual
  review. This is intended: no automatic rewrite of unproven historical pages.

## 5. Tests and checks

Local server: disposable `pgserver` binary, **PostgreSQL 16.2**, loopback only, database
`newsbot_test`, stopped after the run. CI uses the service container `postgres:18-alpine`.
No test ran against production PostgreSQL 18.7.

```
tests/test_historical_repair_path.py
18 passed

tests/test_telegraph_content_protection.py
11 passed

focused set (telegraph report, multipart, slot, phase2s, date input, protection, repair)
142 passed, 2 warnings in 10.59s

python -m pytest -v            # whole project, local PostgreSQL 16.2
================= 1581 passed, 18 warnings in 97.78s (0:01:37) =================

python -m pytest -q --cov=app --cov-report=term-missing
TOTAL                                   8863   1166    87%
1581 passed, 18 warnings in 127.52s

ruff check app scripts tests
All checks passed!
```

Counts: **1581 passed, 0 failed, 0 skipped**. No existing test was removed, skipped or
weakened. New tests: 18 for the repair path, 3 for live-page protection.

The required cases are covered: invalid date, date without a slot, invalid slot, dry run
with no write, no migration or backup call, no ingestion or AI call, no Telegram resend,
ambiguous Telegram state, missing slot record, missing stored hash, live difference in the
first topic, live difference in the last topic, unreadable live page, and no write before
the preflight completes.

## 6. CI (GitHub, traceable)

| Field | Value |
|---|---|
| Workflow | `ci.yml` (manual `workflow_dispatch` on the branch) |
| Run ID | `52547932499` |
| Event | `workflow_dispatch` |
| Branch | `phase-2s-final-safety-followup-2` |
| Head SHA | `8675490` (`8675490` is the code and test commit of this branch) |
| Conclusion | `success` |

Jobs:

| Job | Result |
|---|---|
| Lint (ruff) (3.12) | success |
| Lint (ruff) (3.15) | success |
| Test (pytest) (3.12) | success |
| Test (pytest) (3.15) | success |
| Docs (constants drift) | success |

The CI test jobs run against the service container `postgres:18-alpine`. That is the only
place these tests met PostgreSQL 18.x; the local run above is 16.2.

A documentation-only commit follows this run. Its own `workflow_dispatch` run on the final
head is reported with the delivery message, because a report cannot contain the ID of the
run that checks the report itself.

## 7. No real message and no production access

- Every test uses a local fake Telegraph client and mocked Telegram code; no
  `createPage`, `editPage` or `sendMessage` reached a real service.
- No production `DATABASE_URL` was used. All database work ran on the local disposable
  server.
- No migration and no backup ran anywhere.
- The only GitHub calls were reads of the repository, plus the CI dispatch above.
- No secret value appears in this report or in any commit.

## 8. Open items (BLOCKED or still open)

1. The 2026-12-28 20:00 slot is still half-published. Nothing was repaired.
2. Production has no repair logic: `main` is `bd4d5e9`, which has none of the Phase 2S
   commits. PR #45 remains open and unmerged.
3. The first protected repair will stop on `content_mismatch` for pages written before
   `content_hash` existed. A human must review those pages first.
4. Whether the stored data still rebuilds the original 141 items is not verified here; that
   needs a read-only production query.
5. Aiven connection instability is unchanged.
6. The repair workflow is manual only and was not dispatched. Its first real use needs
   owner approval.

## 9. Confirmation

No merge, no deploy, no migration, no production write, no production SQL, no real Telegram
or Telegraph message and no Publication Gate change were made. PR #45 and the earlier
branches are unchanged.
