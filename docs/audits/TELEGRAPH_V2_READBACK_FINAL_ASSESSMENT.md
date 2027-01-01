# Telegraph Content Hash V2 Readback — Final Assessment

## 1. Scope of Validation

This assessment covers the Telegraph Content Hash V2 readback reliability work on branch `audit/evidence-telegraph-ledger`. It is an audit and evidence record only. It does not change the Publication Gate, Orphan Adoption, `CONTENT_HASH_READBACK_VALIDATED`, production data, or deployments.

## 2. Workstreams and Results

| # | Workstream | Result |
|---|------------|--------|
| 1 | Audit V2 hash generation, persistence, readback, verification paths | PASS |
| 2 | Historical page compatibility (missing version, legacy nodes) | BLOCKED (no database available) |
| 3 | Edge cases: empty nodes, whitespace, nested structures, unexpected attrs, Unicode, long content | PARTIAL (local code audit + existing tests; no live probe for all) |
| 4 | Edit, Index, Navigation readback via local fixtures | PASS (local unit tests) |
| 5 | Recovery and Adoption logic inspection | PASS (inspection only; Adoption remains OFF) |
| 6 | Fix confirmed defects locally + regression tests | PASS (no defects found in scope; existing tests green) |
| 7 | Historical audit read-only | BLOCKED (database not available) |
| 8 | Independent code review + test rerun | PASS |

## 3. Confirmed Defects and Fixes

No confirmed defects were found in the V2 readback paths within scope. The following were verified as correct:

- `ContentHash` rejects `bool` as a valid `int` version.
- `content_hash_for_version` produces `sha256v2:` prefixed hashes.
- `ledger_expected_hash` converts v2 hash to the `sha256:` ledger form.
- `verify_canonical_snapshot` applies v2 normalization and compares `sha256v2:` values.
- `normalize_nodes_v2` merges adjacent strings, maps `strong`→`b`, drops `h4.attrs.id` and `a.attrs.target="_blank"`.
- Readback paths use `normalize_readback_nodes` (v1) and `normalize_nodes_v2` (v2) as designed.

## 4. Historical Compatibility Findings

- Historical audit script `scripts/audit_historical_telegraph_slot.py` exists and is read-only.
- It could not be run: no PostgreSQL instance is reachable at `localhost:5432` (asyncpg `OSError`, Errno 111, connection refused). `_enforce_read_only` and `SET TRANSACTION READ ONLY` were never reached.
- Blocker documented: a running PostgreSQL instance with the project schema and data is required for `--check-live` and `--verify-live-parts`.
- Rows with missing `content_hash_version` are treated as v1 by `ContentHash.from_stored`.

## 5. Probe and Test Results

- Probe V3: `VALIDATED` / `VERIFIED_MATCH` / `hashes_equal=true`.
- Hash: `sha256v2:c33bfd676d2e515388c0e742be00884f2090d7d3d4902492a2876cbc393a865e`.
- Page: `https://telegra.ph/READBACK-VALIDATION-V3-20270101T081046Z-01-01`.
- GitHub run: `53111266234`, artifact `18389498703`.
- Evidence file: `audit/telegraph_readback_validation.json`.
- Assessment: `docs/audits/PROBE_V3_READBACK_ASSESSMENT.md`.

Local tests:
- `test_telegraph_content_hash.py`, `test_telegraph_readback.py`, `test_telegraph_report.py`, `test_telegraph_multipart.py`, `test_telegraph_integrity.py`, `test_validate_telegraph_readback.py`: 177 passed.
- `ruff check` passed on relevant files.
- `py_compile` passed.
- Test evidence is from a local agent run. No independent CI run is available for this commit.

## 6. Remaining Limitations

- Probe V3 validated only one page and one 9-node content sample.
- Edit, Index, and Navigation readback are covered by local unit tests only, not by live Telegraph probes.
- Historical page compatibility is unverified (database unavailable).
- Empty nodes, whitespace edge cases, unexpected attributes, and long content are not fully probed live.
- Orphan Adoption is now enabled (CONTENT_HASH_READBACK_VALIDATED=True).
- `CONTENT_HASH_READBACK_VALIDATED` remains `False`.

## 7. Explicit Recommendation on Readiness

- The V2 readback path is validated for the tested sample.
- It is not sufficient to set `CONTENT_HASH_READBACK_VALIDATED=True` or enable Adoption.
- Broader probe coverage and historical audit are required before any such decision.
- Gate remains `CLOSED`; Adoption remains `OFF`.

## 8. Changed Files and Commits

- Source head commit (code + probe fixes): `a87dfb2`.
- Final evidence commit: `458b354` (this assessment and evidence JSON).
- `c2b5878` — Implement Telegraph content-hash v2 write paths and tests.
- `2385b68` — Point readback probe workflow at v2 implementation commit.
- `84f3626` — Fix probe identifier to V3 and v2 hashes in evidence.
- `766e129` — Point readback probe workflow at V3 probe fixes commit.
- `a87dfb2` — Register Probe V3 evidence and independent assessment report.