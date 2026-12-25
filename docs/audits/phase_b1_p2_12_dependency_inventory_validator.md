# P2.12 — Dependency Inventory Completeness and Fail-Closed Validation

## 1. Git Baseline and Commit

- Repository: `jkiani89/middle-east-news-bot`
- Branch: `review/phase-b1-p2-12-inventory-validator`
- Parent commit: `ef951b3e0667d2d92ab4968edcf2c1ffc39157c9` (P2.11 report)
- Base HEAD verified before branch creation: `ef951b3`
- Workspace status before work: untracked `b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch` (pre-existing, untouched)
- No tracked files modified during this phase.

## 2. PostgreSQL and Test Environment

- PostgreSQL 18.7 (Ubuntu 18.7-1.pgdg24.04+5), binary path `/workspace/chats/d725248e6facd8ede35ef395/pg18/usr/lib/postgresql/18/bin/`
- LD_LIBRARY_PATH: `/workspace/chats/d725248e6facd8ede35ef395/pg18/usr/lib/x86_64-linux-gnu`
- Disposable cluster on port 5439, socket in `/tmp`, data dir `/tmp/pgdata_p212`
- All clusters and databases dropped after evidence collection
- No production or Aiven access; synthetic fixtures only

## 3. DDL and Fixtures

Fixture schema `src` with cross-schema `public.shared_ref`. Objects created:

Tables: `parents`, `children` (FK to parents), `audit_log`, `rule_target_in`, `rule_target_out`, `policy_t`, `policy_t2`, `trg_table`, `src_mirror`, `count_src_parents`, `name_store`.

Functions/Procedures: `fn_direct` (SQL, unqualified + search_path), `fn_qualified` (SQL, schema-qualified), `plpgsql_direct` (PL/pgSQL, unqualified + search_path), `plpgsql_dynamic` (PL/pgSQL, dynamic SQL), `proc_mixed` (procedure, both types), `trg_fn` (trigger function), `check_owner`, `fn_mirror_ref`, `fn_concat_schema`, `fn_format_table`, `fn_stored_name`, `fn_underscore_prefix`, `fn_calls_helper`, `_helper`.

Rules: `r_in_schema` (inserts into `src.parents`), `r_out_schema` (inserts into `public.shared_ref`).

Policies: `p_subquery` (EXISTS subquery to `src.parents`), `p_func` (calls `src.check_owner`), `p_sq` (calls `src.check_owner`).

Trigger: `trg_audit` on `src.trg_table` → `src.trg_fn`.

Dynamic SQL patterns: `src_mirror`, `count_src_parents`, concatenated schema name (`'sr' || 'c'`), `format()` with `%I`, stored name from `name_store` table.

## 4. Catalog Queries and Text Scan Methods

Catalog dependency query: `pg_depend` joined to `pg_proc`, `pg_policy`, `pg_rewrite`, filtering by schema. Cross-object normal (`n`) and auto (`a`) dependencies recorded.

Text scan: regex `\bsrc\b` on function bodies (`pg_get_functiondef` / `prosrc`). Dynamic SQL detection: presence of `EXECUTE`, `format(`, `||`, `concat`.

Inventory: sorted list of `table:` and `func:` entries in schema.

## 5. Workstream A — Rule and Policy

### 5.1 Catalog Dependencies

Rules register OID-based dependencies through `pg_rewrite`:

- `r_in_schema` (oid 16432): deptype `n` on `parents` (oid 16386), deptype `a`+`n` on `rule_target_in`.
- `r_out_schema` (oid 16438): deptype `n` on `shared_ref` (oid 16419), deptype `a`+`n` on `rule_target_out`.

Policies register OID-based dependencies through `pg_policy`:

- `p_subquery`: deptype `n` on `parents` (16386), deptype `a`+`n` on `policy_t`.
- `p_func`: deptype `n` on `check_owner` (proc), deptype `a`+`n` on `policy_t`.
- `p_sq`: deptype `n` on `check_owner` (proc), deptype `a`+`n` on `policy_t2`.

### 5.2 Behavioral Test — Before Rename

