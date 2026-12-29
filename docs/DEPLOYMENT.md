# Deployment Guide (Serverless Zero-Cost Batch Architecture)

This guide covers deploying the Middle East News Bot using **GitHub Actions Cron workflows** and **free-tier managed services** ($0/month).

By switching from an always-on VM (Oracle/Freestyle) to scheduled batch execution in GitHub Actions, the deployment achieves:
- **Zero server management:** No VMs to provision, maintain, or keep alive.
- **Zero credit card requirement:** Neither GitHub Actions, Aiven, nor Backblaze B2 require a credit card.
- **100% cost-free:** Runs within the generous free-tier limits of GitHub Actions (2,000 public minutes/month) and managed free tiers.

---

## Architecture Overview

```
┌────────────────────────────────────────────────────────┐
│  GitHub Actions Scheduled Cron Runner                  │
│  .github/workflows/cron.yml (Runs Every 6h + 8:00 IRST) │
│  .github/workflows/backup.yml (Daily B2 Backup)        │
│  .github/workflows/keepalive.yml (Monthly Heartbeat)   │
└──────────────────────────┬─────────────────────────────┘
                           │
┌──────────────────────────▼─────────────────────────────┐
│  Database (Managed PostgreSQL 18.7 on Aiven)           │
│  Aiven Free: 1 CPU / 1GB RAM / 1GB Disk                │
└──────────────────────────┬─────────────────────────────┘
                           │
┌──────────────────────────▼─────────────────────────────┐
│  Backup & Disaster Recovery (Backblaze B2 via rclone)  │
│  Backblaze B2: 10GB Free Storage, Zero Egress Fees    │
└────────────────────────────────────────────────────────┘
```

---

## Free-Tier Provider Stack ($0/Month, No Credit Card)

| Component | Provider | Free Tier Specification | Card Required | Monthly Cost |
|---|---|---|---|---|
| **Compute & Scheduler** | **GitHub Actions** | 2,000 Linux runner minutes/month | ❌ No | **$0** |
| **Database** | **Aiven** | PostgreSQL 18.7 Free (1 CPU, 1GB RAM, 1GB disk) | ❌ No | **$0** |
| **Backup** | **Backblaze B2** | 10 GB storage, bucket-scoped app key, zero egress | ❌ No | **$0** |
| **AI Processing** | **Google Gemini** | Free Tier multi-project API pool (ISS-020) | ❌ No | **$0** |
| **Delivery** | **Telegram Bot API** | Bot and Channel broadcast | ❌ No | **$0** |

---

## 1. Step-by-Step GitHub Actions Secrets Setup

To run the workflows securely, add your credentials as **Repository Secrets**:

1. On your GitHub repository page, navigate to:
   **Settings** → **Secrets and variables** → **Actions**
2. Click **New repository secret** for each variable below:

### Required Application Secrets

| Secret Name | Description | Example Value |
|---|---|---|
| `DATABASE_URL` | Aiven PostgreSQL connection URI with `postgresql+asyncpg://` | `postgresql+asyncpg://avnadmin:pass@host:port/defaultdb?sslmode=require` |
| `GEMINI_API_KEY` | One or more Google Gemini API keys (comma-separated) | `AIzaSyA..., AIzaSyB...` |
| `TELEGRAM_BOT_TOKEN` | Bot API token from @BotFather | `123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ` |
| `TELEGRAM_CHANNEL_ID` | Telegram Channel ID (must start with `-100`) | `-1001234567890` |
| `TELEGRAM_ADMIN_CHAT_ID` | Your numeric Telegram user ID for admin alerts | `987654321` |

### Optional Tuning Variables

Set these as **Repository Variables** (Settings → Secrets and variables → Actions → Variables) or leave them at their defaults:

| Variable | Default | Description |
|---|---|---|
| `GEMINI_PRIMARY_MODEL` | `gemini-3.5-flash-lite` | Primary analysis model |
| `GEMINI_FALLBACK_MODEL` | `gemini-3.1-flash-lite` | Fallback model used on a retryable 429/503 |
| `GEMINI_TERTIARY_MODEL` | `gemini-3.8-flash` | Last-resort model tried when both Lite models are unavailable |
| `GEMINI_ENABLE_FALLBACK` | `true` | Enable the fallback model |
| `MAX_ARTICLES_PER_BATCH` | `30` in `cron.yml` | Articles collected per feed and processed per run |
| `AI_MAX_ATTEMPTS` | `3` | Retry budget per failed article before it is left alone |
| `AI_MAX_CONSECUTIVE_FAILURES` | `5` | Circuit breaker: stop the batch after this many transient AI failures in a row |
| `IMMEDIATE_PUBLISH_ENABLED` | `true` | Publish each analyzed article to the channel right after it is stored |
| `IMMEDIATE_PUBLISH_ONLY_NEW_EVENTS` | `true` | Skip merged/duplicate events to avoid channel spam |
| `IMMEDIATE_PUBLISH_MAX_PER_RUN` | `10` | Cap on instant messages per batch; the rest wait for the daily report |
| `IMMEDIATE_PUBLISH_DELAY_SECONDS` | `5` | Pause between instant messages to avoid Telegram FloodWait (clamped to 5s) |
| `POSTGRES_SSLROOTCERT` | empty | Path to a CA bundle (e.g. Aiven `ca.pem`); upgrades `sslmode=require` to real certificate validation |
| `NUMBER_CHECK_MODE` (repo variable `vars.NUMBER_CHECK_MODE`) | `log` | Numeric grounding of `headline_fa`/`summary_fa`: `off`, `log` (record in `ai_payload.number_check` only) or `flag` (park the article for review instead of publishing it) |
| `FLAG_ALERT_ENABLED` (repo variable `vars.FLAG_ALERT_ENABLED`) | `true` | Send one admin summary per run for the articles parked for review |
| `FLAG_ALERT_MAX_PER_RUN` (repo variable `vars.FLAG_ALERT_MAX_PER_RUN`) | `5` | Items listed in that single admin message; the rest appear as a count |

> `DRY_RUN_DAILY_REPORT=true` (workflow input) suppresses the daily report, the instant per-article messages **and** the flag alert; only `[DRY RUN]` blocks are printed into the logs. Use it for any test dispatch.

> These three are wired in `.github/workflows/cron.yml` as `${{ vars.X || '<default>' }}`, so the repository variable of the same name overrides the safe default (`log` / `true` / `5`) without editing the workflow. Set them under Settings → Secrets and variables → Actions → **Variables**; leave them unset to keep the defaults.

### Gemini Model Chain (`GEMINI_TERTIARY_MODEL`)

A scheduled run walks a three-layer chain and stops at the first model that answers:

| Order | Variable | Default (`cron.yml`) | Purpose |
|---|---|---|---|
| 1 | `GEMINI_PRIMARY_MODEL` | `gemini-3.5-flash-lite` | Normal analysis |
| 2 | `GEMINI_FALLBACK_MODEL` | `gemini-3.1-flash-lite` | Second Lite model, used on a retryable `429`/`503` |
| 3 | `GEMINI_TERTIARY_MODEL` | `gemini-3.8-flash` | Last resort: keeps the batch alive when both Lite models are unavailable |

- Only a retryable error advances the chain; a malformed prompt or a bad key fails identically on every model and is not retried.
- `GEMINI_ENABLE_FALLBACK=false` disables layers 2 and 3 and keeps only the primary; leave it `true` on cloud runs.
- Duplicate model names are dropped, so setting the tertiary equal to the fallback never causes a second identical attempt.
- The workflow exposes the chain as `${{ vars.GEMINI_TERTIARY_MODEL || 'gemini-3.8-flash' }}` (and the same pattern for primary/fallback), so a repository variable overrides the default without editing `cron.yml` or `app/config.py`.
- This is a fixed architectural rule: a `429`/`503` on both Lite models must never stop the pipeline or trip the batch circuit breaker on its own.

