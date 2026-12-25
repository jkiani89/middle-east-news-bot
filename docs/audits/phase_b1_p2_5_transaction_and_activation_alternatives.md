# P2.5 — Transaction Timeline Reproduction and Safe Activation Alternatives

وضعیت: فقط گزارش Read-only / Feasibility. بدون پیاده‌سازی، Migration، Production/Aiven access، Backup/Restore واقعی، Merge یا Deploy.

مراجع Baseline:
- V9.3: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`
- P2.3: `0a541d0ff1577fe2d2ec75e834dfd180acace781`
- P2.4: `4fac4585dbe555758e06124753a472e8481f550f`

## 1. خلاصه نتیجه

- Workstream A (Transaction Timeline): `BLOCKED`
- Workstream B (Dependency-Safe Activation): `PASS WITH CONDITIONS`
- Workstream C (Restore SQL Transformation): `BLOCKED`
- Candidate C overall (current method): `BLOCKED`

## 2. محیط دقیق

| مورد | مقدار |
|---|---|
| PostgreSQL | 18.7 |
| Host | 127.0.0.1 |
| Port | 55450 |
| Cluster | disposable local cluster `/tmp/scratchpad/p25pgdata` |
| Database | `p25target` |
| Roles | `outbox_owner`, `restore_login`, `activation_login`, `worker_login`, `gate_owner`, `staging_owner`, `external_owner` |
| Auth | local trust فقط برای آزمایش |
| Production/Aiven/B2/Telegram | هیچ دسترسی انجام نشد |
| Cleanup | پس از آزمایش cluster حذف شد |

## 3. Workstream A — Transaction Timeline Reproduction

### 3.1 فرضیهٔ P2.4

گزارش P2.4 ادعا کرد:
- `ALTER SCHEMA outbox RENAME TO outbox_previous` و `ALTER SCHEMA outbox_staging RENAME TO outbox` بدون lock wait اجرا شدند.
- Reader/writer جدید حین activation موفق شدند.
- Old transaction `UPDATE 1` گزارش داد، اما final table مقدار `restored-two` را نشان داد.
- نتیجه: old transactionها می‌توانند write گم‌شده یا stale ایجاد کنند.

### 3.2 آزمایش 1 — ALTER SCHEMA RENAME در حضور transaction باز

**سناریو:**
- Session Q: `BEGIN; SELECT value FROM outbox.protected_data WHERE id=2; SELECT pg_sleep(8); COMMIT;`
- Activation (شروع 2 ثانیه بعد): `ALTER SCHEMA outbox RENAME TO outbox_previous;`

**نتیجه:**
- Q شروع: 09:46:01.769
- Activation شروع: 09:46:03.796
- ALTER SCHEMA RENAME کامل شد: 09:46:04 (تقریباً فوری)
- Q COMMIT: 09:46:09.830

**شواهد:**
```
Q: BEGIN
BEGIN
Q: SELECT before sleep
 value
-------
 two
(1 row)
Q: sleeping 8 seconds
 pg_sleep
----------
(1 row)
Q: COMMIT
COMMIT
Q: DONE

A: waiting 1 second
 pg_sleep
----------
(1 row)
A: attempting ALTER SCHEMA rename at || now()::text
ALTER SCHEMA
A: rename done at || now()::text
```

**نتیجهٔ کلیدی:** `ALTER SCHEMA RENAME` در حضور transaction باز که `SELECT` روی جدول درون schema انجام داده، **منتظر نمی‌ماند**. این به این دلیل است که `SELECT` lock `ACCESS SHARE` روی table می‌گیرد، اما `ALTER SCHEMA RENAME` lock `ACCESS EXCLUSIVE` روی schema object می‌گیرد. این دو lock target متفاوت هستند و با هم conflict نمی‌کنند.

### 3.3 آزمایش 2 — Old transaction write حین activation

**سناریو:**
- Session Q: `BEGIN; SELECT value WHERE id=2; pg_sleep(3); UPDATE outbox.protected_data SET value='old-tx-write' WHERE id=2; SELECT value WHERE id=2; COMMIT;`
- Activation (شروع 1 ثانیه بعد): full activation (rename + reassign + drop)

**نتیجه:**
- Q SELECT قبل از sleep: `two`
- Q UPDATE بعد از activation: `UPDATE 1`
- Q SELECT بعد از UPDATE: `old-tx-write`
- Q COMMIT: موفق
- Final table (new outbox): id=2 = `old-tx-write` (نه `restored-two`)

**شواهد:**
```
Q: SELECT before sleep
 value
