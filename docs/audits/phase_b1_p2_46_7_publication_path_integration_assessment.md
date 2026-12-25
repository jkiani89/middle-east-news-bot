# P2.46.7 — Phase 2: Publication Path Integration Assessment

> نوع سند: Read-only Assessment & Implementation Plan
>
> این سند هیچ کد، Migration، تنظیمات، Worker، Telegram/Telegraph API، Worker/Scheduler، GitHub settings یا DB مشترک/Production را تغییر نداده یا اجرا نمی‌کند. هدف آن تعیین نحوهٔ اتصال امن Publication Operation Ledger (Phase 1) به مسیرهای واقعی انتشار است.

---

## 0. خلاصه اجرایی

- Phase 1 در commit `545da9746b208b24e66ebb46eed1fb91ebbbef28` روی شاخهٔ `phase-b1-publication-operation-ledger` قرار دارد و سرویس `app/publication_operations.py` API لازم (`begin_operation`، `finish_operation`، `get_operation`، `block_scope_if_pending`، `resolve_operation`) را فراهم می‌کند.
- در کد فعلی **هیچ مسیر انتشار Telegram یا Telegraph از Ledger استفاده نمی‌کند**. همهٔ مسیرهای واقعی ارسال یا نوشتن خارجی باید در Phase 2 اتصال داده شوند.
- چند retry خودکار یا تلویحی وجود دارد که پس از نتیجهٔ مبهم می‌تواند دوباره ارسال کند: `send_telegram_message_resilient`، claim با timeout ۱۵ دقیقه‌ای در `daily_report.py`، `recover_missed_briefings`، بازیابی خودکار صفحهٔ Telegraph، `publish_report` با `telegram_message_ids` و بازگشت به وضعیت قبلی، و `--force` در مسیر backfill.
- Telegram و Telegraph باید جداگانه مدل‌سازی شوند. Telegram ارسال پیام/عکس با message ID برمی‌گرداند؛ Telegraph صفحه را ایجاد یا ویرایش می‌کند و نتیجه path/URL دارد. یکسان‌گرفتن semantics آن‌ها نادرست است.
- هیچ exactly-once guarantee وجود ندارد و نباید ادعا شود. هدف، جلوگیری از ارسال/نوشتن دوم بدون marker committed و متوقف‌کردن scope هنگام `in_flight` یا `unknown` است.
- **پیشنهاد محدودهٔ Phase 2:** پیاده‌سازی مرحله‌ای در سه برش کوچک (2A تلگرام پایه، 2B تلگرام زمان‌بندی‌شده/هشدار/اسکریپت‌ها، 2C تلگراف) با commit و تست جداگانه؛ هیچ فعال‌سازی/Deploy تا پوشش کامل همهٔ مسیرهای فعال مجاز نیست. Gate، UI، GitHub Control Store و اجرای Migration در این سند خارج از دامنه‌اند.

---

## 1. Baseline و وضعیت Git

| مورد | مقدار |
|---|---|
| Repository | `jkiani89/middle-east-news-bot` |
| شاخهٔ Phase 1 | `phase-b1-publication-operation-ledger` |
| Phase 1 commit | `545da9746b208b24e66ebb46eed1fb91ebbbef28` |
| Parent مورد انتظار گزارش | همان Phase 1 commit |
| شاخهٔ جدید گزارش | `review/phase-b1-p2-46-7-publication-integration-assessment` |
| وضعیت working tree قبل از نوشتن سند | فقط untrackedهای قبلی: `b1test/`، `pg18/`، `pg18-install/`، `phase_a_evidence.patch` |
| فایل‌های application code تغییریافته | هیچ |
| Migration اجراشده | هیچ |

### تأیید baseline

- شاخهٔ کاری در زمان بررسی: `phase-b1-publication-operation-ledger`
- HEAD در زمان بررسی: `545da9746b208b24e66ebb46eed1fb91ebbbef28`
- `git merge-base` با baseline تأییدشده برابر همان commit است.
- فایل‌های Phase 1 در همان commit موجودند:
  - `app/publication_operations.py`
  - مدل `PublicationOperation` در `app/database/models.py`
  - `alembic/versions/d2e3f4a5b6c7_add_publication_operations.py`
  - `tests/test_publication_operation_ledger.py`
- شاخهٔ گزارش از همین commit ساخته شد. هیچ فایل dirty قبلی حذف یا تغییر داده نشد.
- در این مرحله هیچ تست، Migration، سرویس خارجی، Worker، Scheduler یا GitHub setting اجرا/تغییر داده نشد.

---

## 2. روش بررسی و شمارش call siteها

بررسی بر اساس کد موجود در commit Phase 1 و فقط به‌صورت read-only انجام شد:

- `app/telegram/publisher.py`
- `app/notifications/alerts.py`
- `app/reports/telegraph_client.py`
- `app/reports/telegraph_report.py`
- `app/reports/daily_report.py`
- `app/scheduler/jobs.py`
- `app/processors/pipeline.py`
- `scripts/run_once.py`
- `scripts/_backfill_phase12.py`
- `scripts/dev_only/send_daily_card.py`
- `scripts/dev_only/send_test_alert.py`
- `.github/workflows/cron.yml`، `daily_card_test.yml`، `_backfill_phase12.yml`
- جستجوی call siteهای مستقیم `httpx`، `urllib`، `bot.send_*` و `api.telegram.org` / `api.telegra.ph`

**تعداد ردیف‌های بررسی‌شده در جدول‌های بخش ۳: ۳۷ ردیف**، شامل:

- ۵ نقطهٔ transport/تماس خارجی
- ۸ نقطهٔ فراخوانی نوشتن Telegraph در گزارش
- ۶ تابع ارسال Telegram
- ۱۳ هماهنگ‌کننده/entry point (Scheduler، Pipeline، اسکریپت‌ها)
- ۵ مسیر پشتیبان، dry-run یا HTTP غیرانتشاری

> وضعیت هر ردیف، وضعیت **فعلی** است. `UNSAFE RETRY` یعنی علاوه بر نیاز به اتصال، رفتار retry فعلی هم باید در Phase 2 اصلاح شود. `NEEDS INTEGRATION` یعنی ارسال/نوشتن خارجی بدون Ledger انجام می‌شود و باید متصل شود. `COVERED BY DESIGN` فقط برای مسیر بدون side effect است. `OUT OF SCOPE` یعنی در این اتصال publication قرار نمی‌گیرد.

---

## 3. فهرست کامل external side-effect call siteها

### 3.1. Transportها و تماس‌های مستقیم خارجی (۵ ردیف)

| ID | فایل و خط / متد | side effect بیرونی | وضعیت فعلی | توضیح |
|---|---|---|---|---|
| A1 | `app/telegram/publisher.py:173` — `send_telegram_message_resilient` → `bot.send_message` | ارسال پیام Telegram | **UNSAFE RETRY** | سه بار retry روی `TimeoutError`، `TelegramNetworkError` و `TelegramRetryAfter`؛ timeout می‌تواند پس از پذیرش سرور رخ دهد. |
| A2 | `app/telegram/publisher.py:515` — `publish_daily_card_photo` → `bot.send_photo` | ارسال عکس به admin/channel | **NEEDS INTEGRATION** | retry داخلی ندارد، اما crash بین ارسال و ثبت JobLog می‌تواند دوباره ارسال کند. |
| A3 | `app/notifications/alerts.py:87-97` — `_send_telegram_message` → `httpx.AsyncClient.post` | ارسال پیام هشدار admin | **UNSAFE RETRY** | timeout/خطای شبکه نتیجه را مبهم می‌کند و در اجرای بعدی دوباره تلاش می‌شود؛ cooldown فقط بعد از موفقیت ثبت می‌شود. |
| A4 | `scripts/dev_only/send_test_alert.py:97-105` — `httpx.AsyncClient.post` | ارسال مستقیم پیام تست به Telegram | **NEEDS INTEGRATION** | ارسال مستقیم، جدا از `publish_flag_alert` و بدون Ledger؛ اگر باقی بماند باید گیت شود یا غیرفعال شود. |
| A5 | `app/reports/telegraph_client.py:126-132` — `_call` → `httpx.AsyncClient.post` | `createAccount`، `createPage`، `editPage` (نوشتن)؛ `getPage`، `getPageList` (خواندن) | **NEEDS INTEGRATION** | نقطهٔ واحد HTTP کلاینت؛ classify خطاها اکنون همه را به `TelegraphError` تبدیل می‌کند. `create_account` در خط ۱۵۷ توکن را در warning log می‌نویسد (یافتهٔ امنیتی، بدون چاپ مقدار). |

### 3.2. فراخوانی‌های نوشتن Telegraph در گزارش (۸ ردیف)

| ID | فایل و خط | عمل | وضعیت فعلی | توضیح |
|---|---|---|---|---|
| B1 | `app/reports/telegraph_report.py:1391` — `ensure_token()` | احتمال `createAccount` در صورت نبود توکن | **NEEDS INTEGRATION** | در production بدون توکن `TELEGRAPH_DISABLED` برمی‌گردد، اما در محیط غیر production می‌تواند حساب موقت بسازد؛ یک external mutation است. |
| B2 | `telegraph_report.py:1547` — `edit_page` | ویرایش صفحهٔ موجود موضوع | **NEEDS INTEGRATION** | قبل از فراخوانی هیچ marker Ledger نیست؛ خطای timeout به `TelegraphError` تبدیل می‌شود و rerun بعدی دوباره edit می‌کند. |
| B3 | `telegraph_report.py:1566` — `edit_page` | ویرایش صفحهٔ orphan تأییدشده پس از `pending_create` | **UNSAFE RETRY** | بازیابی خودکار صفحهٔ orphan در rerun و سپس edit؛ با نتیجهٔ مبهم، Ledger باید scope را بسته نگه دارد و این مسیر نباید خودکار ادامه دهد. |
| B4 | `telegraph_report.py:1644` — `create_page` | ایجاد صفحهٔ جدید موضوع/بخش | **UNSAFE RETRY** | `pending_create` قبل از create ثبت می‌شود، اما rerun خودکار می‌تواند orphan را adopt/edit یا در صورت اثبات‌نشدن، دوباره create را آغاز کند. |
| B5 | `telegraph_report.py:1748` — `edit_page` | ویرایش pass دوم برای تکمیل navigation بین بخش‌ها | **NEEDS INTEGRATION** | نوشتن بیرونی مستقل است و به‌عنوان بخشی از یک گزارش، باید operation identity جدا داشته باشد. |
| B6 | `telegraph_report.py:1802` — `edit_page` | ویرایش صفحهٔ surplus به stub بازنشسته | **NEEDS INTEGRATION** | همان ریسک timeout/rerun؛ باید operation مستقل و scope مشترک با slot داشته باشد. |
| B7 | `telegraph_report.py:1840` — `edit_page` | ویرایش صفحهٔ index موجود | **NEEDS INTEGRATION** | index باید پس از تکمیل صفحات، operation مستقل داشته باشد. |
| B8 | `telegraph_report.py:1844` — `create_page` | ایجاد صفحهٔ index جدید | **UNSAFE RETRY** | ایجاد index با `pending_create`/rerunفعلی محافظت نشده؛ timeout می‌تواند index تکراری یا وضعیت ناشناخته بسازد. |

