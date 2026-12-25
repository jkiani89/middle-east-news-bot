# P2.9 — Quiescence and Fencing Feasibility

وضعیت: فقط گزارش Read-only / Feasibility. بدون پیاده‌سازی، Migration، Production/Aiven access، Backup/Restore واقعی، Merge یا Deploy.

مراجع Baseline:
- V9.3: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`
- P2.8: `b76f2d589339b2318efedc17e84e8119f6e48b98`
- P2.7: `55f142227b3a6c4654657e2864f4bff20fcfa99f`

## 1. خلاصه نتیجه

- Fencing token (generation): `PASS` — worker قدیمی با generation قدیمی، پس از bump generation توسط activation، عملاً نمی‌تواند write انجام دهد (`BLOCKED: stale generation`). worker جدید با generation جدید write می‌کند.
- Advisory lock (session-level): `PASS WITH CONDITIONS` — session death advisory lock را آزاد می‌کند و waiter آن را acquired می‌کند. اما acquire/release وابسته به همکاری Application است (PostgreSQL lock را enforce می‌کند اما Application باید آن را فراخوانی کند).
- Advisory lock (transaction-level) + prepared transaction: prepared transaction advisory lock را تا resolve (COMMIT/ROLLBACK PREPARED) نگه می‌دارد. `PASS WITH CONDITIONS`.
- Prepared transactions در crash recovery: `PASS` — پس از crash (immediate stop) و restart، prepared transaction در `pg_prepared_xacts` باقی می‌ماند؛ دادهٔ آن تا resolve دیده نمی‌شود. `pg_stat_activity` به‌تنهایی کافی نیست؛ باید `pg_prepared_xacts` بررسی شود.
- Crash point A (قبل از quiescence): uncommitted transaction rollback می‌شود؛ دادهٔ قبلی حفظ می‌شود. `PASS`.
- Crash point B (پس از quiescence، پیش از Activation): داده حفظ می‌شود؛ هیچ prepared transaction باقی نمی‌ماند. `PASS`.
- Crash point C (پس از Activation): rename پایدار می‌ماند؛ schema جدید فعال است. `PASS`.
- Permission revoke: `PASS` — PostgreSQL revoke را per-statement حتی برای sessionهای باز enforce می‌کند (`permission denied`).
- Enforcement: fencing token و advisory lock به همکاری Application وابسته‌اند (نه کاملاً PostgreSQL-enforced). Permission revoke و crash recovery توسط PostgreSQL enforce می‌شوند.
- Candidate C overall: همچنان `BLOCKED`.

## 2. محیط دقیق

| مورد | مقدار |
|---|---|
| PostgreSQL | 18.7 |
| Host | 127.0.0.1 |
| Port | 55490 |
| Cluster | disposable local cluster `/tmp/scratchpad/p29pgdata` |
| Socket | `/tmp/scratchpad/p29sock` |
| Database | `p29target` |
| تنظیمات ویژه | `max_prepared_transactions = 10` |
| Auth | local trust فقط برای آزمایش |
| Production/Aiven/B2/Telegram | هیچ دسترسی انجام نشد |
| Cleanup | پس از آزمایش cluster حذف شد |

## 3. Fixture

```sql
CREATE SCHEMA control;
CREATE TABLE control.generation (gen bigint PRIMARY KEY, updated_at timestamptz NOT NULL DEFAULT now());
INSERT INTO control.generation (gen) VALUES (1);

CREATE SCHEMA outbox;
CREATE TABLE outbox.protected_data (id bigint PRIMARY KEY, value text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());
INSERT INTO outbox.protected_data (id,value) VALUES (1,'one'),(2,'two');

-- fencing function: writes only if cached gen still current
CREATE OR REPLACE FUNCTION outbox.fenced_update(p_cached_gen bigint, p_id bigint, p_value text) RETURNS text ...;
```

## 4. آزمایش ۱ — Fencing token (generation)

### 4.1 سناریو
- Worker قدیمی generation=1 را cache می‌کند.
- Activation generation را به 2 bump می‌کند.
- Worker قدیمی با cached gen=1 تلاش write می‌کند.
- Worker جدید با gen=2 write می‌کند.

### 4.2 شواهد

```
OLD_WORKER_CACHED_GEN | 1
fenced_update (gen=1, قبل از bump) : OK: wrote with gen=1

--- activation bumps generation ---
GEN_NOW | 2

