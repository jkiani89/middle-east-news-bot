# Telegraph Content-Hash Versioning Design (v1/v2) — Revision 10 (Code Contract and Document Consistency)

Status: **design only**. No code, data, migration, backfill, commit, or probe is authorized by this document.

Protection state at the time of writing:

| Control | State |
|---|---|
| Publication Gate | CLOSED |
| Orphan Adoption | OFF |
| `CONTENT_HASH_READBACK_VALIDATED` | FALSE |
| Old stored hashes | unchanged |
| Migration / old-data backfill | forbidden |
| Implementation of v2 | not authorized |
| Probe V3 | not authorized |
| `776823d` | preserved on the audit branch |

---

## 1. Fixed rules

- No migration. No backfill. Old stored hashes never change.
- `canonical_content_hash` and `canonical_hash_from_snapshot` stay unchanged.
- Wire content does not change.
- SHA-256 does not change.
- Hash and version are one unit. They are written, read, and checked together.
- Every invalid or unknown value is Fail-Closed.

## 2. Version contracts and normalizer labels

| `content_hash_version` | Stored prefix | Ruleset | Normalizer label |
|---|---|---|---|
| 1 | `sha256:` | R1: three confirmed rules, no string merge | 1 (fixed) |
| 2 | `sha256v2:` | R2: three confirmed rules + merge adjacent strings | 2 (fixed) |

- Both versions use the same 64-character lowercase hex digest.
- A v2 value in JSON is exactly `sha256v2:<64hex>`.
- A v1 value is exactly `sha256:<64hex>`.
- Ledger always gets `sha256:<digest>`. The digest does not change.
- R1 is frozen for old records.
- R2 is frozen for v2 records.
- A refactor with identical output keeps the same contract and label.
- Any change in rule output needs a new hash version, a new prefix, and a new label (for example v3 → R3 → label `3`).
- `READBACK_NORMALIZATION_VERSION` lives in `app/reports/telegraph_readback.py` and stays `1`. It is the label for R1 only.
- `normalization_label(content_hash_version)` lives in `app/reports/telegraph_readback.py`, next to `READBACK_NORMALIZATION_VERSION` and `ReadbackVerification`.
  - Its fixed map is `{1: READBACK_NORMALIZATION_VERSION, 2: 2}`.
  - Invalid or unknown versions never reach this function; `ContentHash.from_stored` rejects them first.
  - `ReadbackVerification.normalization_version` is filled from this map.
- `ReadbackVerification` records both `content_hash_version` and `normalization_version`.

## 3. Version validation, ContentHash failure behaviour, and reason precedence

### 3.1 Validation table

| `content_hash_version` | `content_hash` | Result |
|---|---|---|
| missing | `sha256:<hex>` | v1 valid (old record only) |
| missing | `sha256v2:<hex>` | prefix mismatch |
| `1` | `sha256:<hex>` | v1 valid |
| `2` | `sha256v2:<hex>` | v2 valid |
| `1` | `sha256v2:<hex>` | prefix mismatch |
| `2` | `sha256:<hex>` | prefix mismatch |
| `null`, `True`, `False`, `"2"`, `0`, `3`, other | any | invalid version |

Rules:

- Use `type(value) is int`. Do not use `isinstance`, because `isinstance(True, int)` is true.
- The prefix must match the version. Any mismatch is Fail-Closed.
- Do not fall back between versions.
- Read both fields from the same object.

### 3.2 ContentHash failure behaviour

`ContentHash` is one frozen object with `value: str` and `version: int`. Its constructor validates version and prefix together.

- `ContentHash.from_stored(hash_value, version_value)` is the only JSON-to-object entry point.
- It raises a typed `ContentHashError` with a reason code. It never returns a default object.
- No caller may build a pair with a default version. The "missing version means v1" rule applies only when the version key is absent and the value is a valid `sha256:<hex>`.

- `MISSING_VERSION = object()` is the sentinel for an absent version key. It lives in `app/reports/telegraph_content_hash.py`. Callers use `marker.get("content_hash_version", MISSING_VERSION)` (and the same pattern for any marker), so an absent key yields the sentinel and a present `null` stays `None`.
- `ContentHash.from_stored(hash_value, version_value)` receives either the sentinel or the stored value. The sentinel is never equal to `1` or `2`.

### 3.3 Reason-check precedence

Checks run in this fixed order. The first match decides the result.

