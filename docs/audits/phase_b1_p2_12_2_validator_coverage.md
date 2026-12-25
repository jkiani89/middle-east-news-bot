# P2.12.2 — Namespace Dependency Separation & Validator Coverage

## 1. Git Baseline and Commit

- Repository: `jkiani89/middle-east-news-bot`
- Branch: `review/phase-b1-p2-12-2-validator-coverage`
- Parent commit (verified before branch creation): `cac97f1c95196632051b71c82b065069b4ee3e23` (P2.12.1 report)
- Base HEAD verified: `cac97f1c95196632051b71c82b065069b4ee3e23` (matches required parent)
- Workspace status before work: untracked `b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch` (pre-existing, untouched)
- No tracked files modified during this phase except the report file.
- Only allowed file created: `docs/audits/phase_b1_p2_12_2_validator_coverage.md`

## 2. PostgreSQL and Test Environment

- PostgreSQL 18.7 (Ubuntu 18.7-1.pgdg24.04+5)
- Binary path: `/workspace/chats/d725248e6facd8ede35ef395/pg18/usr/lib/postgresql/18/bin/`
- LD_LIBRARY_PATH: `/workspace/chats/d725248e6facd8ede35ef395/pg18/usr/lib/x86_64-linux-gnu`
- Disposable cluster: port 55433, socket `/tmp/p2122`, data dir `/tmp/p2122/data`
- Test databases: `db_a2` (Workstream A qualified), `db_a3` (Workstream A unqualified), `db_b1` (stale search_path), `db_b2` (procedures), `db_b3` (broken + unresolved), `db_b4` (healthy control)
- All clusters and databases dropped after evidence collection (see §8)
- No production or Aiven access; synthetic fixtures only
- Experimental validator and fixtures kept outside the repository in `/tmp/p2122/`

## 3. Workstream A — Namespace Dependency Separation

### 3.1 Purpose

P2.12.1 created functions inside the `src` schema, so the owner schema and the target schema were the same. A `pg_depend` row with `refclassid = pg_namespace` could not be attributed unambiguously: it might mean "this function is owned by schema src" or "this function's body depends on schema src". Workstream A separates the two by placing functions in an independent `app` schema while they reference `src.t`.

### 3.2 DDL (db_a2, qualified references)

```sql
CREATE SCHEMA src;
CREATE SCHEMA app;
CREATE TABLE src.t (id int, val text);
INSERT INTO src.t VALUES (1,'a'),(2,'b');

CREATE FUNCTION app.f_sql_std() RETURNS integer
LANGUAGE SQL
BEGIN ATOMIC
  SELECT count(*)::int FROM src.t;
END;

CREATE FUNCTION app.f_sql_str() RETURNS integer
LANGUAGE SQL AS $$ SELECT count(*)::int FROM src.t; $$;

CREATE FUNCTION app.f_plpgsql() RETURNS integer
LANGUAGE plpgsql AS $$ DECLARE n int; BEGIN SELECT count(*)::int INTO n FROM src.t; RETURN n; END; $$;
```

OIDs before rename (db_a2): schema `src` = 16385, schema `app` = 16386, table `src.t` = 16387.

### 3.3 Catalog dependencies before rename (db_a2)

Query: `pg_proc` joined to `pg_depend`, filtered to `pronamespace = 'app'`.

```
   func    |  refclassid  | refname | deptype
-----------+--------------+---------+---------
 f_plpgsql | pg_language  | plpgsql | n
 f_plpgsql | pg_namespace | app     | n
 f_sql_std | pg_class     | src.t   | n
 f_sql_std | pg_namespace | app     | n
 f_sql_str | pg_namespace | app     | n
```

Observations:

- Every function records a namespace dependency on `app` (its owner schema), regardless of body type. This is the owner-schema dependency.
- `f_sql_std` (SQL-standard body) additionally records a relation dependency on `src.t` (`pg_class`, deptype `n`). It does NOT record a separate namespace dependency on `src`.
- `f_sql_str` (SQL string body) records only the owner namespace `app`. It does NOT record any dependency on `src` (neither namespace nor relation), even though its body contains `src.t`.
- `f_plpgsql` records only the owner namespace `app` plus the language. It does NOT record any dependency on `src`.

Conclusion for §3.3: The existence of a `pg_depend` row with `refclassid = pg_namespace` for a function proves only the owner-schema dependency. It is NOT, by itself, evidence that the function body depends on the target schema. Only the SQL-standard body records a target dependency, and it records it as a relation dependency (`pg_class`) on the target table, not as a namespace dependency.

