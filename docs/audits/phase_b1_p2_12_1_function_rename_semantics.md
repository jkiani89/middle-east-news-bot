# P2.12.1 — SQL Function Dependency Semantics and Schema Rename Scope

## 1. Git Baseline and Commit

- Repository: `jkiani89/middle-east-news-bot`
- Branch: `review/phase-b1-p2-12-1-function-rename-semantics`
- Parent commit: `4de5ccd8cbb7cd8dabb4311aac798816de55a1d3` (P2.12 report)
- Base HEAD verified before branch creation: `4de5ccd8cbb7cd8dabb4311aac798816de55a1d3`
- Workspace status before work: untracked `b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch` (pre-existing, untouched)
- No tracked files modified during this phase except the report file.
- Only allowed file created: `docs/audits/phase_b1_p2_12_1_function_rename_semantics.md`

## 2. PostgreSQL and Test Environment

- PostgreSQL 18.7 (Ubuntu 18.7-1.pgdg24.04+5), binary path `/workspace/chats/d725248e6facd8ede35ef395/pg18/usr/lib/postgresql/18/bin/`
- LD_LIBRARY_PATH: `/workspace/chats/d725248e6facd8ede35ef395/pg18/usr/lib/x86_64-linux-gnu`
- Disposable cluster on port 55432, socket in `/tmp/p2121`, data dir `/tmp/p2121/data`
- Test databases: `db_a` (Workstream A), `db_b1`, `db_b2`, `db_b3` (Workstream B), `db_scratch` (repeat run)
- All clusters and databases dropped after evidence collection
- No production or Aiven access; synthetic fixtures only
- Fixtures, scripts and the experimental validator were kept outside the repository in `/tmp/p2121/`


## 3. DDL and Fixtures

Fixture schema `src`. Tables: `t` (id, val), `src_mirror` (id, val), `parent` (id, name). View: `v_t` (SELECT id, val FROM src.t). RLS policy `p_t_select` on `src.t`. Rule `r_t_ins` on `src.t` (ON INSERT DO INSTEAD NOTHING). Trigger `trg_t` on `src.t` using `src.trg_fn` (PL/pgSQL, appends `_trig` to val).

Naming contract for this phase:
- Schema rename: `src` -> `mig`.
- Table names are preserved by contract in the schema-only scenario (B1): `src_mirror` stays `src_mirror`, `t` stays `t`, `parent` stays `parent`.
- In the table-rename scenarios (B2, B3), `src_mirror` is renamed to `mirror` by contract. `t` and `parent` stay.

Functions (A1-A7) plus helpers:

```sql
-- A1 SQL function, string body, schema-qualified
CREATE FUNCTION src.f_sql_str_qualified() RETURNS integer
LANGUAGE SQL AS $$ SELECT count(*)::int FROM src.t; $$;

-- A2 SQL function, SQL-standard body (BEGIN ATOMIC), schema-qualified
CREATE FUNCTION src.f_sql_std_qualified() RETURNS integer
LANGUAGE SQL
BEGIN ATOMIC
  SELECT count(*)::int FROM src.t;
END;

-- A3 SQL function, string body, unqualified, SET search_path = src, public
CREATE FUNCTION src.f_sql_str_unqualified() RETURNS integer
LANGUAGE SQL SET search_path = src, public
AS $$ SELECT count(*)::int FROM t; $$;

-- A4 SQL function, SQL-standard body, unqualified (created with session search_path src, public)
CREATE FUNCTION src.f_sql_std_unqualified() RETURNS integer
LANGUAGE SQL SET search_path = src, public
BEGIN ATOMIC
  SELECT count(*)::int FROM t;
END;

-- A5 PL/pgSQL, schema-qualified
CREATE FUNCTION src.f_plpgsql_qualified() RETURNS integer
LANGUAGE plpgsql AS $$ DECLARE n int; BEGIN SELECT count(*)::int INTO n FROM src.t; RETURN n; END; $$;

-- A6 PL/pgSQL, dynamic SQL
CREATE FUNCTION src.f_plpgsql_dynamic() RETURNS integer
LANGUAGE plpgsql AS $$ DECLARE n int; BEGIN EXECUTE 'SELECT count(*)::int FROM src.t' INTO n; RETURN n; END; $$;

-- A7 Procedure, direct ref + dynamic SQL
CREATE PROCEDURE src.p_proc(INOUT r integer)
LANGUAGE plpgsql AS $$ BEGIN
  SELECT count(*)::int INTO r FROM src.t;
  EXECUTE 'SELECT count(*)::int FROM src.t' INTO r;
END; $$;
```

