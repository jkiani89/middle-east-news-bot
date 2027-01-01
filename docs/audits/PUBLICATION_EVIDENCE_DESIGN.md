# Publication-Cycle Evidence Logging — Design Proposal (Owner Review)

Status: PROPOSAL ONLY. No implementation, no code change, no migration, no Production write.

Author: Buffy (design draft)
Date: 2027-01-01
Owner decision required before any implementation.

## 1. Problem

The read-only verifier found 4 MISMATCH cases (il parts 1-2, ir parts 1-2, slot 20,
2027-01-01). The stored hash differs from the hash computed from the current
Telegraph page. We cannot determine whether the cause is manual edit, automatic
re-publish, race condition, or a hash storage defect. The tables
`publication_operations` and `job_logs` do not exist, so no audit trail survives.

## 2. Goal

Keep an immutable, append-only record of every publication cycle so that, for any
stored hash, we can later prove:

- what content was published,
- which algorithm version produced the hash,
- which operation published it and when,
- what Telegraph returned,
- what the readback hash was,
- how a later edit links back to the original operation.

This is an evidence system. It does not change publication behavior. It does not
rewrite hashes. It does not close the 4 open MISMATCH cases.

## 3. Scope and non-scope

In scope:

- Design of the evidence record and its fields.
- Design of the linkage between original operation and later edits.
- Design of immutability and append-only rules.
- Design of read-only verification against the evidence record.

Out of scope (requires separate owner approval):

- Any database migration or schema change.
- Any change to publication code.
- Any change to the read-only verifier.
- Any deploy, push, PR, or merge.
- Any Telegram send or Telegraph write.

## 4. Evidence record (one row per publication attempt)

Each publication attempt produces one immutable evidence record. Fields:

| Field | Meaning |
|---|---|
| `operation_id` | Unique id for this publication attempt (UUID). |
| `operation_time` | UTC timestamp when the attempt started. |
| `report_date` | Report date (YYYY-MM-DD). |
| `slot_hour` | Slot hour (0-23). |
| `topic_key` | Topic key. |
| `part` | Part number. |
| `content_hash_version` | Algorithm version used (1 or 2). |
| `prepared_content_hash` | Hash of the prepared content before publication (sha256: or sha256v2:). |
| `normalization_version` | Normalization contract version used. |
| `telegraph_request_result` | Outcome of the Telegraph request: success, error code, or exception type. No token or secret stored. |
| `telegraph_path` | Telegraph path returned on success (if any). |
| `readback_hash` | Hash computed from the Telegraph readback after publication (sha256: or sha256v2:), if readback succeeded. |
| `readback_status` | MATCH / MISMATCH / UNKNOWN / UNSUPPORTED, using the same classifier as the verifier. |
| `parent_operation_id` | For a later edit or re-publish, the operation_id of the original publication. Null for first publication. |
| `edit_reason` | Short code for why a later edit happened (manual, re-publish, correction). Null for first publication. |

## 5. Immutability rules

- Evidence records are append-only. No update, no delete, no overwrite.
- A later edit creates a new record with `parent_operation_id` pointing to the
  original. The original record stays unchanged.
- `prepared_content_hash` and `readback_hash` are never converted or rewritten.
  Each keeps its own prefix and algorithm version.
- `operation_id` is generated once and never reused.
- Records are written only by the publication process, never by the verifier.

## 6. Linkage between original operation and later edits

- First publication: `parent_operation_id = null`.
- Re-publish or edit: new record with `parent_operation_id = <original operation_id>`.
- This forms a chain. A chain can be walked from any record back to the first
  publication.
- The verifier can use this chain to answer: "was this hash ever produced by an
  approved publication, and by which operation?".

## 7. Read-only verification against evidence

- The verifier remains read-only. It reads evidence records but never writes them.
- A new read-only check can compare the stored hash, the prepared content hash,
  and the readback hash for the same operation_id.
- A mismatch between prepared content hash and readback hash for one operation_id
  proves the Telegraph page changed after that publication.
- This check does not change any stored hash and does not close the 4 open MISMATCH
  cases by itself.

## 8. Storage considerations (design only)

- Option A: new table `publication_evidence` in the existing PostgreSQL database.
- Option B: append-only JSONL file under `audit/` (no database change).
- Option C: both, with the database as source of truth and the file as backup.

No option is selected. Selection requires owner approval and a migration plan.

## 9. What this design does not solve

- It does not explain the 4 existing MISMATCH cases. Those stay UNKNOWN.
- It does not authorize re-publish or hash update.
- It does not change the Publication Gate (stays CLOSED).
- It does not deploy anything.

## 10. Open questions for the owner

1. Should evidence be stored in the database, in a file, or both?
2. Should the read-only verifier read evidence records, or stay fully independent?
3. Should `edit_reason` be a free string or a closed enum?
4. Should evidence logging be mandatory for every publication, or opt-in first?
5. What retention period, if any, applies to evidence records?

## 11. Next step

Owner reviews this proposal. If approved, a separate implementation phase is
planned with its own acceptance criteria, tests, and migration (if needed). No work
starts until explicit approval.