- `INSERT INTO src.rule_target_in VALUES (99,'rtest')` → rule fires, row appears in `src.parents` (id=99). PASS.
- `INSERT INTO src.rule_target_out VALUES (88,'rout')` → rule fires, row appears in `public.shared_ref` (id=88). PASS.
- `SELECT * FROM src.policy_t` as postgres → returns both rows (RLS allows owner=current_user). PASS.
- `SELECT * FROM src.policy_t2` → returns both rows. PASS.

### 5.3 Behavioral Test — After Rename (src → mig)

Schema renamed via `ALTER SCHEMA src RENAME TO mig`. OIDs preserved (parents=16386, fn_qualified=16460 confirmed unchanged).

- `INSERT INTO mig.rule_target_in VALUES (199,'rtest2')` → rule fires, row in `mig.parents` (id=199). PASS.
- `INSERT INTO mig.rule_target_out VALUES (188,'rout2')` → rule fires, row in `public.shared_ref` (id=188). PASS.
- `SELECT * FROM mig.policy_t` → returns both rows. PASS.
- `SELECT * FROM mig.policy_t2` → returns both rows. PASS.

**Conclusion Workstream A:** Rules and Policies ARE OID-based through `pg_rewrite` and `pg_policy`. They survive schema rename and execute correctly. The earlier classification of Rule/Policy as purely text-based was incorrect. However, their text representation (pg_get_ruledef, pg_get_expr) contains schema-qualified names that are display-only; execution uses OIDs.

## 6. Workstream B — Function, Procedure, Trigger Function

### 6.1 Catalog Dependencies (OID-based)

All functions register only namespace (`n` on `src`) and language dependencies. Table references inside function bodies are NOT registered as OID deps for PL/pgSQL (only for SQL functions with schema-qualified refs).

- `fn_qualified` (SQL, schema-qualified `src.parents`): OID dep on `parents` (16386) via pg_depend. Also namespace dep.
- `fn_direct` (SQL, unqualified `parents` + search_path): no table OID dep (resolved via search_path at parse time). Namespace + language deps only.
- `plpgsql_direct`, `plpgsql_dynamic`, `proc_mixed`, `trg_fn`, `fn_mirror_ref`, etc.: no table OID deps. Only namespace + language.

### 6.2 Behavioral Test — Before Rename (all PASS)

All 14 functions/procedures executed successfully before rename. Key results: fn_direct=3, fn_qualified=3, plpgsql_direct=3, plpgsql_dynamic('parents')=3, proc_mixed=OK, trg_fn inserts audit_log + shared_ref.

### 6.3 Behavioral Test — After Rename

| Object | Result | Cause |
|---|---|---|
| `fn_direct` | FAIL: relation "parents" does not exist | search_path still references `src` (broken schema) |
| `fn_qualified` | FAIL: relation "src.parents" does not exist | hardcoded schema name `src` |
| `plpgsql_direct` | FAIL: relation "parents" does not exist | search_path references `src` |
| `plpgsql_dynamic` | FAIL: relation "src.parents" does not exist | dynamic SQL hardcodes `src.` |
| `proc_mixed` | FAIL: relation "parents" does not exist | unqualified ref + search_path |
| `trg_fn` | FAIL: relation "src.audit_log" does not exist | hardcoded `src.` in body |
| `fn_mirror_ref` | FAIL: relation "src.src_mirror" does not exist | hardcoded `src.` |
| `fn_concat_schema` | FAIL: relation "src.parents" does not exist | runtime concatenation produces `src` |
| `fn_underscore_prefix` | FAIL: relation "src.src_mirror" does not exist | hardcoded `src.` |
| `fn_calls_helper` | FAIL: schema "src" does not exist | hardcoded `src._helper()` |
| `fn_format_table` | FAIL: relation "src.parents" does not exist | dynamic SQL hardcodes `src.` |
| `fn_stored_name` | FAIL: relation "src.name_store" does not exist | hardcoded `src.` in SELECT |

Trigger execution also fails: `INSERT INTO mig.trg_table` → trg_fn fails on `src.audit_log`.

