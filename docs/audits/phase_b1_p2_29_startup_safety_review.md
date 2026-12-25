# P2.29 — Startup Safety Review (Read-Only)

## 1. Executive Summary

This report reviews the application startup path and all side effects that occur before and during worker operation. It identifies containment measures needed to run a test worker safely against `p225_test_db` without publishing to production channels or modifying production data. No worker was started. No infrastructure was changed. Candidate C remains BLOCKED. Option C remains RECOMMENDED WITH CONDITIONS.

## 2. Startup Path (from `app/main.py`)

The application entrypoint executes the following sequence before the scheduler starts:

1. `sync_sources()` — reads `editorial/sources.json` and upserts `Source` rows in the database.
2. `reconcile_interrupted_jobs()` — marks stale `running` JobLog rows as `interrupted`.
3. `collect_and_process()` — collects articles from RSS and Telegram sources, then runs AI processing.
4. `build_scheduler()` + `scheduler.start()` — schedules hourly collection, daily reports, and cleanup jobs.

All database writes target the database named in `DATABASE_URL`.

## 3. Side Effects and Their Containment

| Side effect | Source | Containment measure |
|---|---|---|
| Source sync (DB write) | `sync_sources()` | Points to test DB via `DATABASE_URL` |
| JobLog writes | `reconcile_interrupted_jobs()`, `collect_and_process()` | Points to test DB via `DATABASE_URL` |
| Article collection (RSS) | `collect_new_articles()` | Writes to test DB; network calls to RSS feeds still occur |
| Article collection (Telegram) | `collect_telegram_posts()` | Reads public Telegram channel pages; writes to test DB |
| AI processing | `process_collected_articles()` | Requires `GEMINI_API_KEY`; set empty to skip AI calls |
| Immediate publication | `publish_immediate_analysis()` | Disabled by `IMMEDIATE_PUBLISH_ENABLED=false` or `APP_ENV=test` |
| Scheduled daily report | `daily_report()` job | Requires `TELEGRAM_CHANNEL_ID` and `TELEGRAM_ADMIN_CHAT_ID`; leave empty or use test values |
| Scheduled cleanup | `cleanup_heavy_columns()`, `cleanup_gemini_request_log()` | Skipped when `APP_ENV=test` |

## 4. Publication Paths from Startup

Two publication paths can reach Telegram:

1. **Immediate publication** (`publish_immediate_analysis`): triggered during `process_collected_articles` if `immediate_publish_enabled=True` and `app_env != "test"`. Default `immediate_publish_enabled=True`, `immediate_publish_dry_run=False`.
2. **Scheduled daily report** (`daily_report` job): triggered by APScheduler at slot hours (08:00/20:00 Tehran). Publishes Telegraph pages and Telegram notification.

Both paths use `settings.telegram_channel_id` and `settings.telegram_admin_chat_id`. If these are empty or point to test destinations, no production message is sent.

## 5. Required Test Environment Configuration

To run the worker safely against `p225_test_db` without publishing:

| Variable | Required value | Purpose |
|---|---|---|
| `DATABASE_URL` | `.../p225_test_db` (Aiven) | Isolate all DB writes to test DB |
| `APP_ENV` | `development` or `test` | `test` skips cleanup jobs; `development` allows them |
| `IMMEDIATE_PUBLISH_ENABLED` | `false` | Disable immediate Telegram publication |
| `IMMEDIATE_PUBLISH_DRY_RUN` | `true` | Extra guard: log only, no send |
| `TELEGRAM_CHANNEL_ID` | empty or test channel ID | Prevent production channel sends |
| `TELEGRAM_ADMIN_CHAT_ID` | empty or test admin chat ID | Prevent production admin sends |
| `GEMINI_API_KEY` | empty (optional) | Skip AI processing; reduces quota usage |
| `MAX_ARTICLES_PER_BATCH` | small value (e.g., 5) | Limit processing volume |

## 6. Containment Verification Checklist

Before starting the test worker, verify all of the following:

1. `SELECT current_database()` returns `p225_test_db`.
2. `APP_ENV` is not `production`.
3. `TELEGRAM_CHANNEL_ID` and `TELEGRAM_ADMIN_CHAT_ID` are empty or test-only.
4. `IMMEDIATE_PUBLISH_ENABLED` is `false`.
5. No production `DATABASE_URL` is in use.

If any check fails, do not start the worker.

## 7. Remaining Risks

- **RSS network calls:** `collect_new_articles` fetches real RSS feeds. This is a read-only network operation but consumes bandwidth. It does not write to production.
- **Telegram channel reads:** `collect_telegram_posts` fetches public Telegram channel pages. Read-only; does not publish.
- **AI quota:** If `GEMINI_API_KEY` is set, AI calls consume quota. Set empty to avoid.
- **Scheduled jobs:** The scheduler will run cleanup and report jobs. With empty Telegram IDs, report sends are skipped. Cleanup jobs modify test DB only (safe).
- **Connection limit:** 6 available connections. The worker uses a small pool. Avoid running during scheduled production windows (03:30, 04:30, 16:30 UTC).

## 8. Conclusion

The application can be run safely against `p225_test_db` if all containment measures in Section 5 are applied. No publication to production channels will occur if `IMMEDIATE_PUBLISH_ENABLED=false` and Telegram destination IDs are empty or test-only. The startup side effects (source sync, collection, AI processing) write only to the test database.

No worker was started. No infrastructure was changed. No files other than this report were modified.

Candidate C remains BLOCKED. Option C remains RECOMMENDED WITH CONDITIONS.

## 9. Publication

Only `docs/audits/phase_b1_p2_29_startup_safety_review.md` is committed on branch `review/phase-b1-p2-29-startup-safety-review`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
