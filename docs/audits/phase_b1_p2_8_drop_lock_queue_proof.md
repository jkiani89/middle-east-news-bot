# P2.8 — DROP Lock Queue, UPDATE Lock Upgrade and Deadlock Proof

وضعیت: فقط گزارش Read-only / Feasibility. بدون پیاده‌سازی، Migration، Production/Aiven access، Backup/Restore واقعی، Merge یا Deploy.

مراجع Baseline:
- V9.3: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`
- P2.7: `55f142227b3a6c4654657e2864f4bff20fcfa99f`
- P2.6: `0c46be31c7fc4bf831bfa13b46dc4486457a1bfd`

## 1. خلاصه نتیجه

- C1 (بازتولید دقیق P2.7 Test C): UPDATE worker بدون انتظار اجرا شد (1.1 ms)، commit کرد، و سپس DROP تکمیل شد. Deadlock رخ نداد. نتیجهٔ P2.7 «UPDATE قبل از DROP ثبت شد» قابل بازتولید است.
- C2 (همان سناریو با `lock_timeout = 2s` روی UPDATE): UPDATE بدون timeout اجرا شد (~1.35 ms). هیچ `lock_timeout`触发 نشد. تأیید می‌کند UPDATE پشت DROP queued نمی‌ماند.
- C3 (baseline بدون DROP): lock upgrade از `AccessShareLock` به `RowExclusiveLock` درون یک transaction باز با موفقیت انجام شد (UPDATE 1).
- علت: `RowExclusiveLock` (UPDATE) با `AccessShareLock` (granted، نگه‌داشته‌شده توسط همان worker) سازگار است، و `AccessExclusiveLock` queued (DROP) چون هنوز granted نشده، درخواست جدید `RowExclusiveLock` را بلاک نمی‌کند. بنابراین UPDATE بلافاصله granted می‌شود و deadlock رخ نمی‌دهد.
- Candidate C overall: همچنان `BLOCKED` (B1 retention-only، inventory false negatives، SQL transformation، وابستگی به نسخهٔ PostgreSQL/Aiven).

## 2. محیط دقیق

| مورد | مقدار |
|---|---|
| PostgreSQL | 18.7 |
| Host | 127.0.0.1 |
| Port | 55480 |
| Cluster | disposable local cluster `/tmp/scratchpad/p28pgdata` |
| Socket | `/tmp/scratchpad/p28sock` |
| Database | `p28target` |
| Roles | `outbox_owner`, `staging_owner`, `restore_login`, `activation_login`, `worker_login` |
| Auth | local trust فقط برای آزمایش |
| Production/Aiven/B2/Telegram | هیچ دسترسی انجام نشد |
| Cleanup | پس از آزمایش cluster حذف شد |

Fixture و OIDهای اولیه همان P2.7 (outbox.protected_data = 16xxx، outbox_staging.protected_data = 16xxx). هر سناریو با reset کامل DB (drop/recreate + setup) اجرا شد.

## 3. روش پایش (monitoring)

پایش با فرکانس ~5 Hz (هر 0.2 s) انجام شد. برای هر iteration ثبت شد:
- `pg_stat_activity`: pid، state، wait_event_type، wait_event، xact_start، query_start، query (70 کاراکتر).
- `pg_locks` روی relation `outbox.protected_data`: pid، mode، granted، fastpath.

فایل‌های log: `/tmp/scratchpad/p28_C1_monitor.log`، `p28_C2_monitor.log`، `p28_C3_monitor.log`.

## 4. سناریو C1 — بازتولید دقیق P2.7 Test C

### 4.1 سناریو
- Worker: `BEGIN`; `SELECT value ...` → `two`; `SELECT pg_sleep(10)`; پس از sleep: `UPDATE outbox.protected_data SET value='c1-write'`; `SELECT`; `COMMIT`.
- Activation (~2 s پس از شروع sleep): `DROP SCHEMA outbox CASCADE` (منتظر می‌ماند).
- پایش 18 s.

### 4.2 شواهد (Worker)

```
C1_BEGIN        | 2026-12-22 10:30:12.41414+00
C1_SELECT       | 2026-12-22 10:30:12.44333+00 | two
C1_SLEEP_START  | 2026-12-22 10:30:12.444183+00
C1_SLEEP_END    | 2026-12-22 10:30:22.446274+00
C1_UPDATE_START | 2026-12-22 10:30:22.446646+00
UPDATE 1
C1_UPDATE_DONE  | 2026-12-22 10:30:22.447773+00 | c1-write
C1_COMMIT       | 2026-12-22 10:30:22.449803+00
```

### 4.3 شواهد (Activation)

```
C1_ACT_BEFORE   | 2026-12-22 10:30:14.482026+00
C1_DROP_ATTEMPT | 2026-12-22 10:30:14.583897+00
NOTICE: drop cascades to table outbox.protected_data
C1_DROP_DONE    | 2026-12-22 10:30:22.455924+00
```
پس از drop: فقط `outbox_staging` باقی ماند.

### 4.4 شواهد پایش (lock queue)

در `TS=10:30:22.288` (قبل از UPDATE 10:30:22.446):
```
pid 27838 | active | Timeout | PgSleep   (worker)
pid 27889 | active | Lock    | relation  (activation)
LOCKS:
  27838 | AccessShareLock    | t | f   (worker, granted)
  27889 | AccessExclusiveLock| f | f   (activation, waiting)
