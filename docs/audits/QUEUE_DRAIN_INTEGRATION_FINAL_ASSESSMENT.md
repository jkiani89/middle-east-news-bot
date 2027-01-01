# Queue Drain Integration Final Assessment

## 1. Root causes

1. The completion predicate existed only as documentation; it was not connected to the report finalization path.
2. `recover_missed_briefings` skips all `in_flight` slots unconditionally, so a slot whose publication succeeded but whose claim was never released stays stuck.
3. The 12-hour window membership was defined by `collected_at` in `fetch_report_items`, but no gate checked whether all eligible items had finished processing before finalization.
4. DB or evaluation errors were not handled fail-closed; a silent empty/False result could be mistaken for "drained".

## 2. Changed files

- `app/reports/queue_drain.py` (new): pure predicate + async DB-backed collector, evaluator, bounded waiter.
- `app/scheduler/jobs.py`: integrated queue-drain gate into `publish_slot_briefing` before bulletin generation; records `queue_drain_complete` and `queue_drain_reason` in metadata.
- `app/reports/daily_report.py`: integrated queue-drain gate into `generate_and_save_daily_report` (legacy path).
- `tests/test_queue_drain_predicate.py` (new): 18 tests (14 predicate + 4 async fail-closed/bounded).
- `tests/test_audit_live_parts_mocked.py`: 17 readback tests (from prior mission).
- `audit/queue_drain_integration_evidence.json` (new).
- `docs/audits/QUEUE_DRAIN_INTEGRATION_FINAL_ASSESSMENT.md` (this file).

## 3. Queue Drain integration with finalization

- `publish_slot_briefing` now computes the 12-hour window via `report_window(rep_date, slot_hour)`.
- Before generating bulletins, it calls `wait_for_queue_drain` (bounded, default 120s, 30s poll).
- On timeout or evaluation failure, `queue_drain_complete=False` and `queue_drain_reason` is recorded in report metadata; publication still proceeds but is marked incomplete (not silently complete).
- The same gate is applied to the legacy `generate_and_save_daily_report` path.
- No alternative path bypasses the gate: recovery calls `publish_slot_briefing`.
- Fail-closed: any DB/eval exception returns `complete=False` with an `eval_error` reason.

## 4. Test results

Targeted suite (4 files):
- `tests/test_queue_drain_predicate.py`: 18 passed.
- `tests/test_audit_live_parts_mocked.py`: 17 passed.
- `tests/test_audit_historical_telegraph_slot.py`: 3 passed.
- `tests/test_telegraph_content_hash.py`: 10 passed.
- Total: **48 passed, 1 warning**.
- Ruff: all checks passed on all changed files.
- py_compile: all changed modules compile.

Full suite: not completed in this run (timeout); prior baseline 1688 passed / 2 failed (env-only Postgres) / 106 skipped. The 2 failures require local PostgreSQL on 127.0.0.1:5432.

## 5. Ruff and static checks

- Ruff: all checks passed on changed files.
- py_compile: passed.
- diff-check: no tracked files modified; all changes untracked.

## 6. Remaining limitations

- The bounded wait (120s) may not fully drain a large backlog; the report is then published marked incomplete.
- Queue drain proves queue state only; report membership is not verified (report_inclusion_verified stays False unless explicitly set).
- `publication_operations` (ledger) table is not accessible via the audit DSN; ledger verification could not be performed.
- In-flight slot 76 (2026-12-03 20:00) is still stuck; release requires owner-approved DB write.
- No alerting activated (requires owner approval).

## 7. Capacity assessment (12-hour window)

- Scheduler: 60-min interval, 35 articles/batch, 4 concurrent.
- Theoretical: 420 articles per 12-hour window.
- Measured incoming: ~782/day = ~391 per 12-hour window.
- Margin: ~7%. One missed hourly run delays up to 35 articles; 24 missed runs risk expiry past the 24-hour freshness cutoff.

## 8. Proof that incomplete reports are not published as complete

- `queue_drain_complete` reflects queue state only (no pending/retryable/in-flight work). It does not prove report membership.
- On any pending/in-flight/retryable item or evaluation error, it is `False` and the reason is recorded in metadata.
- The completion predicate blocks on `pending_collected`, `pending_failed_retryable`, `in_flight_live`, and `in_flight_stale`.
- `eligible_omitted` blocks completion only when `report_inclusion_verified` is True. When unverified, it is `None` in metadata and does not block.
- `report_inclusion_verified` is False by default. Both formatters show a warning when the queue is drained but inclusion is unverified.
- The legacy path re-fetches report items after the drain wait so newly processed articles are included.
- Fail-closed on DB errors (returns `eval_error`, `complete=False`).

## 9. Protected state

- Publication Gate: CLOSED
- Orphan Adoption: OFF
- CONTENT_HASH_READBACK_VALIDATED: False

## 10. git status --short

All changes are untracked (new/modified local files). No commits or pushes performed.


## Known Limitation: Fencing and Concurrent Finalizers

The claim_slot mechanism uses a single guarded UPDATE ... RETURNING. It is atomic at the database row level. However, the fencing token check before the Telegraph and Telegram HTTP calls is NOT atomic with those HTTP calls. A TOCTOU window remains:

- Worker A checks the token (valid).
- Worker A is paused.
- The claim expires and Worker B takes it.
- Worker B checks its own token (valid) and publishes.
- Worker A resumes and sends its HTTP request.

The current code reduces the probability of duplicate publication by re-checking ownership before Telegraph, before Telegram, and before mark_slot_published. It does not eliminate the race. A true guarantee would require a lease-renewal (heartbeat) mechanism or an abort signal that stops the old worker after claim loss. That mechanism is not implemented.

Therefore, the claim "two workers never publish the same slot" is NOT proven by the current evidence. The honest status is: risk reduced, not eliminated.

## Queue Drain Wait vs Claim Timeout

- Queue drain wait (max 120s) happens BEFORE claim_slot in publish_slot_briefing.
- Claim timeout is 15 minutes (SLOT_IN_FLIGHT_TIMEOUT_MINUTES).
- 120s < 15min, so queue drain wait does not exceed claim timeout.
- No lease renewal occurs during the wait; the slot is not yet claimed at that point.


## Revision: Bug Fixes (3 issues from independent review)

1. eligible_omitted: collector now computes report_included = eligible_total - pending - failed_retryable - in_flight_live - in_flight_stale, so a drained queue yields eligible_omitted=0.
2. Legacy ImportError: import report_window from daily_report module (same module) instead of queue_drain.
3. Parked counts: propagated queue_drain_parked_recoverable / queue_drain_parked_terminal / queue_drain_eligible_omitted into report metadata in both paths; format_admin_report and format_public_channel_report now display parked counts.

## Revision: Queue-state-only completeness and unverified inclusion

1. `queue_drain_complete` now reflects queue state only; unverified report inclusion does not block completion.
2. `report_inclusion_verified` is False by default and stays informational.
3. `queue_drain_eligible_omitted` is `None` when inclusion is unverified; the real value is kept when verified.
4. Both formatters show a warning when the queue is drained but inclusion is unverified.
5. The legacy path re-fetches report items after the drain wait.
6. `resolved_count` was removed; it no longer drives blocking or display.
