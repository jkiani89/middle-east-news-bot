# Readback V2 Activation Readiness Audit

Read-only audit. No code, tests, commits, pushes, merges, or deploys were performed.

## 1. Commits Reviewed

New commits on audit/evidence-telegraph-ledger after the prior reviewed state:
- 5a31081 Add read-only mode to Telegraph readback validation
- afe6340 Approve new validation commit for read-only mode
- 4ab3fef Add tests for read-existing mode
- 78c6c59 Simplify read-existing mode by unifying verification path
- 454d4c9 Update approved validation SHA after simplification

Diff scope: 3 files, 185 insertions, 32 deletions.

## 2. Read-Existing Mode Review

- `validate_with_client` accepts `read_existing=False`.
- When `read_existing=True` and an existing probe page exists, it uses the first probe page's path, URL, and title.
- It calls `get_page(path, return_content=True)` only.
- It runs the same readback verification against the prepared hash.
- It never calls `create_page`, `edit_page`, or `delete_page` in this mode.
- When no probe page exists, it returns `NO_EXISTING_PROBE` and exits 1.
- Errors, missing pages, and unsupported responses fail closed (`GETPAGE_FAILED`, `MISMATCH`, etc.).

## 3. Ordinary Probe V3 Behavior

- Default mode (`read_existing=False`) is unchanged: it blocks when a probe page exists (`ALREADY_EXISTS`), then creates at most one page and verifies it.
- All original safety guards remain.

## 4. Exact-Path and Hash Binding

- `readback_page_snapshot(full, expected_path=path)` enforces path equality.
- Prepared hash is `sha256v2` from `_test_nodes()` via `content_hash_for_version`.
- Readback hash is compared with `verify_canonical_snapshot`.

## 5. Single-Run Guard

- Workflow still rejects `run_attempt > 1`.
- Concurrency group remains `validate-telegraph-readback`.

## 6. Tests

- 17 tests pass in `tests/test_validate_telegraph_readback.py`.
- Coverage includes missing token, existing probe block, listing errors, create errors, hash match/mismatch, get-page errors, and read-existing success/failure/no-probe/get-page-error.
- Read-existing tests assert no create/edit/delete calls.

## 7. CI

- No CI runs exist for branch HEAD 454d4c9 (push to a feature branch does not trigger pull_request CI).
- Local tests pass: 17 passed, 1 warning.

## 8. Readback Callers

- `CONTENT_HASH_READBACK_VALIDATED` remains `False` in `app/reports/telegraph_report.py`.
- No Adoption or activation behavior changed.
- Readback validation is evidence only; it does not change production state.

## 9. Evidence

- Successful run: status `VALIDATED`, hashes equal, `VERIFIED_MATCH`.
- Evidence file: `audit/telegraph_readback_validation.json` (uploaded as artifact).
- No new page was created.

## 10. Verdict

PASS_WITH_CONDITIONS

Conditions:
- Changes are on `audit/evidence-telegraph-ledger`, not merged to `main`.
- Readback flag remains False; owner must approve activation.
- A merge and CI run on `main` are still recommended before relying on this in production.

Recommendation: Owner may review and approve activation of Readback V2. No activation performed by this audit.