Additional functions: `src.count_src_parents()` (SQL string body, `FROM src.parent`), `src.count_src_mirror()` (SQL string body, `FROM src.src_mirror`), `src.trg_fn()` (trigger function).


## 4. Workstream A — SQL Function Dependency Semantics

### 4.1 Dependency matrix (before rename, db_a)

| Item | Body type | Reference style | pg_depend (namespace) | pg_depend (relation/table) | prosrc | prosqlbody | Effective search_path |
|---|---|---|---|---|---|---|---|
| A1 f_sql_str_qualified | SQL string | schema-qualified `src.t` | src (n) | none | present | none | caller default |
| A2 f_sql_std_qualified | SQL standard (BEGIN ATOMIC) | schema-qualified `src.t` | src (n) | t (n) | empty string | present | caller default |
| A3 f_sql_str_unqualified | SQL string | unqualified `t` | src (n) | none | present | none | `src, public` (SET) |
| A4 f_sql_std_unqualified | SQL standard (BEGIN ATOMIC) | unqualified `t` | src (n) | t (n) | empty string | present | `src, public` (SET) |
| A5 f_plpgsql_qualified | PL/pgSQL | schema-qualified `src.t` | src (n) | none | present | none | caller default |
| A6 f_plpgsql_dynamic | PL/pgSQL | dynamic SQL `'...src.t'` | src (n) | none | present | none | caller default |
| A7 p_proc | PL/pgSQL procedure | direct + dynamic `src.t` | src (n) | none | present | none | caller default |
| count_src_parents | SQL string | schema-qualified `src.parent` | src (n) | none | present | none | caller default |
| count_src_mirror | SQL string | schema-qualified `src.src_mirror` | src (n) | none | present | none | caller default |

Key observations:
- Only SQL-standard body functions (A2, A4) record a relation dependency on the referenced table `t` in `pg_depend` (`refclassid = pg_class`, deptype `n`). They also record the namespace dependency.
- SQL string body functions (A1, A3, count_src_parents, count_src_mirror) record only the namespace dependency on `src`. They do not record a relation dependency on the referenced table.
- PL/pgSQL functions and procedures (A5, A6, A7) record only namespace and language dependencies. Their body is not parsed at creation, so table references are not tracked.
- For SQL-standard body functions, `prosrc` is an empty string and `prosqlbody` holds the parsed query tree. `pg_get_functiondef` regenerates source from `prosqlbody`.
- For SQL string body functions, `prosrc` holds the raw body text and `prosqlbody` is NULL.

OIDs (db_a, before rename): schema `src` = 16386; table `t` = 16387; `src_mirror` = 16395; `parent` = 16403; `v_t` = 16411; `f_sql_str_qualified` = 16418; `f_sql_std_qualified` = 16419; `f_sql_str_unqualified` = 16420; `f_plpgsql_qualified` = 16421; `f_plpgsql_dynamic` = 16422; `p_proc` = 16423; `count_src_parents` = 16424; `count_src_mirror` = 16425; `trg_fn` = 16416.

### 4.2 Execution before rename (db_a)

All A1-A7 and helpers returned the expected value `2`. View `v_t` returned `2` rows. Trigger test inserted a row and stored `z_trig` (trigger fired). Result: PASS for all.

### 4.3 Execution after schema rename src -> mig (db_a, no fix)

| Item | Result | Error |
|---|---|---|
| A1 f_sql_str_qualified | FAIL | relation "src.t" does not exist |
| A2 f_sql_std_qualified | PASS | 2 |
| A3 f_sql_str_unqualified | FAIL | relation "t" does not exist (search_path stale: src, public) |
| A4 f_sql_std_unqualified | PASS | 2 |
| A5 f_plpgsql_qualified | FAIL | relation "src.t" does not exist |
| A6 f_plpgsql_dynamic | FAIL | relation "src.t" does not exist |
| A7 p_proc | FAIL | relation "src.t" does not exist |
| count_src_parents | FAIL | relation "src.parent" does not exist |
| count_src_mirror | FAIL | relation "src.src_mirror" does not exist |
| v_t | PASS | 2 |
| trigger test | PASS | row stored `z_trig` |