### 3.4 Unqualified variants (db_a3)

Functions created in `app` with `SET search_path = src, public` and unqualified `t` references, session search_path set to `src, public` at creation:

```
       func       |  refclassid  | refname | deptype
------------------+--------------+---------+---------
 f_plpgsql_unqual | pg_language  | plpgsql | n
 f_plpgsql_unqual | pg_namespace | app     | n
 f_std_unqual     | pg_class     | src.t   | n
 f_std_unqual     | pg_namespace | app     | n
 f_str_unqual     | pg_namespace | app     | n
```

Same pattern: the SQL-standard body records a relation dependency on `src.t`; the string body and PL/pgSQL record only the owner namespace `app`. The target schema `src` (reached via search_path) is not recorded as a namespace dependency. The unqualified SQL-standard body resolves the unqualified `t` to `src.t` at parse time and records that relation.

### 3.5 Behavior before and after rename (db_a2)

Execution before rename (all PASS, value 2):

```
f_sql_std  -> 2
f_sql_str  -> 2
f_plpgsql  -> 2
```

Catalog after `ALTER SCHEMA src RENAME TO mig`:

```
   func    |  refclassid  | refname | deptype
-----------+--------------+---------+---------
 f_plpgsql | pg_language  | plpgsql | n
 f_plpgsql | pg_namespace | app     | n
 f_sql_std | pg_class     | mig.t   | n
 f_sql_std | pg_namespace | app     | n
 f_sql_str | pg_namespace | app     | n
```

- Schema OID unchanged: `mig` = 16385 (was `src` = 16385).
- `f_sql_std` relation dependency now displays `mig.t` (same OID 16387, renamed). Namespace dependency still `app`.
- `f_sql_str` and `f_plpgsql`: unchanged, still only `app` namespace. No target dependency to update.

Function definitions after rename:

```
CREATE OR REPLACE FUNCTION app.f_sql_std()
  RETURNS integer
  LANGUAGE sql
 BEGIN ATOMIC
  SELECT (count(*))::integer AS count
     FROM mig.t;
 END

CREATE OR REPLACE FUNCTION app.f_sql_str()
  RETURNS integer
  LANGUAGE sql
 AS $function$ SELECT count(*)::int FROM src.t; $function$

CREATE OR REPLACE FUNCTION app.f_plpgsql()
  RETURNS integer
  LANGUAGE plpgsql
 AS $function$ DECLARE n int; BEGIN SELECT count(*)::int INTO n FROM src.t; RETURN n; END; $function$
```

Execution after rename (no fix):

```
f_sql_std  -> 2   (PASS)
f_sql_str  -> ERROR: relation "src.t" does not exist
f_plpgsql  -> ERROR: relation "src.t" does not exist
```

Unqualified variants (db_a3) after rename: `f_std_unqual` PASS (2), `f_str_unqual` FAIL (`relation "t" does not exist`), `f_plpgsql_unqual` FAIL (`relation "t" does not exist`). Their stored `search_path = src, public` stays stale.

### 3.6 Workstream A classification

| Item | Body type | pg_depend namespace deps | pg_depend relation dep | Body after rename | Execution after rename |
|---|---|---|---|---|---|
| app.f_sql_std | SQL standard (BEGIN ATOMIC) | app (owner) only | src.t -> mig.t (OID-based) | auto-rewritten to mig.t | PASS |
| app.f_sql_str | SQL string body | app (owner) only | none | unchanged src.t | FAIL |
| app.f_plpgsql | PL/pgSQL | app (owner) only | none | unchanged src.t | FAIL |
| app.f_std_unqual | SQL standard, unqualified | app (owner) only | src.t -> mig.t | auto-rewritten to mig.t | PASS |
| app.f_str_unqual | SQL string, unqualified | app (owner) only | none | unchanged t + stale search_path | FAIL |
| app.f_plpgsql_unqual | PL/pgSQL, unqualified | app (owner) only | none | unchanged t + stale search_path | FAIL |

Key conclusion: Namespace dependency in `pg_depend` is always the owner schema. It must not be read as a body dependency on the target schema. Only SQL-standard body functions register a target dependency, and they register it as a relation dependency on the target table. String-body and PL/pgSQL functions register no target dependency at all, so a catalog-only dependency inventory undercounts them.

## 4. Workstream B — Validator Coverage

### 4.1 Experimental validator design