| Step | Condition | Status / reason |
|---|---|---|
| 1 | Hash key missing, value `None`, empty or whitespace-only string, or a non-string value | `UNSUPPORTED` / `missing_expected_hash` |
| 2 | Hash is a string but does not fully match `^(?:sha256\|sha256v2):[0-9a-f]{64}$` | `UNKNOWN` / `invalid_expected_hash` |
| 3 | Version value is not `MISSING_VERSION` and is not int `1` or `2` (including `None`, `True`, `False`, `"2"`, `0`, `3`) | `UNKNOWN` / `invalid_hash_version` |
| 4 | Version value is `MISSING_VERSION` and prefix is `sha256v2:` | `UNKNOWN` / `hash_version_prefix_mismatch` |
| 5 | Version value is not `MISSING_VERSION` and prefix does not match it | `UNKNOWN` / `hash_version_prefix_mismatch` |
| 6 | Otherwise | valid pair (`MISSING_VERSION` + `sha256:` → v1, or explicit v1/v2 match) |

Examples fixed by this order:

- missing version + `sha256v2:ZZZ` → step 2 → `invalid_expected_hash`;
- empty hash + invalid version → step 1 → `missing_expected_hash`;
- version `3` + `sha256v2:<hex>` → step 3 → `invalid_hash_version`;
- version `2` + `sha256:<hex>` → step 5 → `hash_version_prefix_mismatch`.

Boundary mapping in one line: missing, empty, or non-string hash → `UNSUPPORTED`; malformed string hash, bad version, or prefix mismatch → `UNKNOWN`.

## 4. Internal API and Ledger value

### 4.1 ContentHash APIs

Every internal readback/verify API takes a `ContentHash`, not two separate arguments:

- `verify_readback(raw, expected: ContentHash)`
- `verify_page_readback(response, expected_path, expected: ContentHash)`
- `verify_canonical_snapshot(snapshot, expected: ContentHash)`
- `ledger_expected_hash(pair: ContentHash) -> str`

Modules:

- `ContentHash`, `ContentHashError`, `content_hash_for_version`, `normalize_nodes_v2`, and `ledger_expected_hash` live in `app/reports/telegraph_content_hash.py`.
- Readback functions and `normalization_label` live in `app/reports/telegraph_readback.py`.

This keeps imports one-way: readback imports from content hash, and content hash never imports from readback.

### 4.2 Ledger value

`ledger_expected_hash(pair)` is the only way to make a Ledger value:

1. Validate the pair with section 3.
2. Extract the digest with a full regex on lowercase hex: `^[0-9a-f]{64}$`.
3. Build the value as `"sha256:" + digest`.

No free text conversion, no `replace`, no `split`, no `lstrip`. If validation fails, Ledger work does not start.

The existing regex in `publication_operations.py` already rejects `sha256v2:`. This is an extra Fail-Closed layer.

### 4.3 Ledger call-site rule

- Every `tracker.begin` call must receive `expected_content_hash=ledger_expected_hash(pair)`.
- No call may pass `pair.value` directly.
- This applies to the actual operation kinds:
  - `part_content` — Part create and Part edit;
  - `part_navigation` — navigation second pass, the same operation that edits the part page;
  - `part_retire` — Retire;
  - `index_content` — Index.
- There is no separate navigation page call.

Ledger rows do not store a version. This is a known limit. Ledger only compares hashes for equality and never verifies readback.

## 5. v2 hash pipeline, merge rules, and helper

### 5.1 Helper

- Name: `content_hash_for_version(nodes: list[dict[str, Any]], *, version: int = 2) -> ContentHash`
- Location: `app/reports/telegraph_content_hash.py`, next to `canonical_content_hash`.
- It accepts only `version=2`. Any other version raises `ContentHashError` with reason `unsupported_hash_version`. It does not fall back to v1.
- v1 callers keep using `canonical_content_hash` unchanged.
- `normalize_nodes_v2` lives in the same module and is shared with `telegraph_readback.py`, so prepared and readback use one implementation.
- Callers must not use `prepared.content_hash` for v2.

### 5.2 Prepared side

Input: the exact prepared node list passed to `create_page` or `edit_page`.

1. Apply the same top-level filter that `canonical_content_hash` uses today: drop `None`, reject non-dict items, drop empty `{}` nodes. This runs once.
2. Apply `normalize_nodes_v2` to a deep copy. The input is never changed.
3. Compute the digest with `_canonical_hash_from_snapshot(normalized)`.
4. Return `ContentHash(value="sha256v2:" + digest, version=2)`.