Observed behavior:
- SQL-standard body functions (A2, A4) survive the rename without changes. `pg_get_functiondef` regenerates their body to use `mig.t` (unqualified `t` becomes `mig.t`). Their `pg_depend` relation OID (16387) is unchanged and now resolves to `mig.t`.
- SQL string body functions (A1, A3, count_src_parents, count_src_mirror) keep their original text (`src.t`, `t`, `src.parent`, `src.src_mirror`) and break. Their `search_path` SET value stays `src, public` and becomes stale.
- PL/pgSQL functions (A5, A6) and the procedure (A7) keep their original text and break.
- View `v_t` and the trigger survive (OID-based dependencies).
- The schema and table OIDs are unchanged by the rename (namespace OID 16386, table OID 16387).

### 4.4 Execution after manual fix (db_a)

All broken functions were recreated with `mig.` qualifiers (and search_path updated to `mig, public` for the unqualified variants). After fix, A1, A3, A5, A6, A7, count_src_parents and count_src_mirror all returned `2`. Result: PASS for all.

### 4.5 Search_path effective

- A1, A2, A5, A6, A7, count_src_parents, count_src_mirror: no SET clause; effective search_path is the caller's (default `$user, public`).
- A3, A4: `SET search_path = src, public` before rename; after rename the stored value remains `src, public` and becomes stale. A3 breaks because of stale search_path and stale body. A4 survives because its body was rewritten to `mig.t`.


## 5. Workstream B — Schema Rename vs Table Rename

### 5.1 B1 — Schema rename only (db_b1): src -> mig, table names preserved

OID stability: schema OID stayed 16474; table OIDs unchanged (`t`=16475, `src_mirror`=16483, `parent`=16491); view `v_t`=16499 unchanged.

Execution after rename (no fix):
- View `v_t`: PASS (2).
- Trigger test: PASS (row stored `z_trig`).
- Rule `r_t_ins` and policy `p_t_select`: present and bound to `mig.t` (OID-based).
- SQL-standard body functions (f_sql_std_qualified, f_sql_std_unqualified): PASS (2).
- SQL string body functions (f_sql_str_qualified, f_sql_str_unqualified, count_src_parents, count_src_mirror): FAIL (src.* or t not found).
- PL/pgSQL functions (f_plpgsql_qualified, f_plpgsql_dynamic) and procedure (p_proc): FAIL (src.t not found).

Leftover old references after rename:
- Functions still containing `src`: f_sql_str_qualified, f_sql_str_unqualified, f_plpgsql_qualified, f_plpgsql_dynamic, p_proc, count_src_parents, count_src_mirror (7).
- Functions with no `src` leftover: f_sql_std_qualified, f_sql_std_unqualified, trg_fn (3).
- View `v_t`: no `src` leftover (auto-rewritten to mig).

Classification for B1:
- `src_mirror` table name preserved by contract: NOT_A_FALSE_NEGATIVE.
- `count_src_parents` function name preserved by contract: NOT_A_FALSE_NEGATIVE.
- Leftover `src.` in string/PLpgSQL bodies: BROKEN_REFERENCE.
- Stale search_path `src, public` in unqualified variants: UNRESOLVED_DEPENDENCY (search_path not renamed).

### 5.2 B2 — Table rename only (db_b2): src.src_mirror -> src.mirror, schema unchanged

OID stability: renamed table `mirror` kept OID 16525 (was `src_mirror`).

Execution after rename:
- `count_src_mirror`: FAIL (relation "src.src_mirror" does not exist) — its string body still references the old table name.
- `f_sql_str_qualified`, `f_sql_std_qualified`: PASS (2) (they reference `t`, not `src_mirror`).
- View `v_t`, rule `_RETURN`, policy `p_t_select`, trigger `trg_t`: unchanged and PASS (they reference `t`).

Leftover old references:
- `count_src_mirror` still contains `src_mirror` (BROKEN_REFERENCE).
- No other object references `src_mirror`.

