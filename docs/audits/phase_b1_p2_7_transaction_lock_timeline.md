# P2.7 — Transaction Timeline and Lock Proof

وضعیت: فقط گزارش Read-only / Feasibility. بدون پیاده‌سازی، Migration، Production/Aiven access، Backup/Restore واقعی، Merge یا Deploy.

مراجع Baseline:
- V9.3: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`
- P2.6: `0c46be31c7fc4bf831bfa13b46dc4486457a1bfd`
- P2.5: `1b6e9f859fdbce96861aa7ecfcf484f4ec55a3ff`

## 1. خلاصه نتیجه

- Test A (Autocommit + `pg_sleep` هنگام Activation): Activation در حین sleep کامل می‌شود (بدون انتظار)، چون worker هیچ lock جدول/schema در حین `pg_sleep` نگه نمی‌دارد. پس از پایان sleep، sinval پردازش می‌شود و UPDATE به schema جدید می‌رود. Write گم نمی‌شود. `PASS` برای rename-only.
- Test B (Transaction صریح + `pg_sleep` هنگام Activation): Activation rename را بدون انتظار انجام می‌دهد (worker تنها AccessShareLock روی جدول نگه می‌دارد، نه schema). پس از پایان sleep، حتی داخل transaction باز، OID query و UPDATE به schema جدید resolve می‌شوند (sinval در مرز statement پردازش می‌شود). Write به schema جدید می‌رود. Write گم نمی‌شود. `PASS` برای rename-only.
- Test C (DROP SCHEMA ... CASCADE هنگام transaction باز worker): DROP منتظر می‌ماند (`AccessExclusiveLock` روی relation `protected_data`، `granted=f`) تا worker commit کند. Worker UPDATE قبل از DROP ثبت می‌شود، اما پس از DROP schema قدیمی (در این سناریو schema `outbox`) حذف می‌شود و دادهٔ نوشته‌شده از بین می‌رود. `BLOCKED` برای DROP بدون quiescence.
- Candidate C overall: همچنان `BLOCKED` (B1 retention-only، inventory false negatives، وابستگی به نسخهٔ PostgreSQL/Aiven برای sinval، و خطر DROP بدون drain).

## 2. محیط دقیق

| مورد | مقدار |
|---|---|
| PostgreSQL | 18.7 |
| Host | 127.0.0.1 |
| Port | 55470 |
| Cluster | disposable local cluster `/tmp/scratchpad/p27pgdata` |
| Socket | `/tmp/scratchpad/p27sock` |
| Database | `p27target` |
| Roles | `outbox_owner`, `staging_owner`, `restore_login`, `activation_login`, `worker_login` |
| Auth | local trust فقط برای آزمایش |
| Production/Aiven/B2/Telegram | هیچ دسترسی انجام نشد |
| Cleanup | پس از آزمایش cluster حذف می‌شود |

## 3. Fixture

```sql
CREATE SCHEMA outbox AUTHORIZATION outbox_owner;
CREATE TABLE outbox.protected_data (id bigint PRIMARY KEY, value text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
INSERT INTO outbox.protected_data (id,value) VALUES (1,'one'),(2,'two');

CREATE SCHEMA outbox_staging AUTHORIZATION staging_owner;
CREATE TABLE outbox_staging.protected_data (id bigint PRIMARY KEY, value text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
INSERT INTO outbox_staging.protected_data (id,value) VALUES (1,'restored-one'),(2,'restored-two');
```

OIDهای اولیه (Test A): `outbox.protected_data` = 16432 (ns 16431)، `outbox_staging.protected_data` = 16444 (ns 16443).

## 4. Test A — Autocommit و pg_sleep

### 4.1 هدف
مشخص کردن اینکه آیا در حالت autocommit واقعی، یک statement باز (`pg_sleep`) حین Activation باعث stale syscache می‌شود یا خیر. ثبت زمان شروع/پایان هر statement، OID واقعی relation، `pg_stat_activity` و `pg_locks`.

### 4.2 سناریو
- Worker (autocommit): `SELECT value ...` → `two`؛ `SELECT pg_sleep(6)` (statement باز ~6 ثانیه)؛ Activation ~2 ثانیه بعد rename را اجرا می‌کند؛ پس از sleep: OID query + `UPDATE outbox.protected_data SET value='autocommit-write-a'` + `SELECT`.
- Activation: capture before (pg_stat_activity, pg_locks, OIDs)، rename (`outbox`→`outbox_previous`, `outbox_staging`→`outbox`) در یک transaction، capture after.

### 4.3 شواهد (Test A — variant با OID query)

Worker log (کوتاه‌شده):
```
A_INIT   | 2026-12-22 10:21:11.88242+00
A_SELECT_BEFORE | 2026-12-22 10:21:11.887986+00 | two
A_SLEEP_START    | 2026-12-22 10:21:11.888301+00
A_SLEEP_END      | 2026-12-22 10:21:17.890572+00
A_OID_AFTER_SLEEP| 2026-12-22 10:21:17.890858+00
  outbox          | protected_data | 16444 | 16443   <- OID جدید (fresh)
  outbox_previous | protected_data | 16432 | 16431
A_TO_REGCLASS    | 2026-12-22 10:21:17.891982+00 | outbox.protected_data
A_UPDATE_START   | 2026-12-22 10:21:17.892297+00
UPDATE 1
A_UPDATE_DONE    | 2026-12-22 10:21:17.895685+00 | autocommit-write-a
```

Activation log (کوتاه‌شده):
```
ACT_BEFORE  | 2026-12-22 10:21:13.919865+00
pg_stat_activity: pid 26150 | active | Timeout | PgSleep | SELECT pg_sleep(6);
pg_locks (worker pid 26150): تنها virtualxid ExclusiveLock (granted=t). هیچ relation/schema lock.
OIDs before: outbox=16432, outbox_staging=16444
RENAME_START | 2026-12-22 10:21:14.125633+00
ALTER SCHEMA (هر دو) | RENAME_DONE 10:21:14.125933+00
ACT_COMMIT  | 2026-12-22 10:21:14.126847+00
OIDs after: outbox=16444, outbox_previous=16432
```

### 4.4 سناریوی variant (بدون OID query بین sleep و UPDATE)

Worker:
```
A2_SLEEP_START | 2026-12-22 10:21:58.039695+00
A2_SLEEP_END   | 2026-12-22 10:22:04.041286+00
A2_UPDATE_START| 2026-12-22 10:22:04.041713+00
UPDATE 1
A2_UPDATE_DONE | 2026-12-22 10:22:04.046628+00 | autocommit-write-a2
```
Activation rename: 10:22:00.275682–10:22:00.276034 (در حین sleep).

### 4.5 دادهٔ نهایی (Test A variant 1)
```
outbox (new, OID 16444)         : id=2 = autocommit-write-a
outbox_previous (old, OID 16432): id=2 = two   (untouched)
```
Variant 2: `outbox` = `autocommit-write-a2`، `outbox_previous` = `two`.

### 4.6 نتیجهٔ Test A
- Activation در حین `pg_sleep` کامل می‌شود؛ worker هیچ lock جدول/schema نگه نمی‌دارد → هیچ انتظاری نیست.
- پس از پایان sleep (مرز statement، commit statement)، sinval پردازش می‌شود و `outbox` به schema جدید resolve می‌شود.
- UPDATE به schema جدید می‌رود؛ Write گم نمی‌شود.
- `PASS` برای rename-only.

## 5. Test B — Transaction صریح

### 5.1 هدف
ثبت lockها و انتظارهای احتمالی وقتی worker یک transaction صریح باز نگه می‌دارد، Activation فقط rename را انجام می‌دهد، worker سپس UPDATE/SELECT/COMMIT می‌کند، و DROP بعد از COMMIT worker انجام می‌شود.

### 5.2 سناریو
- Worker: `BEGIN`; `SELECT value ...` → `two` (lock روی جدول)؛ `SELECT pg_sleep(10)`؛ پس از sleep: `UPDATE outbox.protected_data SET value='explicit-tx-write-b'`؛ `SELECT`; `COMMIT`.
- Activation (شروع ~2 ثانیه بعد): capture before (pg_stat_activity, pg_locks, OIDs)؛ rename در transaction؛ capture after.

### 5.3 شواهد (Test B)

Worker log:
```
B_BEGIN        | 2026-12-22 10:22:52.159731+00
B_SELECT       | 2026-12-22 10:22:52.162317+00 | two
B_SLEEP_START  | 2026-12-22 10:22:52.162648+00
B_SLEEP_END    | 2026-12-22 10:23:02.164179+00
B_UPDATE_START | 2026-12-22 10:23:02.164551+00
UPDATE 1
B_UPDATE_DONE  | 2026-12-22 10:23:02.166368+00 | explicit-tx-write-b
B_COMMIT       | 2026-12-22 10:23:02.168669+00
```

Activation log (کوتاه‌شده):
```
B_ACT_BEFORE | 2026-12-22 10:22:54.165001+00
pg_stat_activity: pid 26497 | active | Timeout | PgSleep | SELECT pg_sleep(10);
pg_locks (worker pid 26497):
  relation | AccessShareLock | t | protected_data     | outbox
  relation | AccessShareLock | t | protected_data_pkey| outbox
  (هیچ lock روی schema/namespace ثبت نشد)
OIDs before: outbox=16498, outbox_staging=16510
RENAME_ATTEMPT | 10:22:54.413481+00
RENAME_BEGIN   | 10:22:54.413515+00
ALTER SCHEMA (هر دو) | RENAME_DONE 10:22:54.413832+00
ACT_COMMIT     | 10:22:54.415226+00
OIDs after: outbox=16510, outbox_previous=16498
```

Monitor: هیچ `granted=f` مشاهده نشد؛ Activation بدون انتظار rename را انجام داد.

### 5.4 Test B variant (OID query داخل transaction باز)

Worker (B2) پس از sleep:
```
B2_OID_DURING_TX | 2026-12-22 10:24:15.895037+00
  outbox          | protected_data | 16543 | 16542   <- OID جدید (fresh، نه stale)
  outbox_previous | protected_data | 16531 | 16530
B2_UPDATE_START  | 2026-12-22 10:24:15.898281+00
UPDATE 1
B2_UPDATE_DONE   | 2026-12-22 10:24:15.899343+00 | explicit-tx-write-b2
```
Activation rename در حین sleep: 10:24:09.x (rename done قبل از sleep end).

### 5.5 دادهٔ نهایی (Test B)
```
outbox (new, OID 16510)         : id=2 = explicit-tx-write-b
outbox_previous (old, OID 16498): id=2 = two   (untouched)
```
Variant B2: `outbox` = `explicit-tx-write-b2`، `outbox_previous` = `two`.

### 5.6 نتیجهٔ Test B
- Worker تنها `AccessShareLock` روی جدول (و pkey) نگه می‌دارد؛ هیچ lock روی schema/namespace. بنابراین `ALTER SCHEMA RENAME` منتظر نمی‌ماند و rename در حین transaction باز worker انجام می‌شود.
- پس از پایان sleep (مرز statement)، sinval پردازش می‌شود؛ OID query و UPDATE به schema جدید resolve می‌شوند (stale cache مشاهده نشد).
- UPDATE به schema جدید می‌رود؛ Write گم نمی‌شود.
- `PASS` برای rename-only.

## 6. Test C — ترتیب واقعی DROP

### 6.1 هدف
تعیین اینکه آیا `DROP SCHEMA ... CASCADE` هنگام transaction باز worker منتظر می‌ماند، کدام lock باعث انتظار می‌شود، آیا UPDATE worker قبل از DROP ثبت می‌شود، و آیا پس از DROP دادهٔ نوشته‌شده حذف می‌شود.

### 6.2 سناریو
- Worker: `BEGIN`; `SELECT value ...` → `two`; `SELECT pg_sleep(10)`؛ پس از sleep: `UPDATE outbox.protected_data SET value='explicit-tx-write-c'`؛ `SELECT`; `COMMIT`.
- Activation (شروع ~2 ثانیه بعد): capture before؛ `DROP SCHEMA outbox CASCADE`; capture after.

### 6.3 شواهد (Test C)

Worker log:
```
C_BEGIN        | 2026-12-22 10:25:30.748462+00
C_SELECT       | 2026-12-22 10:25:30.750646+00 | two
C_SLEEP_START  | 2026-12-22 10:25:30.75089+00
C_SLEEP_END    | 2026-12-22 10:25:40.752199+00
C_UPDATE_START | 2026-12-22 10:25:40.752422+00
UPDATE 1
C_UPDATE_DONE  | 2026-12-22 10:25:40.753526+00 | explicit-tx-write-c
C_COMMIT       | 2026-12-22 10:25:40.755147+00
```

Activation log:
```
C_ACT_BEFORE | 2026-12-22 10:25:32.758931+00
pg_stat_activity: pid 27002 | active | Timeout | PgSleep | SELECT pg_sleep(10);
OIDs before: outbox=16564, outbox_staging=16576
DROP_ATTEMPT | 2026-12-22 10:25:32.919316+00
NOTICE: drop cascades to table outbox.protected_data
DROP_DONE    | 2026-12-22 10:25:40.758039+00   <- ~7.84 ثانیه انتظار
OIDs after: فقط outbox_staging=16576 (outbox حذف شد)
```

Monitor (iter 3–9):
```
27002 | active | Timeout | PgSleep
27024 | active | Lock | relation
27024 | relation | AccessExclusiveLock | f | protected_data   <- granted=false (منتظر)
```
پس از iter 10 (10:25:41.230): هر دو session پایان یافته‌اند (هیچ ردیفی).

### 6.4 نتیجهٔ Test C
- `DROP SCHEMA outbox CASCADE` منتظر می‌ماند: `AccessExclusiveLock` روی relation `protected_data` با `granted=f`، تا worker commit کند (worker COMMIT 10:25:40.755، DROP_DONE 10:25:40.758).
- lock باعث انتظار: `AccessExclusiveLock` روی جدول `protected_data` (worker یک `AccessShareLock` روی همان جدول نگه داشته است).
- UPDATE worker قبل از DROP ثبت می‌شود (C_UPDATE_DONE 10:25:40.753526 < DROP_DONE 10:25:40.758039).
- پس از DROP، schema `outbox` و جدول `protected_data` (با write `explicit-tx-write-c`) حذف می‌شوند. دادهٔ نوشته‌شده از بین می‌رود (`LOST`).
- `BLOCKED` برای DROP بدون drain/quiescence.

## 7. شواهد خلاصهٔ lock

| سناریو | worker lock در حین sleep | Activation | انتظار؟ |
|---|---|---|---|
| Test A | فقط `virtualxid ExclusiveLock` (هیچ table/schema lock) | rename | خیر |
| Test B | `AccessShareLock` روی `protected_data` + `protected_data_pkey` (relation)؛ هیچ schema/namespace lock | rename | خیر |
| Test C | `AccessShareLock` روی `protected_data` (relation) | `DROP SCHEMA ... CASCADE` | بله — `AccessExclusiveLock` روی `protected_data`، `granted=f`، ~7.84s |

## 8. تحلیل: چرا P2.6 و P2.7 متفاوت‌اند؟

P2.6 گزارش کرد که در حالت autocommit با transaction باز حین activation، UPDATE به schema قدیمی می‌رود (stale syscache)، و در حالت explicit transaction نیز write به schema قدیمی می‌رود (lost write). P2.7 با ثبت timeline دقیق نشان داد:

1. در حالت autocommit واقعی (بدون transaction باز)، UPDATE به schema جدید می‌رود (P2.6 PASS تأیید شد).
2. در حالت autocommit با `pg_sleep` حین activation، پس از پایان sleep (مرز statement)، sinval پردازش می‌شود و UPDATE به schema جدید می‌رود. stale cache مشاهده نشد (اصلاح ادعای P2.6 بخش 3.2).
3. در حالت explicit transaction با `pg_sleep` حین activation، rename بدون انتظار انجام می‌شود، و پس از پایان sleep، حتی داخل transaction باز، OID query و UPDATE به schema جدید resolve می‌شوند (sinval در مرز statement پردازش می‌شود). stale cache مشاهده نشد (اصلاح ادعای P2.6 بخش 3.4).
4. تفاوت گزارش P2.6 احتمالاً از این ناشی شده که P2.6 OID را در حین transaction باز (قبل از مرز statement) capture کرده یا نتیجهٔ `SELECT` session (که به‌دلیل cache stale مقدار write را برمی‌گرداند) را به‌عنوان نوشتن به schema قدیمی تفسیر کرده است. P2.7 با ثبت زمان دقیق rename/commit/update و دادهٔ نهایی هر دو schema نشان داد که write در واقع به schema جدید می‌رود (در PG 18.7).
5. خطر واقعی باقی‌مانده DROP است: `DROP SCHEMA ... CASCADE` منتظر transactionهای باز می‌ماند، اما پس از commit worker اجرا می‌شود و schema قدیمی (و هر write که به آن رسیده باشد) را حذف می‌کند. در Test C، write worker قبل از DROP ثبت شد اما پس از DROP از بین رفت.

## 9. طبقه‌بندی نهایی

| Workstream | طبقه‌بندی (P2.7) |
|---|---|
| A1 (autocommit واقعی، idle) | PASS |
| A1 (autocommit + open tx حین activation) | PASS برای rename-only (stale مشاهده نشد در PG 18.7) |
| A2 (explicit tx باز حین activation) | PASS برای rename-only (stale مشاهده نشد در PG 18.7) |
| B1 (نگهداری schema) | BLOCKED (retention only، activation-safe نیست) |
| B2 (Inventory queries) | PASS WITH CONDITIONS |
| C (DROP بدون quiescence) | BLOCKED (data loss) |
| Candidate C overall (روش فعلی) | BLOCKED |

### Blockerهای باقی‌مانده
1. **DROP بدون drain/quiescence:** `DROP SCHEMA ... CASCADE` منتظر transactionهای باز می‌ماند اما پس از commit worker اجرا می‌شود و schema قدیمی را حذف می‌کند. اگر هر write به schema قدیمی رسیده باشد (مثلاً از worker با stale cache در نسخه‌های دیگر PG یا cursor/portal باز)، گم می‌شود. نیاز به quiescence/drain قبل از DROP.
2. **B1 retention only:** external dependencyها به نسل قدیمی متصل می‌مانند (FK/View به OID قدیمی). نگهداری schema قدیمی write/read را به نسل قدیمی هدایت می‌کند.
3. **Inventory false negatives:** text search و `pg_depend` هر دو false negative دارند (dynamic SQL، constructed names، other object types).
4. **وابستگی به نسخهٔ PostgreSQL:** پردازش sinval در مرز statement در PG 18.7 مشاهده شد؛ نسخهٔ Aiven (ممکن است متفاوت) تست نشده. نمی‌توان به‌عنوان تضمین cross-version ادعا کرد.

### شرایط رفع blocker
1. Quiescence/fencing: قبل از activation و قبل از DROP، تمام transactionهای active drain شوند (یا lock-based fencing).
2. روش activation جایگزین که external dependencyها را به نسل جدید منتقل کند (B3 recreate یا B4 view layer) — B1 کافی نیست.
3. Inventory robust: ترکیب `pg_depend` (direct) + text search (best-effort) + manual review برای dynamic SQL.
4. SQL transformation همچنان BLOCKED (P2.5 Workstream C).
5. Aiven compatibility: `NOT TESTED` — باید روی نسخهٔ واقعی Aiven تأیید شود.

### نتیجهٔ طبقه‌بندی Candidate C
Candidate C در مسیر فعلی همچنان `BLOCKED` است. شواهد P2.7 blocker "stale syscache → lost write on rename" را در PG 18.7 تأیید نکردند (rename-only امن‌تر از گزارش P2.6 است)، اما blockerهای DROP-without-quiescence، B1 retention-only و inventory false negatives همچنان پابرجا هستند و وابستگی به نسخهٔ PostgreSQL/Aiven تأیید نشده است. برای reclassify به PASS، نیاز به: quiescence mechanism تأییدشده، Aiven compatibility test، و روش dependency migration (B3/B4) است.

## 10. Safety Boundary

این گزارش فقط feasibility/design است. هیچ application code، SQL migration، production access، actual backup/restore، merge یا deploy انجام نشد. V9.3، V8.4، Outbox، Phase A و `phase_a_evidence.patch` تغییر نکردند. هیچ‌گونه مجوز ضمنی برای Implementation صادر نمی‌شود. Candidate C همچنان `BLOCKED` است.