### 5.3 Readback side (v2)

1. Validate the strict readback snapshot.
   - Non-list content → `UNKNOWN`, reason `content_not_node_list`.
   - A list item that is `None` or not a dict → `UNKNOWN`, reason `node_not_object`.
   - Raw content `None` is handled by `readback_snapshot` as `UNKNOWN` / `content_missing` before this validation.
   - Do not drop or filter nodes after validation.
   - An empty `{}` node is accepted by validation and kept in the snapshot. It is not removed. It causes a mismatch against prepared content because prepared filtering drops `{}`.
   - Extra valid nodes also cause a mismatch.
2. Apply the same `normalize_nodes_v2` to a deep copy.
3. Compute the digest with the same `_canonical_hash_from_snapshot`.
4. Compare the full value and version with the expected `ContentHash`.

### 5.4 `normalize_nodes_v2` rules

For each node, top down:

1. Apply node rules:
   - `strong` → `b`.
   - `h4`: drop `attrs.id` only when `attrs` has exactly the key `id` and the value is a non-empty string.
   - `a`: drop `attrs.target` only when the value is exactly `_blank`. If `attrs` becomes empty, remove the `attrs` key.
   - Change nothing else.
2. For `children` when it is a list:
   - First normalize nested dict children and nested list children, each recursively.
   - Then merge strings inside this same list:
     - Walk in order.
     - If the current item is a string and the previous kept item is a string, join them into the previous item.
     - Otherwise append the item.
   - Merge never crosses a non-string item or a nested list boundary.
   - Strings inside a nested list merge only inside that nested list.
   - Empty strings take part in the merge: `["a", ""]` → `"a"`, `["", "b"]` → `"b"`, `[""]` stays `[""]`.
   - A single string item stays unchanged.

No other tag, attribute, text, order, or count changes.

### 5.5 Properties

- v1 hash logic is untouched.
- Wire content stays unmerged. The v2 hash is over the normalized projection, not over wire bytes.
- Digests of v1 and v2 are equal only when the prepared nodes, at every depth of the node tree, contain none of these:
  - adjacent strings in any `children` list;
  - a `strong` tag;
  - an `h4` node with `attrs` keys exactly `{"id"}` and a non-empty string id;
  - an `a` node with `attrs.target` exactly `"_blank"`.
- If any of these appears at any depth, v2 changes that node and the digests can differ.
- An `h4` with attrs `{"id": ""}` is not normalized, so it does not break equality.
- The stored values still differ by prefix and version.
- `PreparedContent.content_hash` stays v1-only. No v2 path may use it.
- The probe script must call `content_hash_for_version` on its prepared node list. It must not use `prepared.content_hash`.

## 6. Version-aware canonicalization and orphan identity

### 6.1 Replacement readback API

In `app/reports/telegraph_readback.py`:

- `readback_snapshot(raw)` validates and returns a strict **unnormalized** snapshot. Its raw-input contract is:
  - `None` → `UNKNOWN` / `content_missing`;
  - `str`: after stripping leading whitespace and BOM, an empty string → `UNKNOWN` / `empty_content`; a string whose first non-whitespace character is `<` → `UNSUPPORTED` / `html_readback_unsupported`; otherwise strict JSON parse, and invalid JSON → `UNKNOWN` / `invalid_json`;
  - `list` → validate nodes; a `None` or non-dict item → `UNKNOWN` / `node_not_object`;
  - any other type → `UNKNOWN` / `content_not_node_list`.
- `readback_page_snapshot(response, expected_path)` validates the page envelope like `canonicalize_page_readback`, then calls `readback_snapshot`.
- `normalize_snapshot(snapshot, version)` returns a normalized deep copy. The version must be explicit.
- `verify_canonical_snapshot(snapshot, expected)` picks rules from `expected.version` (R1 for v1, R2 for v2), normalizes a copy, then hashes.

`ReadbackVerification` gains two fields: `content_hash_version: int | None = None` and `normalization_version: int | None = None`. They are `None` when the expected hash is missing, empty, non-string, or otherwise invalid. When a valid `ContentHash` is available, they are the pair's version and `normalization_label(version)`.

Removal rule:

- Remove the unversioned `canonicalize_readback` and `canonicalize_page_readback` from the verification path.
- No implicit v1 default may remain.
- Any code that needs a normalized snapshot must call `normalize_snapshot` with an explicit version.

### 6.2 Orphan recovery

- The caller reads the `pending_create` hash and version first, then builds `ContentHash.from_stored(...)` with `MISSING_VERSION` when the version key is absent. Invalid or unknown data stops before verification. Recovery does not return `adopted: True` in that case. The caller records a failure entry with scope `adopted_hash_invalid`, `topic`, `part`, and `error` (including the `ContentHashError` reason code). Pending stays unchanged, no edit runs, no Ledger call runs, no `published_part` is built, and no counter changes.
- Identity checks use the **raw validated snapshot**, before any normalization:
  - `identity_prefix` check;
  - `expected_identity` fingerprint check;
  - part-number text check;
  - `h4` count check.
- Verification uses the same raw snapshot and applies rules inside `verify_canonical_snapshot`.
- Identity checks must not depend on string merging or node normalization.

### 6.3 Required caller changes

| Caller | Change |
|---|---|
| `telegraph_report.py:1399,1435` | Use raw snapshot for identity checks; build `ContentHash` from pending marker; verify raw snapshot |
| `scripts/audit_historical_telegraph_slot.py:146,218` | Read `part.content_hash` and `content_hash_version`, build `ContentHash`, pass it to `verify_page_readback` |
| `scripts/validate_telegraph_readback.py:187,269-271` | Compute explicit v2 pair with `content_hash_for_version`, use version-aware verification |
| Audit hash check `audit...py:402-406` | Check version and prefix, not only hash format |

Callers must not pass an already normalized snapshot to `verify_canonical_snapshot`.

## 7. Write paths and failure handling

| Path | Pair source | Stored in JSON | Ledger |
|---|---|---|---|
| Create: `pending_create` | One calculation, before any remote call | `pending_create.content_hash` + `content_hash_version`, one commit | Same pair via `ledger_expected_hash(pair)` |
| Create: `published_part` | Same pair from `pending_create` | Both fields, one commit; remove `pending_create` | — |
| Edit | One calculation from final nodes | Both fields, one commit, after remote success | Same pair via `ledger_expected_hash(pair)` |
| Navigation second pass (`part_navigation` + part edit) | One calculation from the final nodes with navigation | `part.content_hash` + `content_hash_version`, one commit, after edit success | Same pair via `ledger_expected_hash(pair)` |
| Retire | One calculation from stub nodes | Only Ledger. Part keeps old hash and is never verified against the stub | Same pair via `ledger_expected_hash(pair)` |
| Index | One calculation from index nodes | Only Ledger | Same pair via `ledger_expected_hash(pair)` |
| Recovery / Adoption | Read the pair from `pending_create` only | On acceptance, do not edit the page; copy the pending pair into `published_part`. See §7.2 | `part_content` with `ledger_expected_hash(pending pair)` |
| Backfill | Not authorized | None | §1 forbids backfill; old stored hashes stay unchanged |

### 7.1 Failure rules — Create

| Failure | Record state | Action |
|---|---|---|
| Before `pending_create` commit | No pending | Stop before any remote call |
| After pending commit, before `create_page` | Pending has v2 pair | Recovery uses stored pair |
| `create_page` failed or unknown | Pending pair unchanged | Stop publishing; Fail-Closed |
| `create_page` succeeded, final commit failed | Pending remains; no `published_part` | Stop publishing; no `created` count |
| Final commit succeeded | Pair on part, pending removed | Done |

Recovery must not accept an orphan or make `published_part` just because the hash matches. It must still pass all Adoption conditions and the flag. With flag FALSE, the result is Fail-Closed: no adoption and no page write. The orphan record commit described in §7.2 and test 12 is still allowed and is not a publication.

### 7.2 Adopted branch — exact rule

This branch runs only when `_recover_pending_page` returns `adopted: True` for a part with no stored path. The page already exists and passed the identity checks, the `h4` count check, and readback verification against the pending pair. Adoption conditions and the flag still apply. Pending marker presence and pair validity are checked before this branch (see §6.2); this branch does not repeat that check.

Steps:

1. Compare current `nodes` with the pending page before any Ledger call:
   - Compute the candidate pair for current `nodes` with the pending pair's own version and rule set: `content_hash_for_version(nodes, version=2)` for v2, or `ContentHash(value=canonical_content_hash(nodes), version=1)` for v1. `canonical_content_hash` already returns `sha256:<hex>` and applies the same prepared node filter as the wire snapshot.
   - Compare the full pair `(value, version)` with `pending_pair`. Both fields must be equal. The live page already matched `pending_pair` by readback verification. So a different pair for current `nodes` means current `nodes` differ from the pending page under its own contract.
   - On a difference: Fail-Closed. Do not call `edit_page`. Do not start Ledger `part_content`. Do not build or commit `published_part`. Keep `pending_create` unchanged. Do not increase any counter. Add a failure entry with `scope: "adopted_content_mismatch"`, `topic`, `part`, and `error`. Mark the topic failed and stop the topic, as in the other failure paths. The result status follows the existing failure rules. Do not recalculate or replace the pending pair. The next run repeats the same check. A changed page needs a separate approved write path, not adoption.
   - On equality, continue. Do not call `edit_page` with current `nodes`.
2. Ledger (`part_content`), begin: call `tracker.begin` with `expected_content_hash=ledger_expected_hash(pending_pair)` before building `published_part`. Never start an edit operation with a hash of current nodes.
   - If `tracker` is `None`: Fail-Closed. Do not call `edit_page`. Do not build or commit `published_part`. Keep `pending_create`. Do not increase any counter. Add a failure entry with scope `ledger`, `topic`, `part`, and `error`. Mark the topic failed and stop the topic. A real publication rejects a missing ledger before the loop, so this rule is tested directly on the adopted branch.
   - `ScopeBlockedError`: an earlier child operation for this scope is still blocking. Fail-Closed. Do not call `edit_page`. Do not build or commit `published_part`. Keep `pending_create`. Do not increase any counter. Add a failure entry with scope `ledger`, `topic`, `part`, and `error`. Mark the topic failed and stop the topic. Do not resolve the blocker here and do not retry `begin` in the same run.
   - Any other `OperationLedgerError` (such as `OperationConflictError`, `OperationPreSendError`, `ManifestValidationError`, `ManifestBindingError`, `OperationNotFoundError`, `OperationCompletionError`, `OperationResolutionError`, `InvalidOperationTransitionError`): Fail-Closed with the same record state and counters. Add a failure entry with scope `ledger`, `topic`, `part`, and `error`. Mark the topic failed and stop the topic. Do not call `tracker.succeed`.
3. Build `published_part` from the adopted path and URL, then copy exactly these two fields from `pending_pair`:
   - `content_hash = pending_pair.value`;
   - `content_hash_version = pending_pair.version`.
   Remove `pending_create`. Before the commit, update `entry_parts`, `pages`, and `row.topic_pages` with this `published_part`. Store both fields in one commit. Do not call `tracker.succeed` before this commit succeeds.
4. If the `published_part` commit fails after `tracker.begin` succeeded, roll back the session and restore `entry_parts`, `pages`, and `row.topic_pages` to their state before step 3. A later save in the failure path must not commit `published_part` or drop `pending_create`. This failure is a confirmed non-publication: no remote write happened in this run.
   - Record a failure entry with scope `ledger`, `topic`, `part`, and `error`. `error` is the text of the `published_part` commit exception (`str(commit_exc)`), in both cases below. Add this entry even when `tracker.fail` raises. Set the run abort flag, mark the topic failed, and stop the topic. Navigation, Index, and Notification do not run. Do not call `tracker.succeed`. Do not increase any counter. The result status follows the existing failure rules.
   - Call `tracker.fail(active_operation_id, fail_exc)`. `fail` takes no classification argument: `_OperationLedgerAdapter.fail` calls `_classify_write_failure(exc)`, and that function reads `getattr(exc, "remote_outcome", "unknown")`. A plain commit exception has no `remote_outcome`, so it would give `unknown` / `ambiguous_outcome`. To get `failed`, the adopted branch must pass an exception with `remote_outcome` set to a value outside `("", "unknown", "ambiguous")`, for example `"not_sent"`. Set that attribute on the commit exception, or wrap the commit exception and keep its `category` or class name. Do not change `_classify_write_failure`. Then `_classify_write_failure` returns `outcome="failed"`, `error_code` (the `category` attribute or the exception class name, cut to 100 characters), and `failure_stage="confirmed_non_publication"`. `fail` calls `finish_child(outcome="failed", ...)` and returns `"failed"`. `confirmed_non_publication` is the local failure stage.
   - When `tracker.fail` returns `"failed"`: the child is closed as `failed`. Do not mark the run ambiguous.
   - When `tracker.fail` raises, or its completion write fails: mark the run ambiguous. The run does not close the child as `failed` in this case. If no completion write landed, the marker stays `in_flight`. The next run is blocked and fails closed until an operator resolves it.