### 3.3. توابع ارسال Telegram (۶ ردیف)

| ID | فایل و خط | وضعیت فعلی | توضیح |
|---|---|---|---|
| C1 | `app/telegram/publisher.py:159` — `send_telegram_message_resilient` | **UNSAFE RETRY** | retry داخلی روی timeout/network؛ مصرف‌کنندهٔ مشترک همهٔ ارسال‌های متنی. |
| C2 | `publisher.py:208` — `publish_report` | **UNSAFE RETRY** | ارسال channel chunks + admin summary؛ resume از `DailyReport.telegram_message_ids`؛ در except، حتی پس از partial delivery، `db_report.status = "failed"` می‌شود. |
| C3 | `publisher.py:409` — `publish_admin_report` | **UNSAFE RETRY** | chunks را با helper مقاوم ارسال می‌کند؛ خطا در `publish_slot_briefing` جدا گرفته می‌شود و retry نوبت بعد ممکن است. |
| C4 | `publisher.py:767` — `publish_immediate_analysis` | **UNSAFE RETRY** | ارسال فوری با helper مقاوم؛ خطا در `_publish_immediate_safely` بلعیده می‌شود و مقاله در اجرای بعدی/دوباره می‌تواند منتشر شود. |
| C5 | `publisher.py:976` — `publish_flag_alert` | **UNSAFE RETRY** | helper مقاوم؛ خطا را می‌بلعد و `return sent` می‌کند؛ payload/run identity پایدار ندارد. |
| C6 | `publisher.py:468` — `publish_daily_card_photo` | **NEEDS INTEGRATION** | `send_photo` مستقیم، بدون helper؛ loop روی admin/channel و بدون Ledger. |

### 3.4. هماهنگ‌کننده‌ها، Scheduler و Scripts (۱۳ ردیف)

| ID | فایل و خط / تابع | وضعیت فعلی | توضیح |
|---|---|---|---|
| D1 | `app/scheduler/jobs.py:381` — `publish_slot_briefing` | **UNSAFE RETRY** | ابتدا Telegraph، سپس `publish_report`، سپس `publish_admin_report`؛ `claim_slot` پس از timeout ۱۵ دقیقه‌ای می‌تواند دوباره claim کند و در خطای Telegram، `release_slot` صدا زده می‌شود. |
| D2 | `jobs.py:656` — `_publish_slot_briefing` | **NEEDS INTEGRATION** | wrapper سازگاری؛ همان رفتار `publish_slot_briefing` را دارد. |
| D3 | `jobs.py:676` — `daily_report` | **UNSAFE RETRY** | مسیر legacy ۲۴ساعته؛ `publish_report` را با `session` صدا می‌زند؛ وضعیت `DailyReport` مبنای retry بعدی است. |
| D4 | `jobs.py:760` — `daily_card_job` | **NEEDS INTEGRATION** | فقط `JobLog.status == "success"` را در `should_run_daily_card` بررسی می‌کند؛ crash پس از send می‌تواند دوباره ارسال کند. |
| D5 | `jobs.py:926` — `recover_missed_briefings` | **UNSAFE RETRY** | فقط `slot_status` را می‌بیند؛ pending/unknown در Ledger را نمی‌بیند و پس از timeout claim دوباره `daily_report` را اجرا می‌کند. |
| D6 | `jobs.py:976` — `run_scheduled_briefings` | **UNSAFE RETRY** | slot جاری + recovery؛ هیچ بررسی Ledger قبل از generation/publish ندارد. |
| D7 | `app/processors/pipeline.py:411` — `_publish_immediate_safely` | **UNSAFE RETRY** | همهٔ خطاهای `publish_immediate_analysis` را می‌بلعد و `False` برمی‌گرداند؛ هیچ نشانه‌ای از pending/unknown باقی نمی‌ماند. |
| D8 | `pipeline.py:2098` — `await publish_flag_alert(...)` | **NEEDS INTEGRATION** | یک بار در پایان batch؛ خطا را می‌بلعد؛ run identity پایدار برای payload ندارد. |
| D9 | `scripts/run_once.py:314,334,336,353,382` | **NEEDS INTEGRATION** | `run_scheduled_briefings`، `daily_report`، `daily_card_job`، `maybe_send_admin_alert`؛ تصمیم‌های `should_run_daily_report`/`should_run_daily_card` فقط وضعیت جدول‌های موجود را می‌بینند. |
| D10 | `app/notifications/alerts.py:148` — `maybe_send_admin_alert` | **UNSAFE RETRY** | `_send_telegram_message` را با `wait_for` صدا می‌زند؛ خطا را می‌بلعد؛ در اجرای بعدی دوباره بررسی می‌کند. |
| D11 | `scripts/dev_only/send_daily_card.py:54` | **NEEDS INTEGRATION** | `publish_daily_card_photo(...dry_run=False)` را مستقیم صدا می‌زند؛ در `cron.yml` مسیر `card_only` و در `daily_card_test.yml` استفاده می‌شود. |
| D12 | `scripts/_backfill_phase12.py:238` | **UNSAFE RETRY** | `publish_telegraph_report(..., force=...)` را مستقیم و با گزینهٔ force صدا می‌زند؛ slot claim معمول را دور می‌زند. |
| D13 | `app/reports/telegraph_report.py:1245` — `publish_telegraph_report` | **UNSAFE RETRY** | چرخهٔ کامل صفحات + index؛ pending/unknown ندارد؛ rerun خودکار و بازیابی orphan دارد؛ وضعیت `failed`/`partial` را در DB می‌نویسد. |

### 3.5. مسیرهای پشتیبان، dry-run یا HTTP غیرانتشاری (۵ ردیف)

| ID | فایل / مسیر | وضعیت فعلی | توضیح |
|---|---|---|---|
| E1 | `telegraph_report.py:1095` — `_recover_pending_page` | **UNSAFE RETRY** | فقط `getPageList`/`getPage` می‌خواند، اما خروجی `adopted` باعث `edit_page` در خط ۱۵۶۶ می‌شود؛ این بازیابی خودکار در rerun با نتیجهٔ مبهم ناسازگار است. |
| E2 | `telegraph_client.py` — `get_page`، `list_pages_until_end` → `_call` | **OUT OF SCOPE** (برای marker) | خواندن است؛ side effect انتشار ندارد. اما `ensure_token` در بعضی مسیرها می‌تواند `createAccount` انجام دهد (B1). |
| E3 | `publisher.py:1041-1068` — `_run_cli_dry_run` | **COVERED BY DESIGN** | فقط `publish_report(..., dry_run=True)` را صدا می‌زند؛ هیچ ارسال خارجی ندارد. |
| E4 | `scripts/dev_only/test_live_daily_report.py` | **OUT OF SCOPE** | فقط تولید/ذخیرهٔ گزارش با Gemini/DB است؛ ارسال Telegram/Telegraph ندارد. |
| E5 | `app/collectors/rss_collector.py` و `scripts/phase20_run_audit.py` | **OUT OF SCOPE** | HTTP GET برای جمع‌آوری RSS/بازبینی است، نه انتشار. |

> **نکته دربارهٔ پوشش:** `publish_telegraph_report` در D13 و B1–B8 هم‌زمان آمده‌اند؛ ردیف D13 وضعیت کل مسیر را نشان می‌دهد و B1–B8 نقاط فراخوانی داخل آن هستند. `send_telegram_message_resilient` در C1 و A1 نیز به همین دلیل دو نمای متفاوت دارند.

---

## 4. طراحی اتصال

### 4.1. قواعد عمومی برای همهٔ مسیرها

این قواعد برای هر ۱۰ پرسش بخش ۴ درخواست کاربر اعمال می‌شود و جدول‌های 4.2 تا 4.5 مقادیر اختصاصی هر مسیر را تکمیل می‌کنند.

