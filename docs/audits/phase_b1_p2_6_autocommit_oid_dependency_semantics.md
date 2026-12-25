# P2.6 — Autocommit OID Verification and Dependency Semantics

وضعیت: فقط گزارش Read-only / Feasibility. بدون پیاده‌سازی، Migration، Production/Aiven access، Backup/Restore واقعی، Merge یا Deploy.

مراجع Baseline:
- V9.3: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`
- P2.4: `4fac4585dbe555758e06124753a472e8481f550f`
- P2.5: `1b6e9f859fdbce96861aa7ecfcf484f4ec55a3ff`

## 1. خلاصه نتیجه

- Workstream A1 (Autocommit واقعی، session خالی، بدون transaction باز حین activation): `PASS` — UPDATE به schema جدید می‌رود.
- Workstream A1 (Autocommit اما با transaction باز حین activation، مثلاً pg_sleep): `BLOCKED` — stale syscache باعث می‌شود UPDATE به schema قدیمی برود.
- Workstream A2 (Transaction صریح باز حین activation، READ COMMITTED): `BLOCKED` — stale syscache باعث می‌شود UPDATE به schema قدیمی برود (write گم می‌شود).
- Workstream B1 (نگهداری schema قدیمی): `BLOCKED` — فقط retention، activation-safe نیست. External dependencyها به نسل قدیمی متصل می‌مانند.
- Workstream B2 (Inventory queryها): `PASS WITH CONDITIONS` — `pg_depend` برای dependencyهای مستقیم معتبر است؛ text search best-effort با false negative مستند.
- Candidate C overall (روش فعلی): `BLOCKED`.

## 2. محیط دقیق

| مورد | مقدار |
|---|---|
| PostgreSQL | 18.7 |
| Host | 127.0.0.1 |
| Port | 55460 |
| Cluster | disposable local cluster `/tmp/scratchpad/p26pgdata` |
| Database | `p26target` |
| Roles | `outbox_owner`, `restore_login`, `activation_login`, `worker_login`, `staging_owner` |
| Auth | local trust فقط برای آزمایش |
| Production/Aiven/B2/Telegram | هیچ دسترسی انجام نشد |
| Cleanup | پس از آزمایش cluster حذف شد |

## 3. Workstream A — Autocommit Target Identity

### 3.1 روش آزمایش

برای هر سناریو موارد زیر ثبت شد:
- `search_path` و `current_schemas(true)` قبل و بعد از Activation
- OID جدول `outbox.protected_data` قبل و بعد از Activation (با `to_regclass` و query مستقیم `pg_class`/`pg_namespace`)
- OID جدول قدیمی و جدید با نام schema و relation
- برای هر UPDATE مشخص شد کدام OID واقعاً هدف قرار گرفته (با بررسی دادهٔ نهایی در هر دو schema)
- وضعیت prepared statement، cursor و transactionهای باز

### 3.2 A1 — سناریوی اول: session با transaction باز حین activation (pg_sleep)

**سناریو:**
- Session worker (autocommit): `SELECT value WHERE id=2` → `two`؛ `pg_sleep(5)`؛ سپس بعد از activation: `UPDATE outbox.protected_data SET value='autocommit-write'`؛ `SELECT`.
- Activation (شروع 1 ثانیه بعد): rename schemas.

**شواهد (OID tracking):**

قبل از activation (session worker):
```
pg_class OIDs (before):
  outbox         | protected_data | 16391
  outbox_staging | protected_data | 16401
search_path: "$user", public
current_schemas(true): {pg_catalog,public}
to_regclass('outbox.protected_data'): outbox.protected_data
prepared statements: (0 rows)
```

بعد از activation (session worker، همان session):
```
pg_class OIDs (after):
  outbox         | protected_data | 16391   ← هنوز OID قدیمی!
  outbox_staging | protected_data | 16401
to_regclass('outbox.protected_data'): outbox.protected_data
prepared statements: (0 rows)
open transactions: (0 rows)   ← اما در لحظهٔ pg_sleep transaction باز بود
UPDATE: UPDATE 1
SELECT after update: autocommit-write
```

دادهٔ نهایی:
```
outbox (new, OID 16401)     : id=2 = restored-two   (untouched)
outbox_previous (old, OID 16391): id=2 = autocommit-write
```

**نتیجهٔ A1 (session با open tx):** UPDATE به schema **قدیمی** (OID 16391، که به `outbox_previous` rename شده) رفت. Write به schema قدیمی نوشته شد و اگر `DROP SCHEMA ... CASCADE` اجرا شود، گم می‌شود. prepared statement و cursor وجود نداشت. علت: transaction باز (pg_sleep) حین activation باعث stale syscache شد؛ sinval پردازش نشد.

### 3.3 A1 — سناریوی دوم: autocommit واقعی (session خالی، بدون transaction باز حین activation)

**سناریو:**
- Session worker (autocommit): `SELECT value WHERE id=2` → `two`؛ سپس `\! sleep 6` (session کاملاً idle، هیچ transaction باز نیست)؛ activation در حین sleep اجرا می‌شود؛ سپس `UPDATE outbox.protected_data SET value='autocommit-write'`؛ `SELECT`.

**شواهد (OID tracking):**

قبل از activation:
```
pg_class OIDs (before):
  outbox         | protected_data | 16416
  outbox_staging | protected_data | 16426