5. After the `published_part` commit succeeds, call `tracker.succeed(active_operation_id, path=adopted_path, url=adopted_url)` with the adopted path and URL. If `succeed` fails, record a failure entry with scope `ledger`, `topic`, `part`, and `error`, set the run abort flag so navigation, Index, and Notification do not run, mark the topic failed and stop the topic. The part record stays as committed with the pending pair. Do not increase any counter. Do not start a second child operation. A later run may be blocked by the still-open child marker. Only after `succeed` returns, increase `recovered` by one and `updated` by one. Do not increase any other counter.
6. Recalculate the pair only when a later write changes the page. The navigation second pass is such a write: it computes one new pair from the final nodes with navigation, uses its digest for `part_navigation` in Ledger, and writes both fields in one commit. A normal Edit on a part with a path also computes a new pair.

No path in this branch recalculates the hash from current nodes before `published_part`.

### 7.3 Failure rules — Edit and navigation second pass

| Failure | Stored record | Action |
|---|---|---|
| Before `edit_page` | Old version unchanged | Safe |
| `edit_page` failed or unknown | Old version unchanged | Fail-Closed |
| `edit_page` succeeded, commit failed | Old version unchanged | Abort; v2 is not recorded early |
| Commit succeeded | v2 + version 2 | Done |

A failed commit stops the run before Navigation, Index, or Notification. The navigation second pass must update the part hash and version together.

## 8. Rollback baselines and concrete fixtures

Use only the pinned readback commits:

- **B0 `e813928a718f3bc52f9d1cc31ac358b4b169d674`**: code before normalization. Accepts only `sha256:`; no normalization rules.
- **B1 `776823d3cf4c240669c93067d0f69751875a1250`**: v1 contract. Three normalization rules, no merge.

Do not use `045d066`. It is not an ancestor of the readback work and has no `telegraph_readback.py`.

Method: load B0 and B1 from their own git worktrees. Run their own tests and modules. Do not simulate old logic.

### 8.1 Fixtures

| Fixture | Content | B0 expected | B1 expected |
|---|---|---|---|
| V2-STD | Stored record: version 2, `sha256v2:<digest>`. Readback is the v2-normalized page (h4 id, strong, target, merged field) | Readback verify: `UNKNOWN` / `invalid_expected_hash` | Same |
| V1-NORM | Stored v1 record with `sha256:<hex>`, no version. Prepared hash is over the plain nodes in section 8.2. Readback has `h4.attrs.id`, `strong`, `a.target="_blank"`, no adjacent strings | Mismatch (no normalization) | Match (three rules) |
| V1-ADJ | Stored v1 record with `sha256:<hex>`, no version. Prepared nodes contain adjacent strings; readback has them merged | Mismatch | Mismatch (merge is not applied) |
| V1-PLAIN | Stored v1 record with `sha256:<hex>`, no version. Identical plain content | Match | Match |

### 8.2 V1-NORM exact nodes

Prepared nodes hashed as v1:

```json
[
  {"tag": "h4", "children": ["عنوان"]},
  {"tag": "p", "children": [{"tag": "b", "children": ["متن"]}, " ادامه"]},
  {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://example.com"}, "children": ["لینک"]}]}
]
```

Readback nodes returned for the same page:

```json
[
  {"tag": "h4", "attrs": {"id": "عنوان"}, "children": ["عنوان"]},
  {"tag": "p", "children": [{"tag": "strong", "children": ["متن"]}, " ادامه"]},
  {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://example.com", "target": "_blank"}, "children": ["لینک"]}]}
]
```

Fixture rules:

- `h4.attrs` is exactly `{"id": "عنوان"}` with a non-empty string id.
- `a.attrs` has `href` plus `target="_blank"`.
- No adjacent strings exist in any `children` list.
- Stored record: version missing, `content_hash = sha256:<v1 digest of prepared nodes>`.

### 8.3 Rollback tests