1. **`operation_id` پایدار:** یک شناسهٔ متنی یکتا و قابل بازتولید برای «یک منطق انتشار» در یک attempt مشخص. باید از target/زمان/محتوا ساخته شود و در retry/restart همان مقدار بماند. شناسهٔ attempt اولیه ثابت است؛ پس از `failed` قطعی، retry فقط با `operation_id` جدید و مجوز صریح مالک استفاده می‌کند. هیچ شمارندهٔ تصادفی یا timestamp غیرقابل‌بازتولید برای attempt اولیه استفاده نمی‌شود.
2. **`scope_key`:** گروهی از عملیات‌ها که نباید هم‌زمان یا پس از نتیجهٔ مبهم ادامه یابند. هر `in_flight`/`unknown` در scope، همهٔ عملیات آن scope را مسدود می‌کند. `published` scope را مسدود نمی‌کند، اما همان `operation_id` دیگر قابل استفاده نیست.
3. **تشخیص تکرار:** PK `operation_id` در Ledger + پرس‌وجوی `in_flight`/`unknown` در `scope_key` (توسط `begin_operation` و `block_scope_if_pending`). برای محتوای قابل تغییر، hash محتوا/چیدمان در `operation_id` می‌آید تا محتوای جدید operation جدید باشد و محتوای یکسان دوباره ارسال/نوشته نشود. استفادهٔ مجدد از `operation_id` موجود باید `OperationConflictError` بدهد.
4. **نقطهٔ `begin_operation`:** پس از همهٔ بررسی‌های محلی و بدون side effect (safe-mode، dry-run، content-quality، ساخت محتوا، محاسبهٔ chunk/plan) و **قبل از اولین فراخوانی خارجی**. هماهنگ‌کننده‌ها باید حتی قبل از تولید گزارش/claim، `block_scope_if_pending` را صدا بزنند تا scope مسدود قبل از کار سنگین یا ارسال متوقف شود. هر خطای `OperationLedgerError` در این بررسی‌ها fail-closed است: هیچ ارسالی انجام نمی‌شود و fallback به مسیر قدیمی مجاز نیست.
5. **تضمین marker قبل از side effect:** `begin_operation` تراکنش کوتاه خود را با قفل advisory و commit کامل می‌کند و فقط بعد از بازگشت موفق، فراخوانی خارجی انجام می‌شود. هیچ تراکنش DB در طول تماس شبکه باز نگه داشته نمی‌شود. در Telegraph، نشانگر `pending_create` موجود فقط بعد از commit موفق Ledger و قبل از `create_page` قابل نوشتن است؛ شکست commit آن نیز باید مانع ارسال شود. اگر `begin_operation`خطا بدهد، هیچ ارسالی مجاز نیست و «failed» durable ادعا نمی‌شود.
6. **ثبت موفقیت:** فقط پس از پاسخ قطعی API که side effect را تأیید می‌کند، `finish_operation(outcome="published", result_ref=...)` صدا زده می‌شود. `result_ref` باید شاهد قابل بازبینی باشد: message ID/chat ID برای Telegram، یا path/url برای Telegraph. به‌روزرسانی وضعیت برنامه (`DailyReport`، `JobLog`، `TelegraphReport`، `bulletin_slots`) باید بعد از `published` و به‌صورت idempotent انجام شود؛ شکست آن نباید باعث ارسال دوباره شود. در چند chunk، هر chunk operation مستقل دارد؛ chunkهای قبلی می‌توانند `published` باشند و chunk بعدی پس از marker خود ارسال شود.
7. **timeout، connection reset و پاسخ مبهم:** هر timeout، قطع اتصال، خطای 5xx، پاسخ غیرقابل‌تفسیر، و هر خطای پس از شروع احتمالی درخواست باید به `finish_operation(outcome="unknown", event_id=..., error_code=..., failure_stage=...)` تبدیل شود. نتیجهٔ مبهم هرگز `failed` نمی‌شود. اگر همان نوشتن `unknown` هم شکست بخورد، رکورد `in_flight` قبلی باقی می‌ماند و scope مسدود است. timeout به‌تنهایی هرگز اثبات عدم انتشار نیست.
8. **خطاهای مجاز برای `failed`:** فقط زمانی که شواهد قطعی وجود دارد که هیچ side effect خارجی رخ نداده است. نمونه‌ها: رد صریح API قبل از پردازش درخواست (با `failure_stage="confirmed_api_rejection"` یا `confirmed_non_publication`)، یا شکست اعتبارسنجی محلی پیش از هر تماس خارجی. timeout، reset، 5xx، پاسخ مبهم، خطای شبکه، و ارسال جزئی هرگز `failed` نیستند. طبقه‌بندی دقیق exceptionهای Telegram/Telegraph باید در Phase 2 با تست و مستندات تأیید شود؛ فعلاً همهٔ آن‌ها در کد موجود قابل تفکیک نیستند (بخش ۱۱).
9. **شکست نوشتن completion:** `finish_operation` ممکن است `OperationCompletionError` بدهد؛ در این حالت رکورد `in_flight` قبلی در DB باقی می‌ماند و scope را مسدود نگه می‌دارد. caller نباید ارسال را تکرار کند، نباید slot را release کند، نباید `DailyReport`/`TelegraphReport` را به `failed` تغییر دهد و نباید موفقیت جعلی ثبت کند. فقط بازیابی state برنامه از روی `result_ref` یک عملیات `published` مجاز است، آن هم بدون ارسال مجدد.
10. **resolve فقط توسط مالک:** هیچ job، scheduler، retry یا cleanup خودکار اجازهٔ resolve ندارد. فقط مالک با `resolve_operation` و شواهد صریح:
    - `acknowledged_ambiguity`: وضعیت `unknown` می‌ماند؛ scope مسدود می‌ماند؛ شواهد ابهام، owner و زمان ثبت می‌شود.
    - `verified_non_publication`: با شواهد قطعی عدم انتشار، وضعیت `failed` می‌شود و scope برای «تلاش جدید با مجوز جداگانه» آزاد می‌شود؛ تاریخ حفظ می‌شود.
    - `duplicate_risk_accepted`: تصمیم صریح مالک برای پذیرش ریسک تکرار است، نه اثبات عدم انتشار؛ وضعیت `unknown` و scope مسدود می‌ماند و شواهد/دلیل ثبت می‌شود.
    - `in_flight` کهنه (پیش‌فرض ۱۵ دقیقه) هم فقط با resolve مالک قابل تغییر است؛ `in_flight` تازه قابل resolve نیست. هیچ رکوردی حذف نمی‌شود.

### 4.2. جدول Telegram

| مسیر | 1) operation_id پیشنهادی | 2) scope_key پیشنهادی | 3) تشخیص تکرار | 4) begin_operation | 5) تضمین marker | 6) finish موفق | 7) timeout/مبهم → unknown | 8) failed مجاز | 9) شکست completion | 10) resolve مالک |
|---|---|---|---|---|---|---|---|---|---|---|
| `send_telegram_message_resilient` | توسط caller تعیین می‌شود؛ خود helper نباید operation_id بسازد. برای یک send: `<caller_op_id>:send` | همان scope caller | caller `operation_id` + scope | در helper **نه**؛ caller قبل از helper. helper نباید retry مبهم داشته باشد. | marker should already be committed before helper call | helper فقط نتیجهٔ API را برمی‌گرداند؛ caller `published` را ثبت می‌کند. | helper باید timeout/network را بدون retry به caller بدهد تا caller `unknown` ثبت کند. | helper خودش `failed` ثبت نمی‌کند. | خطای finish با caller است؛ `in_flight` باقی می‌ماند. | فقط owner روی رکورد caller؛ helper دخالتی ندارد. |
| `publish_report` | slot: `telegram:briefing:<report_date>:<slot_hour>:chunk:<n>:attempt:<attempt>`؛ legacy: `telegram:daily:<report_date>:chunk:<n>:attempt:<attempt>`؛ admin summary: `...:admin_summary` | `telegram:briefing:<report_date>:<slot_hour>:<channel_key>` یا `telegram:daily:<report_date>:<channel_key>` (channel+admin summary در همین scope) | `operation_id` + pending scope؛ برای resume نباید فقط به `DailyReport.telegram_message_ids` اتکا شود | پس از محاسبهٔ chunks و بررسی content-quality/dry-run، قبل از هر `send_telegram_message_resilient`؛ برای هر chunk marker جدا | begin تا commit موفق؛ سپس helper؛ `DailyReport` commit بعد از finish، نه قبل از send | پس از پاسخ تأییدشدهٔ هر chunk: `result_ref` شامل chat_id/message_id؛ admin summary نتیجهٔ جدا؛ فقط بعد از همه `DailyReport` را published کن | timeout/network/5xx/پاسخ نامعتبر و هر خطای پس از ارسال جزئی → chunk جاری `unknown`؛ chunkهای قبلی `published` می‌مانند | فقط رد صریح API قبل از ارسال آن chunk؛ `failure_stage=confirmed_api_rejection`؛ هرگز partial را `failed` نکن | `in_flight` باقی می‌ماند؛ `db_report.status="failed"` نباید نوشته شود؛ slot release نشود؛ retry/ارسال دوباره نشود | owner با شواهد هر chunk؛ `verified_non_publication` فقط اگر قطعی باشد؛ ambiguity/duplicate-risk scope را باز نمی‌کنند |
| `publish_admin_report` | `telegram:admin:<logical_key>:chunk:<n>:attempt:<attempt>` | `telegram:admin:<logical_key>:<admin_key>` (جدا از scope کانال؛ orchestrator در صورت unknown بودن کانال آن را صدا نمی‌زند) | `operation_id` + pending scope | پس از محاسبهٔ chunks و dry-run، قبل از اولین helper | marker commit قبل از helper | `result_ref` = chat_id/message_id هر chunk؛ فقط پس از همه chunks `published` | timeout/network/partial → `unknown` | فقط رد صریح API برای chunk بدون side effect؛ `confirmed_api_rejection` | `in_flight` باقی می‌ماند؛ slot/کانال نباید به‌خاطر آن release شود | owner با شواهد؛ scope admin جدا مدیریت می‌شود |
| `publish_immediate_analysis` | `telegram:immediate:<article_id>:chunk:<n>:attempt:<attempt>` (در `ImmediateAnalysis` یا پارامتر جدید از pipeline) | `telegram:immediate:<article_id>` (یا `<event_id>` اگر پایدارتر باشد؛ باید در pipeline تعیین شود) | article/event identity + content hash در صورت تغییر محتوا؛ operation_id + scope | پس از checks (safe-mode/dry-run/content quality) و قبل از هر send؛ `_publish_immediate_safely` باید context را پاس دهد | marker commit قبل از helper؛ `_publish_immediate_safely` نباید خطای Ledger را به `False` ساده تبدیل و نادیده بگیرد | `result_ref` = message_id/chat_id؛ `published` فقط بعد از همه chunks | timeout/network/5xx/partial → `unknown`؛ scope article مسدود | فقط رد صریح API قبل از ارسال؛ محلی validate قبل از begin | `in_flight` باقی می‌ماند؛ article را نمی‌توان دوباره publish کرد؛ `_publish_immediate_safely` باید pending را log/return کند | owner؛ بعد از ambiguity هیچ republish خودکار؛ retry فقط attempt جدید با مجوز |
| `publish_daily_card_photo` | برای هر مقصد: `telegram:daily_card:<date>:dest:<admin|channel>:attempt:<attempt>` | `telegram:daily_card:<date>` (همهٔ مقصدها؛ جلوگیری از دوباره‌کاری بین cron/card_only/manual) | date + destination + caption/image hash در صورت تغییر؛ operation_id + scope | پس از محاسبهٔ destinations و checks، قبل از `bot.send_photo` برای هر destination | marker commit قبل از `send_photo`؛ ارسال اول (admin) published شدنش اجازهٔ ارسال دوم با op جدید را می‌دهد | `result_ref` = chat_id/message_id/dest | timeout/network/partial (مثلاً admin موفق، channel ناموفق) → `unknown` برای آن destination؛ scope مسدود | فقط رد صریح API قبل از ارسال؛ local validation | `in_flight` باقی؛ JobLog موفق نشود؛ destination دیگر بدون resolve ارسال نشود | owner با شواهد؛ `verified_non_publication` فقط برای destination‌ای که هیچ ارسالی ندارد |
| `publish_flag_alert` | `telegram:flag_alert:<payload_digest>:chunk:<n>:attempt:<attempt>`؛ digest = hash پایدار از article_idهای مرتب‌شده + total + max items + kind | `telegram:flag_alert:<payload_digest>` | digest payload؛ operation_id + scope | پس از `entries`/`enabled`/dry-run و محاسبهٔ متن، قبل از هر send | marker commit قبل از helper | `result_ref` = message_id/chat_id chunks؛ فقط پس از همه chunks `published` | timeout/network/partial → `unknown`؛ scope همان payload مسدود؛ payload متفاوت scope جدا دارد | فقط reject صریح API؛ timeout/network هرگز | `in_flight` باقی؛ `except` فعلی نباید خطای Ledger را به success تبدیل کند؛ no auto retry | owner؛ ambiguity یا duplicate-risk scope را باز نمی‌کند |
| `_send_telegram_message` (alerts) | `telegram:admin_alert:<trigger_identity>:<alert_type>:attempt:<attempt>`؛ `trigger_identity` = job_log.id یا window/hour پایدار (باید از `maybe_send_admin_alert` پاس شود) | `telegram:admin_alert:<alert_type>:<trigger_window>` | alert_type + trigger identity؛ operation_id + scope | پس از تعیین `alert_type` و قبل از `httpx.post` | marker commit قبل از `client.post` | فقط بعد از HTTP موفق `published` با result_ref (حداقل alert_type/زمان/شناسه اجرا؛ message_id اگر از پاسخ استخراج شود) | timeout/network/5xx/پاسخ نامعتبر → `unknown`؛ cooldown به‌عنوان sent ثبت نشود | فقط 4xx صریح با اثبات عدم پذیرش؛ `confirmed_api_rejection` | `in_flight` باقی؛ `maybe_send_admin_alert` خطا را fail-safe log کند اما cooldown/موفقیت ثبت نکند | owner؛ هیچ ارسال خودکار بعدی تا resolve |
| `scripts/dev_only/send_test_alert.py` | اگر باقی بماند: `telegram:dev_test_alert:<scope_input>:attempt:<explicit>`؛ اما بهتر است حذف/غیرفعال شود | `telegram:dev_test_alert:<explicit_scope>` | op_id + scope | باید از helper گیت‌شده استفاده کند، نه `httpx.post` مستقیم | بدون marker هیچ ارسالی مجاز نیست | همان قرارداد helper | timeout/network → `unknown` | همان قرارداد | همان قرارداد | owner؛ این اسکریپت ابزار dev است و نباید در production اجرا شود |
| `scripts/dev_only/send_daily_card.py` | از `publish_daily_card_photo` با context `date` + `attempt` صریح؛ حالت `--send` در تست دستی باید `attempt` جداگانهٔ explicit داشته باشد | `telegram:daily_card:<date>` | date + dest + attempt؛ بدون attempt تصادفی | قبل از `send_photo` توسط publisher؛ script باید scope/attempt را پاس دهد | همان publisher | همان publisher | همان publisher | همان publisher | همان publisher | owner |

