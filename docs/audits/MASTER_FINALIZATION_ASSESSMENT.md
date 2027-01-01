# Master Finalization Assessment

## Executive Summary

- V2 write paths already use `sha256v2` for new publications (`content_hash_for_version(..., version=2)`).
- Historical data is entirely V1: 929 active parts, 733 topics, none have `content_hash`.
- Protected state is unchanged: Publication Gate `CLOSED`, Orphan Adoption `OFF`, `CONTENT_HASH_READBACK_VALIDATED` `False`.
- Read-only DB access is now available (`AUDIT_DATABASE_URL`, user `audit_ro`). WS2 and WS4 are no longer blocked for read-only investigation.
- Local verification: 1688 tests passed, 2 failed due to missing local PostgreSQL, 106 skipped (see test results). Ruff passes on changed files.
- No Production writes, migrations, backfills, or external publication writes occurred in this mission.

## Queue-Drain Investigation (WS1, highest priority)

### Scheduler cadence (from `app/scheduler/jobs.py` and `app/config.py`)

- Collection interval: 60 minutes (`collection_interval_minutes = 60`).
- Articles per batch: 35 (`max_articles_per_batch = 35`).
- AI concurrency: 4 (`ai_processing_concurrency = 4`).
- Article freshness cutoff: 24 hours (`article_max_age_hours = 24`).
- Failed retry window: 48 hours (`failed_retry_window_hours = 48`).
- Max attempts per article: 3 (`ai_max_attempts = 3`).
- Consecutive-failure circuit breaker: 5 (`ai_max_consecutive_failures = 5`).
- Report slots: 08:00 and 20:00 Tehran (`report_slots = "8,20"`).
- Slot grace window: 6 hours (`slot_grace_hours = 6`).
- Recovery lookback: 48 hours (`slot_recovery_lookback_hours = 48`).
- Max recovery slots per run: 4 (`max_recovery_slots_per_run = 4`).

### Theoretical capacity

- 24 runs/day x 35 articles = 840 articles/day.
- Per 12-hour window: 12 runs x 35 = 420 articles.
- Incoming rate (measured from `audit_v_article_language`): 21,909 articles collected between 2026-12-04 and 2027-01-01 = ~782/day.
- Margin: ~840 vs ~782 = ~7%. The system is close to capacity; any failed run risks backlog.

### Lifecycle map

`source ingestion (collect_new_articles) -> queue insertion (status collected) -> Worker claim (build_processing_query) -> processing (process_collected_articles) -> AI analysis -> classification (decide_final_status) -> persistence (Article/Event/Summary) -> report eligibility (generate_slot_bulletins) -> publication (publish_slot_briefing)`.

### Queue states (from `audit_v_article_language`, read-only)

| Status | Count |
|---|---|
| rejected | 12,461 |
| summarized | 9,360 |
| arabic_residue_blocked | 74 |
| flagged_for_review | 14 |
| collected / failed / expired | 0 |

No articles are currently pending or in-flight. The queue is drained at snapshot time. However, the 7% capacity margin means a single failed hourly run can leave ~35 articles unprocessed; the 24-hour freshness cutoff then expires them.

### Starvation protection

- `build_processing_query` gives `failed` articles priority over `collected` (CASE WHEN status='failed' THEN 0).
- Within each group, newest-first (`collected_at DESC, id DESC`).
- Retry window 48h prevents permanent loss of transiently failed articles.

### Completion predicate (recommended)

A window is complete only when all of the following hold:
1. No `collected` articles remain with `reference >= freshness_cutoff`.
2. No `failed` articles remain with `attempt_count < ai_max_attempts` and `collected_at >= retry_cutoff`.
3. No `in_flight` claims older than `SLOT_IN_FLIGHT_TIMEOUT_MINUTES` without a corresponding published slot.
4. All eligible articles appear in the report's `bulletins` payload or are explicitly accounted for (rejected / expired / flagged).

Queue emptiness alone is not sufficient (in-flight, retryable, and parked items must be counted).

## Parked / Deleted / Excluded News Audit (WS2)

### Counts by status (from `audit_v_article_language`, read-only)