### Telegraph Report Pages (optional)

The 12-hour briefing can be published as Telegraph pages: **one page per topic** plus an
index page, with the Telegram message carrying the index link **and a direct link to every
topic page**. While it is disabled, the full bulletin text is sent to Telegram instead and
nothing else changes.

1. Create a Telegraph account and copy its `access_token` (Telegraph cannot recover an
   account without it, so keep it):
   `curl -X POST https://api.telegra.ph/createAccount -d short_name=middle_east_news -d author_name=Middle_East_News`
2. Store the token as the repository **secret** `TELEGRAPH_ACCESS_TOKEN`
   (Settings → Secrets and variables → Actions → Secrets).
3. Set the repository **variable** `TELEGRAPH_ENABLED=true`
   (Settings → Secrets and variables → Actions → Variables).

Optional repository variables: `TELEGRAPH_AUTHOR_NAME`, `TELEGRAPH_AUTHOR_URL`,
`TELEGRAPH_SHORT_NAME`.

> **Safety guard:** in `APP_ENV=production` a run without `TELEGRAPH_ACCESS_TOKEN` never
> creates a throwaway account (its pages could never be edited afterwards); the report is
> recorded as `disabled` and the full text ships to Telegram exactly as before. Never
> commit the token — it belongs only in the secret store.

### Required Backup Secrets (for `backup.yml`)

| Secret Name | Description | Example Value |
|---|---|---|
| `B2_APPLICATION_KEY_ID` | Backblaze application key **ID** (rclone `account`) | `0051a2b3c4d5e6f0000000001` |
| `B2_APPLICATION_KEY` | Backblaze application key (rclone `key`) | `K005abcdefghijklmnopqrstuvwxyz` |
| `B2_BUCKET_NAME` | Bucket the key is scoped to | `newsbot-backups-jkiani89` |

> A Backblaze application key can only write to the bucket(s) it was issued for, so the
> workflow asks rclone which bucket the key can reach (`rclone lsd b2:`) and uses that name;
> `B2_BUCKET_NAME` is only the fallback. To use Cloudflare R2 instead, set the repository
> variable `BACKUP_STORAGE=r2` and provide `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`,
> `R2_ENDPOINT` (and optionally `R2_BUCKET_NAME`).

---

## 2. Workflows Explained

### 2.1 Batch Collection & Reporting (`.github/workflows/cron.yml`)
- **Triggers:**
  - `0 */6 * * *`: Every 6 hours (00:00, 06:00, 12:00, 18:00 UTC) for news collection and processing.
  - `30 4 * * *`: Daily at 04:30 UTC (= **08:00 AM Tehran Time**) to trigger the morning bulletin.
  - `30 16 * * *`: Daily at 16:30 UTC (= **20:00 Tehran Time**) for the evening bulletin.
  - `0 5`, `0 6`, `0 17`, `0 18` UTC: catch-up chances inside each slot's window (see below).
  - `workflow_dispatch`: Manual trigger from the GitHub Actions UI.

> **Catch-up window:** a slot is publishable for `SLOT_GRACE_HOURS` (default 6) after it
> starts, i.e. 08:00-14:00 and 20:00-02:00 Tehran. GitHub can delay or drop a scheduled run,
> so these extra runs make sure a late bulletin still ships; an already published slot is
> skipped by the record stored in `daily_reports.content.bulletins`.
- **Actions performed:**
  1. Sets up Python 3.15 and installs pre-compiled wheels.
  2. Runs `alembic upgrade head` on Aiven to keep schema updated.
  3. Executes `scripts/run_once.py`:
     - Synchronizes active feeds from `editorial/sources.json`.
     - Collects and analyzes new articles.
     - Publishes each analyzed article to the channel immediately after it is stored (capped per run, paced to avoid FloodWait, and skipped entirely in dry-run).
     - Checks whether a briefing slot is due or still inside its catch-up window; if so, generates and publishes that bulletin (with built-in deduplication so it never sends twice for the same slot).
     - Cleans up old request logs.