### 4.3. جدول Telegraph

Telegram و Telegraph هم‌معنا نیستند: در Telegram نتیجهٔ موفق message ID دارد و یک پیام قابل ویرایش نیست؛ در Telegraph `createPage` صفحهٔ جدید با path/url می‌سازد و `editPage` همان صفحه را بازنویسی می‌کند. بنابراین:

- هر `createPage` و هر `editPage` (موضوع، navigation، retire، index) **operation identity مستقل** دارد.
- همهٔ نوشتن‌های یک slot در یک `scope_key` مشترک‌اند تا `unknown` در یک صفحه، نوشتن صفحات بعدی و index و اطلاع‌رسانی Telegram را متوقف کند؛ `published` یک صفحه، نوشتن صفحهٔ بعدی را مسدود نمی‌کند.
- متن صفحه/چیدمان در `operation_id` به‌صورت hash می‌آید. اگر همان محتوا دوباره در rerun دیده شود، operation قبلی `published` است و باید بدون تماس خارجی skip شود. اگر محتوا تغییر کرده باشد، operation جدید با hash جدید ساخته می‌شود.
- `_recover_pending_page` در وضعیت فعلی فقط read است، اما caller آن را به `edit_page` تبدیل می‌کند. در Phase 2 تا وقتی scope مسدود است، نباید اجرا/اقدام شود؛ `unknown` هرگز نباید orphan را خودکار adopt/edit کند.

| مسیر | 1) operation_id پیشنهادی | 2) scope_key پیشنهادی | 3) تشخیص تکرار | 4) begin_operation | 5) تضمین marker | 6) finish موفق | 7) timeout/مبهم → unknown | 8) failed مجاز | 9) شکست completion | 10) resolve مالک |
|---|---|---|---|---|---|---|---|---|---|---|
| ایجاد صفحهٔ موضوع/بخش (`create_page`، خط ۱۶۴۴) | `telegraph:<report_date>:<slot_hour>:topic:<topic_key>:part:<n>:create:<layout_hash>:attempt:<attempt>` | `telegraph:slot:<report_date>:<slot_hour>:<account_key>` | `operation_id` + pending scope؛ layout_hash بخش + slot/topic/part؛ `pending_create` شاهد کمکی است نه جایگزین Ledger | پس از plan و محاسبهٔ hash، قبل از `pending_create`/`create_page`؛ اگر scope مسدود است اصلاً begin نمی‌شود | begin commit؛ سپس (در صورت حفظ) `pending_create` commit شود؛ سپس `create_page`؛ هر شکست قبل از create مانع ارسال است | `result_ref` = `{"path": ..., "url": ...}`؛ سپس حذف `pending_create` و ثبت state | timeout/reset/5xx/پاسخ مبهم create → `unknown`؛ scope کل slot مسدود؛ در اجرای بعدی `_recover_pending_page` نباید خودکار edit/adopt کند | فقط پاسخ صریح API که اثبات کند صفحه ساخته نشده؛ `confirmed_api_rejection`؛ timeout/reset هرگز | `in_flight` باقی؛ `TelegraphReport` نباید completed/partial=new page ثبت شود؛ index و Telegram متوقف | owner؛ برای create مبهم اگر بعداً وجود صفحه اثبات شد، Phase 1 classification برای «published» ندارد → scope تا تصمیم/قابلیت آینده مسدود می‌ماند |
| ویرایش صفحهٔ موضوع (`edit_page`، خطوط ۱۵۴۷، ۱۵۶۶، ۱۷۴۸، ۱۸۰۲، ۱۸۴۰) | `telegraph:<report_date>:<slot_hour>:<action>:<topic_key>:part:<n>:<content_hash>:attempt:<attempt>`؛ `action` ∈ `edit|nav|retire|index_edit`؛ برای صفحهٔ adoptشده نیز operation مستقل با path و content hash | همان `telegraph:slot:<report_date>:<slot_hour>:<account_key>` | hash محتوای جدید + path + topic/part؛ operation_id + scope | پس از محاسبهٔ محتوای نهایی و hash، قبل از `edit_page`؛ اگر scope مسدود است متوقف | begin commit قبل از `edit_page`؛ هیچ نوشتن DB برنامه‌ای به‌جای marker نیست | `result_ref` = path/url؛ سپس ثبت state | timeout/reset/5xx/پاسخ مبهم → `unknown`؛ صفحه ممکن است قدیم یا جدید باشد؛ scope مسدود؛ هیچ retry خودکار edit | فقط اگر API صریحاً ویرایش را رد کرده باشد و هیچ نوشتنی رخ نداده؛ `confirmed_api_rejection` | `in_flight` باقی؛ `TelegraphReport` status مبنای retry نشود؛ index/notification متوقف | owner؛ شواهد باید شامل بررسی صفحه (getPage) و پاسخ API باشد؛ `verified_non_publication` فقط با اثبات عدم تغییر؛ duplicate-risk هم scope را باز نمی‌کند |
| index publication (`create_page` خط ۱۸۴۴ / `edit_page` خط ۱۸۴۰) | ایجاد: `telegraph:<slot>:index:create:<index_hash>:attempt:<attempt>`؛ ویرایش: `...:index:edit:<content_hash>:attempt:<attempt>` | همان scope slot | hash محتوای index + وضعیت index path؛ operation_id + scope | فقط پس از تکمیل موفق همهٔ صفحات لازم؛ قبل از create/edit index | begin commit قبل از create/edit | `result_ref` = index path/url؛ فقط بعد از آن اجازهٔ Telegram notification در orchestrator | timeout/ambig → `unknown`؛ اگر index ساخته شده باشد Telegram نباید بدون resolve ارسال شود | فقط reject صریح API index بدون نوشتن | `in_flight` باقی؛ index/notification موفق ثبت نشود | owner؛ اگر index واقعاً ساخته شده باشد تا افزودن مسیر closure، `unknown` باقی می‌ماند |
| `_recover_pending_page` (خط ۱۰۹۵) | نباید خودش operation جدید بسازد؛ فقط بخشی از بررسی read-only برای operation ایجاد موجود است | همان scope slot؛ قبل از هر کار باید `block_scope_if_pending` بررسی شود | تطبیق pending با slot/topic/part + layout_hash + getPage | فقط پس از بررسی Ledger و فقط اگر scope مسدود نباشد؛ در وضعیت unknown اصلاً اجرا نشود | خودش marker نمی‌سازد؛ adoption آن فقط پس از begin و فقط به‌عنوان بخشی از operation ایجاد/ویرایش مجاز است | adoption به‌تنهایی `published` نیست؛ نتیجهٔ آن باید به شواهد تبدیل شود | اگر listing/getPage خطا داد یا کامل نبود → هیچ adoption/نوشتنی؛ `unknown` اگر عملیات قبلی مبهم است | adoption ناقص/مبهم نباید failed شود | هیچ release خودکار | owner؛ در صورت نیاز به ادامه، تصمیم صریح مالک برای resolution |
| `ensure_token` / `create_account` (خط ۱۶۴ `ensure_token`، خط ۱۵۷ log) | **پیشنهاد: حذف auto-create از مسیر انتشار؛ توکن باید از config بیاید.** اگر نگه داشته شود: `telegraph:account:<author_short_name>:create:attempt:<attempt>` | `telegraph:account:<author_short_name>` (جدا از scope صفحه‌ها) | author_short_name + attempt؛ توکن جدید قابل بازتولید نیست | اگر auto-create مجاز شد، قبل از `createAccount`؛ بهتر است fail-closed شود و `TelegraphNotConfiguredError` بدهد | marker commit قبل از `createAccount`؛ توکن باید امن persist شود | ساخت حساب به‌عنوان `published` با result_ref غیرحساس (short_name؛ هرگز token) | timeout/ambig → `unknown`؛ حساب ممکن است ساخته شده باشد و توکن گم شود | فقط reject صریح API | `in_flight` باقی؛ هیچ create بعدی تا resolve | owner؛ به‌دلیل غیرقابل‌بازیابی بودن حساب، توصیهٔ اصلی حذف auto-create است. یافتهٔ امنیتی: خط ۱۵۷ توکن را در warning log می‌نویسد و باید حذف شود. |
| `_backfill_phase12.py` (خط ۲۳۸) | از همان identityهای صفحه، اما `force` باید `attempt` صریح جدید بگیرد؛ برای بازپخش عمدی نباید operation_id منتشرشده را دوباره استفاده کند | همان scope slot | op_id + scope؛ force بدون attempt جدید ممنوع | قبل از هر صفحه؛ بررسی scope و pending | همان Publisher/Ledger | همان Publisher/Ledger | همان Publisher/Ledger | همان Publisher/Ledger | همان Publisher/Ledger | owner؛ این اسکریپت دستی باید یا حذف/غیرفعال شود یا فقط با context صریح اجرا شود |

