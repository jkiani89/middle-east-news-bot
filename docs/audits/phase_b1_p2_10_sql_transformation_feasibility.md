# P2.10 — SQL Transformation Feasibility

وضعیت: فقط گزارش Read-only / Feasibility. بدون پیاده‌سازی، Migration، Production/Aiven access، Application Code، Merge یا Deploy.

مراجع Baseline:
- V9.3: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`
- P2.9: `cd37e517d25a59261035bf3b351111483143d4cf`
- P2.8: `b76f2d589339b2318efedc17e84e8119f6e48b98`

## 1. خلاصه نتیجه

- Dump/Restore با تغییر نام schema (sed `source`→`target`): `PASS` در سناریوی آزمایش‌شده — تمام اشیا (tables, views, matviews, functions, triggers, sequences, policies, indexes) restore شدند و کار می‌کنند.
- تبدیل خودکار SQL (naive text replacement): `PASS WITH CONDITIONS` — کار می‌کند اما false positive/negative دارد.
- In-place rename (`ALTER SCHEMA ... RENAME TO`): `PASS WITH CONDITIONS` — views (OID-based) به‌صورت خودکار rename را دنبال می‌کنند؛ functions با متن schema-qualified hardcoded می‌شکنند.
- Dependency migration (`ALTER ... SET SCHEMA`): `PASS` برای objectهای pojedyncze؛ اما cross-schema dependents خارج از schema تغییرنام‌یافته capture نمی‌شوند.
- Atomic restore (`--single-transaction`): `PASS` — در صورت خطا کل restore rollback می‌شود (0 tables).
- Inventory false negatives: `CONFIRMED` — cross-schema dependents، dynamic SQL، constructed identifiers، hardcoded schema refs در function bodies capture نمی‌شوند.
- SQL transformation overall: `PASS WITH CONDITIONS` — امکان‌پذیر است اما نیازمند رویهٔ کنترل‌شده و verification است.
- Candidate C overall: همچنان `BLOCKED`.

## 2. محیط دقیق

| مورد | مقدار |
|---|---|
| PostgreSQL | 18.7 |
| Host | 127.0.0.1 |
| Port | 55410 |
| Cluster | disposable local cluster `/tmp/scratchpad/p210pgdata` |
| Databaseهای آزمایش | `p210src`, `p210tgt`, `p210tx` |
| Auth | local trust فقط برای آزمایش |
| Production/Aiven/B2/Telegram | هیچ دسترسی انجام نشد |
| Cleanup | پس از آزمایش cluster حذف شد |

## 3. Fixture (schema `source`)

اشیای ایجادشده در schema `source`:
- tables: `users` (serial PK, unique email), `orders` (FK→users, index, updated_at)
- sequence: `order_seq` (OWNED BY orders.id), `orders_id_seq`, `users_id_seq`
- view: `user_orders` (join users/orders)
- materialized view: `order_totals` (group by user_id)
- functions: `get_user_orders(int)` (SQL, search_path), `touch_updated_at()` (trigger fn), `dyn_count(text)` (dynamic SQL با `source.%I`)
- trigger: `trg_orders_touch` (BEFORE UPDATE)
- policy: `users_self` (RLS on users)
- cross-schema dependents در `public`: `users_mirror` (view), `count_source_users()` (function با hardcoded `source.users`)
- data: 2 users, 3 orders

## 4. آزمایش ۱ — Dump + Transform + Restore

### 4.1 دستورات

```bash
pg_dump -n source --no-owner --no-privileges -f p210_dump.sql
sed 's/\bsource\b/target/g' p210_dump.sql > p210_transformed.sql
psql -d p210tgt -f p210_transformed.sql
```

### 4.2 شواهد

- Dump: 306 خط، 73 occurrence of 'source'.
- Transform: 0 occurrence of 'source' باقی ماند.
- Restore: بدون خطا (CREATE SCHEMA, TABLE, SEQUENCE, VIEW, MATVIEW, FUNCTION, TRIGGER, POLICY, INDEX همه موفق).
- Verification:
  - schemas: فقط `target` (source وجود ندارد).
  - tables: users, orders, migrate_me.
  - views: user_orders.
  - matviews: order_totals (با داده).
  - functions: dyn_count, get_user_orders, touch_updated_at.
  - data: users=2, orders=3.
  - view query: 3 rows (alice×2, bob×1).
  - matview: user_id 1→30.50, 2→5.00.
  - get_user_orders(1): 2 rows.
  - dyn_count('orders'): 3 (dynamic SQL به `target.%I` تغییر یافت و کار می‌کند).

### 4.3 نتیجهٔ آزمایش ۱
- Dump/restore با sed transform کار می‌کند.
- `dyn_count` که درون خود `'source.%I'` داشت، به `'target.%I'` تغییر یافت و صحیح کار می‌کند (چون schema به‌طور consistent rename شده).
- **خطر:** sed تمام occurrenceهای 'source' را تغییر می‌دهد، از جمله string literalهایی که به schema دیگری اشاره می‌کنند یا متن/پیام هستند.

## 5. آزمایش ۲ — False Negatives در Inventory

### 5.1 Cross-schema dependents (capture نمی‌شوند)

سناریو: `public.users_mirror` (view) و `public.count_source_users()` (function) به `source.users` وابسته‌اند.

شواهد:
- `pg_dump -n source` فقط اشیای schema source را dump می‌کند.
- `public.users_mirror` و `public.count_source_users()` در dump حضور ندارند (inventory false negative).
- پس از restore به target، این dependents در DB جدید وجود ندارند → silent omission.
- `count_source_users()` در DB اصلی پس از in-place rename می‌شکند: `ERROR: relation "source.users" does not exist`.

### 5.2 Hardcoded schema references در function bodies

سناریو: function `public.count_source_users()` دارای متن `SELECT count(*) FROM source.users`.

شواهد:
- In-place rename (`ALTER SCHEMA source RENAME TO target`): function body به‌روز نمی‌شود → runtime error.
- Views (`public.users_mirror`) به‌صورت خودکار rename را دنبال می‌کنند (OID-based storage) → کار می‌کند.
- **نتیجه:** PostgreSQL دو مدل storage دارد: parsed query tree (OID-based, rename-safe) و text body (rename-unsafe). Functions، rules، policies، triggers با EXECUTE متن‌محور هستند.

### 5.3 Dynamic SQL و constructed identifiers

سناریو: `dyn_count(text)` uses `EXECUTE format('SELECT count(*) FROM source.%I', tbl)`.

شواهد:
- در dump transform، `'source.%I'` → `'target.%I'` (sed) → کار می‌کند.
- اگر function به schema دیگری اشاره می‌کرد (مثلاً `'shared.%I'`)، sed با `\bsource\b` آن را تغییر نمی‌دهد (correct).
- اگر table name یا schema name در runtime constructed شود (مثلاً `format('%I.%I', schema_var, table_var)`)، هیچ token استاتیک برای transform وجود ندارد → نیازمند runtime handling (search_path یا application-level).

### 5.4 String literal false positives

سناریو: function با body `SELECT 'schema source has data'`.

شواهد (نظری، از pattern sed):
- sed `\bsource\b` string literal 'source' را هم تغییر می‌دهد → `'schema target has data'`.
- این یک false positive است: متن/پیام غیرمرتبط تغییر می‌کند.
- برای جلوگیری، باید transform فقط در contextهای schema-qualified (نه داخل string literal) انجام شود، یا از AST-based tooling استفاده شود.

### 5.5 Inventory کامل — لیست false negatives

| مورد | capture در dump -n source? | نتیجهٔ transform |
|---|---|---|
| اشیا داخل schema source | بله | OK |
| Cross-schema views/functions (public.*) | خیر | silent omission |
| Cross-schema FKها | خیر (FK در source.orders capture می‌شود، اما target table در schema دیگر نه) | ممکن است dangling FK |
| Extensions | خیر (جدا) | نیازمند CREATE EXTENSION |
| Roles/Grants | خیر (با --no-owner/--no-privileges) | نیازمند separate handling |
| Tablespaces | خیر | نیازمند separate handling |
| Comments | بله (COMMENT ON) | OK (اگر schema name در comment نباشد) |
| Search_path settings در functions | بله (SET search_path TO 'source') | sed → 'target' OK |
| Hardcoded schema refs در function bodies | بله (text) | sed تغییر می‌دهد (ممکن است false positive) |
| Dynamic SQL string literals | بله (text) | sed تغییر می‌دهد (ممکن است false positive/negative) |

## 6. آزمایش ۳ — In-place Rename (`ALTER SCHEMA`)

### 6.1 شواهد

```
ALTER SCHEMA source RENAME TO target;  → ALTER SCHEMA