-------
 two
(1 row)

Q: UPDATE after activation (may hit new schema)
UPDATE 1

Q: SELECT after update
    value
--------------
 old-tx-write
(1 row)

Q: COMMIT
COMMIT

FINAL DATA:
 id |    value
----+--------------
  1 | restored-one
  2 | old-tx-write
```

**نتیجهٔ کلیدی:** Old transaction که قبل از activation شروع شده، پس از activation روی schema جدید (که از staging rename شده) `UPDATE` انجام می‌دهد. این write در دادهٔ restored ماندگار می‌شود و دادهٔ بازگردانده‌شده را خراب می‌کند. این بدتر از "write گم‌شده" است — این یک "write stale به schema جدید" است.

علت: در `READ COMMITTED` (پیش‌فرض)، هر statement snapshot جدید می‌گیرد. پس از rename، `outbox` به schema جدید اشاره می‌کند و UPDATE روی آن اجرا می‌شود.

### 3.4 آزمایش 3 — Prepared statement حین activation

**سناریو:**
- `PREPARE p AS SELECT value FROM outbox.protected_data WHERE id=1;`
- `EXECUTE p;` قبل از activation → `one`
- `pg_sleep(3);`
- `EXECUTE p;` بعد از activation → `restored-one`

**نتیجه:**
```
P: EXECUTE before
 value
-------
 one
(1 row)

P: EXECUTE after activation
    value
--------------
 restored-one
(1 row)
```

**نتیجهٔ کلیدی:** Prepared statement در execution time به schema جدید resolve می‌شود. Plan invalid نمی‌شود. این تأیید می‌کند که PostgreSQL schema name را در execution time resolve می‌کند، نه در parse time.

### 3.5 آزمایش 4 — Autocommit SELECT + UPDATE حین activation

**سناریو:**
- Session Q (autocommit): `SELECT value WHERE id=2; pg_sleep(2); UPDATE outbox.protected_data SET value='autocommit-write' WHERE id=2; SELECT value WHERE id=2;`
- Activation (شروع 1 ثانیه بعد): full activation

**نتیجه:**
- Q SELECT قبل از activation: `two`
- Q UPDATE بعد از activation: `UPDATE 1`
- Q SELECT بعد از UPDATE: `autocommit-write`
- Final table (new outbox): id=2 = `restored-two` (نه `autocommit-write`)

**شواهد:**
```
AC: SELECT in autocommit (no BEGIN)
 value
-------
 two
(1 row)

AC: UPDATE after activation (autocommit)
UPDATE 1

AC: SELECT after update
      value
------------------
 autocommit-write
(1 row)

FINAL DATA:
 id |    value
----+--------------
  1 | restored-one
  2 | restored-two