### 4.4. جدول هماهنگ‌کننده‌ها و Scheduler

| مسیر | 1–3) identity/scope | 4–6) begin/marker/success | 7–8) unknown/failed | 9–10) completion failure/resolve |
|---|---|---|---|---|
| `publish_slot_briefing` | scope slot `telegraph:slot:...` و `telegram:briefing:...`؛ notification/admin identity از senderها | در start `block_scope_if_pending` هر دو scope را قبل از generate/claim صدا بزن؛ claim فعلی فقط بعد از این بررسی؛ `publish_telegraph_report` و `publish_report` هر کدام marker خود را دارند | اگر Telegraph `unknown` شد، Telegram notification و admin باید متوقف شوند؛ اگر Telegram notification `unknown` شد، admin نباید ارسال شود؛ slot `failed` نشود | خطای completion/ledger نباید `release_slot` یا `mark_slot_published` را اجرا کند؛ owner resolve |
| `daily_report` (legacy) | `telegram:daily:<report_date>`؛ chunks طبق `publish_report` | قبل از `generate_and_save_daily_report` scope را بررسی کن؛ `publish_report` marker می‌سازد | timeout/partial → unknown؛ `DailyReport` status ملاک نیست؛ retry خودکار ممنوع | `JobLog` فقط بعد از published موفق؛ completion failure → pending |
| `daily_card_job` | `telegram:daily_card:<date>`؛ destination ops طبق `publish_daily_card_photo` | قبل از fetch/render/send scope را بررسی کن؛ `publish_daily_card_photo` marker می‌سازد | تنظیم `JobLog success` فقط بعد از published؛ crash/timeout → pending/unknown | JobLog/DB نباید مبنای ارسال دوباره باشد |
| `recover_missed_briefings` | از scope همان slot | قبل از `slot_status`/`daily_report` برای هر کاندید `block_scope_if_pending`؛ هر pending/in_flight/unknown را skip کن | `slot_status` failed/in_flight قدیمی مبنای retry نیست؛ فقط Ledger free اجازهٔ تلاش جدید می‌دهد | هرگز عملیات ambiguous را خودکار resolve/retry نکن؛ فقط report کن |
| `run_scheduled_briefings` | مثل بالا | slot جاری هم قبل از publish بررسی scope؛ recovery پس از آن | `daily_report` اگر pending را برگرداند، خطای scheduler نیست اما نباید send شود | no release/resolve خودکار |
| `_publish_immediate_safely` | `telegram:immediate:<article_id>` | context را به `publish_immediate_analysis` پاس بده: article_id/event_id؛ قبل از publish بررسی/begin توسط publisher | خطای Ledger را log کن و `False` برگردان ولی scope pending را از بین نبر؛ `immediate_published` را موفق نشمار | no auto retry؛ مقاله را دوباره publish نکن |
| `pipeline` → `publish_flag_alert` | `telegram:flag_alert:<payload_digest>` | payload digest/context را بساز؛ `publish_flag_alert` marker می‌سازد | خطای Ledger را نادیده نگیر؛ alert exception نباید batch را خراب کند اما unknown باید باقی بماند | no auto retry؛ owner resolve |
| `run_once` / `should_run_*` | scopeهای daily/daily_card/slot | قبل از تصمیم `daily_report`/`daily_card_job`/`run_scheduled_briefings` و در finally `maybe_send_admin_alert`، pending بررسی شود؛ خطای Ledger fail-closed | `--force-daily-report`/`--force-daily-card` نباید published ID را دوباره اجرا کند؛ retry مبهم ممنوع | release/resolve خودکار ممنوع؛ alert fail-safe فقط برای «عدم ارسال» |
| `alerts.maybe_send_admin_alert` | `telegram:admin_alert:<trigger>:<alert_type>` | trigger identity (job log id/زمان) را به `_send_telegram_message` بده؛ marker قبل از HTTP | cooldown فقط پس از `published`؛ timeout → unknown؛ cooldown record نباید success ثبت کند | no auto retry؛ Ledger error → skip send و log |
| `send_daily_card.py --send` و cron `card_only` | از context تاریخ/attempt publisher | باید همان مسیر `publish_daily_card_photo` گیت‌شده را طی کند و pending را بررسی کند | بدون Ledger هیچ ارسالی نکن؛ dry-run/بدون `--send` side effect ندارد | no auto retry؛ attempt دستی باید صریح باشد |
| `_backfill_phase12.py` | scope slot + attempt صریح برای force | قبل از publish باید pending/scope بررسی شود؛ `force` فقط با attempt جدید و مجوز | timeout/partial = unknown؛ no auto | owner resolve؛ بهتر است در Phase 2 غیرفعال/محدود شود |

### 4.5. ترتیب دقیق فراخوانی Ledger و external API

برای هر واحد ارسال/نوشتن (مثلاً یک chunk Telegram یا یک بار `create_page`/`edit_page`):

1. اعتبارسنجی محلی کامل (dry-run/safe-mode/content quality/متن/محدودیت حجم/list کامل مقصدها). اگر dry-run یا safe-mode است، هیچ marker و هیچ تماس خارجی لازم نیست.
2. `block_scope_if_pending(scope_key)`؛ هر `OperationLedgerError` → توقف فوری، بدون توقف و بدون fallback به مسیر قدیمی. اگر blocker برگشت → توقف و گزارش وضعیت blocker.
3. ساخت `operation_id` قطعی از target + محتوا/hash + attempt.
4. `begin_operation(operation_id, scope_key, kind=..., path=..., target=..., incident_id=..., gate_epoch=...)`. فقط بازگشت موفق این تابع اجازهٔ تماس خارجی می‌دهد.
5. در Telegraph در صورت حفظ نشانگر `pending_create`، commit آن **بعد از** step 4 و **قبل از** `create_page`؛ شکست commit آن نیز مانع تماس خارجی است.
6. تماس خارجی؛ تا زمانی که پاسخ قطعی نیست، `finish_operation` صدا زده نمی‌شود.
7. طبقه‌بندی نتیجه:
   - موفق قطعی: `finish_operation(outcome="published", result_ref=...)`.
   - خطای صریح API با اثبات عدم side effect: `finish_operation(outcome="failed", error_code=..., failure_stage="confirmed_api_rejection" یا "confirmed_non_publication")`.
   - timeout/reset/5xx/پاسخ مبهم/partial: `finish_operation(outcome="unknown", event_id=..., error_code=..., failure_stage=...)`.
8. اگر `finish_operation` خطا داد: `in_flight` قبلی باقی می‌ماند؛ توقف loop؛ هیچ state موفق/ناموفقی در جدول‌های برنامه ثبت نشود؛ هیچ slot release نشود؛ retry نشود.
9. فقط بعد از `published`: به‌روزرسانی idempotent وضعیت برنامه (`DailyReport`، `JobLog`، `TelegraphReport`، `bulletin_slots`) از روی `result_ref`/نتایج Ledger. اگر این commit شکست بخورد، ارسال تکرار نمی‌شود؛ عملیات بعدی می‌تواند state را از روی Ledger ترمیم کند.
10. در loop چند chunk/چند صفحه: هر واحد مراحل 1–9 را جدا طی می‌کند. هر `unknown` فوراً loop را متوقف می‌کند و scope را مسدود نگه می‌دارد؛ هیچ cleanup/ادامهٔ خودکار وجود ندارد.

