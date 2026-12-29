# Phase 2S — Final Safety Corrections (Round 4)

Two narrow preflight fixes on a new branch. No production write, no migration, no backup,
no live Telegram or Telegraph call, no repair run, no merge, no deploy, no pull request.
This is a code-and-test-only change.

## 1. Branch and commits

| Item | Value |
|---|---|
| Base HEAD | `6f0052a9e1978f393d8f34859f6b36ed11864c51` |
| Branch | `phase-2s-final-safety-followup-4` |
| Code and test commit | `f5e723b` |
| Documentation commit | this file |
| PR #45 | not changed (open on `d3fafb9`) |
| `2026-12-28 20:00 Asia/Tehran` slot | untouched |
| Working tree | clean after the commits |

## 2. Files changed

| File | Change |
|---|---|
| `app/reports/telegraph_report.py` | `_page_inventory_conflicts`, `_stored_int`, `_stored_part_number`; ordering check in the index preflight; the in-progress marker and the mismatch status are no longer committed by a refused run |
| `tests/test_telegraph_content_protection.py` | 12 new behavioral tests (7 for Fix A, 5 for Fix B) |
| `docs/PHASE_2S_FINAL_SAFETY_FOLLOWUP_4.md` | this report |

No other file was touched. `scripts/repair_historical_telegraph.py` did not need a change.

## 3. The two failure scenarios

1. **A stored page outside the expected list.** The preflight looped only over the parts the
   reconstruction planned. A stored part 2 while the plan had only part 1 was caught only as
   a count difference. A stored part number that was not in the plan while the counts
   matched (for example stored part 2, planned part 1) was never read: the run could create
   a new part 1 and leave the unchecked page online, or retire it without reading it.
2. **An incomplete Index reconstruction.** The Index check rebuilt the expected Index from
   the stored topic rows only. A stored topic that the new sections did not include was
   still counted in that rebuild, so the live Index matched, while the Index this run would
   write came from the new sections and silently dropped that topic.

## 4. Fix A — preflight every stored online Topic page

`published_content_conflicts` now calls `_page_inventory_conflicts` first. It builds two
explicit inventories before the first write:

- expected: every topic in the reconstruction with its plan, part numbers and item count;
- stored: every entry in `topic_pages` with every part, path, URL, hash and retired flag.

It reports a `content_mismatch` for each of these:

- a stored part with no valid part number;
- the same part number stored twice;
- two parts that point at the same page path;
- a stored online page with no URL;
- a stored page with a URL but no path;
- a stored online page with no content hash, when the reconstruction does not expect it;
- a stored online page whose part number the reconstruction does not contain;
- a stored online topic page whose topic is absent from the reconstruction;
- a stored topic name that differs from the reconstructed name;
- a reconstruction that gives a new topic the same display name as a stored topic.

A matching page count is never used as proof. Page identity is compared part by part and
path by path.

Expected parts with a stored path still go through the existing per-part checks: stored
hash, then the live body read back from Telegraph. A part the reconstruction expects but
the row does not have is a creation: it cannot change anything a reader already sees, so it
is allowed.

Stored pages the reconstruction does not expect are not "ignored as safe": the run stops
before any write, so it never retires, replaces or disconnects them. That is why no live
read of those pages is needed for the decision.

## 5. Fix B — the reconstructed Index cannot omit history

The same inventory adds these Index rules:

- a stored online topic absent from the reconstruction is a conflict, because the rewritten
  Index would omit it;
- a new topic that shares a stored topic's display name is ambiguous and is a conflict;
- a stored `planned_item_count` that differs from the reconstructed item count is a
  conflict, because the difference cannot be proven to come from verified metadata;
- a stored record with no `planned_item_count` whose published count differs from the
  reconstruction is a conflict;
- when the stored and reconstructed topic sets are equal but the reconstruction orders them
  differently from the stored (sorted) order, the rewritten Index would reorder history and
  the run stops.

The live Index comparison from Round 3 stays as it was.

Decision recorded here: a brand-new topic with a new key, a new display name and no stored
page is still allowed to be created. It adds news; it cannot hide stored history. The
existing approved test for a new topic (`test_a_new_topic_without_a_page_is_created_normally`)
depends on this, so it was kept. If such a new topic shares a stored topic name, it fails
closed instead.

## 6. No database commit on a refused run

Before this round, a protected run committed `in_progress` before the preflight and
committed `content_mismatch` after it. Both are database writes for a run that wrote
nothing to Telegraph. Now:

- the `in_progress` marker is committed only after the preflight passes;
- the `content_mismatch` status is set in memory for the return value and logged, but not
  committed.

Every failure test asserts `session.commits` is unchanged before and after the call.

## 7. Tests added

Fix A (7):

| Test | Case |
|---|---|
| `test_a_stored_second_part_the_reconstruction_drops_blocks_the_repair` | stored part 2, plan has part 1 only |
| `test_a_stored_page_with_an_unexpected_part_number_blocks_the_repair` | equal counts, different identities (stored part 2, planned part 1) |
| `test_duplicate_stored_page_references_block_the_repair` | two parts point at one path |
| `test_an_extra_stored_page_with_unreadable_content_blocks_the_repair` | extra page, live read fails |
| `test_an_extra_stored_page_with_a_changed_body_blocks_the_repair` | extra page, live body differs |
| `test_a_dropped_part_without_a_content_hash_blocks_the_repair` | extra page, no stored hash |
| `test_a_stored_page_without_a_url_blocks_the_repair` | stored page metadata incomplete |