to_regclass('outbox.protected_data'): outbox.protected_data
```

بعد از activation (session worker، همان session، idle بود):
```
pg_class OIDs (after):
  outbox          | protected_data | 16426   ← OID جدید به‌درستی
  outbox_previous | protected_data | 16416
to_regclass('outbox.protected_data'): outbox.protected_data
prepared statements: (0 rows)
open transactions: (0 rows)
UPDATE: UPDATE 1
SELECT after update: autocommit-write
```

دادهٔ نهایی:
```
outbox (new, OID 16426)     : id=2 = autocommit-write   ← UPDATE به new رفت
outbox_previous (old, OID 16416): id=2 = two   (untouched)
```

**نتیجهٔ A1 (autocommit واقعی):** UPDATE به schema **جدید** (OID 16426) رفت. Write گم نشد. `search_path` و `current_schemas(true)` تغییر نکردند. هیچ prepared statement یا transaction باز وجود نداشت. Autocommit واقعی (بدون transaction باز حین activation) به‌درستی به schema جدید resolve می‌شود.

### 3.4 A2 — Transaction صریح باز حین activation (READ COMMITTED)

**سناریو:**
- Session worker: `BEGIN`؛ `SELECT value WHERE id=2` → `two`؛ `pg_sleep(5)`؛ سپس بعد از activation: `UPDATE outbox.protected_data SET value='explicit-tx-write'`؛ `SELECT`؛ `COMMIT`.
- Activation (شروع 1 ثانیه بعد): rename + drop old.

**شواهد (OID tracking):**

قبل از activation:
```
pg_class OIDs (before):
  outbox         | protected_data | 16426
  outbox_staging | protected_data | 16436
to_regclass('outbox.protected_data'): outbox.protected_data
```

بعد از activation (هنوز در همان transaction):
```
pg_class OIDs (after):
  outbox         | protected_data | 16426   ← هنوز OID قدیمی (stale syscache)
  outbox_staging | protected_data | 16436
