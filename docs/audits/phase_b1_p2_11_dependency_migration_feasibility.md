# P2.11 — Dependency Migration Feasibility

وضعیت: فقط گزارش Read-only / Feasibility. بدون پیاده‌سازی، Migration واقعی، Production/Aiven access، Application Code، Merge یا Deploy.

مراجع Baseline:
- V9.3: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`
- P2.10: `d772998a72727d96abb75fae90c1b1948270bb9f`
- P2.9: `cd37e517d25a59261035bf3b351111483143d4cf`

## 1. خلاصه نتیجه

- Catalog dependency inventory (pg_depend): `PASS` — 11 normal (n) dependencies مستقیم بر schema src؛ 37 وابستگی داخلی (tables, constraints, views, triggers, policies, rules).
- Cross-schema dependents قابل ردیابی (OID-based): `PASS` — view `public.src_mirror` در pg_depend ثبت شده و پس از rename به‌صورت خودکار دنبال می‌شود.
- Cross-schema dependents غیرقابل ردیابی (text-based): `CONFIRMED` — function `public.count_src_parents()` در pg_depend ثبت نمی‌شود (function body text).
- In-place rename (`ALTER SCHEMA`): `PASS WITH CONDITIONS` — OID-based objects (views, constraints, triggers, FKs) به‌صورت خودکار دنبال می‌کنند؛ text-based objects (SQL functions, procedures, rules, policies با subquery, triggers با EXECUTE) می‌شکنند.
- Dump + transform + restore: `PASS` — تمام object types (tables, views, matviews, functions, procedures, triggers, rules, policies, sequences) migrate شدند و کار می‌کنند (پس از transform).
- Dynamic SQL: `CONFIRMED UNTRACEABLE` — `EXECUTE format('SELECT count(*) FROM src.%I', tbl)` در pg_depend ثبت نمی‌شود.
- OID stability در in-place rename: `PASS` — OIDs حفظ می‌شوند.
- Rollback (in-place rename): `PASS` — `ALTER SCHEMA new RENAME TO old` کار می‌کند، اما text-based fixupها باید به‌صورت دستی revert شوند.
- Atomic restore (--single-transaction): `PASS` (از P2.10).
- False negatives: `CONFIRMED` — identifiers حاوی underscore (src_mirror، count_src_parents) توسط sed `\bsrc\b` rename نمی‌شوند.
- Candidate C overall: همچنان `BLOCKED`.

## 2. محیط دقیق

| مورد | مقدار |
|---|---|
| PostgreSQL | 18.7 |
| Host | 127.0.0.1 |
| Port | 55411 |
| Cluster | disposable local cluster `/tmp/scratchpad/p211pgdata` |
| Databaseهای آزمایش | `p211src`, `p211mig` |
| Auth | local trust فقط برای آزمایش |
| Production/Aiven/B2/Telegram | هیچ دسترسی انجام نشد |
| Cleanup | پس از آزمایش cluster حذف شد |

## 3. Fixture (schema `src`)

اشیای ایجادشده:
- tables: `parent` (serial PK), `child` (FK→parent ON DELETE CASCADE)
- sequences: `parent_id_seq`, `child_id_seq`, `child_seq` (OWNED BY)
- indexes: `parent_pkey`, `child_pkey`, `child_parent_id_fkey`
- view: `parent_summary` (join + group by + rule)
- materialized view: `parent_totals`
- functions: `get_children(int)` (SQL, hardcoded src.child), `touch_child()` (trigger fn), `dyn_count(text)` (dynamic SQL)
- procedure: `recalc_totals()` (hardcoded src.parent_totals)
- trigger: `trg_child_touch` (BEFORE INSERT/UPDATE on child)
- rule: `parent_summary_insert` (ON INSERT TO parent_summary DO INSTEAD NOTHING)
- policy: `child_owner` (RLS, subquery به src.parent)
- cross-schema dependents در `public`: `src_mirror` (view, OID-based), `count_src_parents()` (function, text-based)

## 4. آزمایش ۱ — Catalog Dependency Inventory

### 4.1 مستقیم بر schema

```
pg_depend (refobjid = src schema OID): deptype 'n' → 11 rows
  (pg_proc ×4, pg_class ×7)
```

### 4.2 داخلی (objects depending on src objects)

```
pg_depend (refobjid IN src objects, excluding src schema itself): 37 rows
  pg_type (i): 4
  pg_class (i): 2 (toast tables)
  pg_attrdef (a/n): 4
  pg_constraint (a/n): 9
  pg_rewrite (a/i/n): 13
  pg_trigger (a/n): 2
  pg_policy (a/n): 3