```

در `TS=10:30:22.637` (پس از UPDATE 10:30:22.447 و commit 10:30:22.449): هیچ session فعالی روی `p28target` نیست (هر دو پایان یافته‌اند)؛ `LOCKS` خالی. DROP در 10:30:22.455 تکمیل شده است.

### 4.5 نتیجهٔ C1
- UPDATE worker در `10:30:22.446646` شروع و در `10:30:22.447773` پایان یافت (~1.1 ms). هیچ انتظاری نداشت.
- commit در `10:30:22.449803`، یعنی **پیش** از DROP_DONE `10:30:22.455924`.
- اگر UPDATE پشت DROP queued می‌ماند، completion آن پس از DROP (≥ 10:30:22.455) می‌بود. چون پیش از DROP تمام شد، UPDATE **منتظر نماند**.
- Deadlock رخ نداد (هیچ `deadlock detected` یا abort مشاهده نشد).
- `DROP SCHEMA ... CASCADE` پس از commit worker تکمیل شد و schema `outbox` را حذف کرد.

## 5. سناریو C2 — همان C1 با `lock_timeout = 2s` روی UPDATE

### 5.1 هدف
تعیین اینکه آیا UPDATE worker پشت DROP queued می‌ماند. اگر بماند، `lock_timeout = 2s` باید پس از ~2 s خطای timeout بدهد.

### 5.2 سناریو
همان C1، با این تفاوت که worker پیش از UPDATE اجرا می‌کند:
```sql
SET LOCAL lock_timeout = '2s';
```

### 5.3 شواهد (Worker)

```
C2_SLEEP_END          | 2026-12-22 10:31:08.068681+00
C2_LOCK_TIMEOUT_SET   | 2026-12-22 10:31:08.069229+00
C2_UPDATE_START       | 2026-12-22 10:31:08.069542+00
UPDATE 1
C2_UPDATE_DONE        | 2026-12-22 10:31:08.070896+00 | c2-write
C2_COMMIT             | 2026-12-22 10:31:08.073069+00
```

### 5.4 شواهد (Activation)

```
C2_DROP_ATTEMPT | 2026-12-22 10:31:00.095809+00
C2_DROP_DONE    | 2026-12-22 10:31:08.077817+00
```

### 5.5 نتیجهٔ C2
- UPDATE در ~1.35 ms پایان یافت. هیچ خطای `lock_timeout` رخ نداد.
- بنابراین UPDATE **پشت DROP queued نمی‌ماند**. تأیید مستقل C1.
- `SET LOCAL lock_timeout` بدون خطا commit شد.

## 6. سناریو C3 — Baseline بدون DROP (lock upgrade)

### 6.1 هدف
ثبت رفتار عادی lock upgrade درون یک transaction باز، بدون حضور DROP، به‌عنوان baseline.

### 6.2 سناریو
- Worker: `BEGIN`; `SELECT value ...` → `two`; `SELECT pg_sleep(3)`; `UPDATE outbox.protected_data SET value='c3-write'`; `SELECT`; `COMMIT`.
- بدون Activation/DROP. پایش 12 s.

### 6.3 شواهد (Worker)

```
C3_BEGIN        | 2026-12-22 10:31:43.058732+00
C3_SELECT       | 2026-12-22 10:31:43.061379+00 | two
C3_SLEEP_START  | 2026-12-22 10:31:43.061838+00
C3_SLEEP_END    | 2026-12-22 10:31:46.063546+00
C3_UPDATE_START | 2026-12-22 10:31:46.063968+00
UPDATE 1
C3_UPDATE_DONE  | 2026-12-22 10:31:46.065615+00 | c3-write
C3_COMMIT       | 2026-12-22 10:31:46.067667+00
```

### 6.4 شواهد پایش (lock upgrade)

در تمام iterationهای حین sleep (10:31:43.068–10:31:45.716):
```
pid 28796 | AccessShareLock | t | t   (granted, fastpath)
```
پس از sleep end / UPDATE (10:31:46.065): session پایان یافته، `LOCKS` خالی.

### 6.5 نتیجهٔ C3
- lock upgrade از `AccessShareLock` به `RowExclusiveLock` درون یک transaction باز **با موفقیت** انجام شد (UPDATE 1، بدون خطای lock).
- baseline تأیید می‌کند که در غیاب DROP، lock upgrade مشکلی ندارد.
- در حضور DROP (C1/C2)، همین lock upgrade بدون انتظار انجام شد.

## 7. تحلیل lock: چرا UPDATE منتظر نمی‌ماند؟

### 7.1 وضعیت lockها
- Worker در حین `pg_sleep` یک `AccessShareLock` روی `protected_data` نگه می‌دارد (granted=t).
- Activation `DROP SCHEMA outbox CASCADE` درخواست `AccessExclusiveLock` روی `protected_data` می‌دهد. این lock با `AccessShareLock` worker سازگار نیست → DROP منتظر می‌ماند (granted=f).
- Worker پس از sleep درخواست `RowExclusiveLock` برای UPDATE می‌دهد.

### 7.2 سازگاری
- `RowExclusiveLock` با `AccessShareLock` **سازگار** است (AccessShare فقط با AccessExclusive conflict دارد؛ RowExclusive با Share/ShareRowExclusive/Exclusive/AccessExclusive conflict دارد).
- Worker خودش `AccessShareLock` را نگه داشته است. درخواست جدید `RowExclusiveLock` از همان backend است.
- `AccessExclusiveLock` DROP هنوز **granted نشده** (در صف انتظار است). PostgreSQL درخواست جدید را granted می‌کند اگر با تمام lockهای granted سازگار باشد. چون تنها granted lock `AccessShareLock` (worker) است و با `RowExclusiveLock` سازگار است، درخواست granted می‌شود.
- queued `AccessExclusiveLock` (DROP) درخواست جدید را بلاک نمی‌کند، چون هنوز granted نشده و PostgreSQL queue fairness در این حالت `RowExclusiveLock` را جلوی `AccessExclusiveLock` queued granted می‌کند (سازگاری با granted locks کافی است).

### 7.3 نتیجه
- UPDATE بلافاصله granted می‌شود (بدون انتظار).
- Worker commit می‌کند (lockهای worker آزاد می‌شوند).
- DROP (منتظر AccessExclusiveLock) اکنون granted می‌شود و schema را حذف می‌کند.
- **Deadlock رخ نمی‌دهد**: worker منتظر DROP نمی‌ماند (RowExclusive granted)، و DROP منتظر worker بود (AccessShare). هیچ circular wait وجود ندارد.

### 7.4 سناریوی بالقوهٔ deadlock (برای کامل بودن)
اگر worker درخواست lock modeای می‌داد که با `AccessExclusiveLock` queued conflict داشت یا اگر DROP قبلاً `AccessExclusiveLock` را acquired کرده بود، آنگاه worker منتظر DROP می‌ماند و DROP منتظر worker → circular wait → deadlock. اما در سناریوی فعلی، DROP نمی‌تواند `AccessExclusiveLock` را acquired کند تا worker `AccessShareLock` را نگه دارد، و worker's `RowExclusiveLock` با granted `AccessShareLock` سازگار است. بنابراین deadlock رخ نمی‌دهد. این نتیجه فقط برای PG 18.7 و این ترتیب lock تأیید شده است.

## 8. پاسخ به ابهام P2.7 Test C

P2.7 گزارش کرد که UPDATE در 10:25:40.752 ثبت شد و DROP در 10:25:40.758 تکمیل شد، اما وضعیت lock درخواست UPDATE و wait_event آن را نشان نداد. P2.8 با بازتولید مستقل نشان داد:

1. UPDATE worker بدون انتظار اجرا می‌شود (C1: ~1.1 ms؛ C2: ~1.35 ms با lock_timeout=2s بدون timeout).
2. هیچ deadlock رخ نمی‌دهد.
3. DROP پس از commit worker تکمیل می‌شود.
4. علت: `RowExclusiveLock` با granted `AccessShareLock` سازگار است و queued `AccessExclusiveLock` (DROP) آن را بلاک نمی‌کند.

بنابراین نتیجهٔ P2.7 «UPDATE قبل از DROP ثبت شد» **تأیید و توضیح داده شد**. ابهام lock queue رفع شد.

## 9. طبقه‌بندی نهایی

| Workstream | طبقه‌بندی (P2.8) |
|---|---|
| A1 (autocommit واقعی، idle) | PASS |
| A1 (autocommit + open tx حین activation) | PASS برای rename-only |
| A2 (explicit tx باز حین activation) | PASS برای rename-only |
| B1 (نگهداری schema) | BLOCKED (retention only) |
| B2 (Inventory queries) | PASS WITH CONDITIONS |
| C (DROP lock queue / deadlock) | RESOLVED — UPDATE بدون انتظار، بدون deadlock، DROP پس از commit تکمیل می‌شود؛ اما data loss پس از DROP باقی است (BLOCKED برای DROP بدون drain) |
| Candidate C overall | BLOCKED |

### Blockerهای باقی‌مانده (بدون تغییر)
1. **B1 retention only:** external dependencyها به نسل قدیمی متصل می‌مانند.
2. **Inventory false negatives:** dynamic SQL، constructed names، other object types.
3. **SQL transformation:** BLOCKED (P2.5 Workstream C).
4. **Aiven compatibility:** NOT TESTED.
5. **DROP data loss:** DROP بدون quiescence پس از commit worker schema قدیمی را حذف می‌کند. اگر هر write به schema قدیمی رسیده باشد (مثلاً از worker با stale cache در نسخه‌های دیگر PG یا cursor/portal باز)، گم می‌شود. نیاز به quiescence/drain قبل از DROP.

### نتیجهٔ طبقه‌بندی Candidate C
Candidate C در مسیر فعلی همچنان `BLOCKED` است. P2.8 ابهام lock queue در Test C را رفع کرد (UPDATE بدون انتظار، بدون deadlock)، اما blockerهای B1، inventory، SQL transformation و Aiven compatibility پابرجا هستند. برای reclassify به PASS، نیاز به: quiescence mechanism تأییدشده، Aiven compatibility test، و روش dependency migration (B3/B4) است.

## 10. Safety Boundary

این گزارش فقط feasibility/design است. هیچ application code، SQL migration، production access، actual backup/restore، merge یا deploy انجام نشد. V9.3، V8.4، Outbox، Phase A و `phase_a_evidence.patch` تغییر نکردند. هیچ‌گونه مجوز ضمنی برای Implementation صادر نمی‌شود. Candidate C همچنان `BLOCKED` است.