| # | Check | Expected |
|---|---|---|
| 1 | Readback of V2-STD | B0 and B1: `UNKNOWN`, reason `invalid_expected_hash`; no observed hash comparison |
| 2 | Orphan Recovery with v2 pending | B0 and B1: no adoption, no `published_part`, run fails closed. Do not assert one exact reason; old code may stop at identity or `h4` checks |
| 3 | Audit of v2 part | B0 and B1: topic in `topics_with_invalid_content_hash`; audit fails |
| 4 | Old Edit on v2 page, forced write (`force=True` or layout change) | Old code does not read `content_hash_version` and does not verify the stored hash. Old code builds the new part from `{**record, ...}` and never removes `content_hash_version`. After success the record has a v1 `sha256:` hash and keeps the stale `content_hash_version: 2` from the old v2 record. New code rejects this mixed pair with `UNKNOWN` / `hash_version_prefix_mismatch` |
| 5 | Prefix conversion scan over `app/` and `scripts/` at both pins | No old path turns `sha256v2:` into a valid v1 hash without a new write |
| 6 | Fixtures V1-NORM, V1-ADJ, V1-PLAIN | Results exactly as in the fixture table for each baseline |

### 8.4 Test 4 commit-failure injection

- Force a write on a v2 part page (`force=True` or a layout change).
- Wrap the session so the commit after a successful old `edit_page` raises an error.
- Assert under both B0 and B1:
  - old code does not read `content_hash_version`;
  - old code does not verify the stored v2 hash;
  - the database row still has the v2 record unchanged (`sha256v2:...` and version 2);
  - no v1 record is committed by the failed run.

### 8.5 Old-code vs new-code reason note

Old code (`e813928` and `776823d`) returns `UNKNOWN` / `invalid_expected_hash` when it sees `sha256v2:`. New code with a missing version and `sha256v2:` returns `UNKNOWN` / `hash_version_prefix_mismatch`. Do not mix these two reasons in fixtures or assertions.

Old code status for a missing, empty, or non-string hash is `UNSUPPORTED`. `UNSUPPORTED` also applies to an HTML string readback. It is not limited to a missing hash.

Old Edit is a downgrade path: it never verifies the stored hash, and a successful old write replaces the v2 hash with a v1 `sha256:` hash but keeps the stale `content_hash_version: 2` key because old code spreads `{**record, ...}` and never removes it. The result is a mixed pair (`sha256:` with version 2), which new code rejects with `UNKNOWN` / `hash_version_prefix_mismatch`. This is not a false accept, and test 4 asserts this mixed state.

## 9. Tests for the implementation phase

1. Golden test: v1 hashes and `canonical_content_hash` do not change.
2. Version validation: missing, 1, 2, `null`, `True`, `False`, `"2"`, 0, 3.
3. Prefix must match version in all cases; `ContentHashError` reasons follow the section 3.3 order.
4. Normalizer labels: v1 → 1, v2 → 2; existing `READBACK_NORMALIZATION_VERSION == 1` test stays unchanged.
5. Merge rules: nested lists, empty strings, string non-string string, single string.
6. Prepared v2 equals readback v2 after merge. A list item that is `None` or non-dict fails validation as `UNKNOWN` / `node_not_object`; raw content `None` fails as `UNKNOWN` / `content_missing`; `{}` is kept and causes a mismatch.
7. Digest equality:
   - plain nodes give equal digests;
   - prepared nodes with `strong`, `h4` attrs `{"id": "عنوان"}`, or `a.target="_blank"` give different digests;
   - `h4` attrs `{"id": ""}` gives equal digests;
   - nested patterns at deeper `children` levels give different digests.