| Status | Count | Notes |
|---|---|---|
| rejected | 12,461 | Editorial/relevance/quality exclusions |
| summarized | 9,360 | Published-eligible |
| arabic_residue_blocked | 74 | Arabic residue gate |
| flagged_for_review | 14 | Title-only, number mismatch, injection |

### Arabic residue

- 123 articles have `arabic_blocking = True` (74 blocked + 40 rejected + 9 summarized).
- 21,786 have `has_arabic_residue = True` but `arabic_blocking = False` (residue present but below blocking threshold).

### Flagged for review (14 articles)

All 14 have `attempt_count = 1`. Mix of `full_body` (8) and `telegram_post` (6). Languages: en (13), fa (1).

### Text source distribution

| text_source | rejected | summarized | arabic_blocked | flagged |
|---|---|---|---|---|
| full_body | 5,932 | 4,318 | 46 | 8 |
| rss_summary | 4,102 | 3,735 | 24 | 0 |
| telegram_post | 2,427 | 1,307 | 4 | 6 |

### Model calls (from `audit_v_language_calls`)

| Model | success | error | timeout |
|---|---|---|---|
| gemini-3.5-flash-lite | 2,463 | 175 | 1 |
| gemini-3.1-flash-lite | 3,100 | 211 | 29 |
| gemini-3.8-flash | 37 | 219 | 10 |

Total: 6,245 calls. Error rate ~10%.

### Parked-item recovery

- `arabic_residue_blocked` items are terminal unless content is re-processed.
- `flagged_for_review` items (title-only) remain available for retry when a body becomes available.
- `rejected` items are terminal editorial decisions.
- No `collected` or `failed` items exist at snapshot time, so no retry backlog.

### Deletion / retention

- `cleanup_heavy_columns` nulls `original_text` and `ai_payload` for articles older than 7 days (keeps row, title, content_hash for dedup).
- No soft-delete column exists; `expired` status is the parking state for stale articles.

## V2 Publication Readiness (WS3)

- V2 is the default for new publications (`content_hash_for_version(..., version=2)` produces `sha256v2:`).
- Historical V1 stays compatible via `ContentHash.from_stored` (MISSING_VERSION -> version 1).
- No feature flag exists; none added. Adoption remains `OFF`.
- `_verify_live_parts` and `verify_page_readback` handle both V1 and V2 correctly (17 mocked tests pass).
- No V1 leakage in new V2 writes (verified by code inspection and tests).
- Fail-closed semantics verified: missing/invalid hashes return UNKNOWN or UNSUPPORTED, never VERIFIED_MATCH.

## In-Flight Slot Investigation (WS4)

### Actual in-flight slot (from read-only DB)

- `bulletin_slots` row 76: report_date 2026-12-03, slot_hour 20, status `in_flight`, claimed_at 2026-12-03 16:34 UTC.
- Corresponding `telegraph_reports` row 37: status `telegraph_completed`, telegram_status `sent`, index_path `گزارش-2000--پنجشنبه-۱۲-آذر-۱۴۰۵-12-03`, index_url present, window 2026-12-03 04:30-16:30 UTC.

### Finding

The publication (Telegraph + Telegram) succeeded, but the slot claim was never released (`mark_slot_published` did not run or failed). The slot is stuck in `in_flight`. Because `recover_missed_briefings` skips all `in_flight` slots unconditionally, this slot will never be auto-recovered.

### Duplicate-publication risk

- Telegraph pages are already recorded; `publish_telegraph_report` reuses existing pages (no duplicate Telegraph write).
- Telegram notification: `publish_slot_briefing` does not check `telegraph_reports.telegram_status` before sending; a retry could send a duplicate Telegram notification.
- Safest repair: verify the telegraph row (done, completed/sent), then release the claim and mark published. This is a DB write requiring owner approval.

### Other non-completed slots

- `telegraph_reports` row 2: report_date 2026-11-16, slot 8, status `pending`, telegram_status `sent`, index_path NULL. Telegram sent but Telegraph never completed. No auto-repair (repair_eligible is false for pending).
- `telegraph_reports` row 87: report_date 2026-12-28, slot 20, status `telegraph_partial`, telegram_status `sent`, index_path present. This is the only `repair_eligible` candidate.

## Reliability Tests & Remediation (WS5)

