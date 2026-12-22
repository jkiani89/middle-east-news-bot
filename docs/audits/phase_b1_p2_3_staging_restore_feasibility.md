# P2.3 — Staging Restore and Database-Enforced Access Boundary Feasibility

وضعیت: فقط گزارش Read-only / Feasibility؛ بدون پیاده‌سازی، Migration، Production access، Backup/Restore واقعی، Merge یا Deploy.

مراجع Baseline:
- V9.3: `ea9e5f2700e7b8346c571c8d7dc1974d14e48c54`
- P2: `a7328cd3836b425f6b6d5e62b53cb2c0a45b8005`
- P2.1: `6075b423b08596f34c93327ef3d765e25ed0cd12`
- P2.2: `6572ca26e1f66bba4a4b2170609e6e09f0316099`
- V8.4: `docs/audits/phase_b1_outbox_schema_design_v8_4.md`

## 1. خلاصه نتیجه

- Candidate A (Protected Transaction Gate): در P2.2 `BLOCKED` باقی می‌ماند؛ bypass مستقیم توسط Restore Role اثبات شد.
- Candidate B (Role-separated Restore): در P2.2 `BLOCKED` باقی می‌ماند.
- Candidate C (Staging Restore + Atomic Activation): در PostgreSQL محلی `PASS WITH CONDITIONS` طبقه‌بندی می‌شود. Restore به staging، validation، schema rename در یک Transaction، rollback، ownership/ACL/dependency preservation و block کردن bypass مستقیم به schema فعال در صورت اعمال دقیق privilege model اثبات شد.
- اما دو شرط مهم باقی می‌ماند:
  1. Restore Login نباید member (حتی SET FALSE) از Schema Owner staging باشد؛ باید فقط direct `USAGE, CREATE` روی staging schema داشته باشد.
  2. Activation باید ownership schema staging را به `outbox_owner` منتقل کند، همه grantهای restore login و PUBLIC را revoke کند، و metadata وابسته مانند `search_path` تابع را اصلاح کند.
- Aiven compatibility: `NOT TESTED` / `UNVERIFIED`. هیچ production access انجام نشد.

## 2. محیط دقیق

| مورد | مقدار |
|---|---|
| PostgreSQL | 18.7 (Ubuntu 18.7-1.pgdg24.04+1) |
| Host | 127.0.0.1 |
| Port | 55436 |
| Cluster | disposable local cluster `/tmp/scratchpad/p23pgdata` |
| Databases | `p23source`, `p23target` |
| Roles | `outbox_owner`, `restore_login`, `activation_login`, `worker_login`, `gate_owner`, `staging_owner` |
| Auth | local trust برای آزمایش؛ هیچ Secret/Credential production استفاده نشد |
| Cleanup | پس از آزمایش cluster حذف شد |

هیچ دسترسی به Production، Aiven، B2، Telegram یا سیستم خارجی انجام نشد.

## 3. معماری Candidate C

### 3.1 Sequence

1. Restore Login فقط روی schema `outbox_staging` restore می‌کند.
2. Restore در یک Transaction (`--single-transaction`) اجرا می‌شود.
3. Validation قبل از activation انجام می‌شود: row count، object inventory، constraint/index/trigger/function/view.
4. Activation Login در یک Transaction:
   - Gate row را `FOR UPDATE` lock می‌کند.
   - fencing token و lease را validate می‌کند.
   - staging data را validate می‌کند.
   - `REASSIGN OWNED BY restore_login TO outbox_owner`
   - `ALTER SCHEMA outbox RENAME TO outbox_previous`
   - `ALTER SCHEMA outbox_staging RENAME TO outbox`
   - `DROP SCHEMA outbox_previous CASCADE`
   - ownership/metadata اصلاح می‌شود
   - Gate را update می‌کند.
5. اگر هر مرحله fail شود، Transaction rollback می‌شود و schema فعال تغییر نمی‌کند.

### 3.2 Diagram

```text
Restore Login
  -> writes only outbox_staging
  -> cannot SET ROLE outbox_owner
  -> cannot ALTER/DROP outbox

Activation Login (privileged)
  -> locks coordination.restore_gate FOR UPDATE
  -> validates staging
  -> REASSIGN OWNED restore_login -> outbox_owner
  -> ALTER SCHEMA outbox -> outbox_previous
  -> ALTER SCHEMA outbox_staging -> outbox
  -> DROP SCHEMA outbox_previous CASCADE
  -> revoke restore_login/PUBLIC privileges
  -> update gate

Revocation path
  -> waits on gate row lock or fails by timeout
```