**نکتهٔ ترتیب Telegraph:** ابتدا plan تمام صفحات و محاسبهٔ hashها؛ سپس برای هر صفحه begin → (pending در صورت وجود) → create/edit → finish. صفحهٔ index فقط بعد از successful finish همهٔ صفحات لازم. `pending_create` و `_recover_pending_page` نباید قبل از بررسی Ledger اجرا شوند و نباید در وضعیت `unknown` باعث edit/adopt خودکار شوند.

---

## 5. رفتار خطاها و unknown outcomes

| وضعیت | رفتار لازم در Phase 2 | ممنوع |
|---|---|---|
| DB/Schema/Ledger در دسترس نیست یا جدول/rev نیست | fail-closed؛ هیچ ارسال/نوشتن خارجی انجام نمی‌شود؛ خطا log می‌شود | fallback به مسیر قدیمی؛ نادیده‌گرفتن خطا در `except` |
| `begin_operation` خطا (insert/commit/connection) | هیچ ارسالی نمی‌شود؛ caller خطای pre-send را گزارش می‌کند | ادعای ثبت durable `failed`؛ ادامهٔ send |
| `finish_operation` خطا بعد از send | `in_flight` قبلی باقی می‌ماند؛ scope مسدود؛ هیچ retry نیست | نوشتن `failed` در DB برنامه؛ release slot؛ ارسال دوباره |
| timeout/connection reset/5xx/پاسخ مبهم | `unknown` ثبت می‌شود؛ scope مسدود | `failed` ثبت‌کردن؛ timeout را اثبات عدم انتشار دانستن |
| partial delivery (مثلاً chunk 1 موفق، chunk 2 timeout) | chunk 1 `published`، chunk 2 `unknown`؛ کل scope مسدود؛ index/admin/notification بعدی متوقف | `failed` کردن کل عملیات؛ resume خودکار از app state |
| رد صریح API قبل از side effect | فقط با شاهد قطعی `failed` با `failure_stage=confirmed_api_rejection` / `confirmed_non_publication` | استفاده از این مسیر برای timeout/5xx/پاسخ نامشخص |
| `operation_id` تکراری | `OperationConflictError`؛ هیچ تماس خارجی و هیچ reset وضعیت موجود | ساخت رکورد دوم؛ تغییر وضعیت `published`/`unknown` موجود |
| `in_flight` کهنه یا `unknown` موجود | scope مسدود؛ فقط owner resolve می‌کند | cleanup خودکار؛ تبدیل خودکار به `failed`؛ retry |
| `published` موجود | همان `operation_id` قابل استفادهٔ مجدد نیست؛ محتوای یکسان نباید دوباره ارسال شود | تفسیر `published` به‌عنوان اجازهٔ duplicate |

### 5.1. تفکیک خطاهای Telegram/Telegraph (نیازمند تأیید در Phase 2)

- `send_telegram_message_resilient` اکنون `TelegramRetryAfter`، `(TimeoutError, TelegramNetworkError)` و `TelegramAPIError` را جدا می‌کند، اما `TelegramAPIError` شامل دامنهٔ وسیعی است و timeout/network را داخل خود retry می‌کند.
- `telegraph_client._call` همهٔ خطاهای HTTP، non-JSON و `ok:false` را به یک `TelegraphError` تبدیل می‌کند؛ بنابراین کد فعلی نمی‌تواند «رد صریح API» را از «timeout/قطع ارتباط» تشخیص دهد.
- **UNVERIFIED:** طبقه‌بندی دقیق error classهای aiogram و پاسخ‌های Telegraph (به‌ویژه HTTP 4xx/5xx، `ok:false`، timeout در create/edit) بدون تماس خارجی و بدون تست‌های اختصاصی قابل اثبات نیست. Phase 2 باید exception type/status را جدا کند و برای هر دسته تست داشته باشد؛ تا آن زمان فقط قواعد محافظه‌کارانهٔ بالا مجاز است.

---

## 6. تعامل با Scheduler، recovery و retry

### 6.1. retryهای موجود و اقدام لازم

| مکانیزم فعلی | ریسک | اقدام لازم در Phase 2 |
|---|---|---|
| `send_telegram_message_resilient` (تلاش ۳ باره روی Timeout/Network/RetryAfter) | timeout پس از پذیرش سرور → ارسال دوم؛ retry داخل یک helper بدون marker | حذف retry برای `TimeoutError`/`TelegramNetworkError`/5xx مبهم. `TelegramRetryAfter`/رد صریح فقط اگر ثابت شود درخواست رد شده و سیاست مالک اجازه دهد، در همان operation و با marker موجود؛ در غیر این صورت `failed`/`unknown` طبق طبقه‌بندی. |
| `publish_report`: resume از `DailyReport.telegram_message_ids` | commit بخشی از DB ممکن است با finish Ledger هم‌زمان نباشد؛ `status="failed"` پس از partial | Ledger مرجع باشد؛ فقط operationهای `published` قابل skip هستند؛ `unknown`/`in_flight` scope را می‌بندد؛ نوشتن `failed` پس از partial حذف/اصلاح شود. |
| `claim_slot` با `SLOT_IN_FLIGHT_TIMEOUT_MINUTES = 15` (`daily_report.py:1315`) | claim پس از ۱۵ دقیقه منقضی می‌شود و اجرای بعدی می‌تواند دوباره ارسال کند | claim موقت می‌تواند برای concurrency قدیمی بماند، اما **نباید** جای Ledger را بگیرد؛ تا وقتی Ledger pending است claim/release هیچ اجازهٔ ارسالی نمی‌دهد. |
| `release_slot` پس از خطای Telegram (`jobs.py`) | تلاش بعدی برای notification مجدداً اجرا می‌شود | فقط پس از `failed` قطعی و بدون side effect؛ برای `unknown` یا خطای finish، release ممنوع؛ slot pending می‌ماند. |
| `recover_missed_briefings` (فقط `slot_status`) | slot `failed`/`pending` پس از timeout یا crash می‌تواند دوباره publication کامل را اجرا کند | قبل از `slot_status`/`daily_report`، `block_scope_if_pending` برای Telegraph و Telegram؛ هر `in_flight`/`unknown` → skip؛ no auto retry. |
| `daily_report` legacy و `should_run_daily_report` | فقط `DailyReport.status`/message IDs را می‌بیند | بررسی Ledger scope قبل از generation/publish؛ fail-closed؛ `--force` نتواند `published` را دوباره بسازد. |
| `daily_card_job` و `should_run_daily_card` | فقط `JobLog success` را می‌بیند؛ crash پس از send → ارسال دوم | بررسی scope کارت قبل از fetch/render/send؛ JobLog فقط پس از `published`؛ `card_only` و `daily_card_test` هم از publisher گیت‌شده استفاده کنند. |
| `alerts.maybe_send_admin_alert` | cooldown فقط بعد از موفقیت؛ timeout → اجرای بعدی دوباره تلاش می‌کند؛ خطا بلعیده می‌شود | marker قبل از HTTP؛ timeout → `unknown`؛ cooldown پس از published؛ Ledger error → skip + log، نه ارسال. |
| `publish_immediate_analysis` / `_publish_immediate_safely` | exception بلعیده می‌شود؛ article در وضعیت summarized می‌ماند؛ اجرای بعدی ممکن است دوباره publish کند | context article/event؛ بررسی scope قبل از send؛ خطای Ledger fail-closed؛ unknown باقی می‌ماند؛ no auto retry. |
| `publish_flag_alert` | exception بلعیده می‌شود؛ runهای بعدی با entries جدید/قدیمی می‌توانند دوباره ارسال کنند | payload digest پایدار؛ marker قبل از هر send؛ خطای Ledger log شود اما scope pending حفظ شود؛ no retry. |
| `publish_telegraph_report` rerun/pending_create | rerun خودکار existing pages را edit می‌کند؛ orphan adopt/edit خودکار | scope slot قبل از هر کار بررسی؛ هر `unknown` تمام slot را مسدود کند؛ `_recover_pending_page` در unknown اجرا نشود؛ no auto adopt/edit. |
| `_backfill_phase12.py` با `force` | می‌تواند published page را بازنویسی کند و slot claim را دور بزند | فقط با attempt صریح + بررسی scope؛ در Phase 2 ترجیحاً غیرفعال/خارج از مسیر production. |
| `send_test_alert.py --send` | HTTP مستقیم و خارج از helper/publisher | حذف ارسال مستقیم یا مسیر کردن از helper گیت‌شده؛ ابزار dev در production ممنوع. |

### 6.2. قواعد recovery

- `recover_missed_briefings` نباید برای slotهایی که Ledger pending دارند حتی `generate` یا `slot_report_date`/claim را شروع کند؛ ابتدا scope را بررسی کند و pending را در خروجی گزارش کند.
- شکست نوشتن completion یا خطای DB در `finish_operation` باید مانند pending واقعی رفتار شود؛ `slot_status`/`JobLog`/`DailyReport` نمی‌توانند آن را نادیده بگیرند.
- `should_run_daily_report`/`should_run_daily_card`/`run_once` باید Ledger را fail-closed بررسی کنند؛ خطای Ledger یعنی «اجرا نکن»، نه «از مسیر قدیمی اجرا کن».
- هیچ Worker/Scheduler نباید رکورد `in_flight`/`unknown` را پاک، resolve یا به `failed` تبدیل کند.
- `--force` فقط می‌تواند یک attempt جدید با `operation_id` صریح و مجوز مالک باشد؛ نباید `operation_id` `published` را دوباره استفاده کند.

---

## 7. ترتیب پیشنهادی اتصال در فازهای کوچک

