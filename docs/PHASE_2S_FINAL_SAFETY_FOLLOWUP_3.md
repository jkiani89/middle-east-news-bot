# Phase 2S — Final Safety Corrections (Round 3)

Three narrow safety fixes on a new branch. No merge, no deploy, no production write, no
migration, no backup, no real Telegram or Telegraph request, and no repair run.

## 1. Branch

| Item | Value |
|---|---|
| Parent SHA | `1f3b2f0ecac7b93d2fe5a22b47e8ba8c2082b6c8` |
| Branch | `phase-2s-final-safety-followup-3` |
| Working tree before the work | clean (0 modified files) |
| PR #45 | not changed |
| Earlier branches | not changed |
| `2026-12-28 20:00` slot | untouched |

Commits: the code and test commit, then this documentation commit.

## 2. Files changed

| File | Change |
|---|---|
| `app/reports/telegraph_report.py` | read-only calls load the stored row; the preflight verifies the live index page; an empty record is a conflict |
| `scripts/repair_historical_telegraph.py` | Telegraph settings are checked before the claim; new exit code 8 |
| `tests/test_telegraph_content_protection.py` | 7 new tests: dry run on the real row, empty record, index edited/unreadable/missing, last-topic conflict |
| `tests/test_historical_repair_path.py` | 3 new tests for disabled Telegraph, missing token and dry run without a token |
| `tests/test_telegraph_token_guard.py` | session fake changed because `persist=False` now reads the stored row (see 3.1) |
| `docs/PHASE_2S_FINAL_SAFETY_FOLLOWUP_3.md` | this report |

## 3. The three fixes

### 3.1 Dry run reads the real historical row

Before, `persist=False` made the publication build a fresh empty row, so a dry run could
not see the stored `topic_pages`, page paths or `content_hash` values, and its checks were
worth nothing.

Now a read-only call loads the stored row with `get_report_row`. If no row exists it falls
back to a fresh row, but the repair script stops earlier in that case (exit code 3), so a
synthetic record is never treated as a healthy historical slot. In addition, the preflight
reports `content_mismatch` when a slot has neither an online page nor an index: "no
published page or index exists to verify for this slot".

Nothing is persisted: every `await session.commit()` on this path is behind `if persist`,
and the dry run passes `persist=False`. A test counts commits and proves the count does not
change.

Contract change and one test edit: `tests/test_telegraph_token_guard.py` used
`AsyncMock()` as the session. With the new read, that mock returned a mock row. Those three
tests are about the token guard, not about row loading, so they now use a small
`_EmptySession` whose `scalar` returns `None`. No assertion was weakened.

### 3.2 The index page is verified before the first write

The preflight now also reads the live index page with `get_page(index_path, return_content=True)`
and compares it with the index the stored pages describe. The comparison runs together with
every topic check, before the first `create_page` or `edit_page`, so a conflict in the last
topic or in the index leaves every page untouched.

- Unreadable index, unreadable body, or a different body: `content_mismatch`, zero writes.
- Missing index: it is created only after every existing page passed its checks.
- The expected index is rebuilt from the stored topic records (topic name, published item
  count, part links, URL) and the slot window, not from this run's items, because a repair
  may legitimately add a missing topic and that changes the index afterwards.

Limit, stated plainly: the rebuild uses the stored item count per topic. If one news event
belonged to more than one topic at publish time, the historical total line can differ from
the rebuild, and the check will stop the repair with `content_mismatch`. That is the safe
direction (no write), but it is an approximation, not a proof. The index body has no stored
hash of its own, so exact historical proof of the index text is **not** available.

### 3.3 Telegraph settings are checked before the claim

`repair()` now checks, before opening a session:

- `settings.telegraph_enabled` is true;
- `settings.telegraph_access_token` is non-empty after stripping.

Otherwise it returns exit code 8 with `telegraph_disabled` or `telegraph_token_missing`.
Tests prove zero sessions, zero claims, zero commits, zero `mark_slot_*` calls and zero
publish calls in all three cases (disabled, empty token, whitespace token). This path never
creates a Telegraph account, and a dry run is refused in the same way.

## 4. Tests

Local server: disposable `pgserver` binary, **PostgreSQL 16.2**, loopback only, database
`newsbot_test`, stopped after the run. PostgreSQL 18.7 is not available here, so nothing was
tested against it. CI uses the service container `postgres:18-alpine`.

```
tests/test_telegraph_content_protection.py     18 passed
tests/test_historical_repair_path.py           21 passed
tests/test_telegraph_token_guard.py             3 passed
focused set (7 files)                         152 passed
python -m pytest -v                           1591 passed, 18 warnings in 77.92s
coverage                                      TOTAL 8899 1167 87%
ruff check app scripts tests                   All checks passed!
```

Counts: **1591 passed, 0 failed, 0 skipped**. No test was removed. New tests: 7 for the
content path, 3 for the configuration guard.

Covered negative cases: dry run reads the real row; dry run has no commit and no
create/edit; a live difference is found in a dry run; an empty record is not a success; an
edited index blocks every write; an unreadable index stops the run; a missing index is
created only after the checks; a conflict in the last topic leaves the index untouched;
disabled Telegraph, empty token and whitespace token stop before the claim with zero DB
writes.

## 5. Workflow check

`.github/workflows/telegraph-historical-repair.yml`, verified by reading the file and by
`test_the_repair_workflow_is_manual_only_and_runs_no_migration_or_backup`:

- only `workflow_dispatch`;
- `dry_run` default `true`;
- `slot_hour` limited to `8` and `20`);
- no `migrate_with_backup`, no `resolve_backup_storage`, no `rclone`, no `alembic`, no
  `run_once.py`, no `send_daily_card`, no ingestion step;
- no Gemini or Telegram variable at all;
- `permissions: contents: read` and one concurrency group.

The workflow was not run in this round.

## 6. CI on GitHub

| Field | Value |
|---|---|
| Workflow | `ci.yml` (`workflow_dispatch`) |
| Run ID | `52554294081` |
| Event | `workflow_dispatch` |
| Branch | `phase-2s-final-safety-followup-3` |
| Head SHA | `71bad46` |
| Conclusion | `success` |

Jobs: Lint (ruff) 3.12 success, Lint (ruff) 3.15 success, Test (pytest) 3.12 success,
Test (pytest) 3.15 success, Docs (constants drift) success.

This run covers the code and test commit. The documentation commit that carries this text
is dispatched separately; its run ID is reported with the delivery message, because a
report cannot contain the ID of the run that checks the report.

## 7. Confirmations

- The dry run changes neither the database nor Telegraph: `persist=False`, no commit, no
  create or edit call, and a test counts the commits.
- The preflight covers every topic part and the index before the first write.
- Telegraph settings are checked before the claim.
- No production connection, no production SQL, no migration, no backup, no merge, no
  deploy, no real Telegram or Telegraph message, no Publication Gate change.
- PR #45, its branch and the earlier follow-up branches are unchanged.

## 8. Remaining limits and unproven items

1. The `2026-12-28 20:00` slot is still half-published. No repair ran.
2. Production still has no repair logic: `main` is `bd4d5e9`.
3. The index check is a rebuild from stored counts, not a stored hash. Multi-topic items can
   make it fail closed. Exact historical index proof is unavailable.
4. Live pages written before `content_hash` existed still stop the repair; a human review
   comes first.
5. Whether the stored data still rebuilds the original 141 items is not verified; that needs
   a read-only production query.
6. Aiven connection instability is unchanged.
7. The repair workflow has never been dispatched and needs owner approval for its first use.