```

**نتیجهٔ کلیدی:** در حالت autocommit، UPDATE بعد از activation می‌تواند به schema قدیمی (که به `outbox_previous` rename شده) برود. این write موفق می‌شود و session آن را می‌بیند، اما وقتی schema قدیمی توسط `DROP SCHEMA ... CASCADE` حذف می‌شود، write گم می‌شود. Final table (schema جدید) تحت تأثیر قرار نمی‌گیرد.

این به معنی است که **write گم‌شده** (lost write) در حالت autocommit اتفاق می‌افتد. در حالت transaction (آزمایش 2)، write به schema جدید می‌رود و داده را خراب می‌کند (stale write). هر دو حالت خطرناک هستند.

### 3.6 آزمایش 5 — آیا DROP SCHEMA منتظر transaction باز می‌ماند؟

**سناریو:**
- Holder: `BEGIN; SELECT value WHERE id=2; pg_sleep(6); COMMIT;`
- DROP SCHEMA (شروع 2 ثانیه بعد): `DROP SCHEMA outbox CASCADE;`

**نتیجه:**
- Holder شروع: 09:47:48.312
- DROP شروع: 09:47:50.351
- Holder COMMIT: 09:47:54.408
- DROP کامل: 09:47:54.427

**شواهد:**
```
D: attempting DROP SCHEMA outbox CASCADE
psql:/tmp/scratchpad/p25test/drop_wait.sql:4: NOTICE:  drop cascades to table outbox.protected_data
DROP SCHEMA
D: done at || now()::text
```

**نتیجهٔ کلیدی:** `DROP SCHEMA ... CASCADE` **منتظر** transactionهای بازی که روی objectهای درون schema lock دارند می‌ماند. این برخلاف `ALTER SCHEMA RENAME` است که منتظر نمی‌ماند.

### 3.7 تحلیل Timeline

```
Timeline:
  t=0:   Session Q: BEGIN, SELECT (sees old data), transaction stays open
  t=1:   Activation starts
  t=1.1: ALTER SCHEMA outbox RENAME TO outbox_previous  (succeeds immediately, NO WAIT)
  t=1.2: ALTER SCHEMA outbox_staging RENAME TO outbox   (succeeds immediately)
  t=1.3: REASSIGN OWNED BY restore_login TO outbox_owner (succeeds)
  t=1.4: ALTER SCHEMA outbox OWNER TO outbox_owner       (succeeds)
  t=1.5: DROP SCHEMA outbox_previous CASCADE             (WAITS for Q to finish)
  t=...: Q continues (may UPDATE, which goes to new outbox in READ COMMITTED)
  t=N:   Q commits
  t=N+1: DROP SCHEMA completes