Path: `/tmp/p2122/validator.py` (disposable only, not committed). Uses `psql` subprocess. For a given database and old schema name:

1. Discover all user functions, procedures and views.
2. For each function/procedure:
   - Text scan (after stripping `--` line comments and `/* */` block comments) for leftover `old.` qualifier outside single-quoted string literals -> `BROKEN_REFERENCE`.
   - Stale search_path: if `proconfig` contains `search_path` with the old schema name -> `UNRESOLVED_DEPENDENCY`.
   - Unresolved dynamic SQL: if the body contains `EXECUTE`, `format(`, `||` or `concat` and any single-quoted string literal contains the old schema name -> `UNRESOLVED_DEPENDENCY`.
   - Execution: `SELECT schema.func()` for functions, `CALL schema.proc(...)` for procedures. Any error -> `BEHAVIORAL_FAILURE`.
3. For each view: text scan for leftover `old.` (comments/strings stripped) -> `BROKEN_REFERENCE`; execution `SELECT count(*) FROM view` -> `BEHAVIORAL_FAILURE` on error.
4. Overall: `PASS` if no issues, `BLOCKED` if any issue, `INCONCLUSIVE` if no objects found. Exit codes: 0 (PASS), 1 (BLOCKED), 2 (INCONCLUSIVE).

False-positive control: comments and single-quoted string literals are stripped before the broken-reference scan, so benign mentions of the old schema name in comments or unrelated strings do not produce `BROKEN_REFERENCE`. Dynamic-SQL unresolved detection requires both a dynamic keyword and the old schema name inside a string literal.

### 4.2 B1 — Stale search_path

Fixture (db_b1): `src.t`, function `src.f_stale()` with `SET search_path = src, public` and unqualified `t`. After `ALTER SCHEMA src RENAME TO mig`:

- Stored `proconfig`: `{"search_path=src, public"}` (stale, not rewritten).
- Execution: `ERROR: relation "t" does not exist`.
- Validator output (summary): `overall: BLOCKED`, 1 object, `UNRESOLVED_DEPENDENCY+BEHAVIORAL_FAILURE`, `stale_search_path: true`.

Conclusion: The validator detects the stale search_path and returns BLOCKED. Coverage for stale search_path: PASS (detected).

### 4.3 B2 — Procedure (direct and dynamic)

Fixture (db_b2): `src.p_direct()` (direct `FROM src.t`) and `src.p_dynamic()` (`EXECUTE '... src.t ...'`). After rename to `mig`:

- `p_direct`: execution `ERROR: relation "src.t" does not exist`.
- `p_dynamic`: execution `ERROR: relation "src.t" does not exist` (at EXECUTE).
- Validator output: both BLOCKED.
  - `mig.p_direct`: `BROKEN_REFERENCE+BEHAVIORAL_FAILURE`, `broken_matches: 1`.
  - `mig.p_dynamic`: `UNRESOLVED_DEPENDENCY+BEHAVIORAL_FAILURE`, `dynamic_with_old: true`.

Conclusion: The validator covers both direct and dynamic procedures. Direct -> broken reference; dynamic -> unresolved dependency. Coverage for procedures: PASS (both detected, distinction preserved).

### 4.4 B3 — Broken and Unresolved

Fixture (db_b3): `f_broken` (SQL string body `FROM src.t`) and `f_unresolved` (PL/pgSQL dynamic `EXECUTE '... src.t ...'`). After rename:

- Both fail at execution.
- Validator output: both BLOCKED.
  - `mig.f_broken`: `BROKEN_REFERENCE+BEHAVIORAL_FAILURE`.
  - `mig.f_unresolved`: `UNRESOLVED_DEPENDENCY+BEHAVIORAL_FAILURE`.

Neither receives PASS. Conclusion: Broken reference and unresolved dependency are never classified as PASS. Coverage: PASS.

### 4.5 B4 — Healthy Control

Fixture (db_b4): post-migration healthy state in schema `mig`. Objects: `f_sql_std`, `f_sql_str`, `f_plpgsql`, `f_dynamic`, `p_proc`, `v_t`, plus `f_healthy` whose body contains a line comment `-- migrated from src schema; harmless mention src. in comment` and a string literal `'src.old'`, while referencing `mig.t`. All objects execute successfully (value 2 / CALL OK / view count 2).

- Validator output: `overall: PASS`, 7 objects, 7 PASS, 0 BLOCKED.
- `f_healthy`: `PASS`, `broken_matches: 0`, `dynamic_with_old: false`.

