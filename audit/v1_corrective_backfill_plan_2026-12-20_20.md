# Corrective Plan: V1 Content Hash Backfill for 2026-12-20 20:00

Status: READ-ONLY FIRST. No Production write is authorized by this plan.

## Goal

Recompute the 10 stored V1 content hashes for `report_date=2026-12-20`, `slot_hour=20` using the official readback contract:

1. `readback_page_snapshot(response, expected_path)`
2. `normalize_readback_nodes(snapshot)`
3. `canonical_hash_from_snapshot(normalized_snapshot)`

The current 10 stored hashes use raw page content. They do not match the official V1 readback contract.

## Scope

- Only slot `2026-12-20 20:00`.
- Only the 10 active Telegraph parts.
- Only fields `content_hash` and `content_hash_version`.
- No Telegraph writes.
- No Telegram sends.
- No changes to status, Telegram status, index path, or unrelated JSONB fields.
- Publication Gate remains CLOSED.

## Phase 0 - Evidence and authorization

1. Save this plan and the independent mismatch report.
2. Obtain explicit written authorization for one corrective Production write.
3. Confirm the authorization names only `2026-12-20 20:00`.
4. Confirm no broader backfill, migration, or deployment is requested.

## Phase 1 - Read-only verification

1. Read the target row with a read-only DSN.
2. Confirm:
   - `status = telegraph_completed`
   - `telegram_status = sent`
   - exactly 10 active parts
   - no retired part is counted as active
3. For each of the 10 parts:
   - fetch the exact stored path;
   - validate `response["path"] == expected_path`;
   - build `snapshot = readback_page_snapshot(response, path)`;
   - normalize with `normalize_readback_nodes(snapshot)`;
   - compute `expected_hash = canonical_hash_from_snapshot(normalized)`;
   - compare with stored `content_hash`;
   - confirm `content_hash_version == 1`.
4. Record all 10 comparisons in an evidence artifact.
5. If any page fetch fails, path mismatches, or hash cannot be computed, stop. Do not write.
6. If all 10 comparisons are identical, no corrective write is needed. Stop.
7. If any comparison differs, continue to Phase 2 as a dry run only.

## Phase 2 - Dry-run corrective calculation

1. Recompute all 10 proposed hashes from live Telegraph pages using the official contract.
2. Validate:
   - all 10 proposed hashes are non-empty;
   - all 10 proposed hashes are distinct;
   - all paths exactly match stored paths;
   - all proposed hashes match the recomputed live hashes;
   - no proposed hash equals the current stored hash unless the page is already correct.
3. Build a mapping of:
   - topic key
   - part number
   - path
   - current stored hash
   - proposed corrected hash
4. Save the mapping as a sanitized artifact.
5. Do not connect with a write DSN in this phase.

## Phase 3 - Safety checks before any write

All of the following must pass before a write is attempted:

1. Target slot is exactly `2026-12-20 20:00`.
2. Row exists and is unique.
3. `status = telegraph_completed`.
4. `telegram_status = sent`.
5. Exactly 10 active parts.
6. Every active part has a non-empty path.
7. Every stored path fetches successfully.
8. Every response path matches the requested path.
9. Every normalized live hash matches the proposed corrected hash.
10. The write DSN user is not `audit_ro` or any audit user.
11. A separate read-only preflight session has completed successfully.
12. The corrective mapping contains exactly 10 entries.
13. No extra or missing topic/part keys exist.
14. `before_write` checks pass.
15. Publication Gate remains CLOSED.

If any check fails, stop and report the failure. Do not write.

## Phase 4 - Authorized corrective write

This phase is not authorized by this document.

If explicitly authorized later:

1. Open one write session.
2. Lock the target row with `SELECT ... FOR UPDATE`.
3. Revalidate all safety checks inside the locked transaction.
4. Update only `content_hash` and `content_hash_version` for the 10 active parts.
5. Preserve all unrelated JSONB fields.
6. Read back all 10 stored values in the same transaction.
7. Verify each stored value equals the proposed corrected hash.
8. Verify each version equals 1.
9. Verify row status and Telegram status are unchanged.
10. Commit only after all read-back checks pass.
11. Roll back the session on any exception.
12. Do not perform a partial write.

## Phase 5 - Post-commit verification

1. Open a separate session after commit.
2. Read the target row again.
3. Recompute all 10 normalized live hashes.
4. Compare each recomputed hash to the persisted hash.
5. Verify version 1 for all 10 parts.
6. Verify status and Telegram status remain unchanged.
7. Save a sanitized after-state artifact.
8. If any mismatch remains, report it and stop. Do not overwrite again.

## Required tests

- h4 generated id normalization.
- strong to b normalization.
- anchor target `_blank` normalization.
- unchanged content.
- malformed readback.
- response path mismatch.
- proposed V1 hash matching the official readback verifier.
- rollback on exception.
- JSONB preservation.
- duplicate active part detection.

## Current known mismatch

All 10 active parts for `2026-12-20 20:00` currently mismatch when compared with `normalize_readback_nodes` + `canonical_hash_from_snapshot`.

## Publication Gate

Publication Gate remains CLOSED. No merge, deploy, or Production write is performed by this plan.