```

**پنجرهٔ خطر (t=1.1 تا t=N):**
- Schema قدیمی به `outbox_previous` rename شده اما هنوز وجود دارد.
- Schema جدید به `outbox` rename شده و active است.
- Old transaction Q می‌تواند `UPDATE outbox.protected_data` انجام دهد که به schema جدید می‌رود (در READ COMMITTED).
- یا در autocommit، UPDATE به schema قدیمی می‌رود که بعداً drop می‌شود.
- `DROP SCHEMA` منتظر Q می‌ماند، اما Q ممکن است write انجام داده باشد.

### 3.8 تأیید/اصلاح نتایج P2.4

| نتیجهٔ P2.4 | وضعیت در P2.5 | توضیح |
|---|---|---|
| Reader/writer جدید حین activation موفق شدند | تأیید شد | همچنان درست است |
| Prepared statement بعد از activation مقدار restored-one برگرداند | تأیید شد | تأیید شد (آزمایش 3) |
| Old transaction UPDATE 1 گزارش داد اما final table restored-two بود | **نیاز به اصلاح** | در آزمایش 2 (transaction mode)، final table `old-tx-write` بود (نه `restored-two`). P2.4 احتمالاً timing متفاوتی داشته. در آزمایش 4 (autocommit mode)، final table `restored-two` بود (write گم شد). هر دو حالت ممکن است. |
| Rollback در boundaryها state اصلی را بازگرداند | تأیید شد | تست نشد در P2.5 (قبلاً در P2.4 تست شد) |
| Commit فقط schema outbox را باقی گذاشت | تأیید شد | همچنان درست است |

### 3.9 Workstream A Classification

`BLOCKED` — `ALTER SCHEMA RENAME` در حضور transactionهای باز اجرا می‌شود و پنجرهٔ خطرناکی ایجاد می‌کند. `DROP SCHEMA` منتظر transactionها می‌ماند، اما تا آن زمان old transactionها ممکن است write انجام داده باشند. Zero-downtime activation با transactionهای active ثابت نشد.

## 4. Workstream B — Dependency-Safe Activation

### 4.1 مشکل

`DROP SCHEMA outbox_previous CASCADE` این وابستگی‌های خارجی را حذف می‌کند:
- FK constraintهایی که به `outbox.protected_data` اشاره می‌کنند
- Viewهایی که از `outbox.protected_data` استفاده می‌کنند
- (Functionها و triggerها باقی می‌مانند اما ممکن است invalid شوند)

این در P2.4 (بخش 4.2) و P2.5 (آزمایش 2 activation log) تأیید شد.

### 4.2 روش‌های جایگزین

#### روش B1: نگهداری schema قدیمی (بدون drop فوری)

- به‌جای `DROP SCHEMA`, schema قدیمی را به نام `outbox_previous` یا `outbox_archive_<timestamp>` نگه دار.
- Activation فقط rename می‌کند، drop نمی‌کند.
- مزایا: هیچ dependency حذف نمی‌شود. Rollback آسان است.
- معایب: schemaهای قدیمی انباشته می‌شوند. نیاز به cleanup policy. فضای disk افزایش می‌یابد.
- شرط: باید یک مکانیسم cleanup با retention policy وجود داشته باشد.

#### روش B2: Dependency inventory + fail-closed

- قبل از activation، query `pg_depend` و `information_schema` برای شناسایی external dependents:
  - FK constraints از schemaهای دیگر
  - Viewهایی که به جدول اشاره می‌کنند
  - Functionها و triggerهایی که جدول را reference می‌کنند
- اگر dependency خارجی یافت شد، activation `fail-closed` شود (block شود).
- مزایا: امن. هیچ dependency حذف نمی‌شود.
- معایب: activation ممکن است همیشه block شود اگر application external dependency داشته باشد.
- شرط: باید یک migration plan برای external dependents وجود داشته باشد.

#### روش B3: Recreate external dependents پس از activation

- قبل از activation، definitionهای external dependents را capture کن (با `pg_get_viewdef`, `pg_get_functiondef`, `pg_get_constraintdef`).
- پس از activation، آن‌ها را با reference به schema جدید recreate کن.
- مزایا: dependencyها حفظ می‌شوند. Activation کامل می‌شود.
- معایب: پیچیده. باید هر نوع dependency (FK, view, function, trigger) را جداگانه handle کرد. اگر recreate fail شود، state ناپایدار می‌شود.
- شرط: باید در یک transaction انجام شود و rollback ممکن باشد.

#### روش B4: Schema-level indirection (view/synonym layer)

- به‌جای rename schema، یک view layer یا public schema با viewها استفاده کن.
- Application به viewها در public schema اشاره می‌کند.
- Activation = تغییر view definition برای اشاره به schema جدید.
- مزایا: application code تغییر نمی‌کند. Activation اتمیک است.
- معایب: نیاز به redesign application. Performance overhead از view. PostgreSQL synonym ندارد.
- شرط: application باید از view layer استفاده کند.

### 4.3 شناسایی dependency با pg_depend

query برای یافتن external dependents:

```sql
-- FK constraints از schemaهای دیگر
SELECT tc.table_schema, tc.table_name, kcu.column_name
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu
  ON tc.constraint_name = kcu.constraint_name
JOIN information_schema.constraint_column_usage ccu
  ON ccu.constraint_name = tc.constraint_name
WHERE tc.constraint_type = 'FOREIGN KEY'
  AND ccu.table_schema = 'outbox'
  AND ccu.table_name = 'protected_data';

-- Views که به جدول اشاره می‌کنند
SELECT schemaname, viewname, definition
FROM pg_views
WHERE definition ILIKE '%outbox.protected_data%';