Classification for B2:
- `src_mirror` renamed to `mirror` by contract, but `count_src_mirror` body was not updated: BROKEN_REFERENCE.
- Objects not depending on `src_mirror` are unaffected: NOT_A_FALSE_NEGATIVE for them.

### 5.3 B3 — Schema rename + table rename (db_b3): src -> mig, then src_mirror -> mirror

OID stability: schema OID stayed 16558; renamed table `mirror` kept OID 16567 (was `src_mirror`).

Execution after both renames (no fix):
- SQL-standard body functions (f_sql_std_qualified, f_sql_std_unqualified): PASS (2).
- View `v_t`: PASS (2).
- Trigger test: PASS (row stored `z_trig`).
- Rule, policy, trigger: present and bound.
- SQL string body functions (f_sql_str_qualified, f_sql_str_unqualified, count_src_parents, count_src_mirror): FAIL.
- PL/pgSQL functions (f_plpgsql_qualified, f_plpgsql_dynamic) and procedure (p_proc): FAIL.

Leftover old references after both renames:
- Functions containing `src`: f_sql_str_qualified, f_sql_str_unqualified, f_plpgsql_qualified, f_plpgsql_dynamic, p_proc, count_src_parents, count_src_mirror (7).
- Functions containing `src_mirror`: count_src_mirror (1).
- View `v_t`: no leftover.

Classification for B3:
- `src_mirror` renamed to `mirror` by contract and table list shows `mirror`: table rename applied. But `count_src_mirror` still references `src.src_mirror`: BROKEN_REFERENCE (and, from the table-rename contract view, the function body is now a FALSE_NEGATIVE because the old table name survived in text).
- `count_src_parents`: BROKEN_REFERENCE (src.parent).
- Other string/PLpgSQL functions: BROKEN_REFERENCE (src.t).
- Dynamic SQL in f_plpgsql_dynamic and p_proc: UNRESOLVED_DEPENDENCY (hidden `src.t` inside string literals).
- SQL-standard body functions and view: NOT_A_FALSE_NEGATIVE (auto-rewritten, no leftover).


## 6. False Negative Classification

Classification rules used:
- NOT_A_FALSE_NEGATIVE: table name intentionally preserved by contract.
- FALSE_NEGATIVE: table should have been renamed but the transform did not rename it.
- UNRESOLVED_DEPENDENCY: schema reference hidden in dynamic SQL and not resolved.
- BROKEN_REFERENCE: old text reference remains after rename and execution fails.
- BEHAVIORAL_FAILURE: catalog dependency exists but runtime behavior is broken.

Summary table (B1/B2/B3 combined, selected objects):

| Object | Scenario | Leftover | Classification |
|---|---|---|---|
| table src_mirror | B1 | preserved by contract | NOT_A_FALSE_NEGATIVE |
| function count_src_parents name | B1 | preserved by contract | NOT_A_FALSE_NEGATIVE |
| table src_mirror | B2/B3 | renamed to mirror | not applicable (rename applied) |
| f_sql_std_qualified body | B1/B3 | none (auto-rewritten) | NOT_A_FALSE_NEGATIVE |
| f_sql_std_unqualified body | B1/B3 | none (auto-rewritten) | NOT_A_FALSE_NEGATIVE |
| view v_t | B1/B3 | none (auto-rewritten) | NOT_A_FALSE_NEGATIVE |
| f_sql_str_qualified body | B1/B3 | `src.t` | BROKEN_REFERENCE |
| f_sql_str_unqualified body | B1/B3 | `t` + stale search_path | BROKEN_REFERENCE / UNRESOLVED_DEPENDENCY |
| f_plpgsql_qualified body | B1/B3 | `src.t` | BROKEN_REFERENCE |
| f_plpgsql_dynamic body | B1/B3 | `src.t` (in string literal) | UNRESOLVED_DEPENDENCY |
| p_proc body | B1/B3 | `src.t` (direct + dynamic) | BROKEN_REFERENCE / UNRESOLVED_DEPENDENCY |
| count_src_parents body | B1/B3 | `src.parent` | BROKEN_REFERENCE |
| count_src_mirror body | B1/B3 | `src.src_mirror` | BROKEN_REFERENCE |
| count_src_mirror body | B2 | `src.src_mirror` | BROKEN_REFERENCE (and FALSE_NEGATIVE under table-rename contract) |
| trigger trg_t | B1/B3 | none | NOT_A_FALSE_NEGATIVE (OID-based) |
| policy p_t_select | B1/B3 | none | NOT_A_FALSE_NEGATIVE (OID-based) |
| rule r_t_ins / _RETURN | B1/B3 | none | NOT_A_FALSE_NEGATIVE (OID-based) |