8. Negative tests: text, href, attrs, order, wrong `target`, unknown tags.
9. Caller tests: version-aware canonicalization for report, audit, and probe.
10. Orphan identity checks use the raw snapshot. A fixture where merge changes adjacent strings still passes identity checks and fails or passes verification by version rules.
11. Failure tests for Create, Edit, and navigation second pass.
12. Adopted branch: no edit, no recalculation; `published_part` copies the pending pair; Ledger `part_content` uses the digest of the pending pair; commit failure keeps pending. A later navigation second pass computes and stores a new pair.
   - Flag FALSE: with `CONTENT_HASH_READBACK_VALIDATED=False`, adoption does not run and this branch is not entered. The existing recovery returns the orphan result, records the `orphan` entry in the part, and commits it. Assert the failure entry with scope `orphan`, `topic`, `part`, `path`, and `error`, and the committed part record with `orphan`. Assert no `edit_page`, no Ledger call, no adopted `published_part` with the pending pair, no failure entry with scope `ledger`, `adopted_hash_invalid`, or `adopted_content_mismatch`, and no adoption counter.
   - Current nodes that differ from the pending page fail closed with `adopted_content_mismatch`. No edit, no Ledger call, no `published_part`, pending kept, topic marked failed, no counter.
   - Ordering: `tracker.begin` is called before the `published_part` commit. `tracker.succeed` is called only after the `published_part` commit succeeds. A fake tracker records the call order. The test also checks that `tracker.succeed` gets the keyword arguments `path=` and `url=`, set to the adopted path and URL.
   - v1 pending path: a pending v1 pair with matching current nodes adopts with `ContentHash(value=canonical_content_hash(nodes), version=1)` and makes one value with one `sha256:` prefix. Current nodes that differ from the v1 pending pair fail closed with `adopted_content_mismatch`.
   - Recovery/Caller step 1: an invalid or missing pending pair never enters the adopted branch. Recovery does not return `adopted: True`; the caller records a failure entry with scope `adopted_hash_invalid` that includes the `ContentHashError` reason code. No edit, no Ledger call, no `published_part`, pending kept, topic marked failed, no counter.
   - Missing tracker: a direct unit test of the adopted branch with `tracker=None` fails closed. No edit, no `published_part`, pending kept, failure entry with scope `ledger`, `topic`, `part`, and `error`, topic marked failed, no counter.
   - `ScopeBlockedError`, `ManifestBindingError`, or any other `OperationLedgerError` from `tracker.begin`: same fail-closed result. No edit, no `published_part`, no `succeed`, pending kept, failure entry with scope `ledger`, `topic`, `part`, and `error`, topic marked failed, no counter.
   - `published_part` commit failure after a successful `begin`: the session is rolled back and the in-memory `entry_parts`, `pages`, and `row.topic_pages` are restored to their pre-step-3 state. A later save in the failure path does not persist `published_part` and does not drop `pending_create`. The exception passed to `tracker.fail` has `remote_outcome` set to a value outside `("", "unknown", "ambiguous")`, so `_classify_write_failure` returns `failed` / `confirmed_non_publication`. `tracker.fail` is called with the commit error and records `failed`, not `unknown`; the run is not marked ambiguous. Assert the failure entry with scope `ledger`, `topic`, `part`, and `error` equal to `str(commit_exc)`. The abort flag is set, the topic is stopped, and navigation, Index, and Notification do not run. Pending is kept. No `succeed` call and no counter.
   - `tracker.fail` failure case: a separate case where `tracker.fail` raises, or its completion write fails. Assert the run is marked ambiguous, the abort flag is set, the topic is stopped, navigation, Index, and Notification do not run, pending is kept, no `succeed` call runs, and no counter changes. Assert the failure entry with scope `ledger`, `topic`, `part`, and `error` equal to `str(commit_exc)` is still recorded. When no completion write landed, assert the child marker stays `in_flight`, and the next run is blocked and fails closed.
   - `tracker.succeed` failure after the `published_part` commit succeeds: the part record keeps the pending pair, a failure entry with scope `ledger`, `topic`, `part`, and `error` is recorded, the run abort flag is set, navigation, Index, and Notification do not run, no second child operation starts, and no counter increases.
   - Success counters: after `published_part` commits and `succeed` returns, `recovered` increases by one and `updated` increases by one. No other counter changes. A failed adoption never changes these counters.
13. Ledger value tests: malformed prefix, uppercase hex, wrong length, and a raw `sha256v2:` value refused by the Ledger regex.
14. Rollback tests from section 8 on both pinned worktrees.
15. No migration and no change to stored v1 hashes.

## 10. Activation conditions

- Implementation needs separate approval.
- Probe V3 must show a real v2 match before any activation decision.
- Local tests alone are not sufficient.
- Adoption stays OFF and the flag stays FALSE until an independent audit.

## 11. Current repository state

- Branch: `audit/evidence-telegraph-ledger`.
- HEAD: `0680a03` (this design document). Parent baseline: `776823d3cf4c240669c93067d0f69751875a1250` (B1).
- No v2 implementation exists: no `content_hash_version`, `sha256v2`, `ContentHash`, or `ledger_expected_hash` in the code.
- The only existing related constant is `READBACK_NORMALIZATION_VERSION = 1` at `app/reports/telegraph_readback.py:32`.