| برش | دامنهٔ کد | خروجی/معیار |
|---|---|---|
| **2A — Shared integration contract + Telegram publisher core** | یک helper/ماژول جدید برای ساخت context (operation_id/scope/attempt) و fail-closed ledger guard؛ `app/telegram/publisher.py` برای `send_telegram_message_resilient` (حذف retry مبهم)، `publish_report`، `publish_admin_report`، `publish_immediate_analysis`؛ حداقل تغییر در `pipeline` برای پاس‌دادن article/event context؛ تست‌های Ledger + fake bot روی PostgreSQL واقعی | هیچ ارسال بدون marker؛ timeout → unknown؛ completion failure → in_flight؛ no auto retry؛ تست‌های موجود فقط در صورت تغییر رفتار مستند update شوند (بدون weaken assertion) |
| **2B — Telegram scheduled/recovery/alert/card/scripts** | `publish_daily_card_photo`، `publish_flag_alert`، `alerts.maybe_send_admin_alert`/`_send_telegram_message`، `jobs.py` (`publish_slot_briefing`, `daily_report`, `daily_card_job`, `recover_missed_briefings`, `run_scheduled_briefings`)، `scripts/run_once.py`، `scripts/dev_only/send_daily_card.py`، `send_test_alert.py`، `should_run_*` guards | scope pending متوقف‌کننده؛ slot claim timeout نتواند ambiguous را retry کند؛ alert/card/flag fail-closed؛ اسکریپت‌های bypass گیت شوند؛ تست‌های scheduler/recovery |
| **2C — Telegraph** | `publish_telegraph_report`، تمام call siteهای `create_page`/`edit_page`، index، navigation/retire، `_recover_pending_page`، `ensure_token`/`create_account`، `_backfill_phase12.py` | identity مستقل برای هر create/edit/index؛ no auto adopt/edit در unknown؛ token leak رفع شود؛ auto-create حساب غیرفعال یا محافظت‌شده؛ تست‌های fake client + PG |
| **2D — فعال‌سازی/عملیات (جداگانه و با مجوز)** | فقط پس از پوشش کامل همهٔ مسیرهای فعال؛ Migration روی DB هدف، deploy، owner runbook، feature wiring (بدون Gate/UI مگر مجوز جدا) | بدون فعال‌سازی/Deploy تا همهٔ مسیرها پوشش دارند؛ migration dependency رعایت شود |

**توصیهٔ محدودهٔ Phase 2 implementation:** فقط **2A** به‌عنوان اولین برش کدنویسی تأیید شود؛ 2B و 2C در پیام‌های مجوز جداگانه. اگر مالک بخواهد Phase 2 کامل باشد، سه برش باید commit/تست جدا داشته باشند و هیچ‌کدام تا تکمیل هر سه مسیر واقعی فعال/Deploy نشوند. این سند هیچ مجوزی برای شروع 2A صادر نمی‌کند.

---

## 8. تست‌های لازم برای هر مسیر

> این تست‌ها در Phase 1 نوشته نشده‌اند و در این assessment اجرا نشده‌اند. برای هر تست باید fake bot/client استفاده شود تا هیچ تماس Telegram/Telegraph واقعی انجام نشود؛ برای سناریوهای همزمانی و رفتار Ledger از PostgreSQL تست محلی با الگوی `tests/test_publication_operation_ledger.py` استفاده شود.

### 8.1. تست‌های مشترک Ledger در سطح integration

- ثبت marker قبل از تماس خارجی: fake bot/client هنگام فراخوانی از یک connection مستقل بررسی کند که رکورد `operation_id` با `status=in_flight` در DB commit شده است.
- خطای insert/commit در `begin_operation`: هیچ تماس خارجی انجام نشود؛ خطای pre-send برگردد؛ هیچ رکورد `failed` durable وجود نداشته باشد.
- timeout/connection reset/5xx/پاسخ نامعتبر در fake client: `finish_operation(unknown)` صدا زده شود؛ scope مسدود بماند؛ هیچ retry خودکار رخ ندهد.
- خطای `finish_operation` (commit failure) بعد از تماس موفق: رکورد `in_flight` در DB باقی بماند و scope مسدود باشد؛ تماس خارجی تکرار نشود؛ state برنامه به `failed` تغییر نکند.
- `ScopeBlockedError`/`OperationPreSendError`/`OperationLedgerError` نباید در caller به fallback مسیر قدیمی تبدیل شود.
- `operation_id` تکراری در attempt جدید/قدیمی rejected؛ history حفظ شود.
- two independent connections/processes هم‌زمان روی یک scope: فقط یکی `begin` را می‌برد (تست واقعی PostgreSQL، نه thread-only).
- scopeهای متفاوت مستقل بمانند؛ `published` مانع scope نباشد اما مانع reuse همان ID باشد.
- stale در `in_flight` و `unknown` مسدود بمانند؛ هیچ cleanup خودکار وجود نداشته باشد.

### 8.2. تست‌های اختصاصی هر مسیر

| مسیر | تست‌های لازم |
|---|---|
| `send_telegram_message_resilient` | timeout/network → بدون retry و `unknown`؛ `TelegramRetryAfter` طبق سیاست تأییدشده؛ `TelegramAPIError` صریح reject → failed؛ marker از caller؛ تست‌های موجود retry باید با رفتار جدید هماهنگ شوند و assertion ضعیف نشود. |
| `publish_report` | marker قبل از اولین `send_message`؛ multi-chunk: chunk1 published و chunk2 timeout → chunk1 published + chunk2 unknown + scope blocked؛ admin summary بعد از channel؛ خطای channel → admin ارسال نشود؛ `DailyReport` پس از timeout به failed تبدیل نشود؛ line 326 resume فقط با Ledger published مجاز باشد؛ app DB commit failure پس از published باعث ارسال دوباره نشود. |
| `publish_admin_report` | marker جدا/scope admin؛ timeout → unknown؛ failure در admin، slot کانال را دست‌نخورده/بدون release نگه دارد؛ line 454 helper failure. |
| `publish_immediate_analysis` | article/event context؛ begin failure → no bot call؛ timeout → unknown و scope article blocked؛ `_publish_immediate_safely` خطای Ledger را به موفقیت/retry تبدیل نکند؛ اجرای بعدی article همان scope را blocked ببیند؛ admin_only/content-quality/dry-run بدون marker. |
| `publish_daily_card_photo` | `send_photo` marker قبل از تماس؛ هر destination operation جدا؛ admin موفق + channel timeout → channel unknown + scope blocked؛ admin دوباره ارسال نشود؛ JobLog فقط بعد از published؛ crash پس از send → unknown. |
| `publish_flag_alert` | digest پایدار payload؛ marker قبل از helper؛ timeout → unknown؛ exception helper در `publish_flag_alert` نباید Ledger pending را حذف/موفق کند؛ payload یکسان در اجرای بعدی conflict/blocked؛ payload متفاوت scope جدا. |
| `_send_telegram_message` / alerts | marker قبل از `httpx.post`؛ timeout → unknown و cooldown ثبت نشود؛ `maybe_send_admin_alert` fail-safe remain running اما send نکند؛ 4xx صریح → failed؛ خطای DB → no send/no cooldown. |
| `send_test_alert.py` | اگر باقی بماند: `--send` فقط با Ledger/helper؛ هیچ مسیر مستقیم `httpx.post` تست نشود/مجاز نباشد؛ dry-run بدون network. |
| `send_daily_card.py` / workflow card_only | `--send` از publisher گیت‌شده استفاده کند؛ scope تاریخ/attempt صریح؛ absence of Ledger → fail closed؛ dry-run بدون marker/ارسال. |
| `publish_telegraph_report` — create/edit/index | fake client call-order test (Ledger row in_flight at call time)؛ create timeout → unknown و عدم اجرای `_recover_pending_page`/edit در rerun؛ create explicit reject → failed؛ edit timeout → unknown و صفحه قدیم/جدید نامعلوم؛ index فقط بعد از تکمیل صفحات؛ index timeout → unknown و Telegram notification متوقف؛ published edit با همان hash دوباره فراخوانی نشود؛ محتوای جدید ID جدید؛ navigation/retire operation جدا؛ `pending_create` commit failure → no create. |
| `_recover_pending_page` | scope blocked → تابع/ادعای adoption اصلاً اجرا نشود؛ listing incomplete/error → orphan reason و no write؛ adoption با Ledger مجاز فقط بعد از begin/review، نه در unknown؛ تست‌های فعلی orphan باید رفتار جدید را صریح تأیید کنند. |
| `ensure_token` | absence of token در production/non-production → `TelegraphNotConfiguredError`/disabled و no `createAccount`؛ اگر auto-create حذف شود، تست عدم call؛ log حاوی token نباشد. |
| `publish_slot_briefing` / `daily_report` / `recover_missed_briefings` / `run_scheduled_briefings` | pending ledger باعث skip قبل از generate/claim شود؛ slot claim timeout نتواند scope pending را retry کند؛ `release_slot` روی unknown/finish error صدا زده نشود؛ `--force` نتواند published را دوباره publish کند؛ `recover_missed_briefings` برای `in_flight`/`unknown` هیچ `daily_report` صدا نزند؛ `run_once` در خطای Ledger fail-closed باشد. |
| `scripts/_backfill_phase12.py` | force فقط با attempt صریح؛ scope pending → skip؛ timeout → unknown؛ هیچ bypass در تست نباشد. |

### 8.3. تست‌های موجود و سیاست تغییر

- تست‌های فعلی `tests/test_telegram_publisher.py`، `tests/test_immediate_publish.py`، `tests/test_flag_alert.py`، `tests/test_daily_card.py`، `tests/test_slot_bulletin.py`، `tests/test_telegraph_report.py`، `tests/test_telegraph_multipart.py`، `tests/test_telegraph_token_guard.py` رفتار قدیمی retry/recovery را انتظار دارند.
- در Phase 2، هر assertion که با قرارداد جدید (timeout → unknown و عدم retry) ناسازگار است باید فقط پس از تأیید مالک و با حفظ پوشش به‌روزرسانی شود؛ هیچ تستی حذف، skip یا تضعیف نمی‌شود.

---

## 9. Migration dependency و ترتیب اجرای آینده