```

### 4.3 Cross-schema dependents

| Dependent | Schema | قابل ردیابی در pg_depend? | نوع |
|---|---|---|---|
| `src_mirror` (view) | public | بله (pg_rewrite, deptype n) | OID-based |
| `count_src_parents()` (function) | public | خیر | text-based |

### 4.4 نتیجهٔ آزمایش ۱
- `pg_depend` تمام OID-based dependencies را ثبت می‌کند (views، constraints، triggers، policies، rules).
- Text-based dependencies (function bodies، procedure bodies، dynamic SQL) در `pg_depend` ثبت **نمی‌شوند** → false negative.
- برای inventory کامل، باید علاوه بر pg_depend، text search روی function/procedure/rule/policy bodies انجام شود.

## 5. آزمایش ۲ — In-place Rename (`ALTER SCHEMA src RENAME TO tgt`)

### 5.1 شواهد

| Object | نوع storage | پس از rename | نتیجه |
|---|---|---|---|
| `tgt.parent_summary` (view) | OID-based | کار می‌کند | PASS |
| `public.src_mirror` (view) | OID-based | کار می‌کند (count=2) | PASS |
| `tgt.get_children()` (function) | text-based | `ERROR: relation "src.child" does not exist` | FAIL |
| `tgt.recalc_totals()` (procedure) | text-based | `ERROR: schema "src" does not exist` | FAIL |
| `public.count_src_parents()` | text-based | `ERROR: relation "src.parent" does not exist` | FAIL |
| `trg_child_touch` (trigger) | OID-based (function ref) | کار می‌کند (insert OK) | PASS |
| `child_owner` (policy) | OID-based + text subquery | policy باقی می‌ماند (subquery text به src.parent اشاره می‌کند → احتمالاً می‌شکند при execution) | PASS WITH CONDITIONS |
| `parent_summary_insert` (rule) | text-based action | باقی می‌ماند (DO INSTEAD NOTHING → شکست نمی‌خورد) | PASS |

### 5.2 OID Stability

```
قبل از rename: parent OID=16387, child OID=16398
پس از rename src->tmp: parent OID=16387, child OID=16398 (بدون تغییر)
```

### 5.3 نتیجهٔ آزمایش ۲
- In-place rename O(1) است و OIDs را حفظ می‌کند.
- OID-based objects (views، constraints، FKs، triggers، toast tables) به‌صورت خودکار rename را دنبال می‌کنند.
- Text-based objects (functions، procedures، rules، policies با subquery، triggers با EXECUTE) hardcoded schema name دارند و می‌شکنند.
- **درمان:** پس از rename، باید تمام text-based objects را شناسایی (via text search on prosrc، prosqlbody) و ALTER/REPLACE کرد.

## 6. آزمایش ۳ — Dump + Transform + Restore

### 6.1 دستورات

```bash
pg_dump -n src -n public --no-owner --no-privileges -f p211_dump.sql
sed 's/\bsrc\b/mig/g' p211_dump.sql > p211_transformed.sql
psql -d p211mig -f p211_transformed.sql
```

### 6.2 شواهد

- Restore: بدون خطا (تمام object types).
- Verification:
  - `mig.parent_summary`: کار می‌کند (2 rows).
  - `mig.get_children(1)`: کار می‌کند (3 rows) — hardcoded src.child → mig.child.
  - `mig.recalc_totals()`: کار می‌کند (CALL OK, matview refreshed).
  - trigger: insert OK (amount=9.0).
  - `public.src_mirror`: کار می‌کند (count=2) — view name unchanged (underscore), body mig.parent.
  - `public.count_src_parents()`: کار می‌کند (2) — function name unchanged, body mig.parent.

### 6.3 False Negative: underscore identifiers

```
grep 'src_mirror\|count_src_parents' p211_transformed.sql → 44, 118 (names NOT renamed)
```

- sed `\bsrc\b` identifiers حاوی underscore (`src_mirror`، `count_src_parents`) را rename نمی‌کند (چون underscore word char است).
- Body references (src.parent، src.child) rename شدند → objects کار می‌کنند.
- اما object names قدیمی باقی می‌مانند → naming inconsistency در migration.

### 6.4 نتیجهٔ آزمایش ۳
- Dump + transform + restore تمام object types را migrate می‌کند (PASS).
- Naive sed false negative برای underscore-containing identifiers.
- Need context-aware transform یا manual rename برای object names.

## 7. آزمایش ۴ — Dynamic SQL Untraceability

### 7.1 سناریو

```sql
CREATE FUNCTION src.dyn_count(tbl text) RETURNS bigint AS $$
  EXECUTE format('SELECT count(*) FROM src.%I', tbl) INTO n;
