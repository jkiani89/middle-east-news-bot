# Telegraph Historical Read-only Audit

## Base Commit

`774a39f3a7903326c4cc054c88457e7c0f7320a9` on branch `audit/evidence-telegraph-ledger`.

## Run Method

- Script: `scripts/audit_historical_telegraph_slot.py`
- Command: `python3 scripts/audit_historical_telegraph_slot.py --report-date 2027-01-01 --slot-hour 8`
- Live flags (`--check-live`, `--verify-live-parts`): not run, because read-only could not be established.
- Independent connection test: `asyncpg.connect("postgresql://newsbot:...@localhost:5432/newsbot")` failed with `OSError` (Errno 111, connection refused on `127.0.0.1:5432` and `::1:5432`).
- `_enforce_read_only` was called and attempted `session.execute("SET TRANSACTION READ ONLY")`; the connection failed before the command could succeed in PostgreSQL.

## Result

**BLOCKED**

Reason: no PostgreSQL instance reachable at `localhost:5432`. `_enforce_read_only` was called and attempted `SET TRANSACTION READ ONLY`, but the connection failed before success. The script returned `database_not_read_only`.

## Audit Script Output

```json
{
  "reasons": ["database_not_read_only"],
  "repair_eligible": false,
  "report_date": "2027-01-01",
  "slot_hour": 8,
  "sufficient": false,
  "sufficient_scope": "structural_data_only",
  "telegraph_row_present": false
}
```

Note: `telegraph_row_present: false` is the default error-path value. It does not prove that a historical record is absent; the record was not checked.

## Findings

- No historical records were read.
- No V1/V2 hash comparison was performed.
- No live Telegraph readback was performed.
- No mismatch or match counts are available.

## Limitations

- Database connection is required for any historical audit.
- `SET TRANSACTION READ ONLY` was attempted but could not be verified, because the connection failed.
- An attempt to establish a read-only transaction was made, but the transaction was not established because the connection failed.

## Protected State (unchanged)

- Publication Gate: `CLOSED`
- Orphan Adoption: `OFF`
- `CONTENT_HASH_READBACK_VALIDATED`: `False`
- No production, database, migration, or deployment changes were made.

## Next Prerequisite

A running PostgreSQL instance with the project schema and data, reachable via the configured `DATABASE_URL`, with read-only access verified by `SET TRANSACTION READ ONLY`.