- 17 mocked readback tests (no network, no credentials) covering: VERIFIED_MATCH, VERIFIED_MISMATCH, UNKNOWN (listing/get_page errors, malformed responses, missing/invalid paths/hashes), UNSUPPORTED (missing hash), V1 and V2 handling, fail-closed semantics.
- Ruff passes on all changed files.
- No production code changes in this workstream; tests only.

## MISSING_VERSION & Serialization (WS6)

- Evaluated: replacing `object()` with a frozen dataclass/enum provides no meaningful safety gain.
- Kept `MISSING_VERSION = object()` sentinel; `_json_default` converts it to `None`.
- 3 direct serialization tests pass.
- No DB migration introduced.

## Index Live-Check & Historical Compatibility (WS7)

- Historical V1 index pages can be checked for structure (path/URL validity, link completeness, navigation consistency) independently of per-part hashes.
- `--check-live` validates index structure; `--verify-live-parts` validates per-part hashes (returns UNSUPPORTED for V1 parts without hashes).
- UNSUPPORTED is correctly distinguished from VERIFIED_MATCH/VERIFIED_MISMATCH.
- V1 backfill feasibility: read-only dry-run can compute proposed hashes from stored nodes; no writes performed. 929 parts lack `content_hash`.

## Alerting & Observability (WS8)

- No existing telegraph data-quality alerting. Smallest improvement: a read-only summary job surfacing in-flight slots, missing index paths, queue backlog, oldest pending item, parked counts, repeated retry failures, unresolved ledger operations, incomplete reports.
- Not implemented (requires owner approval for any new job/alert activation).

## Final Readiness Assessment (WS9)

### Fully implemented and tested

- Collection, processing, AI analysis, classification, storage.
- Report generation (3 slots/day: 08/14/20 originally, now 08/20).
- Telegraph + Telegram publication with ledger.
- V2 hash generation and readback verification.
- Mocked readback tests (17).

### Implemented but not sufficiently verified

- Queue-drain under production load (capacity margin ~7%).
- In-flight slot recovery (stuck slot exists).
- Live readback on real V1 index pages.

### Blocked by missing environment/access

- `publication_operations` (ledger) table not accessible via audit DSN.
- `articles` table not accessible via audit DSN (only `audit_v_article_language` view).

### Requires owner decision

- Release of stuck in-flight slot (DB write).
- V2 adoption flag activation.
- Any alerting activation.

### Optional improvement

- Queue-drain completion predicate (recommended above).
- Expired in-flight claim recovery (with duplicate-send guard).

## Blockers and Required Owner Decisions

1. Release stuck in-flight slot (2026-12-03 20:00) — DB write, requires approval.
2. Repair partial/pending telegraph reports — DB write, requires approval.
3. V2 adoption decision — flag currently OFF.
4. Alerting activation — requires approval.

## Tests and Exact Results

- Targeted: `tests/test_telegraph_content_hash.py`, `tests/test_audit_historical_telegraph_slot.py`, `tests/test_audit_live_parts_mocked.py` -> **30 passed, 1 warning** (17 + 3 + 10).
- Full suite (prior run): **1688 passed, 2 failed, 106 skipped, 12 warnings** in 90.53s.
  - 2 failures are environment-only: `test_publication_ledger_admin` requires local PostgreSQL on 127.0.0.1:5432.
- Ruff: all checks passed on changed files.

## Changed Files (this mission)

- `scripts/audit_historical_telegraph_slot.py` (MISSING_VERSION serialization fix)
- `tests/test_audit_historical_telegraph_slot.py` (3 serialization tests)
- `tests/test_audit_live_parts_mocked.py` (17 mocked readback tests)
- `docs/audits/MASTER_FINALIZATION_ASSESSMENT.md`
- `audit/master_finalization_evidence.json`
- `docs/audits/MASTER_FINALIZATION_PROGRESS.md` (new)

## Protected State (unchanged)

- Publication Gate: `CLOSED`
- Orphan Adoption: `OFF`
- `CONTENT_HASH_READBACK_VALIDATED`: `False`
- No Production deployment, merge, or external publication writes occurred.


## Follow-Up Mission Findings (Priority 1-5)

### Priority 1 — Queue Drain Implementation Proposal