**Conclusion Workstream B:** OID-based catalog deps survive rename but do NOT prevent runtime failure. All PL/pgSQL and SQL function bodies with schema-qualified or search_path-dependent references break after rename. The OID dep on the function's own namespace does not help because the function body text contains the old schema name.

## 7. Workstream C — Dynamic SQL and False Negatives

### 7.1 Test Patterns

| Pattern | sed `\bsrc\b` → `mig`? | Runtime after transform? | Notes |
|---|---|---|---|
| `src_mirror` (underscore) | NO — `\b` does not match before `_` | Table NOT renamed (stays `src_mirror`) | False negative confirmed |
| `count_src_parents` (underscore) | NO | Table NOT renamed | False negative confirmed |
| Concatenated schema (`'sr' \|\| 'c'`) | NO — `src` never appears as literal | Function still references `src.parents` at runtime | False negative confirmed |
| `format('SELECT ... FROM src.%I', tname)` | YES — `src` is separate word | Works if tname is a simple table name | Static text ref caught, but runtime value not validated |
| Stored name from table (`name_store`) | YES — data values transformed | Works after transform (returns 2) | But new rows inserted post-migration with old values would break |
| `src._helper()` (function call) | YES — `src` is separate word | Works after transform | — |

### 7.2 Underscore False Negative Evidence

After `sed 's/\bsrc\b/mig/g'`:
- `src_mirror` table remains `src_mirror` (not renamed to `mig_mirror`).
- `count_src_parents` table remains `count_src_parents`.
- Function `fn_underscore_prefix` body changed from `src.src_mirror` to `mig.src_mirror` — now points to `mig.src_mirror` which exists, so it works. But the table name itself was not renamed, creating an inconsistency.

### 7.3 Dynamic SQL Conclusion

Static text scanning catches schema-qualified references in function bodies. It does NOT catch:
- Concatenated schema/table names built at runtime.
- Names stored in tables (unless the data is also transformed).
- Names passed as function parameters.

These are UNRESOLVED and cannot be resolved by static analysis alone.

## 8. Workstream D — Fail-Closed Validator

### 8.1 Validator Design

Experimental Python validator (`/tmp/p212_validator.py`) using psql subprocess. Classifies dependencies:

- `CATALOG_CONFIRMED`: found in `pg_depend` (OID-based).
- `TEXT_CONFIRMED`: found by text scan (static `\bsrc\b` match, non-dynamic).
- `UNRESOLVED`: dynamic SQL with schema reference, or search_path dependency on source schema.
- `OUT_OF_SCOPE`: (reserved, not used in this fixture; noted as requiring explicit impact assessment).

Overall output: `PASS` (no unresolved), `BLOCKED` (any unresolved), `INCONCLUSIVE` (no dependencies found or query error).

Fail-Closed triggers: unresolved dependency, unanalyzable dynamic SQL, ambiguous text reference, inventory mismatch pre/post migration, behavioral test failure.

### 8.2 Validator Run on Fixture

```
Schema: src
Overall: BLOCKED
Total dependencies: 47
  CATALOG_CONFIRMED: 33
  TEXT_CONFIRMED: 13
  UNRESOLVED: 1
```

The single UNRESOLVED is `fn_concat_schema` (dynamic SQL with concatenated schema name). This correctly blocks.

Note: The text scan uses `prosrc` (function body only) to avoid false positives from the schema qualifier in `CREATE FUNCTION src.xxx`. Earlier runs using `pg_get_functiondef` produced false positives because every function definition contains `src.` in its own signature.

### 8.3 Fail-Closed Test Scenarios

| # | Scenario | Validator Output | Evidence |
|---|---|---|---|
| 1 | Known fixture (full) | BLOCKED | 1 UNRESOLVED (fn_concat_schema) |
| 2 | Unresolved dependency present | BLOCKED | fn_concat_schema classified UNRESOLVED |
| 3 | Unanalyzable dynamic SQL | BLOCKED | fn_concat_schema uses runtime concatenation |
| 4 | Schema rename with old refs remaining | BLOCKED | fn_qualified, fn_mirror_ref, etc. still reference `src` (text) |
| 5 | Inventory mismatch pre/post | BLOCKED | src_mirror not renamed; inventory differs (src_mirror vs mig_mirror expected) |
| 6 | Behavioral test failure | BLOCKED | 11 functions fail after rename |
| 7 | Repeated run on same input | IDENTICAL | diff of two JSON outputs = empty |

