# Telegraph Historical Read-only Audit

## Base Commit

`d27d4ca` on branch `audit/evidence-telegraph-ledger`.

## Run Method

- Script: `scripts/audit_historical_telegraph_slot.py`
- Command: `python3 scripts/audit_historical_telegraph_slot.py --report-date <date> --slot-hour <8|20>` (run for all 94 stored slots, 2026-11-15 to 2027-01-01).
- Live flags (`--check-live`, `--verify-live-parts`): the 94-slot structural audit did not run them. A separate read-only sample run later executed `--verify-live-parts` via GitHub Actions (slot 2026-12-20 20:00) using the repository secret `TELEGRAPH_ACCESS_TOKEN`.
- Database: read-only connection verified with `SET TRANSACTION READ ONLY` (audit_ro user on Aiven PostgreSQL).
- Read-only was established for every slot.

## Result

**PASS WITH CONDITIONS**

Structural audit passed for 94 slots. All stored Telegraph topic parts are V1 (no `content_hash`). No invalid content hashes were found. A read-only live sample was performed for 10 parts. All returned UNSUPPORTED because historical V1 parts have no content_hash; no content match or mismatch was established.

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
- Live Telegraph readback sample (slot 2026-12-20 20:00, 10 parts): all parts `UNSUPPORTED` (`topic_pages_without_content_hash`); listing complete. No `VERIFIED_MATCH` or `VERIFIED_MISMATCH`. Historical V1 data has no `content_hash`, so content comparison is not possible.

## Limitations

- Live Telegraph readback on historical V1 data cannot verify content (no `content_hash`); sample run returned `UNSUPPORTED` for all 10 parts.
- One slot has incomplete data (`in_flight`).
- No V2 hashes exist to compare against V1.

## Live Readback Sample (read-only)

- Slot: 2026-12-20 20:00.
- Method: GitHub Actions, `--verify-live-parts` only (no `--check-live`), repository secret `TELEGRAPH_ACCESS_TOKEN`.
- Parts checked: 10.
- Status counts: `VERIFIED_MATCH` 0, `VERIFIED_MISMATCH` 0, `UNKNOWN` 0, `UNSUPPORTED` 10.
- Listing complete: yes.
- `live_parts_verified`: false.
- Reason: `topic_pages_without_content_hash` (all historical parts are V1 without `content_hash`).

## Protected State (unchanged)

- Publication Gate: `CLOSED`
- Orphan Adoption: `OFF`
- `CONTENT_HASH_READBACK_VALIDATED`: `False`
- No production, database, migration, or deployment changes were made.

## Next Prerequisite

Historical V1 content remains unverifiable without stored hashes. Do not enable Adoption or mark readback validation complete based on this sample.