- Phase 2 به جدول `publication_operations` و revision `d2e3f4a5b6c7` وابسته است؛ اگر کد جدید قبل از وجود جدول/rev اجرا شود، باید fail-closed باشد و هیچ ارسال/نوشتنی انجام ندهد.
- در این assessment هیچ Migrationی اجرا نشد. برای اتصال Phase 2 احتمالاً هیچ فیلد جدیدی لازم نیست (`result_ref` می‌تواند JSON/متن شاهد باشد)؛ هر تغییر schema اضافی نیازمند Migration جدید و مجوز جداگانه است.
- ترتیب آینده، فقط پس از مجوز جداگانهٔ مالک:
  1. توقف Workerها/ورودی‌های زمان‌بندی‌شده و اطمینان از نبود publication فعال یا مبهم قدیمی (طبق runbook عملیاتی).
  2. Backup/verify طبق رویهٔ موجود پروژه.
  3. اجرای `alembic upgrade` تا `d2e3f4a5b6c7` روی DB هدف و تأیید `alembic current`، وجود جدول/constraint/indexها.
  4. Deploy کد Phase 2 که برای خواندن/نوشتن Ledger fail-closed است؛ هیچ fallback به مسیر قدیمی ندارد.
  5. مشاهدهٔ canary/safe-mode؛ activate فقط پس از پوشش همهٔ مسیرهای send.
- Downgrade یا حذف جدول هرگز نباید history را پاک کند یا در حضور `in_flight`/`unknown` انجام شود؛ نیازمند توقف و resolve مالک است.
- `alembic upgrade head` در این سند و در این مرحله اجرا نشد؛ local test DB فقط در Phase 1 با metadata تست ساخته شده بود.

---

## 10. ریسک‌ها و موارد UNVERIFIED

| مورد | وضعیت | توضیح |
|---|---|---|
| طبقه‌بندی دقیق خطاهای Telegram/Telegraph (4xx/5xx/429/timeout/ok:false) | **UNVERIFIED** | هیچ تماس خارجی انجام نشد؛ `telegraph_client` همه را `TelegraphError` می‌کند و `send_telegram_message_resilient` timeout/network را retry می‌کند. Phase 2 باید classification را با تست و تأیید مالک قطعی کند. |
| احتمال ارسال/نوشتن دوم در timeout | **UNVERIFIED / ریسک پذیرفته‌شده** | Ledger فقط جلوی ارسال بدون marker را می‌گیرد؛ API خارجی برای timeout هیچ exactly-once نمی‌دهد. پس از `unknown` scope مسدود است و duplicate risk باید صریحاً توسط مالک تصمیم‌گیری شود. |
| بازیابی خودکار صفحهٔ Telegraph پس از unknown | **UNVERIFIED / نیازمند تصمیم طراحی** | `_recover_pending_page` فعلی برای کاهش duplicate ساخته شده، اما با قرارداد جدید `unknown` نباید خودکار adopt/edit کند. باید در Phase 2C تصمیم و تست شود. |
| اثبات «منتشر شد» پس از unknown | **UNVERIFIED** | `resolve_operation` در Phase 1 فقط `verified_non_publication` را به `failed` می‌برد و دو classification دیگر را `unknown` نگه می‌دارد؛ اگر مالک بعداً وجود پیام/صفحه را اثبات کند، API فعلی مسیر بستن به `published` ندارد. این محدودیت باید قبل از Phase 2 روشن شود. |
| Migration روی DB هدف/Production/Aiven | **UNVERIFIED** | طبق مجوز انجام نشد؛ ترتیب آینده در بخش ۹ آمده است. |
| همزمانی integration روی PostgreSQL واقعی | **UNVERIFIED** | Phase 1 همزمانی واقعی را تست کرده، اما تست همزمانی مسیرهای Phase 2 هنوز نوشته/اجرا نشده است. |
| نشت توکن در log/error | **UNVERIFIED / یافتهٔ کد فعلی** | `telegraph_client.create_account` خط ۱۵۷ توکن را در warning log می‌نویسد. همچنین URLهای `api.telegram.org/bot<token>/...` در `alerts.py` و `send_test_alert.py` ممکن است در exception/log ظاهر شوند. در Phase 2 باید همهٔ logها/exceptionها redact شوند؛ هیچ token/secret در گزارش چاپ نمی‌شود. |
| auto-create حساب Telegraph | **OUT OF SCOPE پیشنهادی** | توصیه: در همهٔ محیط‌ها توکن ثابت الزامی باشد و `createAccount` خودکار حذف شود؛ در غیر این صورت باید operation و persistence امن جدا داشته باشد. |
| `publish_report` نوشتن `status="failed"` پس از partial | **FAIL فعلی (برای قرارداد جدید)** | در کد فعلی در except حتی پس از ارسال بخشی، `DailyReport.status="failed"` می‌شود؛ باید در Phase 2 حذف/اصلاح شود تا partial outcome با `unknown` Ledger هم‌راستا باشد. |
| `publish_flag_alert` / `_publish_immediate_safely` / `maybe_send_admin_alert` خطا را می‌بلعند | **FAIL فعلی (برای fail-closed Ledger)** | fail-safe بودن برای batch خوب است، اما نباید خطای Ledger یا unknown را پنهان کند یا اجازهٔ retry بدهد؛ باید scope pending را حفظ و گزارش کند. |
| مسیرهای dev/manual (`send_test_alert`, `send_daily_card --send`, `_backfill`) | **NEEDS INTEGRATION / OUT OF SCOPE پیشنهادی** | در Phase 2 باید یا کاملاً از helper گیت‌شده عبور کنند یا غیرفعال/محدود به محیط dev شوند. |
| اسکریپت‌های HTTP غیرانتشاری (`rss_collector`, `phase20_run_audit`) | **OUT OF SCOPE** | فقط خواندن/جمع‌آوری هستند؛ در این دامنه marker لازم ندارند. |
| تست‌های موجود retry/recovery | **NEEDS UPDATE (بعد از مجوز)** | تغییر رفتار timeout/retry و orphan recovery باید با تست‌های جدید/اصلاح‌شده و بدون تضعیف assertion همراه باشد. |
| Gate، UI، GitHub Control Store، Outbox/Queue | **OUT OF SCOPE** | در این فاز طراحی/پیاده‌سازی نمی‌شوند؛ Phase 2 فقط اتصال مسیرهای publication به Ledger است. |
| exactly-once guarantee | **ممنوع/UNVERIFIED** | هیچ تضمینی وجود ندارد و نباید در کد/گزارش ادعا شود. |

---

## 11. پیشنهاد نهایی برای محدودهٔ Phase 2 implementation

### 11.1. محدودهٔ پیشنهادی برای اولین مجوز کدنویسی (Phase 2A)

- افزودن قرارداد مشترک context/identity/guard برای انتشار (ماژول helper بدون Gate و بدون Outbox) و پوشش:
  - `send_telegram_message_resilient` با حذف retry مبهم
  - `publish_report`
  - `publish_admin_report`
  - `publish_immediate_analysis` + حداقل تغییر در `_publish_immediate_safely` برای پاس‌دادن context
- الزامات پذیرش:
  - هیچ تماس خارجی بدون `begin_operation` commit شده نباشد.
  - timeout/network/5xx/partial → `unknown` و scope مسدود؛ `failed` فقط برای رد قطعی/محلی.
  - شکست `finish_operation` رکورد `in_flight` را حفظ کند.
  - هیچ fallback به مسیر قدیمی؛ هیچ retry خودکار پس از ابهام.
  - تست‌های واقعی PostgreSQL/Ledger + fake bot، بدون تماس خارجی.
  - هیچ Migration جدید و هیچ Deploy/فعال‌سازی در این برش نباشد.

### 11.2. برش‌های بعدی (نیازمند مجوز جداگانه)

- **Phase 2B:** `publish_daily_card_photo`، `publish_flag_alert`، `alerts`، `jobs.py` (slot/daily/recovery)، `run_once`، scriptهای `send_daily_card` و `send_test_alert`؛ گاردهای scope در scheduler/recovery و حذف release/retry پس از unknown.
- **Phase 2C:** کل Telegraph (`publish_telegraph_report`، create/edit/nav/retire/index، `_recover_pending_page`، `ensure_token`)، رفع log توکن، non-active کردن auto-create، و به‌روزرسانی `_backfill_phase12`.
- **Phase 2D (فقط با مجوز جدا):** Migration روی DB هدف، deploy، runbook عملیاتی و هر تغییر Gate/UI/Control Store. تا قبل از تکمیل 2A+2B+2C هیچ مسیر واقعی نباید به کد جدید وابسته/فعال شود.

### 11.3. موارد باز نیازمند تصمیم مالک قبل از کدنویسی

1. سیاست نهایی برای `TelegramRetryAfter` (429) و `TelegramAPIError`های 4xx/5xx و `Telegraph ok:false`: کدام‌ها «رد صریح» محسوب می‌شوند؟
2. سیاست `_recover_pending_page`: آیا در Phase 2C حذف/محدود شود یا فقط پس از resolve مالک اجرا شود؟
3. اگر پس از timeout وجود پیام/صفحه اثبات شد، آیا Phase 2 باید قابلیت جدید «verified publication closure» داشته باشد یا scope تا ابد blocked بماند؟ (API فعلی Phase 1 فقط `verified_non_publication` را به `failed` می‌برد.)
4. آیا `ensure_token`/`createAccount` در همهٔ محیط‌ها به توکن ثابت محدود شود؟
5. آیا اسکریپت‌های dev/manual (`send_test_alert.py --send`، `send_daily_card.py --send`، `_backfill_phase12.py`) در Phase 2 غیرفعال شوند یا با attempt صریح گیت شوند؟
6. نحوهٔ به‌روزرسانی تست‌های قدیمی retry/orphan با حفظ پوشش و بدون تضعیف assertion.

---

## 12. وضعیت پایان این Assessment

- **نوع کار:** Read-only Assessment & Implementation Plan
- **تغییر application code:** هیچ
- **اجرای Migration:** هیچ
- **تماس خارجی Telegram/Telegraph/Worker/Scheduler/Production:** هیچ
- **فایل خروجی این فاز:** همین گزارش
- **وضعیت Phase 2 implementation:** **BLOCKED / در انتظار تأیید جداگانهٔ مالک**
- **هیچ مجوزی برای شروع Phase 2 coding، Migration، اتصال واقعی، Merge یا Deploy از این سند صادر نمی‌شود.**