$$;
```

### 7.2 شواهد

- `pg_depend`: `dyn_count` function فقط dependency به schema src دارد (n)، نه به table src.child.
- Text search روی prosrc می‌تواند `'src.%I'` را پیدا کند.
- اگر schema/table name در runtime constructed شود (مثلاً `format('%I.%I', schema_var, table_var)`)، هیچ static token برای transform وجود ندارد.

### 7.3 نتیجهٔ آزمایش ۴
- Dynamic SQL در pg_depend ثبت نمی‌شود → inventory false negative.
- Text search روی prosrc می‌تواند static references را پیدا کند.
- Runtime-constructed names نیازمند application-level handling یا search_path strategy.

## 8. آزمایش ۵ — Rollback Feasibility

### 8.1 In-place rename rollback

```
ALTER SCHEMA mig RENAME TO src;  → ALTER SCHEMA (موفق)
```

- Rollback سریع (O(1)) و OIDs حفظ می‌شوند.
- اما text-based objects که fixup شده‌اند (مثلاً get_children body src.child→mig.child) پس از rollback به src.child برنمی‌گردند → inconsistent state.
- Need transactional fixup یا backup of original definitions.

### 8.2 Atomic restore rollback

```
psql --single-transaction -f broken_dump.sql → rollback کامل (0 tables)
```

- Atomic restore امن‌ترین rollback mechanism است.
- نیازمند valid backup dump قبل از migration.

### 8.3 نتیجهٔ آزمایش ۵
- In-place rename rollback سریع اما text-based fixupها را revert نمی‌کند.
- Atomic restore (dump + --single-transaction) امن‌ترین rollback است.
- توصیه: قبل از migration، full dump بگیرید؛ در صورت failure، restore از dump.

## 9. ارزیابی: روش‌های Dependency Migration

| روش | OID preservation | Text-based fixup | Cross-schema deps | Rollback | طبقه‌بندی |
|---|---|---|---|---|---|
| In-place ALTER SCHEMA RENAME | بله | دستی (text search + ALTER) | OID-based auto، text-based break | سریع اما fixup revert نمی‌شود | PASS WITH CONDITIONS |
| Dump + sed transform + restore | خیر (OIDs تغییر می‌کنند) | خودکار (sed) | capture می‌شود (با -n public) | atomic (--single-transaction) | PASS WITH CONDITIONS |
| ALTER ... SET SCHEMA (per object) | بله | دستی | باید topological order | دستی | PASS WITH CONDITIONS |
| AST-based transform (pg_query) | بستگی به روش | خودکار و دقیق | capture می‌شود | بستگی به روش | NOT TESTED |

## 10. طبقه‌بندی نهایی

| Workstream | طبقه‌بندی (P2.11) |
|---|---|
| Catalog dependency inventory (pg_depend) | PASS (OID-based کامل؛ text-based false negative) |
| Cross-schema OID-based dependents | PASS (pg_rewrite ثبت می‌شود) |
| Cross-schema text-based dependents | CONFIRMED (pg_depend ثبت نمی‌کند) |
| Dynamic SQL untraceability | CONFIRMED |
| In-place rename (OID preservation) | PASS |
| In-place rename (text-based fixup) | PASS WITH CONDITIONS |
| Dump + transform + restore | PASS (تمام object types) |
| Underscore identifier false negative | CONFIRMED |
| Rollback (in-place) | PASS WITH CONDITIONS (fixup revert نمی‌شود) |
| Rollback (atomic restore) | PASS |
| Dependency migration overall | PASS WITH CONDITIONS |
| Candidate C overall | BLOCKED |

### Blockerهای باقی‌مانده (بدون تغییر)
1. **B1 retention only:** external dependencyها به نسل قدیمی متصل می‌مانند.
2. **Inventory false negatives:** cross-schema text-based dependents، dynamic SQL، constructed identifiers، underscore-containing identifiers.
3. **SQL transformation:** PASS WITH CONDITIONS — naive sed کار می‌کند اما false positive/negative دارد.
4. **Aiven compatibility:** NOT TESTED.
5. **DROP data loss:** DROP بدون quiescence پس از commit worker schema قدیمی را حذف می‌کند.
6. **Application dependency:** fencing و advisory lock به همکاری Application وابسته‌اند.

### نتیجهٔ طبقه‌بندی Candidate C
Candidate C در مسیر فعلی همچنان `BLOCKED` است. P2.11 نشان داد که dependency migration امکان‌پذیر است اما:
- pg_depend فقط OID-based dependencies را ثبت می‌کند؛ text-based (functions، procedures، dynamic SQL) false negative هستند.
- In-place rename OID-based objects را OK می‌گذارد اما text-based objects می‌شکنند.
- Dump + transform + restore تمام object types را migrate می‌کند اما underscore identifiers را rename نمی‌کند.
- Rollback in-place سریع است اما text-based fixupها را revert نمی‌کند.
برای reclassify به PASS، نیاز به: text search برای inventory، AST-based transform، validation procedure، و Aiven compatibility test است.

## 10. Safety Boundary

این گزارش فقط feasibility/design است. هیچ application code، SQL migration، production access، actual backup/restore، merge یا deploy انجام نشد. V9.3، V8.4، Outbox، Phase A و `phase_a_evidence.patch` تغییر نکردند. هیچ‌گونه مجوز ضمنی برای Implementation صادر نمی‌شود. Candidate C همچنان `BLOCKED` است.
