# Telegraph Historical Read-only Audit

## Base Commit

`d27d4ca` on branch `audit/evidence-telegraph-ledger`.

## Run Method

- Script: `scripts/audit_historical_telegraph_slot.py`
- Command: `python3 scripts/audit_historical_telegraph_slot.py --report-date <date> --slot-hour <8|20>` (run for all 94 stored slots, 2026-11-15 to 2027-01-01).
- Live flags (`--check-live`, `--verify-live-parts`): not run. `TELEGRAPH_ACCESS_TOKEN` is not configured, and these flags contact the Telegraph API.
- Database: read-only connection verified with `SET TRANSACTION READ ONLY` (audit_ro user on Aiven PostgreSQL).
- Read-only was established for every slot.

## Result

**PASS WITH CONDITIONS**

Structural audit passed for 94 slots. All stored Telegraph topic parts are V1 (no `content_hash`). No invalid content hashes were found. Live Telegraph readback was not performed.

## Scope

- Slots checked: 94 (48 at hour 08, 46 at hour 20).
- Slots with a Telegraph row: 94.
- Slot status counts: `published` 93, `in_flight` 1.
- Telegram status counts: `sent` 94.
- Already complete: 92.
- Topics checked: 733.
- Active parts checked: 929.
- Topics without `content_hash` (V1): 733 (all topics).
- Parts without `content_hash` (V1): 929 (all active parts).
- Parts with `content_hash` (V2): 0.
- Content-hash version values present: none (all V1).
- Topics with invalid content hash: 0.
- Topics without URL: 2.
- Topics without path: 2.
- Topics with invalid part URL: 2.
- Topics with invalid part number: 0.
- Topics with invalid parts structure: 0.
- Flat legacy topic entries: 48.

## Reasons Recorded

- `topic_pages_without_content_hash`: 93 slots.
- `slot_status_in_flight`: 1 slot.
- `no_message_ids`: 1 slot.
- `missing_index_path`: 1 slot.
- `no_online_topic_pages`: 1 slot.
- `topic_pages_without_url`: 1 slot.
- `topic_pages_without_path`: 1 slot.
- `topic_pages_with_invalid_part_url`: 1 slot.

## Findings

- Historical data is entirely V1. No V2 hashes exist yet, which is expected because V2 adoption has not been enabled.
- No malformed or invalid content hashes were found.
- One slot (2026-12-31 20:00) is `in_flight` with missing index path/URLs; this is a data-quality issue, not a hash issue.
- Live Telegraph readback (`--check-live`, `--verify-live-parts`) was not run. `TELEGRAPH_ACCESS_TOKEN` is not configured, so these checks cannot execute.

## Limitations

- Live Telegraph readback was not performed; only structural database audit was done.
- One slot has incomplete data (`in_flight`).
- No V2 hashes exist to compare against V1.

## Protected State (unchanged)

- Publication Gate: `CLOSED`
- Orphan Adoption: `OFF`
- `CONTENT_HASH_READBACK_VALIDATED`: `False`
- No production, database, migration, or deployment changes were made.

## Next Prerequisite

Configure `TELEGRAPH_ACCESS_TOKEN` and run `--verify-live-parts` for a sample of slots to validate live readback before considering V2 adoption.