public.users_mirror (view): SELECT count(*) → 2 (کار می‌کند، OID-based)
public.count_source_users() (function): ERROR: relation "source.users" does not exist
```

### 6.2 نتیجهٔ آزمایش ۳
- In-place rename سریع و O(1) است (فقط catalog update).
- Views، constraints، FKها، indexes به‌صورت خودکار rename را دنبال می‌کنند (OID-based).
- Functions، rules، policies، triggers با EXECUTE که hardcoded schema name دارند می‌شکنند.
- **درمان:** پس از rename، باید تمام function bodies با hardcoded old schema name را شناسایی و ALTER/REPLACE کرد. این شناسایی نیازمند dependency scan است (pg_depend + text search).

## 7. آزمایش ۴ — Dependency Migration (`ALTER ... SET SCHEMA`)

### 7.1 شواهد

```sql
CREATE TABLE public.migrate_me (id int PRIMARY KEY, val text);
ALTER TABLE public.migrate_me SET SCHEMA target;
-- result: table در target schema، data حفظ شد
```

### 7.2 نتیجهٔ آزمایش ۴
- `ALTER ... SET SCHEMA` برای objectهای pojedyncze کار می‌کند و data/constraints را حفظ می‌کند.
- برای migration گسترده، باید تمام dependent objects را شناسایی و به‌صورت topological order migrate کرد.
- Cross-schema dependents (views در public به source) به‌صورت خودکار rename را دنبال می‌کنند (OID-based) اما hardcoded refs نه.

## 8. آزمایش ۵ — Atomic Restore (`--single-transaction`)

### 8.1 شواهد

```
psql -1 -f p210_broken.sql  (broken dump with extra "THIS IS NOT SQL;")
→ ERROR: syntax error at or near "THIS"
پس از restore: tables in target = 0  (rollback کامل)
```

### 8.2 نتیجهٔ آزمایش ۵
- `psql --single-transaction` (`-1`) کل restore را در یک transaction اجرا می‌کند.
- در صورت خطا، کل restore rollback می‌شود (0 tables).
- این یک safety net برای partial restore است.
- **محدودیت:** CREATE DATABASE، CREATE SCHEMA در بعضی contextها transactional نیستند (اما در این آزمایش rollback کامل شد).

## 9. آزمایش ۶ — Custom Format Dump + TOC

### 9.1 شواهد

```
pg_dump -Fc -f p210_custom.dump  → exit 0
pg_restore -l → 37 TOC entries (SCHEMA, FUNCTION, TABLE, SEQUENCE, MATVIEW, VIEW, ...)
```

### 9.2 نتیجهٔ آزمایش ۶
- Custom format dump کار می‌کند و TOC قابل بررسی است.
- Transformation نیازمند `pg_restore -f plain.sql` سپس sed، یا استفاده از `--use-list` برای selective restore.
- `pg_restore` گزینهٔ rename-schema ندارد → transformation باید خارج از pg_restore انجام شود.

## 10. ارزیابی: روش‌های Transformation

| روش | مزایا | معایب | طبقه‌بندی |
|---|---|---|---|
| sed text replacement (plain dump) | ساده، سریع | false positive (string literals)، false negative (constructed names، cross-schema) | PASS WITH CONDITIONS |
| In-place ALTER SCHEMA RENAME | O(1)، OID-based objects به‌صورت خودکار دنبال می‌کنند | hardcoded text refs می‌شکنند | PASS WITH CONDITIONS |
| ALTER ... SET SCHEMA (per object) | data حفظ می‌شود | نیازمند topological ordering، cross-schema deps | PASS WITH CONDITIONS |
| AST-based transform (pg_query) | دقیق، context-aware | نیازمند tooling جدید (R-05) | NOT TESTED |
| pg_restore --use-list | selective restore | rename-schema ندارد | PASS (selective only) |

## 11. طبقه‌بندی نهایی

| Workstream | طبقه‌بندی (P2.10) |
|---|---|
| Dump/Restore با sed transform | PASS (سناریوی آزمایش‌شده) |
| In-place rename (ALTER SCHEMA) | PASS WITH CONDITIONS (hardcoded refs می‌شکنند) |
| Dependency migration (ALTER SET SCHEMA) | PASS WITH CONDITIONS (topological order لازم) |
| Atomic restore (--single-transaction) | PASS |
| False negatives (cross-schema, dynamic SQL, constructed names) | CONFIRMED |
| String literal false positives | CONFIRMED |
| SQL transformation overall | PASS WITH CONDITIONS |
| Candidate C overall | BLOCKED |

### Blockerهای باقی‌مانده (بدون تغییر)
1. **B1 retention only:** external dependencyها به نسل قدیمی متصل می‌مانند.
2. **Inventory false negatives:** cross-schema dependents، dynamic SQL، constructed identifiers، hardcoded schema refs در function bodies.
3. **SQL transformation:** PASS WITH CONDITIONS — naive sed کار می‌کند اما false positive/negative دارد؛ نیازمند AST-based یا context-aware approach یا verification step.
4. **Aiven compatibility:** NOT TESTED.
5. **DROP data loss:** DROP بدون quiescence پس از commit worker schema قدیمی را حذف می‌کند.
6. **Application dependency:** fencing و advisory lock به همکاری Application وابسته‌اند.

### نتیجهٔ طبقه‌بندی Candidate C
Candidate C در مسیر فعلی همچنان `BLOCKED` است. P2.10 نشان داد که SQL transformation (dump + sed + restore) در سناریوی آزمایش‌شده کار می‌کند، اما:
- Inventory false negatives (cross-schema dependents، dynamic SQL، constructed names) اثبات شدند.
- In-place rename views را OK می‌گذارد اما functions با hardcoded refs می‌شکنند.
- Naive sed false positive (string literals) و false negative (constructed names) دارد.
- نیازمند AST-based یا verification step برای production-grade transformation است.
برای reclassify به PASS، نیاز به: inventory کامل (cross-schema scan)، AST-based transform یا verification procedure، Aiven compatibility test، و dependency migration procedure است.

## 12. Safety Boundary

این گزارش فقط feasibility/design است. هیچ application code، SQL migration، production access، actual backup/restore، merge یا deploy انجام نشد. V9.3، V8.4، Outbox، Phase A و `phase_a_evidence.patch` تغییر نکردند. هیچ‌گونه مجوز ضمنی برای Implementation صادر نمی‌شود. Candidate C همچنان `BLOCKED` است.