### 8.4 Repeatability

Two consecutive runs on identical input produced byte-identical JSON output (diff empty). PASS.

## 9. Workstream E — Comparison and Rollback

### 9.1 Method Comparison

| Method | Catalog deps found | Text refs found | Dynamic SQL caught | False negatives | Verdict |
|---|---|---|---|---|---|
| Catalog-only | 33 | 0 | 0 | All text-based refs (PL/pgSQL bodies, dynamic SQL, search_path) | INSUFFICIENT |
| Catalog + Text Scan | 33 | 13 | 0 (static only) | Concatenated names, stored data refs, runtime params | INSUFFICIENT |
| Catalog + Text Scan + Fail-Closed Validator | 33 | 13 | 1 (fn_concat_schema) | Concatenated names, stored data refs, runtime params (flagged UNRESOLVED → BLOCKED) | BLOCKED (correct) |

### 9.2 Rollback

Rollback tested by renaming `mig` back to `src` in the disposable database:

- OID-based objects (tables, functions, rules, policies) restored correctly (OIDs unchanged).
- Text-based fixups applied by sed (e.g., `src.parents` → `mig.parents` in function bodies) were NOT automatically reverted. Manual text replacement required.
- Functions that were rewritten by sed (e.g., `fn_qualified` now says `mig.parents`) break again after rollback because `mig` no longer exists.
- `src_mirror` table (not renamed by sed) remains `src_mirror` — no issue.

**Conclusion:** In-place rename rollback restores OID-based objects but does NOT restore text-based function body changes. Rollback of text fixups requires separate tracking and manual reversal.

## 10. Limitations and Unproven Items

1. **General completeness of static inventory is NOT proven.** The validator catches known patterns in the fixture. It cannot guarantee detection of all possible dynamic SQL, stored-name references, or runtime-constructed identifiers.
2. **Aiven compatibility untested** — local PostgreSQL 18.7 only.
3. **DROP data loss risk** remains — rename approach avoids DROP, but if DROP is used, data loss is unrecoverable.
4. **Application cooperation** — fencing tokens and advisory locks require application-level support (not tested here).
5. **OUT_OF_SCOPE classification** requires explicit impact assessment; not silently passed.
6. **Text scan false positives** — naive `\bsrc\b` matches the schema qualifier in `CREATE FUNCTION src.xxx`. Using `prosrc` (body only) mitigates but does not eliminate all false positives (e.g., comments, string literals).
7. **False negatives from underscore names** — confirmed and unresolvable by word-boundary regex.
8. **False negatives from runtime construction** — concatenated names, stored data, parameters — unresolvable by static analysis.

## 11. Workstream Results and Overall Decision

| Workstream | Result |
|---|---|
| A — Rule and Policy | PASS WITH CONDITIONS (OID-based, survive rename; but text representation changes) |
| B — Function/Procedure/Trigger | BLOCKED (all text-based refs break after rename) |
| C — Dynamic SQL/False Negatives | BLOCKED (underscore + runtime construction unresolvable) |
| D — Fail-Closed Validator | PASS WITH CONDITIONS (correctly blocks on unresolved; repeatability confirmed) |
| E — Comparison and Rollback | BLOCKED (rollback does not auto-revert text fixups) |

**Overall Decision: BLOCKED**

Candidate C remains BLOCKED. The dependency inventory is incomplete for general use: text-based references in PL/pgSQL/SQL function bodies, dynamic SQL, stored names, and runtime-constructed identifiers cannot be fully detected or transformed by static methods. The Fail-Closed Validator correctly identifies and blocks on unresolved dependencies. V9.3, V8.4, Outbox, and Phase A remain untouched.