## 7. Experimental Validator Results

Validator: `/tmp/p2121/validator.sh` (disposable only, not committed). Checks:
1. Leftover old schema qualifier `src.` in function/view definitions -> BROKEN_REFERENCE / UNRESOLVED_DEPENDENCY.
2. Execution of view and all functions -> BEHAVIORAL_FAILURE on error.

Run on `db_b3` (after both renames), twice:

Run 1 and Run 2 produced identical output:
- Leftover old-schema-qualifier count: 6 (f_sql_str_qualified, f_plpgsql_qualified, f_plpgsql_dynamic, p_proc, count_src_parents, count_src_mirror).
- View v_t: PASS (2).
- f_sql_std_qualified: PASS (2).
- f_sql_str_qualified, f_plpgsql_qualified, f_plpgsql_dynamic, count_src_parents, count_src_mirror: FAIL.
- Final status: BLOCKED (exit code 1).

Repeatability: PASS (identical output on two runs).

## 8. Rollback and Repeatability

- Schema rename rollback (`ALTER SCHEMA mig RENAME TO src`) restores schema/table OIDs and SQL-standard body functions automatically, because their dependencies are OID-based.
- Text-based function bodies that were manually fixed to `mig.` do not roll back automatically; they must be rewritten back to `src.`. So rollback of a full migration is PASS WITH CONDITIONS (automatic for OID-based objects, manual for text-based fixups).
- search_path SET values (`src, public`) are not rewritten by rename and are not restored by rollback unless manually corrected.
- Repeatability of experiments: the same results were obtained on `db_a` and `db_scratch` for Workstream A, and the validator output was identical across two runs on `db_b3`.

## 9. Limitations and Unproven Items

- All tests run on local PostgreSQL 18.7 only. Aiven compatibility is not tested.
- Only a small synthetic fixture was used. Large schemas, many dependencies, and production data shapes are not covered.
- Dynamic SQL detection is limited to the patterns in the fixture (`EXECUTE '...src.t...'`, `EXECUTE '...src.t...'` in procedure). Other dynamic patterns (format with %I, stored names, concatenated schema names) were not re-tested in this phase; they remain as classified in P2.11/P2.12.
- The experimental validator is not complete: it checks leftover `src.` qualifiers and execution of a fixed function list. It does not check rules, policies, triggers, or arbitrary objects. It is not claimed to be a general validator.
- SQL-standard body functions survived rename in this environment. Their behavior under dump/restore across different clusters (OID change) is not tested here.
- No real backup or restore was performed.
- No application dependency analysis was performed.

## 10. Workstream Results and Overall Decision

- Workstream A (SQL Function Dependency Semantics): PASS WITH CONDITIONS. SQL-standard body functions are OID-based and survive schema rename automatically; SQL string body, PL/pgSQL, and dynamic SQL are text-based and break.
- Workstream B1 (schema rename only): PASS WITH CONDITIONS. OID-based objects (view, trigger, policy, rule, SQL-standard body functions) survive; text-based objects break.
- Workstream B2 (table rename only): PASS WITH CONDITIONS. Only objects depending on the renamed table break; others survive.
- Workstream B3 (schema + table rename): PASS WITH CONDITIONS. Combined effect of B1 and B2; text-based references to both schema and table break.
- Workstream C (false negative classification): PASS. Classification table produced and documented.
- Experimental validator: PASS WITH CONDITIONS. Outputs BLOCKED on broken/unresolved references; repeatable; not a complete validator.

Overall decision: Candidate C (Trust Anchor / Backup Ledger) remains BLOCKED. The new evidence shows that SQL-standard body functions are OID-based and survive schema rename, which reduces the number of broken objects, but SQL string body, PL/pgSQL, and dynamic SQL references remain broken and require manual text fixups. The inventory false negatives (underscore identifiers, concatenated schema names, stored names) and the other blockers from P2.12 remain unresolved.