Conclusion: The validator does not produce BLOCKED merely because a benign string or schema name appears in unrelated text (comment or string literal). No false positive observed. Coverage: PASS.

### 4.6 B5 — Repeatability

Validator run twice on identical states:

- db_b3 (BLOCKED state): byte-identical JSON output across two runs.
- db_b4 (PASS state): byte-identical JSON output across two runs.

Conclusion: Stable output on fixed input. Repeatability: PASS.

### 4.7 Validator limitations (explicit)

1. The validator is experimental and disposable; it is not a production validator and is not committed.
2. It discovers only functions, procedures and views in non-system schemas. It does not inspect rules, policies, triggers, constraints, default expressions, or arbitrary objects.
3. Text scanning uses `prosrc` (body only) for functions. For SQL-standard body functions, `prosrc` is empty, so broken-reference detection relies on execution and on the regenerated definition; catalog relation deps are not re-verified by the validator.
4. Dynamic SQL detection is limited to `EXECUTE`, `format(`, `||`, `concat` with the old schema name inside a string literal. It does not detect runtime-constructed schema names (concatenation producing `src`, stored names in tables, parameterized names), which remain UNRESOLVED by static analysis.
5. Underscore-containing identifiers (e.g. `src_mirror`, `count_src_parents`) are not detected by the `old.` qualifier scan, because the qualifier is absent; they remain a known false-negative class from P2.12.
6. The validator assumes the old schema name is passed as an argument and is a simple identifier. It does not attempt to infer rename mappings.
7. Healthy-control coverage is one small fixture; it does not prove absence of false positives for all benign text patterns.

## 5. Classification Summary

| Scenario | Result |
|---|---|
| A1 Namespace separation (qualified) | PASS WITH CONDITIONS (owner namespace != target; target captured only via relation dep for SQL-standard body) |
| A2 Namespace separation (unqualified) | PASS WITH CONDITIONS (same pattern; search_path stale after rename) |
| B1 Stale search_path detection | PASS |
| B2 Procedure direct + dynamic detection | PASS |
| B3 Broken + Unresolved never PASS | PASS |
| B4 Healthy control no false positive | PASS |
| B5 Repeatability | PASS |

## 6. Acceptance Criteria Check

1. Namespace of owner function distinguished from namespace of target schema: YES (§3.3, §3.4 show only owner namespace recorded; target captured via relation dep).
2. Catalog dependency compared with actual function behavior before/after rename: YES (§3.5).
3. Stale search_path scenario covered by validator: YES (§4.2, BLOCKED).
4. Procedure direct and dynamic covered or limitation stated: YES (§4.3, both detected).
5. Broken reference and unresolved dependency never PASS: YES (§4.4).
6. Healthy sample receives PASS with no documented false positive: YES (§4.5).
7. Repeated validator run on fixed input produces stable output: YES (§4.6).
8. Validator limitations and out-of-scope items recorded: YES (§4.7).

## 7. Overall Decision

Candidate C (Trust Anchor / Backup Ledger) remains BLOCKED.

P2.12.2 confirms and sharpens P2.12.1: the namespace dependency in `pg_depend` is the owner schema and must not be mistaken for a body dependency on the target schema. Only SQL-standard body (BEGIN ATOMIC) functions record a target dependency, as a relation dependency on the target table, and those survive schema rename automatically. String-body, PL/pgSQL and dynamic SQL record no target dependency and break after rename. The experimental validator now covers stale search_path, procedures (direct and dynamic), broken and unresolved references, healthy control (no false positive) and repeatability. The remaining blockers from P2.12 (inventory false negatives for underscore identifiers, runtime-constructed names, stored names, Aiven compatibility, DROP data loss, application dependency) remain unaddressed. Candidate C overall remains BLOCKED.

## 8. Cleanup

After evidence collection, the disposable cluster was stopped and all test databases dropped:

- Databases dropped: `db_a2`, `db_a3`, `db_b1`, `db_b2`, `db_b3`, `db_b4`.
- Cluster stopped: `pg_ctl -D /tmp/p2122/data stop`.
- `/tmp/p2122` removed.
- Experimental validator and fixtures were under `/tmp/p2122` and are deleted with it.
- Pre-existing untracked files (`b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch`) were not touched.

## 9. Publication

Only `docs/audits/phase_b1_p2_12_2_validator_coverage.md` is committed on branch `review/phase-b1-p2-12-2-validator-coverage`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
EOF
echo "written"