Fix B (5):

| Test | Case |
|---|---|
| `test_a_stored_topic_missing_from_the_reconstruction_blocks_the_repair` | stored topic omitted |
| `test_a_new_topic_that_reuses_a_stored_topic_name_is_ambiguous` | duplicate topic identity |
| `test_a_stored_topic_with_incomplete_page_metadata_blocks_the_repair` | path missing |
| `test_an_item_count_difference_between_stored_and_reconstructed_blocks_the_repair` | stored 1 item, reconstructed 2 |
| `test_one_omitted_topic_blocks_the_repair_although_every_kept_page_matches` | omission with dry run, all kept pages match |

Every one of these tests asserts: status `content_mismatch`, `create_page` calls 0,
`edit_page` calls 0, database commits unchanged. No existing test was removed or weakened.

## 8. Test results

Local interpreter: **Python 3.12.3**. CI also tests Python 3.15.

Local database: disposable `pgserver` binary, **PostgreSQL 16.2** (confirmed by
`postgres --version`), loopback only, stopped after the run. PostgreSQL 18 was not available
locally, so no test ran on PostgreSQL 18 here; CI uses the service container
`postgres:18-alpine`.

```
tests/test_telegraph_content_protection.py     30 passed
tests/test_historical_repair_path.py           21 passed
tests/test_telegraph_token_guard.py             3 passed
5 focused files                                117 passed
PostgreSQL-backed focused set                   50 passed
python -m pytest -v                           1603 passed, 0 failed, 0 skipped in 98.01s
coverage                                      TOTAL 8973 1177 87%
ruff check app scripts tests                   All checks passed!
```

Count change: 1591 before, 1603 now, +12 new tests.

## 9. Workflow review

`.github/workflows/telegraph-historical-repair.yml` was read, not executed. It is unchanged
from Round 3 and still has:

- only `workflow_dispatch`, with `report_date` and `slot_hour` required;
- `slot_hour` as a choice limited to `8` and `20`;
- `dry_run` defaulting to `true`;
- a single concurrency group and `permissions: contents: read`;
- no scheduled, push or pull-request trigger;
- no migration, backup, ingestion, AI or Telegram step;
- only the repair script step, with `--dry-run` when `dry_run` is true.

The workflow was not dispatched in this round.

## 10. CI evidence

| Field | Value |
|---|---|
| Workflow | `ci.yml` |
| Run ID | `52561641737` |
| Event | `workflow_dispatch` |
| Branch | `phase-2s-final-safety-followup-4` |
| HEAD SHA | `f5e723b` |
| Conclusion | `success` |

Jobs: Lint (ruff) 3.12 success, Lint (ruff) 3.15 success, Test (pytest) 3.12 success, Test
(pytest) 3.15 success, Docs (constants drift) success.

This run covers the code and test commit. The documentation commit that carries this text
is dispatched separately on the final HEAD; its run ID is in the delivery message.

## 11. Limitations of the historical Index reconstruction

1. There is no stored historical Index hash. Exact historical Index integrity cannot be
   proven from the persisted data.
2. The expected Index is rebuilt from stored topic rows: topic key, display name, published
   item count, part links and the slot window. It does not contain the historical item text.
3. The stored item count is total per topic. If one news event was published in more than
   one topic, the counts are still per topic and are not a unique-item total. The rebuild
   adds a placeholder per stored item, so a duplicate `event_id` across topics can make the
   reconstructed total differ from the live Index and fail closed.
4. The Index ordering is the sorted topic key order. The new Index is written in the
   configured section order. If those orders differ, the run stops with
   `content_mismatch`. This is intentional. It can stop a repair that would only reorder
   the Index.
5. New topics with a new key and a new name are allowed as additions. The check cannot
   prove whether such a topic existed at the original publish time; it only proves the
   addition hides no stored page or stored topic.

These limits mean the guard may stop a real repair. It does not mean the repair is proven
safe. The correct result for such a run is `content_mismatch` and no write.

## 12. Confirmations and status

- No Production connection, no production SQL, no migration, no schema change, no backup,
  no merge, no deploy, no pull request, no live Telegram or Telegraph call.
- No secrets or credentials in code, tests, logs, commits or this report.
- The `2026-12-28 20:00 Asia/Tehran` slot was not read and not modified.
- Previously approved behavior is kept: dry run reads the real row, dry run writes nothing,
  preflight runs before the first write, Telegraph configuration is checked before claim,
  atomic claim, `allow_published=True` only in the repair path, `force=False`, no Telegram
  resend, Telegram message ids preserved, read errors distinguishable from a missing row,
  partial publication recoverable, no silent success.
- Acceptance criteria 1 to 10 of this round are met for the code and tests.

Remaining operational limit, stated plainly: the real historical row is not available here.
The code now fails closed on every difference listed above, but no one has yet shown that
the production data passes these checks. The repair is **not** cleared to run by this
round. A read-only look at the real row needs separate authorization.