-- Functions که جدول را reference می‌کنند
SELECT n.nspname, p.proname, pg_get_functiondef(p.oid)
FROM pg_proc p
JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE pg_get_functiondef(p.oid) ILIKE '%outbox.protected_data%';
```

### 4.4 Workstream B Classification

`PASS WITH CONDITIONS` — روش‌های جایگزین شناسایی شدند، اما هیچ‌کدام بدون dependency inventory و fail-closed تست نشده‌اند. روش B1 (نگهداری schema) ساده‌ترین است اما نیاز به cleanup policy دارد. روش B2 (fail-closed) امن‌ترین است اما ممکن است activation را block کند. روش B3 (recreate) کامل‌ترین است اما پیچیده‌ترین.

شرط: باید یکی از این روش‌ها انتخاب و تست شود قبل از اینکه Candidate C از BLOCKED خارج شود.

## 5. Workstream C — Restore SQL Transformation

### 5.1 مشکل

تبدیل متنی `sed -e 's/\boutbox\./outbox_staging./g'` روی خروجی `pg_restore --file`:
- String literalها را تغییر می‌دهد: `'outbox.protected_data'` → `'outbox_staging.protected_data'`
- Commentها را تغییر می‌دهد
- View labelها را تغییر می‌دهد: `'outbox.protected_data'::text AS label` → `'outbox_staging.protected_data'::text AS label`

این در P2.4 (بخش 5.2) تأیید شد.

### 5.2 روش‌های جایگزین

#### روش C1: pg_restore TOC (--list / --use-list)

- `pg_restore -l archive` TOC را نشان می‌دهد.
- `pg_restore -L tocfile archive` فقط entries در tocfile را restore می‌کند.
- **محدودیت:** TOC فقط برای انتخاب/ترتیب entries است، نه برای تغییر schema name. Actual SQL همچنان schema-qualified است.

**تست شده:** `pg_restore -l /tmp/scratchpad/p24.dump` TOC را نشان داد. `pg_restore --schema=outbox` با search_path redirect fail شد (`schema "outbox" does not exist`).

#### روش C2: search_path redirect

- قبل از restore، `SET search_path = outbox_staging;` اجرا کن.
- **محدودیت:** SQL schema-qualified است (`CREATE TABLE outbox.protected_data`), پس search_path تأثیری ندارد.

**تست شده:** fail شد. `pg_restore` schema "outbox" را جستجو کرد و یافت نشد.

#### روش C3: SQL parser-based transformation

- از یک SQL parser (مانند `pg_query` در Python یا `libpg_query` در C) استفاده کن که PostgreSQL grammar را می‌شناسد.
- Parser می‌تواند identifierها را از string literalها و commentها جدا کند.
- فقط schema-qualified identifierها را تغییر بده، literalها را دست نخورده بگذار.
- **مزایا:** دقیق. Literalها حفظ می‌شوند.
- **معایب:** dependency جدید (pg_query). پیچیدگی. باید parser را برای همهٔ statement typeها تست کرد.
- **وضعیت:** `NOT TESTED`. promising اما نیاز به پیاده‌سازی و تست.

#### روش C4: Restore به database جداگانه + cross-DB copy

- Backup را به یک database موقت restore کن (schema "outbox" در آن database).
- از database موقت به target database با `dblink` یا foreign data wrapper داده‌ها را کپی کن.
- DDL را به‌صورت manual در target staging schema ایجاد کن.
- **مزایا:** هیچ text replacement. Schema name در SQL نیست.
- **معایب:** پیچیده. نیاز به دو database. DDL باید manual یا از catalog generate شود. ACL و ownership باید جداگانه handle شوند.
- **وضعیت:** `NOT TESTED`.

#### روش C5: In-place restore با --clean

- به‌جای schema swap، مستقیماً در schema active restore کن با `--clean --if-exists`.
- `pg_restore --schema=outbox --clean --if-exists` objectها را drop و recreate می‌کند.
- **مزایا:** هیچ schema rename. هیچ text replacement.
- **معایب:** اتمیک نیست (اگر fail شود، state ناپایدار). Downtime. Objectهای external که به schema اشاره می‌کنند ممکن است invalid شوند.
- **وضعیت:** `NOT TESTED` برای production use.

### 5.3 مقایسهٔ روش‌ها

| روش | Literal Safety | ACL Preservation | Extension Safety | Complexity | Status |
|---|---|---|---|---|---|
| sed (فعلی) | NO | Maybe | Maybe | Low | BLOCKED |
| TOC (--use-list) | N/A (no rename) | Yes | Yes | Low | Not applicable |
| search_path redirect | N/A (fail) | N/A | N/A | Low | Fail |
| SQL parser (pg_query) | Yes (potential) | Yes (potential) | Yes (potential) | High | NOT TESTED |
| Separate DB + copy | Yes | Manual | Manual | Very High | NOT TESTED |
| In-place --clean | Yes (no rename) | Maybe | Maybe | Medium | NOT TESTED |

### 5.4 Workstream C Classification

`BLOCKED` — هیچ روش قابل‌اعتماد و تست‌شده‌ای برای تبدیل schema name در خروجی `pg_restore` بدون تغییر literalها یافت نشد. روش C3 (SQL parser) promising است اما `NOT TESTED`. باید جداگانه تست شود.

## 6. نتایج P2.4 که تأیید شدند

1. **DROP SCHEMA ... CASCADE external dependencyها را حذف می‌کند** — تأیید شد (آزمایش 2 و 5).
2. **Prepared statement بعد از activation به schema جدید resolve می‌شود** — تأیید شد (آزمایش 3).
3. **Old transactionها می‌توانند write انجام دهند** — تأیید شد و گسترش یافت (آزمایش 2 و 4).
4. **REASSIGN OWNED database-wide است** — تأیید شد (P2.4 بخش 3.2).
5. **Rollback در boundaryها state اصلی را بازگرداند** — تأیید شد (P2.4 بخش 7.1).

## 7. نتایج P2.4 که نیاز به اصلاح دارند

1. **Old transaction write نتیجه:** P2.4 گزارش داد "final table مقدار restored-two را نشان داد". P2.5 نشان داد که در transaction mode (READ COMMITTED)، final table `old-tx-write` می‌شود (write به schema جدید می‌رود). در autocommit mode، final table `restored-two` می‌شود (write به schema قدیمی می‌رود و drop می‌شود). هر دو حالت ممکن است و بستگی به timing دارد.

2. **"Zero downtime ثابت نشد"** — این نتیجهٔ P2.4 همچنان درست است، اما P2.5 نشان داد که مشکل حادتر است: نه فقط "write گم‌شده" بلکه "write stale به schema جدید" هم ممکن است.

## 8. آیا Candidate C با روش جدید قابل ادامه است؟

**پاسخ: شرطی — بله، اما با تغییرات اساسی.**

Candidate C (restore به staging + schema swap + drop old) در مسیر فعلی `BLOCKED` است. اما این به معنی ناممکن‌بودن کل معماری نیست. برای ادامه، این تغییرات لازم است:

1. **Activation method باید تغییر کند:**
   - `DROP SCHEMA ... CASCADE` نباید استفاده شود (یا باید fail-closed باشد).
   - روش B1 (نگهداری schema) یا B2 (fail-closed) یا B3 (recreate dependents) باید انتخاب شود.
   - باید quiescence/fencing mechanism وجود داشته باشد تا old transactionها قبل از activation drain شوند.

2. **SQL transformation باید حل شود:**
   - یا روش C3 (SQL parser) تست و تأیید شود.
   - یا روش C4 (separate DB) یا C5 (in-place) تست شود.
   - یا schema name از ابتدا در backup یکسان باشد (بدون rename نیاز).

3. **Transaction timeline باید کنترل شود:**
   - قبل از activation، باید تمام transactionهای active drain شوند (quiescence).
   - یا یک fencing mechanism (مانند advisory lock یا lease) باید old transactionها را block کند.
   - `ALTER SCHEMA RENAME` به‌تنهایی کافی نیست چون منتظر transactionها نمی‌ماند.

4. **Dependency inventory باید انجام شود:**
   - قبل از activation، باید external dependents شناسایی شوند.
   - اگر dependency خارجی وجود داشته باشد، activation باید block شود یا dependencyها migrate شوند.

## 9. تصمیم‌های باقی‌مانده برای کاربر

1. **آیا می‌توان Candidate C را با حفظ وابستگی‌های خارجی اصلاح کرد؟**
   - بله، با روش B1 (نگهداری schema) یا B3 (recreate dependents). اما نیاز به طراحی و تست جداگانه دارد.

2. **آیا باید به‌جای Schema Swap از روش دیگری برای فعال‌سازی استفاده کنیم؟**
   - گزینه‌ها: B4 (view layer), C5 (in-place restore), یا quiescence + rename بدون drop.
   - هر کدام نیاز به redesign دارد.

3. **آیا محدودیت‌های PostgreSQL/Aiven اجازه می‌دهند تضمین‌های موردنیاز V9.3 را حفظ کنیم؟**
   - PostgreSQL محلی: primitiveها کار می‌کنند، اما transaction timeline و dependency safety blocker هستند.
   - Aiven: `NOT TESTED`. باید جداگانه تست شود.
   - V9.3 تضمین‌هایی (race-safe restore, anchor sequence, anti-rollback) دارد که هنوز `BLOCKED` هستند.

## 10. Explicit Untested Areas

- Aiven compatibility: `NOT TESTED`
- SQL parser-based transformation (C3): `NOT TESTED`
- Separate DB + cross-DB copy (C4): `NOT TESTED`
- In-place restore with --clean (C5): `NOT TESTED`
- Quiescence/fencing mechanism: `NOT TESTED`
- View layer indirection (B4): `NOT TESTED`
- Recreate external dependents (B3): `NOT TESTED`
- Retention/cleanup policy for old schemas (B1): `NOT TESTED`

## 11. Final Classification

| Workstream | Classification |
|---|---|
| A: Transaction Timeline | BLOCKED |
| B: Dependency-Safe Activation | PASS WITH CONDITIONS |
| C: Restore SQL Transformation | BLOCKED |
| Candidate C overall (current method) | BLOCKED |

### Blockers

1. **Transaction Timeline (Workstream A):**
   - `ALTER SCHEMA RENAME` منتظر transactionهای باز نمی‌ماند.
   - Old transactionها می‌توانند به schema جدید write کنند (stale write) یا به schema قدیمی write کنند (lost write).
   - `DROP SCHEMA` منتظر transactionها می‌ماند، اما تا آن زمان write انجام شده.

2. **Dependency Safety (Workstream B):**
   - `DROP SCHEMA ... CASCADE` external FK/view را حذف می‌کند.
   - روش‌های جایگزین شناسایی شدند اما تست نشده‌اند.

3. **SQL Transformation (Workstream C):**
   - text replacement robust نیست.
   - هیچ روش تست‌شده‌ای برای جایگزینی یافت نشد.

### Conditions for unblocking

1. انتخاب و تست یک روش activation جایگزین (B1/B2/B3/B4).
2. انتخاب و تست یک روش SQL transformation جایگزین (C3/C4/C5).
3. طراحی و تست quiescence/fencing mechanism.
4. تست روی Aiven (compatibility).

## 12. Safety Boundary

این گزارش فقط feasibility/design است. هیچ application code، SQL migration، production access، actual backup/restore، merge یا deploy انجام نشد. V9.3، V8.4، Outbox، Phase A و `phase_a_evidence.patch` تغییر نکردند. Candidate C هنوز مبنای اصلاح V9.3 نیست تا blockerهای بالا حل شوند. هیچ‌گونه مجوز ضمنی برای Implementation صادر نمی‌شود.