to_regclass('outbox.protected_data'): outbox.protected_data
prepared statements: (0 rows)
UPDATE: UPDATE 1
SELECT after update: explicit-tx-write
COMMIT: موفق
```

دادهٔ نهایی (پس از drop old):
```
outbox (new): id=2 = restored-two   (untouched — write گم شد)
outbox_previous: dropped (با write داخلش)
```

**نتیجهٔ A2:** در یک transaction صریح که قبل از activation باز شده، حتی در READ COMMITTED، `pg_class` state قدیمی را نشان می‌دهد (stale syscache). `outbox` به schema **قدیمی** (OID 16426) resolve می‌شود. UPDATE write را به schema قدیمی می‌نویسد. وقتی `DROP SCHEMA ... CASCADE` اجرا می‌شود (پس از COMMIT)، write **گم می‌شود** (lost write)، نه stale write به schema جدید.

این با ادعای P2.5 (بخش 3.3) متفاوت است: P2.5 ادعا کرد final table (new outbox) مقدار `old-tx-write` را نشان داد (stale write به schema جدید). آزمایش P2.6 با OID tracking نشان داد که در واقع write به schema قدیمی می‌رود و گم می‌شود. session خودش write را می‌بیند (به‌دلیل stale cache)، اما دادهٔ نهایی در schema جدید تحت تأثیر قرار نمی‌گیرد.

### 3.5 تحلیل: چرا P2.5 و P2.6 متفاوت‌اند؟

| عامل | P2.5 | P2.6 |
|---|---|---|
| Transaction باز حین activation | بله (pg_sleep) | بله (pg_sleep / explicit BEGIN) |
| syscache state | stale | stale (تأیید شد با OID) |
| UPDATE target | گزارش شد: new schema | تأیید شد: **old schema** |
| نتیجهٔ نهایی | گزارش شد: stale write به new | تأیید شد: lost write به old (drop) |

علت تفاوت گزارش: P2.5 از OID tracking استفاده نکرد و نتیجهٔ `SELECT` session (که به‌دلیل stale cache مقدار write را برمی‌گرداند) را به‌عنوان نوشتن به schema جدید تفسیر کرد. P2.6 با بررسی مستقیم دادهٔ هر دو schema نشان داد که write در واقع به schema قدیمی رفته است.

### 3.6 طبقه‌بندی Workstream A

- **A1 (autocommit واقعی، idle):** `PASS` — UPDATE به schema جدید می‌رود. Write گم نمی‌شود.
- **A1 (autocommit + open tx حین activation):** `BLOCKED` — stale syscache باعث write به schema قدیمی می‌شود.
- **A2 (explicit tx باز حین activation):** `BLOCKED` — stale syscache باعث write به schema قدیمی می‌شود (lost write).

**اصلاح نتیجهٔ P2.5:** ادعای «autocommit باعث write به schema قدیمی می‌شود» فقط وقتی transaction باز حین activation وجود داشته باشد صادق است، نه در autocommit واقعی (idle). ادعای «stale write به schema جدید» در P2.5 نیاز به اصلاح دارد: در واقع write به schema قدیمی می‌رود (lost write).

## 4. Workstream B — Dependency Semantics

### 4.1 Fixture

- `outbox.protected_data` (نسل قدیمی): OID 16456، داده `one`, `two`
- `outbox_staging.protected_data` (نسل جدید): OID 16466، داده `restored-one`, `restored-two`
- `external_schema.external_ref`: جدول با FK به `outbox.protected_data(id)` (confrelid = 16456)
- `external_schema.external_view`: view که از `outbox.protected_data` می‌خواند
- `external_schema.dyn_func`: function با dynamic SQL literal (`EXECUTE 'SELECT ... FROM outbox.protected_data'`)
- `external_schema.dyn_func2`: function با constructed name (`EXECUTE format('... FROM %I.protected_data', sch)`)

### 4.2 B1 — نگهداری schema قدیمی (بدون drop)

Activation فقط rename انجام داد (بدون drop). نتایج:

**FK (confrelid):**
```
قبل: confrelid = 16456 (outbox.protected_data)  [نسل قدیمی]
بعد: confrelid = 16456 (outbox_previous.protected_data)  [هنوز نسل قدیمی]
```
FK به نسل جدید (OID 16466) منتقل **نشد**. همچنان به نسل قدیمی (OID 16456) متصل است.

**View definition:**
```
قبل: SELECT ... FROM outbox.protected_data
بعد: SELECT ... FROM outbox_previous.protected_data  [PostgreSQL خودکار rewrite کرد]
```
View به نسل جدید منتقل **نشد**. همچنان نسل قدیمی را می‌خواند.

**رفتار (خواندن از external_view):**
```
external_view → id=1 value='one', id=2 value='two'  [دادهٔ نسل قدیمی، نه restored-one/restored-two]
```

**رفتار (FK enforcement):**
- Insert `outbox_id=999` → FK violation (999 در نسل قدیمی وجود ندارد)
- Insert `outbox_id=2` → موفق (2 در نسل قدیمی وجود دارد)

**نتیجهٔ B1:** نگهداری schema قدیمی حذف فوری وابستگی‌ها را متوقف می‌کند، اما external dependencyها **به نسل جدید منتقل نمی‌شوند**. FK و View همچنان به نسل قدیمی (OID 16456) متصل می‌مانند. خواندن/نوشتن از مسیر external object همچنان به نسل قدیمی می‌رسد.

**طبقه‌بندی B1:** `BLOCKED` — فقط retention، activation-safe نیست. B1 را نمی‌توان «Dependency-Safe» اعلام کرد.

### 4.3 B2 — Inventory queryها و false negativeها

**پرسش‌های پیشنهادی P2.5 (بخش 4.3):**

1. **FK query (information_schema):** قبل از activation (schema هنوز `outbox`) کار می‌کند. اما بعد از rename، `ccu.table_schema` به `outbox_previous` تغییر می‌کند و query با فیلتر `ccu.table_schema = 'outbox'` نتیجه‌ای برنمی‌گرداند (false negative بعد از rename). باید قبل از activation اجرا شود یا با هر دو نام بررسی شود.

2. **pg_views text search:** view مستقیم (`external_view`) که definition شامل `outbox.protected_data` است، پیدا می‌شود. اما viewهایی که به‌صورت غیرمستقیم (مثلاً از طریق function یا CTE) به جدول اشاره می‌کنند ممکن است پیدا نشوند.

3. **pg_proc text search:** function با literal text (`dyn_func`) پیدا می‌شود. اما function با constructed name (`dyn_func2` که از `format('%I.protected_data', sch)` استفاده می‌کند) **پیدا نمی‌شود** (false negative). همچنین query باید `prokind <> 'a'` فیلتر داشته باشد، وگرنه روی aggregate functionها fail می‌شود (`pg_get_functiondef` روی aggregate خطا می‌دهد).

4. **pg_depend (OID-based):** authoritative برای dependencyهای مستقیم:
   - FK `external_ref_outbox_id_fkey` (deptype 'n') ✓
   - View `external_view` rule `_RETURN` (deptype 'n') ✓
   - اما dynamic SQL references (`dyn_func`, `dyn_func2`) را **پیدا نمی‌کند** (چون در creation time parse نمی‌شوند و OID dependency ثبت نمی‌شود).

**محدودیت‌های مستند:**
- `pg_views` text search: فقط viewهایی که definition شامل literal schema-qualified name است را پیدا می‌کند. Indirect references (function calls، CTEها، subqueryها) را ممکن است از دست بدهد.
- `pg_proc` body text search: dynamic SQL با constructed names را پیدا نمی‌کند. همچنین aggregate/functionهای خاص باعث خطا می‌شوند (نیاز به `prokind` filter).
- `pg_depend` OID-based: authoritative برای direct dependencies (FK, view, rule, trigger, constraint) اما dynamic SQL references را پیدا نمی‌کند.
- Object typeهای دیگر (type، operator، cast، rule، trigger، policy، default value، FDW) باید جداگانه بررسی شوند؛ هیچ‌کدام از queryهای پیشنهادی P2.5 اینها را پوشش نمی‌دهند.

**طبقه‌بندی B2:** `PASS WITH CONDITIONS` — `pg_depend` برای direct dependencyها معتبر است. Text search best-effort است و false negative مستند شده. ادعای پوشش کامل نداشته باشید.

## 5. نتایج P2.5 که نیاز به اصلاح دارند

1. **Autocommit claim (P2.5 بخش 3.5):** P2.5 ادعا کرد «در حالت autocommit، UPDATE بعد از activation به schema قدیمی می‌رود». P2.6 نشان داد که این فقط وقتی transaction باز حین activation وجود داشته باشد صادق است. در autocommit واقعی (session خالی)، UPDATE به schema جدید می‌رود. ادعای P2.5 باید اصلاح شود: علت stale cache از transaction باز است، نه autocommit per se.

2. **Explicit-tx claim (P2.5 بخش 3.3):** P2.5 ادعا کرد «final table (new outbox) مقدار old-tx-write را نشان داد (stale write به schema جدید)». P2.6 با OID tracking نشان داد که write در واقع به schema قدیمی می‌رود و گم می‌شود (lost write)، نه stale write به schema جدید. session خودش write را می‌بیند (stale cache)، اما دادهٔ نهایی در schema جدید `restored-two` می‌ماند.

3. **B1 as Dependency-Safe (P2.5 بخش 4.2):** P2.5 B1 را به‌عنوان گزینهٔ ساده معرفی کرد. P2.6 نشان داد B1 فقط retention است، نه activation-safe. External dependencyها به نسل قدیمی متصل می‌مانند.

## 6. طبقه‌بندی نهایی

| Workstream | طبقه‌بندی |
|---|---|
| A1 (autocommit واقعی، idle) | PASS |
| A1 (autocommit + open tx حین activation) | BLOCKED |
| A2 (explicit tx باز حین activation) | BLOCKED |
| B1 (نگهداری schema) | BLOCKED (retention only) |
| B2 (Inventory queries) | PASS WITH CONDITIONS |
| Candidate C overall (روش فعلی) | BLOCKED |

### Blockerها

1. **Stale syscache / open transactions:** هر session که transaction باز حین activation داشته باشد، می‌تواند به schema قدیمی write کند (lost write). `ALTER SCHEMA RENAME` منتظر transactionهای باز نمی‌ماند و sinval را پردازش نمی‌کند تا transaction بسته شود.
2. **B1 retention only:** external dependencyها به نسل قدیمی متصل می‌مانند. نگهداری schema قدیمی write/read را به نسل قدیمی هدایت می‌کند، نه نسل جدید.
3. **Inventory false negatives:** text search و pg_depend هر دو false negative دارند (dynamic SQL، constructed names، other object types).

### شرایط رفع blocker

1. Quiescence/fencing mechanism: قبل از activation، تمام transactionهای active drain شوند.
2. یک روش activation جایگزین که external dependencyها را به نسل جدید منتقل کند (B3 recreate یا B4 view layer).
3. Inventory robust: ترکیب `pg_depend` (direct) + text search (best-effort) + manual review برای dynamic SQL.
4. SQL transformation همچنان BLOCKED (P2.5 Workstream C).

## 7. Safety Boundary

این گزارش فقط feasibility/design است. هیچ application code، SQL migration، production access، actual backup/restore، merge یا deploy انجام نشد. V9.3، V8.4، Outbox، Phase A و `phase_a_evidence.patch` تغییر نکردند. Candidate C هنوز مبنای اصلاح V9.3 نیست تا blockerهای بالا حل شوند. هیچ‌گونه مجوز ضمنی برای Implementation صادر نمی‌شود. Candidate C همچنان `BLOCKED` است.