## 4. Role و Privilege Model

### 4.1 نقش‌ها

- `outbox_owner`: NOLOGIN، owner schema/table/function/view فعال.
- `restore_login`: LOGIN، فقط `USAGE, CREATE` مستقیم روی `outbox_staging`؛ member `outbox_owner` نیست.
- `activation_login`: LOGIN، member `outbox_owner`, `gate_owner`, `staging_owner`, `restore_login` با SET TRUE؛ DB owner برای REASSIGN.
- `worker_login`: LOGIN، فقط SELECT روی جداول فعال.
- `gate_owner`: NOLOGIN، owner coordination schema/gate/functions.
- `staging_owner`: NOLOGIN، owner staging schema قبل از activation.

### 4.2 قاعده مهم

Restore Login نباید member از `staging_owner` یا `outbox_owner` باشد. membership حتی با `SET FALSE` privilegeها را inherit می‌کند و bypass ایجاد می‌کند. Restore Login فقط باید direct grant روی staging schema داشته باشد.

### 4.3 Gate

Gate در schema `coordination` قرار دارد. Restore Login فقط `SELECT` و `EXECUTE` روی function acquisition دارد. Activation Login gate را `FOR UPDATE` lock می‌کند. Revocation هم‌زمان منتظر lock می‌ماند یا timeout می‌شود.

## 5. Test Cases و Commands

### TC1 — Restore into staging

Command:

```bash
pg_restore --schema=outbox --clean --if-exists --file=restore.sql source.dump
# transform outbox -> outbox_staging
# remove CREATE/DROP SCHEMA and OWNER statements
psql -U restore_login -d target --single-transaction -f restore_staging.sql
```

نتیجه: exit 0. staging دارای table، view، sequence، index، constraint، trigger، function و 2 row بود. ACL worker SELECT حفظ شد. owner اولیه `restore_login` بود.

### TC2 — Validation before activation

Validation شامل row count = 2، object inventory، constraint/index/trigger/function/view. نتیجه `PASS`.

### TC3 — Atomic activation

Command:

```sql
BEGIN;
-- validate gate and staging
REASSIGN OWNED BY restore_login TO outbox_owner;
ALTER SCHEMA outbox RENAME TO outbox_previous;
ALTER SCHEMA outbox_staging RENAME TO outbox;
DROP SCHEMA outbox_previous CASCADE;
UPDATE coordination.restore_gate ...;
COMMIT;
```

نتیجه: exit 0. active data = 2 restored row. old active schema حذف شد. owner همه objects = `outbox_owner`.

### TC4 — Rollback atomicity

Command:

```sql
BEGIN;
ALTER SCHEMA outbox RENAME TO outbox_previous;
ALTER SCHEMA outbox_staging RENAME TO outbox;
ROLLBACK;
```

نتیجه: پس از rollback، هر دو schema name اصلی باقی ماندند. `PASS`.

### TC5 — Failed restore rollback

Command:

```bash
psql -U restore_login --single-transaction -f restore_with_division_by_zero.sql
```

نتیجه: exit 3، staging table count = 0. `PASS`.

### TC6 — Failed activation leaves active unchanged

Activation با gate validation failure اجرا شد. نتیجه: active data unchanged (`99, old-active`)، staging unchanged. `PASS`.

### TC7 — Concurrent revocation

Command:

```sql
-- session 1
BEGIN; SELECT ... FOR UPDATE; SELECT pg_sleep(5); COMMIT;

-- session 2
SET statement_timeout='2s';
UPDATE coordination.restore_gate SET gate_state='blocked' ...;
```

نتیجه: session 2 با `canceling statement due to statement timeout` fail شد. Revocation منتظر lock ماند. `PASS`.

### TC8 — Direct bypass as restore_login

Commands:

```sql
INSERT INTO outbox.protected_data ...;
CREATE TABLE outbox.bypass (...);
ALTER SCHEMA outbox RENAME ...;
DROP TABLE outbox.protected_data;
SET ROLE outbox_owner;
```

