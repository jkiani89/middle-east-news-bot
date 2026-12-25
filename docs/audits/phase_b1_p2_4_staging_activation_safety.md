# P2.4 — Staging Activation Safety and Dependency Validation

وضعیت: فقط گزارش Read-only / Feasibility. بدون پیاده‌سازی، Migration، Production/Aiven access، Backup/Restore واقعی، Merge یا Deploy.

مراجع Baseline:
- V9.3: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`
- P2.2: `6572ca26e1f66bba4a4b2170609e6e09f0316099`
- P2.3: `0a541d0ff1577fe2d2ec75e834dfd180acace781`

## 1. خلاصه نتیجه

- Ownership Transfer: `PASS WITH CONDITIONS`
- External Dependency Safety: `BLOCKED` برای روش پیشنهادی `DROP SCHEMA ... CASCADE`
- Restore SQL Transformation: `BLOCKED` برای تبدیل متنی ساده (`sed`)
- Application Session and DDL Behavior: `PASS WITH CONDITIONS`
- Failure and Recovery: `PASS`
- نتیجهٔ کلی Candidate C: `BLOCKED` برای مسیر اجرای فعلی؛ این به معنی اثبات نشدن ناممکن‌بودن کل معماری نیست، بلکه دو blocker فنی باقی مانده‌اند.

Blockerهای اصلی:
1. تبدیل SQL خروجی `pg_restore --file` با replacement متنی، literalها و identifierها را تغییر می‌دهد.
2. `DROP SCHEMA outbox_previous CASCADE` وابستگی‌های خارجی (FK و View) را حذف می‌کند.

## 2. محیط دقیق

| مورد | مقدار |
|---|---|
| PostgreSQL | 18.7 |
| Host | 127.0.0.1 |
| Port | 55440 |
| Cluster | disposable local cluster `/tmp/scratchpad/p24pgdata` |
| Database | `p24target`, `p24source` |
| Roles | `outbox_owner`, `restore_login`, `activation_login`, `worker_login`, `gate_owner`, `staging_owner`, `external_owner` |
| Auth | local trust فقط برای آزمایش |
| Production/Aiven/B2/Telegram | هیچ دسترسی انجام نشد |
| Cleanup | پس از آزمایش cluster حذف شد |

## 3. Role و Ownership Model

### 3.1 وضعیت قبل از activation

- schema `outbox`: owner `outbox_owner`
- schema `outbox_staging`: owner `staging_owner`
- table `outbox_staging.protected_data`: owner `restore_login`
- table `unrelated.restore_owned`: owner `restore_login` (عمداً برای تست scope)
- external schema/table/view/function/trigger: owner `external_owner` یا postgres

### 3.2 شواهد ownership

قبل:

```text
outbox_staging | protected_data | restore_login
unrelated      | restore_owned  | restore_login
```

بعد از `REASSIGN OWNED BY restore_login TO outbox_owner`:

```text
outbox     | protected_data | outbox_owner
unrelated  | restore_owned  | outbox_owner
```

Schema owners:

```text
outbox    | staging_owner
unrelated | postgres
```

نتیجهٔ مهم:
- `REASSIGN OWNED` فقط objectهای متعلق به `restore_login` را منتقل می‌کند؛ schema owner را منتقل نمی‌کند.
- `REASSIGN OWNED` database-wide است و objectهای خارج از staging را هم تغییر می‌دهد.
- بنابراین نمی‌توان از `REASSIGN OWNED` بدون scope check استفاده کرد.
- schema `outbox_staging` باید جداگانه با `ALTER SCHEMA ... OWNER TO outbox_owner` منتقل شود.

### 3.3 Privilege boundary

- `restore_login` نباید member `staging_owner` یا `outbox_owner` باشد. membership حتی با `SET FALSE` privilegeها را inherit می‌کند.
- `restore_login` باید فقط direct `USAGE, CREATE` روی staging schema داشته باشد.
- `activation_login` برای `REASSIGN OWNED` باید DB owner یا superuser باشد. بدون این privilege، REASSIGN fail می‌شود.
- `ALTER SCHEMA ... OWNER TO` و revokeها باید توسط role ممتاز انجام شوند.

## 4. Dependency Safety

### 4.1 Fixtures خارجی

ایجاد شد:
- `external.external_view`: view با reference schema-qualified به `outbox.protected_data`
- `external.external_table.outbox_id`: FK به `outbox.protected_data(id)`
- `external.external_func()`: SQL function با reference به `outbox.protected_data`
- `external.external_trigger_func()` + trigger روی `external.external_table`
- `external.unqualified_view`: view با reference unqualified `protected_data` با `search_path=external,outbox`

### 4.2 نتیجهٔ activation

`DROP SCHEMA outbox_previous CASCADE` این notice را تولید کرد:

```text
drop cascades to table outbox_previous.protected_data
drop cascades to constraint external_table_outbox_id_fkey on table external.external_table
drop cascades to view external.external_view
drop cascades to view external.unqualified_view
```

پس از activation:

| Object خارجی | نتیجه |
|---|---|
| `external.external_table` | باقی ماند |
| `external.external_table_pkey` | باقی ماند |
| `external.external_view` | حذف شد |
| `external.unqualified_view` | حذف شد |
| FK `external_table_outbox_id_fkey` | حذف شد |
| `external.external_func()` | باقی ماند و بعد از activation روی جدول جدید کار کرد |
| `external.external_trigger_func()` + trigger | باقی ماند |

نتیجهٔ مهم:
- `DROP SCHEMA ... CASCADE` objectهای وابستهٔ خارجی را حذف می‌کند.
- این روش برای activation خودکار امن نیست.
- یک preflight dependency inventory یا dependency migration plan لازم است.

## 5. Restore SQL Transformation

### 5.1 روش آزمایش‌شده

```bash
pg_restore --schema=outbox --clean --if-exists --file=restore.sql source.dump
sed -e 's/\boutbox\./outbox_staging./g' ...
```

### 5.2 شواهد شکست

Fixture شامل string literal `'outbox.protected_data'` و comment بود. بعد از transformation:

```text
-- This string must not be changed: 'outbox_staging.protected_data'
RETURN 'outbox_staging.protected_data is a string, not a schema reference';
```

و view label:

```text
'outbox_staging.protected_data'::text AS label
```

اما reference واقعی schema هم درست transform شده بود. بنابراین replacement متنی نمی‌تواند literal و identifier را از هم جدا کند.

### 5.3 failure modeها

- تغییر string literalها
- تغییر commentها
- تغییر identifierهای schema-qualified
- حذف یا نادرستی `OWNER TO` statements
- ACL statements ممکن است با grantor نادرست fail شوند
- extension-related statements ممکن است خارج از schema هدف باشند و transform نشوند
- dependency references ممکن است literal یا identifier باشند و قابل تشخیص نباشند

نتیجه:
- تبدیل متنی فعلی `BLOCKED` است.
- یک parser/TOC-based method یا روشی بدون text replacement باید جداگانه تست شود.

## 6. Application Session and DDL Behavior

### 6.1 Reader/Writer حین activation

در آزمایش:
- Session A یک transaction باز قبل از activation داشت و 2 ثانیه sleep کرد.
- activation پس از commit Session A اجرا شد.
- در حین `pg_sleep(5)` activation:
  - reader جدید: `SELECT count(*)` موفق شد و 2 row برگرداند.
  - writer جدید: `UPDATE` موفق شد.

نتیجه:
- reader/writer جدید می‌توانند حین activation به schema جدید دسترسی داشته باشند.
- هیچ lock wait مشاهده نشد.
- این نشان می‌دهد activation به‌صورت کامل invisible نیست.

### 6.2 Prepared statement

Session با `PREPARE p AS SELECT value FROM outbox.protected_data WHERE id=1;` قبل از activation:
- بعد از activation، `EXECUTE p` موفق شد و `restored-one` برگرداند.

نتیجه:
- prepared statement invalid نشد.
- به نظر می‌رسد در execution time به object جدید resolve شد.

### 6.3 Old transaction write

Session Q قبل از activation:
- `SELECT value ... id=2` مقدار `two` را دید.
- بعد از activation، `UPDATE outbox.protected_data SET value='old-tx-write' WHERE id=2` گزارش `UPDATE 1` داد.
- اما final table مقدار `restored-two` را نشان داد، نه `old-tx-write`.

نتیجه:
- transaction قدیمی می‌تواند write به object قدیمی انجام دهد.
- این write در نتیجهٔ نهایی schema جدید دیده نشد.
- بنابراین old transactionها می‌توانند write گم‌شده یا stale ایجاد کنند.
- zero downtime ثابت نشد.

### 6.4 Classification

- Session behavior: `PASS WITH CONDITIONS`
- شرط: قبل از activation باید transactionها drain/quiesce شوند، یا مکانیسم fence/lease تضمین کند old transactionها نمی‌توانند write کنند.

## 7. Failure and Recovery

### 7.1 تست‌های rollback

 rollback بعد از این boundaryها انجام شد:
- بعد از REASSIGN
- بعد از rename schema قدیمی
- بعد از rename staging
- قبل از drop schema قدیمی
- حین metadata correction
- بلافاصله قبل از commit

نتیجه:
- در همهٔ موارد، schemaها به نام‌های اصلی برگشتند.
- هیچ partial activation مشاهده نشد.

### 7.2 commit

پس از commit کامل:
- فقط schema `outbox` باقی ماند.
- `outbox_staging` و `outbox_previous` حذف شدند.

### 7.3 Classification

- Failure and Recovery: `PASS`

## 8. Explicit Untested Areas

- Aiven compatibility: `NOT TESTED`
- Robust SQL transformation بدون text replacement: `NOT TESTED`
- Safe dependency migration برای external FK/view: `NOT TESTED`
- Zero-downtime activation با active transactionها: `NOT TESTED` / not demonstrated
- `activation_login` بدون DB ownership اما با scoped ownership transfer: `NOT TESTED`
- Extension-owned objects inside Outbox: `NOT TESTED`
- Prepared statements across connection pools در application runtime: `NOT TESTED`

## 9. Final Classification

| Area | Classification |
|---|---|
| Ownership Transfer | PASS WITH CONDITIONS |
| External Dependency Safety | BLOCKED |
| Restore SQL Transformation | BLOCKED |
| Application Session and DDL Behavior | PASS WITH CONDITIONS |
| Failure and Recovery | PASS |
| Candidate C overall (current method) | BLOCKED |

### Conditions / Blockers

1. Ownership:
   - `REASSIGN OWNED` database-wide است و schema owner را منتقل نمی‌کند.
   - activation باید ownership را فقط برای objectهای staging منتقل کند.
   - staging schema owner باید جداگانه به `outbox_owner` منتقل شود.
   - activation role باید DB owner/superuser یا معادل آن باشد.

2. Dependencies:
   - `DROP SCHEMA ... CASCADE` external FK/view را حذف می‌کند.
   - قبل از activation باید dependency inventory انجام شود.
   - یا external dependents باید migrate/recreate شوند، یا activation باید block شود.

3. SQL transformation:
   - text replacement robust نیست.
   - باید روشی بدون تغییر literalها تست شود.

4. Sessions:
   - old transactionها می‌توانند stale write ایجاد کنند.
   - قبل از activation باید transactions drain/quiesce شوند.

## 10. Safety Boundary

این گزارش فقط feasibility/design است. هیچ application code، SQL migration، production access، actual backup/restore، merge یا deploy انجام نشد. V9.3، V8.4، Outbox، Phase A و `phase_a_evidence.patch` تغییر نکردند. Candidate C هنوز مبنای اصلاح V9.3 نیست تا blockerهای بالا حل شوند.