--- old worker retries with stale cached gen=1 ---
fenced_update : BLOCKED: stale generation (cached=1, current=2)

--- new worker uses gen=2 ---
fenced_update : OK: wrote with gen=2

--- final data ---
id=2 | new-worker-write
```

### 4.3 نتیجهٔ آزمایش ۱
- Worker قدیمی پس از bump generation **عملاً نمی‌تواند write انجام دهد** (fenced_update 0 row affected + پیام BLOCKED).
- Worker جدید با generation جدید write می‌کند.
- Fencing token به‌عنوان سازوکار تشخیص‌محور کار می‌کند.
- **محدودیت:** enforcement به Application وابسته است (Application باید gen را cache کند و قبل از write بررسی کند). PostgreSQL به‌تنهایی نمی‌تواند این بررسی را بدون trigger/function enforce کند. با trigger روی جدول می‌توان enforce DB-level کرد، اما worker identity/context باید توسط Application ست شود.

## 5. آزمایش ۲ — Advisory lock (session-level)

### 5.1 سناریو
- Worker advisory lock 42 را acquired می‌کند و `pg_sleep(10)` اجرا می‌کند (lock نگه داشته می‌شود).
- Activation ~2 s پس از شروع، `pg_advisory_lock(42)` را فراخوانی می‌کند (منتظر می‌ماند).
- ~5 s پس از شروع، worker backend توسط `pg_terminate_backend` کشته می‌شود.
- ثبت زمان acquired توسط activation.

### 5.2 شواهد

Worker log:
```
EXP2_LOCK_ACQUIRE | 2026-12-22 10:37:00.843625+00
pg_advisory_lock  (returned)
EXP2_LOCK_HELD    | 2026-12-22 10:37:00.844719+00
psql: FATAL: terminating connection due to administrator command
```

Activation log:
```
EXP2_ACT_WAITING   | 2026-12-22 10:37:02.84703+00
pg_advisory_lock   (blocked until worker death)
EXP2_ACT_ACQUIRED  | 2026-12-22 10:37:05.919835+00
```

Killer log:
```
worker pid=29670
terminating at 2026-12-22 10:37:05.798
pg_terminate_backend: t
```

### 5.3 نتیجهٔ آزمایش ۲
- Advisory lock توسط session نگه داشته می‌شود.
- مرگ session (terminate) advisory lock را **آزاد** می‌کند.
- Activation منتظر ماند (~3.07 s) و پس از مرگ worker lock را acquired کرد (~0.12 s پس از terminate).
- **محدودیت:** acquire/release به همکاری Application وابسته است. PostgreSQL lock را enforce می‌کند (waiter بلاک می‌شود)، اما Application باید `pg_advisory_lock` را فراخوانی کند. اگر Application آن را فراخوانی نکند، PostgreSQL نمی‌تواند worker قدیمی را متوقف کند. همچنین advisory lock session-level است؛ اگر session نمیرد اما hang کند، lock آزاد نمی‌شود (نیاز به timeout یا terminate).

## 6. آزمایش ۳ — Advisory lock (transaction-level) + prepared transaction

### 6.1 سناریو
- `BEGIN; SELECT pg_advisory_xact_lock(42); PREPARE TRANSACTION 'advlock_tx';`
- بررسی `pg_prepared_xacts` و `pg_locks` (advisory).
- `ROLLBACK PREPARED`.

### 6.2 شواهد

```
pg_prepared_xacts: advlock_tx | prepared | postgres   (1 row)
pg_locks (advisory, objid=42): pid=NULL | ExclusiveLock | t
ROLLBACK PREPARED: OK
پس از resolve: prepared_remaining=0, adv_locks=0
```

### 6.3 نتیجهٔ آزمایش ۳
- Transaction-level advisory lock توسط prepared transaction **نگه داشته می‌شود** (pid=NULL، detached از session).
- Lock تا resolve (COMMIT/ROLLBACK PREPARED) آزاد نمی‌شود.
- **محدودیت:** prepared transaction می‌تواند advisory lock را نامحدود نگه دارد. اگر Application crash کند و prepared transaction resolve نشود، lock leak می‌شود. نیاز به monitoring/recovery procedure.

## 7. آزمایش ۴ — Prepared transactions در crash recovery

### 7.1 سناریو
- `BEGIN; UPDATE outbox.protected_data SET value='prepared-write' WHERE id=2; PREPARE TRANSACTION 'crash_tx';`
- Crash (immediate stop).
- Restart.
- بررسی `pg_prepared_xacts` و داده.
- `COMMIT PREPARED`.

### 7.2 شواهد

قبل از crash:
```
pg_prepared_xacts: crash_tx | prepared | postgres
outbox.protected_data id=2: new-worker-write  (prepared write هنوز دیده نمی‌شود)
```

پس از restart:
```
pg_prepared_xacts: crash_tx | prepared | postgres   (survived)
outbox.protected_data id=2: new-worker-write   (هنوز دیده نمی‌شود)
```

پس از `COMMIT PREPARED 'crash_tx'`:
```
prepared_remaining: 0
outbox.protected_data id=2: prepared-write   (اکنون دیده می‌شود)
```

### 7.3 نتیجهٔ آزمایش ۴
- Prepared transaction پس از crash در `pg_prepared_xacts` باقی می‌ماند (با timestamp آماده‌سازی).
- دادهٔ prepared تا resolve دیده نمی‌شود.
- `pg_stat_activity` به‌تنهایی کافی نیست؛ باید `pg_prepared_xacts` بررسی شود.
- Resolution (COMMIT/ROLLBACK PREPARED) باید توسط Application/DBA انجام شود. PostgreSQL آن را persist می‌کند اما خودش resolve نمی‌کند.

## 8. آزمایش ۵ — Crash points

### 8.1 Crash point A: قبل از quiescence کامل

سناریو: worker یک transaction باز با UPDATE commit‌نشده دارد؛ crash (immediate stop)؛ restart.

شواهد:
```
قبل از crash: value = 'crash-A-uncommitted' (داخل tx)
پس از restart: value = 'baseline' (rollback)
prepared: 0
```

نتیجه: uncommitted transaction rollback می‌شود؛ دادهٔ قبلی حفظ می‌شود. `PASS`.

### 8.2 Crash point B: پس از quiescence، پیش از Activation

سناریو: هیچ transaction فعال نیست؛ value='quiesced'؛ crash؛ restart.

شواهد:
```
پس از restart: value = 'quiesced'
prepared: 0
active sessions: 1 (فقط connection فعلی)
```

نتیجه: داده حفظ می‌شود؛ هیچ prepared transaction باقی نمی‌ماند. `PASS`.

### 8.3 Crash point C: پس از Activation

سناریو: activation rename انجام می‌شود (outbox→outbox_previous, outbox_staging→outbox)؛ crash؛ restart.

شواهد:
```
پس از restart: schemas = outbox, outbox_previous
outbox value = restored-quiesced (نسل جدید فعال)
prepared: 0
```

نتیجه: rename پایدار می‌ماند؛ schema جدید فعال است. `PASS`.

## 9. آزمایش ۶ — Permission revoke (DB-enforced)

### 9.1 سناریو
- Role `perm_worker` با SELECT, UPDATE روی outbox.protected_data.
- Session perm_worker: `BEGIN; SELECT value ...;` (tx باز).
- Session postgres: `REVOKE UPDATE ON outbox.protected_data FROM perm_worker;`
- Session perm_worker: `UPDATE ...` → باید fail شود.

### 9.2 شواهد

```
REVOKE UPDATE: OK
existing session UPDATE: ERROR: permission denied for table protected_data
```

### 9.3 نتیجهٔ آزمایش ۶
- PostgreSQL permission revoke را **per-statement حتی برای sessionهای باز** enforce می‌کند.
- این یک سازوکار DB-enforced برای fencing است (REVOKE UPDATE/USAGE/CONNECT).
- **محدودیت:** revoke فقط writeهای جدید را بلاک می‌کند؛ transactionهایی که قبلاً UPDATE را اجرا کرده‌اند (commit‌نشده) ممکن است commit شوند. همچنین revoke روی schema/table برای sessionهایی که قبلاً plan cache دارند ممکن است تأخیر داشته باشد (plan invalidation). برای drain کامل، نیاز به terminate sessionهاست.

## 10. ارزیابی: Application-dependent vs PostgreSQL-enforced

| سازوکار | PostgreSQL-enforced? | Application-dependent? | شواهد |
|---|---|---|---|
| Fencing token (generation check) | خیر (بدون trigger) | بله — Application باید gen را cache و بررسی کند | آزمایش ۱ |
| Fencing via trigger (DB-level) | بله (trigger enforce می‌کند) | بله — Application باید worker identity/context را ست کند | نظری (تست نشد) |
| Advisory lock (session-level) | بله (lock wait enforce می‌شود) | بله — Application باید pg_advisory_lock را فراخوانی کند | آزمایش ۲ |
| Advisory lock (tx-level) | بله | بله — Application باید pg_advisory_xact_lock را فراخوانی کند | آزمایش ۳ |
| Permission revoke | بله (per-statement) | خیر برای enforcement، بله برای drain کامل | آزمایش ۶ |
| Crash recovery (WAL) | بله | خیر | آزمایش ۵، ۷ |
| Prepared transaction persistence | بله (persist می‌شود) | بله — Resolution باید توسط Application/DBA انجام شود | آزمایش ۴، ۷ |
| Quiescence (drain active txs) | بله (terminate/enforce) | بله — Application باید graceful drain را هماهنگ کند | آزمایش ۵ |

### نتیجهٔ ارزیابی
- **PostgreSQL-enforced:** crash recovery (WAL)، permission revoke (per-statement)، lock enforcement (waiter بلاک می‌شود).
- **Application-dependent:** fencing token، advisory lock acquire/release، prepared transaction resolution، graceful drain.
- **ترکیب:** یک سازوکار quiescence robust باید هر دو را ترکیب کند: DB-level enforcement (revoke + terminate + timeout) + Application-level cooperation (fencing token + advisory lock + graceful drain).

## 11. طبقه‌بندی نهایی

| Workstream | طبقه‌بندی (P2.9) |
|---|---|
| Fencing token (generation) | PASS (تشخیص‌محور؛ enforcement به Application وابسته) |
| Advisory lock (session-level) | PASS WITH CONDITIONS (session death آزاد می‌کند؛ acquire/release به Application وابسته) |
| Advisory lock (tx-level) + prepared tx | PASS WITH CONDITIONS (lock leak risk تا resolve) |
| Prepared transactions در crash recovery | PASS (persist می‌شود؛ resolution Application/DBA) |
| Crash point A (قبل از quiescence) | PASS |
| Crash point B (پس از quiescence، پیش از Activation) | PASS |
| Crash point C (پس از Activation) | PASS |
| Permission revoke (DB-enforced) | PASS |
| Quiescence کامل (drain + fence + crash safety) | PASS WITH CONDITIONS (ترکیب DB + Application) |
| Candidate C overall | BLOCKED |

### Blockerهای باقی‌مانده (بدون تغییر)
1. **B1 retention only:** external dependencyها به نسل قدیمی متصل می‌مانند.
2. **Inventory false negatives:** dynamic SQL، constructed names، other object types.
3. **SQL transformation:** BLOCKED (P2.5 Workstream C).
4. **Aiven compatibility:** NOT TESTED.
5. **DROP data loss:** DROP بدون quiescence پس از commit worker schema قدیمی را حذف می‌کند.
6. **Application dependency:** fencing و advisory lock به همکاری Application وابسته‌اند؛ PostgreSQL به‌تنهایی نمی‌تواند worker قدیمی را بدون terminate یا revoke متوقف کند.

### نتیجهٔ طبقه‌بندی Candidate C
Candidate C در مسیر فعلی همچنان `BLOCKED` است. P2.9 نشان داد که quiescence و fencing با ترکیب DB-level enforcement (revoke, terminate, crash recovery) و Application-level cooperation (fencing token, advisory lock, graceful drain) امکان‌پذیر است، اما:
- B1، inventory، SQL transformation، Aiven compatibility همچنان پابرجا هستند.
- Fencing و advisory lock به همکاری Application وابسته‌اند؛ نمی‌توان آنها را کاملاً PostgreSQL-enforced اعلام کرد.
- Prepared transactions نیاز به resolution procedure دارند.
برای reclassify به PASS، نیاز به: quiescence mechanism تأییدشده، Aiven compatibility test، روش dependency migration (B3/B4)، و resolution procedure برای prepared transactions است.

## 12. Safety Boundary

این گزارش فقط feasibility/design است. هیچ application code، SQL migration، production access، actual backup/restore، merge یا deploy انجام نشد. V9.3، V8.4، Outbox، Phase A و `phase_a_evidence.patch` تغییر نکردند. هیچ‌گونه مجوز ضمنی برای Implementation صادر نمی‌شود. Candidate C همچنان `BLOCKED` است.