A concrete completion predicate is now implemented in `app/reports/queue_drain.py`
(`evaluate_queue_drain`, `QueueDrainInputs`, `QueueDrainResult`, `missed_run_impact`).
Tests: `tests/test_queue_drain_predicate.py` (14 passed).

Guarantee assessment:
- The current system cannot *guarantee* complete eligible-news processing before
  report finalization. Capacity margin is ~7% (840/day vs ~782/day incoming).
- One missed hourly run delays up to 35 articles by ~1 hour; 24 missed runs
  (a full day) risks expiry of articles past the 24-hour freshness cutoff.
- Safe throughput improvements within existing infra: none recommended without
  measurement. Batch size (35) and concurrency (4) are deliberately capped for
  Aiven free-tier DB safety. Raising them risks overlap with the next hourly run.
- Reports cannot silently omit eligible items IF the completion predicate is
  checked before finalization and non-zero reasons block publication (fail-safe
  policy documented in WS1). Implementation of the pre-finalization check is the
  remaining step.

### Priority 2 — Parked and Deleted News Reconciliation

- Expired count: 0 at snapshot (no `expired` status in `audit_v_article_language`).
  The `expired` state exists in the `articles` table but none are present here.
- arabic_blocked (74) vs arabic_blocking=True (123):
  - 74: status `arabic_residue_blocked` + blocking (terminal).
  - 40: status `rejected` + blocking (rejection took priority per decide_final_status ordering).
  - 9: status `summarized` + blocking (view threshold differs from production gate; no repair attempted).
  - Production gate correctly prioritizes rejection over residue.
- Deleted/soft-deleted: no soft-delete column; `cleanup_heavy_columns` nulls heavy
  columns but keeps the row. No hard-deleted records observed.
- Recoverable items: 14 `flagged_for_review` (title-only, waits for body fetch) and
  74 `arabic_residue_blocked` (if content re-processed). They are not
  auto-reconsidered because their status is terminal (`flagged_for_review` /
  `arabic_residue_blocked`), so they never re-enter `build_processing_query`.
  No mass unpark performed.

### Priority 3 — In-Flight Slot Safety

- Slot 76 (2026-12-03 20:00): `in_flight` in `bulletin_slots`, but corresponding
  `telegraph_reports` row is `telegraph_completed`/`sent` with index path present.
  Publication succeeded; claim was never released. `recover_missed_briefings` skips
  all `in_flight` slots unconditionally (status check, no age test).
- Previously reported slot (2026-12-31 20:00): actually `published` (bulletin_slots
  row 188) and `telegraph_completed`/`sent` (telegraph_reports row 93). Not in-flight.
  The earlier report date was inaccurate.
- Ledger (`publication_operations`) table is NOT accessible via the audit DSN
  (only 4 tables/views exposed). Ledger verification could not be performed.
- Proposed safe reconciliation: treat `in_flight` claims older than
  `SLOT_IN_FLIGHT_TIMEOUT_MINUTES` (15 min) as expired; before retrying, check
  `telegraph_reports.telegram_status` and skip Telegram send if already `sent`;
  reuse existing Telegraph pages (already implemented in `publish_telegraph_report`).
  This prevents duplicate publication. Requires owner approval (DB write).

### Priority 4 — V2 Clarification

- V2 is the default write format: all 6 call sites in `telegraph_report.py`
  (`part`, `navigation`, `retire`, `index`) use `content_hash_for_version(..., version=2)`.
- V1 is used only via `ContentHash.from_stored` for historical readback.
- There is NO feature flag controlling V1 vs V2 writes. `Adoption OFF` refers to the
  readback validation/adoption gate (`CONTENT_HASH_READBACK_VALIDATED = False`), not
  the write format. No code change is needed for new-slot-only V2 behavior.
- No Production behavior altered.

### Priority 5 — Final Evidence

- Assessment updated with follow-up findings.
- Evidence JSON updated.
- New files: `app/reports/queue_drain.py`, `tests/test_queue_drain_predicate.py`.
- Tests: 14 new predicate tests + 17 readback + 3 serialization + 10 content_hash = 44 targeted.
- Ruff: all checks passed on changed files.
- Full diff reviewed; no protected files modified.