نتیجه:
- INSERT: permission denied.
- CREATE TABLE قبل از revoke: succeeded (به دلیل direct/public privilege).
- ALTER SCHEMA: permission denied.
- DROP TABLE: permission denied.
- SET ROLE outbox_owner: permission denied.

بعد از revoke direct/public privileges و transfer ownership، CREATE هم denied شد. `PASS WITH CONDITIONS`.

### TC9 — Ownership/ACL/dependency preservation

نتیجه:
- owner objects: `outbox_owner`.
- ACL: `worker_login SELECT` حفظ شد.
- constraints: PK، FK به `public.dep`، NOT NULL.
- indexes: PK و `idx_pd_value`.
- triggers: `trg_touch_pd` و RI triggers.
- function و view کار کردند.
- view definition به `outbox.protected_data` rewrite شد.
- function `search_path` همچنان `outbox_staging` ماند و باید در activation اصلاح شود.

### TC10 — Crash behavior

- قبل از activation: active unchanged، staging remains، gate held تا lease expiry.
- حین activation: transaction rollback، active unchanged.
- بعد از activation commit: active restored، old schema dropped.
- connection loss during restore: single-transaction rollback، staging empty.

## 6. نتایج کلیدی

1. Staging restore می‌تواند بدون direct access به schema فعال انجام شود.
2. Activation می‌تواند atomic باشد زیرا `ALTER SCHEMA RENAME` و `DROP SCHEMA CASCADE` در PostgreSQL transactional هستند.
3. Rename schema view definition را به schema جدید rewrite می‌کند.
4. Function `search_path` به‌طور خودکار rewrite نمی‌شود و باید اصلاح شود.
5. Revocation می‌تواند با `FOR UPDATE` روی gate row در برابر activation serialize شود.
6. Direct bypass قابل block است اگر:
   - Restore Login member owner roles نباشد.
   - staging schema direct grant داشته باشد.
   - activation ownership و privileges را revoke/transfer کند.
   - PUBLIC create/usage revoke شود.
7. Candidate C به application discipline وابسته نیست؛ boundary توسط PostgreSQL privileges و transaction enforce می‌شود.

## 7. محدودیت‌های Aiven (UNVERIFIED)

- Aiven customer superuser absent است؛ ability to create/transfer ownership/reassign objects `UNVERIFIED`.
- `REASSIGN OWNED` و `ALTER ... OWNER TO` ممکن است نیاز به DB owner/superuser داشته باشد.
- Ability to revoke PUBLIC create/usage and manage schema ownership on Aiven `UNVERIFIED`.
- Single-database/free-tier constraints for staging schema `UNVERIFIED`.
- Gate row locking و concurrency behavior on Aiven `NOT TESTED`.
- هیچ production/Aiven access در این گزارش انجام نشد.

## 8. Final Classification

| Candidate / Area | Classification |
|---|---|
| Candidate A — Protected Transaction Gate | BLOCKED |
| Candidate B — Role-separated Restore | BLOCKED |
| Candidate C — Staging Restore + Atomic Activation (local) | PASS WITH CONDITIONS |
| Candidate C — Aiven compatibility | NOT TESTED |
| Overall staging architecture feasibility | PASS WITH CONDITIONS |

### Conditions for Candidate C

1. Restore Login must not be member of `staging_owner` or `outbox_owner`.
2. Restore Login must have only direct `USAGE, CREATE` on staging schema.
3. Staging schema must be pre-created by a separate owner.
4. Activation must run as a privileged role that can `REASSIGN OWNED` and alter schema ownership.
5. Activation must transfer ownership to `outbox_owner`.
6. Activation must revoke direct grants and PUBLIC create/usage on activated schema.
7. Activation must correct function metadata such as `search_path`.
8. Gate must be locked with `FOR UPDATE` during activation.
9. Restore must use `--single-transaction` or equivalent rollback-safe execution.
10. Aiven compatibility must be tested before any production claim.

## 9. Safety Boundary

این گزارش فقط feasibility/design است. هیچ application code، SQL migration، production access، actual backup/restore، merge یا deploy انجام نشد. V9.3، V8.4، Outbox، Phase A و `phase_a_evidence.patch` تغییر نکردند.