### 2.2 Repository Heartbeat (`.github/workflows/keepalive.yml`)
- **Trigger:** `0 3 1 * *` (monthly, 1st at 03:00 UTC) plus `workflow_dispatch`.
- **Why:** GitHub silently disables scheduled workflows in a **public** repository after 60 days
  without repository activity. This bot produces no commits of its own, so without a heartbeat
  the schedules would stop with no failed run and no email. The workflow stamps the date into
  `docs/HEARTBEAT.md` and commits it, well inside that window.
- **Manual re-enable:** if the schedule is ever disabled anyway
  ("This scheduled workflow is disabled because there hasn't been activity..."), open the
  Actions tab and click **Enable workflow**, or run `gh workflow enable cron.yml`.

### 2.3 Automated Database Backup (`.github/workflows/backup.yml`)
- **Triggers:**
  - `0 2 * * *`: Daily at 02:00 UTC.
  - `workflow_dispatch`: Manual trigger from GitHub Actions UI.
- **Actions performed:**
  1. Installs `rclone`.
  2. Uses transient `postgres:18-alpine` Docker container to run `pg_dump -Fc` against Aiven `DATABASE_URL` (the client must match the server's major version, otherwise `pg_dump` aborts).
  3. Validates the dump with `pg_restore --list`, uploads it to Backblaze B2 (`db/`), and
     verifies the uploaded object's name and byte size. It **deletes nothing**: old-backup
     pruning is a separate, explicit action (`scripts/prune_backups.sh --yes`).

---

### 2.4 External Cron Reliability

GitHub Actions `schedule` triggers are **best-effort**, not a guaranteed timer. GitHub
documents that scheduled workflows can start several minutes late under load, and in
practice they can be delayed for hours or silently dropped. For a time-boxed bulletin this
is fatal: the slot logic correctly refuses to publish outside its catch-up window, so a
six-hour delay is indistinguishable from a missing run.

**Observed incident (2026-11-15).** The 20:00 Tehran bulletin (16:30 UTC) was never
published and `bulletin_slots` had no row for it, while the 08:00 slot published normally:

- the 08:00 slot was claimed at `05:34:00Z` by run `43681348002`
  (`Slot decision: slot=8, now=09:04, grace=3h -> publish=True`; the grace was 3h then
  and is 6h now):
- **no workflow run existed at all between `13:39:16Z` and `21:07:42Z`**, so the 16:30 UTC
  schedule and its 17:00/18:00 UTC catch-up chances never fired;
- the next three runs (`21:07:42Z`, `21:27:28Z`, `22:20:54Z`) all logged
  `Slot decision: slot=20, now=00:42/01:11/01:53, grace=6h -> publish=False`
  — by then Tehran time was past the 20:00-23:00 window, so the code did the right thing.

**Defence in depth.** Keep the `schedule` triggers as the second layer; add an external
pinger as the first layer so the 16:30 UTC (and optionally 04:30 UTC) dispatch does not
depend on GitHub's scheduler at all. Duplicate triggers are safe: the slot record in
`bulletin_slots`/`daily_reports.content.bulletins` makes a second run for an already
published slot a no-op.

#### Evening Briefing (20:00 Tehran)

[cron-job.org](https://cron-job.org) is free and supports arbitrary custom HTTP headers,
a custom method and a request body — exactly what the GitHub dispatch API needs. Jobs have
a 30-second timeout and **no automatic retries**, so keep the GitHub `schedule` catch-up
runs in place.

1. **Create the token (once).** At <https://github.com/settings/personal-access-tokens/new>
   create a **fine-grained** token:
   - *Repository access*: **Only select repositories** -> this repository.
   - *Permissions* -> *Repository permissions* -> **Actions: Read and write** (nothing else).
   - Set the shortest practical expiry and note the renewal date.
   A classic token with the `repo` scope also works, but is far broader. **Never commit the
   token, never paste it into an issue or a workflow file, and do not add it as a repository
   secret** — a `workflow_dispatch` callee does not need it. It lives only in cron-job.org.
2. **Create the job.** Sign in at <https://console.cron-job.org>, click **Create cronjob**.
3. **Common** tab:
   - *Title*: `Middle East News Bot - 20:00 Tehran bulletin`
   - *URL*:
     ```
     https://api.github.com/repos/jkiani89/middle-east-news-bot/actions/workflows/cron.yml/dispatches
     ```
   - *Enable job*: on. Leave *Notify on failure* on so a broken token or URL is visible.
4. **Schedule** tab:
   - *Time zone*: **UTC** (do not pick Tehran here; the cron times below are UTC).
   - *Execution schedule*: **Every day** at **16:30**.
   - Optional extra chances inside the 20:00-23:00 Tehran window (16:30-19:30 UTC): add
     jobs at **17:00** and **17:30** UTC, or set the same job to run at 16:30, 17:00 and 17:30.
5. **Advanced** tab:
   - *Request method*: **POST**
   - *Request body*:
     ```json
     {"ref":"main"}
     ```
   - *Headers* (add each as a separate custom header):
     ```
     Accept: application/vnd.github+json
     Authorization: Bearer <YOUR_FINE_GRAINED_TOKEN>
     X-GitHub-Api-Version: 2022-11-28
     Content-Type: application/json
     ```
6. **Save**, then use **Test run**. GitHub answers `204 No Content` on success; cron-job.org
   shows the status code in the execution history.

#### Morning Briefing (08:00 Tehran)

The morning slot is the mirror image of the evening one: same token, same dispatch URL,
same method, body and headers — only the title and the schedule time change.

- *Title*: `Middle East News Bot - 08:00 Tehran bulletin`
- *URL*: the same
  `https://api.github.com/repos/jkiani89/middle-east-news-bot/actions/workflows/cron.yml/dispatches`
- *Schedule* tab: *Time zone* **UTC**, *Execution schedule* **every day at 04:30**
  (= 08:00 Tehran). Optional extra chances inside the 08:00-11:00 Tehran window
  (04:30-07:30 UTC): add 05:00 and 05:30 UTC.
- *Advanced* tab: *Request method* **POST**, *Request body* `{"ref":"main"}`, and the same
  headers as above (`Accept`, `Authorization: Bearer <YOUR_FINE_GRAINED_TOKEN>`,
  `X-GitHub-Api-Version: 2022-11-28`, `Content-Type: application/json`).

> **Two jobs on the free plan.** cron-job.org does not cap the number of jobs per account
> (fair use applies), so keep **two independent jobs** — one at **04:30 UTC** and one at
> **16:30 UTC** — rather than one job with multiple run times. Separate jobs give each slot
> its own title, history and failure notification, so a broken morning job cannot be confused
> with a broken evening one.

#### Verification

- In the cron-job.org history the test run must return **204** (a `401`/`403` means the token
  is wrong, expired, or missing *Actions: write*; `404` usually means a typo in the owner,
  repository or workflow file name).
- In **Actions -> Scheduled Batch Runner** a new run must appear with
  **event = `workflow_dispatch`** and actor = the token owner.
- In that run's log the line `Slot decision: slot=20, ... -> publish=True` (evening job) or
  `slot=8, ... -> publish=True` (morning job), or
  `run=False (Briefing 20:00/08:00 for <date> already published.)`, confirms the bulletin
  layer was reached. A `publish=False` with `now=…` outside 20:00-23:00 means the job fired too
  late — check the cron-job.org schedule time zone.
- `workflow_dispatch` must stay enabled in `.github/workflows/cron.yml`; the dispatch API
  only works for a workflow that declares it, and the workflow file must exist on the `ref`
  you dispatch (`main`).

### 2.5 Where migrations are allowed to run

- **Production (GitHub Actions):** the only allowed path is `.github/workflows/cron.yml` →
  `scripts/migrate_with_backup.sh`. It refuses to migrate unless the dump produced by that
  same run passed `pg_restore --list`, was uploaded, and its name and byte size were verified
  at the destination.
- **Legacy Docker Compose:** `scripts/deploy.sh` runs `alembic upgrade head` directly, with
  **no Backup Gate**. Running it against the production database is **not allowed**; it exists
  for local/legacy hosts only.
- **CI:** `.github/workflows/ci.yml` migrates a throwaway PostgreSQL service for the test
  suite; it never touches production.
- Any manual `alembic upgrade head` against production is forbidden outside the gated
  workflow.

## 3. Database Setup: Aiven PostgreSQL 18.7 Free

1. Sign up at [aiven.io](https://aiven.io) (no credit card required).
2. Create a service: **PostgreSQL 18.7**, plan: **Free Plan** (1 CPU, 1GB RAM, 1GB storage).
3. From the service overview, copy the **Service URI**:
   ```text
   postgres://avnadmin:PASSWORD@HOST:PORT/defaultdb?sslmode=require
   ```
4. Convert the prefix to `postgresql+asyncpg://`:
   ```text
   postgresql+asyncpg://avnadmin:PASSWORD@HOST:PORT/defaultdb?sslmode=require
   ```
5. Save this URI as `DATABASE_URL` in your GitHub Repository Secrets.

> [!TIP]
> **Inactivity Keepalive:** Aiven may sleep free databases after long inactivity. Because GitHub Actions runs every 6 hours and queries the database, the connection is kept active automatically.

---

## 4. Manual Testing & Verification

You can test the entire pipeline on demand without waiting for the cron timer:

1. In GitHub, click the **Actions** tab.
2. Select **Scheduled Batch Runner** in the left sidebar.
3. Click **Run workflow**:
   - Check `dry_run_daily_report` if you want to test report generation without messaging Telegram.
   - Check `force_daily_report` to generate and send a report regardless of the time window.
4. Inspect the workflow run logs to confirm successful execution.

### Local Testing with Python
To run the batch script locally with your `.env`:
```powershell
.\.venv\Scripts\python scripts/run_once.py --dry-run-daily-report
```

---

## 5. Troubleshooting Matrix

| Symptom | Cause | Solution |
|---|---|---|
| `FATAL: password authentication failed` | Incorrect Aiven credentials | Verify `DATABASE_URL` in GitHub Secrets. |
| Workflow fails on `alembic upgrade` | Missing SSL flag in connection string | Ensure `?sslmode=require` is at the end of `DATABASE_URL`. |
| Daily report not sent in morning | Iran timezone mismatch | Iran time is UTC+3:30; `cron: '30 4 * * *'` matches 08:00 AM Tehran. |
| Telegram message rejected | Bot not admin in channel | Add bot to your channel and grant "Post Messages" permission. |
| Backup fails with `rclone error` | Invalid B2 keys | Check `B2_APPLICATION_KEY_ID` and `B2_APPLICATION_KEY` in GitHub Secrets. |
| `you must use bucket "..." with this application key` | `B2_BUCKET_NAME` names a different bucket than the key allows | The workflow discovers the bucket from the key; correct the secret if you want it to be the fallback too. |
| `pg_dump: error: aborting because of server version mismatch` | Dump image older than the PostgreSQL server | Use `postgres:<server major>-alpine` in `scripts/backup.sh`. |

---

## 6. Production Read-Only Audit Role (`audit_ro`)

### 6.1 معرفی

نقش `audit_ro` در PostgreSQL Production به‌عنوان **Production Read-Only Audit Database Role** تعریف شده است.

- **Role:** `audit_ro`
- **Database:** `defaultdb`
- **Schema:** `public`

ویژگی‌های Role:

- `LOGIN = true`
- `SUPERUSER = false`
- `CREATEROLE = false`
- `CREATEDB = false`
- `REPLICATION = false`
- `BYPASSRLS = false`

عضویت (Membership):

- `avnadmin` عضو `audit_ro` با `ADMIN OPTION` است.
- این عضویت به معنی عضویت `audit_ro` در `avnadmin` نیست.

مجوزها (Permissions):

- `USAGE` روی schema `public`
- `SELECT` روی `public.bulletin_slots`
- `SELECT` روی `public.telegraph_reports`

مجوزهای ردشده (Verified denied):

- `INSERT` روی `bulletin_slots` = false
- `UPDATE` روی `telegraph_reports` = false
- بررسی قبلی نشان داده `INSERT`/`UPDATE`/`DELETE` روی هر دو جدول مجاز نیست.

### 6.2 مسئولیت Role

- خواندن داده‌های موردنیاز ممیزی تاریخی Telegraph.
- استفاده توسط GitHub Actions Workflow مربوط به audit (`audit-historical-telegraph-slot.yml`).
- محدود بودن به حداقل دسترسی لازم (Least Privilege).
- عدم استفاده برای عملیات عادی ربات یا انتشار محتوا.
- این Role مجوز اجرای تعمیر، انتشار Telegram یا تغییر Telegraph ندارد.

### 6.3 محدودیت‌های قطعی (Hard Limits)

- هرگز از `DATABASE_URL` اصلی برنامه برای ممیزی استفاده نشود.
- برای ممیزی Production فقط `AUDIT_DATABASE_URL` مجاز است.
- مقدار Secret، رمز یا DSN واقعی هرگز در مستندات، Log یا گزارش GitHub قرار نگیرد.
- هرگز به `audit_ro` مجوز نوشتن داده نشود.
- هرگز `SUPERUSER`، `CREATEDB`، `CREATEROLE`، `REPLICATION` یا `BYPASSRLS` فعال نشود.
- دسترسی فقط به جدول‌های موردنیاز و با تأیید مالک تغییر کند.
- این Role صرفاً برای ممیزی خواندنی است و مجوز تعمیر یا انتشار ندارد.

### 6.4 Secret اتصال

- نام Secret: `AUDIT_DATABASE_URL`
- کاربرد: DSN فقط‌خواندنی برای Role `audit_ro` در Production.
- فقط نام Secret و کاربرد آن مستند می‌شود؛ مقدار آن هرگز خوانده، چاپ یا ذخیره نمی‌شود.

### 6.5 Workflow

فایل Workflow: `.github/workflows/audit-historical-telegraph-slot.yml`

- وابستگی‌ها: `AUDIT_DATABASE_URL` و `TELEGRAPH_ACCESS_TOKEN`.
- Secretها فقط در Step موردنیاز (`Run read-only audit`) در دسترس هستند؛ هیچ Step دیگری به آنها دسترسی ندارد.
- JSON خروجی فقط به فایل `audit_result.json` نوشته می‌شود؛ در Log چاپ نمی‌شود.
- آپلود Artifact فقط در صورت موفقیت (`if: success()`) انجام می‌شود.
- اجرای Workflow صرفاً برای ممیزی است و به معنی اجازه تعمیر نیست.
- Workflow فقط از تب Actions به صورت دستی (`workflow_dispatch`) اجرا می‌شود.

### 6.6 تغییر مجوزها

- تغییر مجوزهای `audit_ro` نیازمند تأیید صریح مالک است.
- تغییر ساختار Role یا دسترسی‌های آن باید همراه با بررسی امنیتی و ثبت شواهد باشد.
- هیچ‌کس نباید فرض کند این Role مجوز یا مسئولیت بیشتری از موارد ثبت‌شده دارد.
- دسترسی فقط به جدول‌های موردنیاز و با تأیید مالک تغییر کند.

---

## 7. See Also

- [docs/BACKUP_RESTORE.md](file:///d:/Joud%20Files/middle-east-news-bot/docs/BACKUP_RESTORE.md) — Backup and disaster recovery procedures
- [docs/LOCAL_SETUP.md](file:///d:/Joud%20Files/middle-east-news-bot/docs/LOCAL_SETUP.md) — Local development guide
- [docs/archive/ANTI_IDLE.md](file:///d:/Joud%20Files/middle-east-news-bot/docs/archive/ANTI_IDLE.md) — Archived Oracle VM anti-idle guide
