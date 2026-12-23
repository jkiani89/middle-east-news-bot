# P2.46.4 — طراحی کنترل انتشار با یک اپراتور (Single-Operator Publication Control)

وضعیت: فقط طراحی و بررسی خواندنی. هیچ تنظیم GitHub، Branch Protection، Ruleset، Branch، Collaborator، Token، Secret، Credential، Permission، کد، تست، Database، Worker، Telegram، Telegraph، Restore، Merge یا Deploy تغییر نکرد یا اجرا نشد.

تاریخ: 2026-12-23

## 1. خلاصه تصمیم معماری تک‌نفره

**تصمیم معماری:** Publication Control Store همان سند Git با نام `gate-state.json` روی شاخه `publication-control` می‌ماند. مدل دو حالته `CLOSED` / `OPEN` و Gate مشترک با خواندن تازه پیش از هر side effect حفظ می‌شود. مدل امنیتی قبلی که به «Approver مستقل» و «PR با تأیید نفر دوم» وابسته بود، حذف می‌شود.

**واقعیت قطعی مالک پروژه که مبنای طراحی است:**
- مالکیت مخزن شخصی است.
- Operator همان مالک مخزن است.
- Approver همان مالک مخزن است.
- Approver مستقل وجود ندارد و نباید به‌عنوان پیش‌فرض یا شرط طراحی شود.
- Gate policy حالت Strict دارد.
- Commit signing اختیاری است.
- Collaborator اضافی لازم نیست و نباید ایجاد شود.

**تفکیک صریح مفاهیم:** در این مدل «تأیید صریح مالک» (explicit owner authorization) وجود دارد، اما «تأیید مستقل» (independent approval) وجود ندارد. این گزارش هرگز ادعا نمی‌کند که مدل تک‌نفره تأیید مستقل یا جداسازی وظایف دارد. تأیید OPEN یک attestation ثبت‌شده از سوی مالک است، نه بازبینی یک شخص دوم.

**کنترل‌های اصلی:**
- بستن Gate یک اقدام مستقیم و فوری مالک است و به PR، تأیید شخص دیگر یا انتظار وابسته نیست.
- بازکردن Gate فقط با اقدام آگاهانه و صریح مالک ممکن است؛ بازشدن خودکار وجود ندارد.
- هر خطای خواندن، وضعیت نامعلوم، داده نامعتبر یا ناسازگار معادل `CLOSED` است.
- Gate در برابر Force Push و حذف شاخه با Ruleset محافظت می‌شود، اما این محافظت در برابر مالک/Admin تضمین مطلق نیست.
- از آنجا که یک نفر هم می‌بندد و هم باز می‌کند، جداسازی وظایف فنی وجود ندارد. اگر حساب یا Credential مالک به خطر بیفتد، مهاجم می‌تواند Gate را باز کند. این ریسک باقی‌مانده پذیرفته‌شده است و در بخش ۷ ثبت شده است.

**وضعیت نهایی این فاز: READY WITH CONDITIONS**

## 2. تفاوت‌های لازم نسبت به P2.46.3

### 2.1 Baseline تأییدشده

| مورد | مشاهده |
|---|---|
| Commit مبنا | `3f1f3d7052fd6bab347497aa708fc26ac4cd7030` |
| تأیید از GitHub | Ref شاخه `review/phase-b1-p2-46-3-control-store-security-plan` روی remote دقیقاً همین SHA است |
| P2.46.1 خوانده شد | `docs/audits/phase_b1_p2_46_1_publication_safety_gate_corrections.md` در همین commit |
| P2.46.2 خوانده شد | `docs/audits/phase_b1_p2_46_2_git_control_store_feasibility.md` در همین commit |
| P2.46.3 خوانده شد | `docs/audits/phase_b1_p2_46_3_control_store_security_implementation_plan.md` در همین commit |
| شاخه گزارش | `review/phase-b1-p2-46-4-single-operator-control` |
| فایل جدید | فقط `docs/audits/phase_b1_p2_46_4_single_operator_control_design.md` |
| فایل‌های Untracked موجود | `b1test/`، `pg18/`، `pg18-install/`، `phase_a_evidence.patch` دست‌نخورده |

انحراف Baseline وجود ندارد. اسناد قبلی تغییر نمی‌کنند.

### 2.2 تغییرات نسبت به P2.46.3

| موضوع | P2.46.3 | P2.46.4 |
|---|---|---|
| هویت Operator | باید تعیین می‌شد | مالک مخزن است؛ تصمیم قطعی مالک |
| هویت Approver | انتخاب Approver مستقل الزامی بود (`USER DECISION REQUIRED`) | همان مالک مخزن است؛ Approver مستقل وجود ندارد |
| Collaborator دوم | لازم بود | لازم نیست و نباید ایجاد شود |
| مسیر به‌روزرسانی OPEN | PR با تأیید Reviewer دوم | نوشتن مستقیم مالک روی سند با اعتبارسنجی اتمی و ثبت attestation؛ بدون PR و بدون تأیید نفر دوم |
| Ruleset با «Required approval» | بخش اصلی کنترل بود | حذف می‌شود؛ مالک نمی‌تواند PR خودش را تأیید کند و این قاعده OPEN را مسدود می‌کند |
| Options بستن فوری | انتخاب بین Option 1 و Option 2 | انتخاب حذف می‌شود؛ بستن مستقیم همیشه ممکن است |
| قاعده P2.46.1 درباره تفاوت Actor | «Approver باید با Actor بستن/Restore متفاوت باشد» | این شرط با تصمیم مالک لغو می‌شود؛ هشدار ریسک باقی می‌ماند |
| Commit signing | تصمیم مالک لازم بود | اختیاری است؛ پیش‌فرض این طراحی بدون الزام امضا است |
| جداسازی وظایف | از طریق Reviewer مستقل | وجود ندارد؛ با کنترل‌های جبرانی و پذیرش ریسک جایگزین می‌شود |

**تصمیم صریح:** این طراحی بخشی از کنترل P2.46.1 (تفاوت Actor) و بخش‌های وابسته به Reviewer در P2.46.3 را supersede می‌کند. بقیه طراحی P2.46.1 (سند واحد Git، حالت‌های دوگانه، خواندن تازه، fail-closed، توالی Restore) معتبر می‌ماند.

## 3. طراحی نهایی Gate و authorization

### 3.1 حالت‌ها و داده‌های حسابرسی

حالت‌ها فقط `CLOSED` و `OPEN` هستند. دلیل بستن، incident، epoch، attestation، شواهد و items داده حسابرسی‌اند، نه حالت جداگانه.

Schema مفهومی `gate-state.json`:
- `schema_version`: عدد نسخه Schema
- `epoch`: عدد صحیح یکنوا و افزایشی
- `status`: فقط `CLOSED` یا `OPEN`
- `previous_commit_sha`: SHA آخرین commit معتبر سند (اختیاری/پیشنهادی برای زنجیره ردگیری)
- `incident`: `{incident_id, type, reason, restore_id, opened_at, opened_by, backup_ref, target_db, restore_evidence_ref, evidence_checklist_ref}`
- `approval`: `null` یا `{approval_type: "owner_explicit", incident_id, epoch, approved_by, approved_at, restore_id, evidence_ref, checklist_ref, evidence_reviewed}`
- `review_items`: فهرست `{item_id, incident_id, path, candidate_key, local_state, external_evidence, ambiguity, status: unresolved|resolved, decision, decided_by, decided_at, evidence}`

`approved_by` همان GitHub login مالک است. اگر `approved_by` با `opened_by` یکی باشد، این برابری باید در سند آشکار ثبت شود و «تأیید مستقل» نامیده نشود.

### 3.2 قواعد Strict Gate

1. **Fail-closed:** وضعیت نامعلوم، خطای خواندن، timeout، پاسخ غیر از 200، خطای 403/429، JSON نامعتبر، Schema ناشناخته، فیلد گم‌شده، یا ناسازگاری incident/epoch همگی `CLOSED` ارزیابی می‌شوند. هیچ fallback به `OPEN` قبلی وجود ندارد.
2. **ابطال با Restore جدید:** هر Restore یا incident جدید یک `incident_id` تازه می‌سازد، `epoch` را یک واحد افزایش می‌دهد، `status` را `CLOSED` می‌کند و `approval` را `null` می‌کند. attestation قدیمی دیگر با incident/epoch جاری مطابقت ندارد.
3. **اتصال attestation:** برای پذیرش `OPEN` باید `approval.incident_id == incident.incident_id`، `approval.epoch == epoch` و `approval.restore_id == incident.restore_id` باشد. `approval_type` باید `owner_explicit` باشد و `approved_by` با مالک پیکربندی‌شده برابر باشد.
4. **موارد حل‌نشده:** وجود هر item با `status == "unresolved"` برای incident جاری مانع `OPEN` است. Automation فقط می‌تواند item اضافه کند؛ resolve کردن فقط با تصمیم و شاهد انسانی است.
5. **محافظت در برابر Race:** هر تغییر سند یک commit تک‌فایلی با `sha` فعلی blob است. نوشتن با `sha` قدیمی باید رد شود (409 Conflict). نوشتن `OPEN` یک تراکنش منطقی است: در همان نسخه از سند، نبود unresolved، اعتبار incident/epoch/restore_id و کامل بودن شواهد بررسی می‌شود. Worker همان invariantها را پس از خواندن دوباره بررسی می‌کند.
6. **بدون کش OPEN:** هر Worker پیش از هر side effect خارجی یک خواندن تازه از Control Store انجام می‌دهد. هیچ process حق ندارد از حافظه، Environment Variable یا فایل محلی به‌عنوان مجوز انتشار استفاده کند. سند `OPEN` با epoch قدیمی مجوز کار جدید نیست.
7. **پوشش همه مسیرها:** همه مسیرهای Telegram و Telegraph باید Gate را در ورودی job/script و بلافاصله پیش از هر side effect شبکه بررسی کنند. پوشش باید شامل ارسال‌های چندتکه، عکس، Alertها، ساخت/ویرایش صفحه Telegraph، ساخت حساب Telegraph، بازیابی صفحه ناتمام و اسکریپت‌های دستی باشد.
8. **بدون مسیر جایگزین:** هیچ اسکریپت دستی، dry-run غیرخالص، کتابخانه کمکی یا Workflow نباید Gate را دور بزند. مسیرهای صرفاً dry-run که هیچ تماس شبکه‌ای ندارند مستثنا هستند.

### 3.3 اختیارات

| اقدام | مجاز | شرط |
|---|---|---|
| بستن Gate | مالک مخزن | مستقیم، بدون PR و بدون انتظار برای شخص دیگر؛ ثبت `opened_by`، زمان و incident/epoch |
| شروع incident جدید | مالک | افزایش epoch، پاک‌کردن approval، وضعیت `CLOSED` |
| افزودن unresolved item | مالک یا automation | automation فقط افزودن؛ resolve فقط انسانی با شاهد |
| ثبت تصمیم مورد | مالک | تصمیم، زمان، شاهد و هویت ثبت می‌شود |
| بازکردن Gate | فقط مالک | اقدام آگاهانه و صریح؛ بدون خودکارسازی |
| خواندن Gate | Workerها | فقط read |
| تغییر Ruleset یا حذف شاخه | Admin مالک | از نظر فنی ممکن است؛ ریسک بخش ۷ |

**بازکردن Gate باید در یک commit صریح باشد.** ابزار مالک پیش از نوشتن، همان اعتبارسنجی‌ها را اجرا می‌کند و در صورت هر نقصی نوشتن را رد می‌کند و Gate `CLOSED` می‌ماند. هیچ Job، Scheduler، Retry یا Runbookی مجاز به بازکردن خودکار Gate نیست.

## 4. کنترل‌های جبرانی ریسک تک‌نفره

از آنجا که مالک تنها شخص است، این کنترل‌ها جایگزین جداسازی وظایف می‌شوند و محدودیت آن‌ها صریح است:

1. **تأیید صریح و ثبت‌شده:** OPEN فقط با فرمان یا اقدام مشخص مالک، با `approval_type="owner_explicit"`، زمان UTC، Restore ID، incident ID، epoch و ارجاع به شواهد ثبت می‌شود.
2. **ثبت Evidence Review:** پیش از OPEN، مالک باید چک‌لیست همان Restore را کامل کند و `evidence_ref`، `checklist_ref` و `evidence_reviewed=true` را در سند ثبت کند. صحت ادعاهای چک‌لیست باید در شواهد قابل ردگیری باشد.
3. **حسابرسی و ردگیری:** تاریخچه commit شاخه `publication-control`، login مالک، metadata زمان GitHub و فیلدهای سند، مسیر حسابرسی را تشکیل می‌دهند. برای تشخیص تغییر معمولی سند، `previous_commit_sha` و `epoch` کمک می‌کند. این کنترل tamper-evident در برابر Admin/مالک نیست که تاریخچه را بازنویسی کند.
4. **ابطال attestation قدیمی:** افزایش اجباری `epoch` و `incident_id` تازه در هر Restore، approval قبلی را بی‌اثر می‌کند. Worker هر دو فیلد را بررسی می‌کند.
5. **مسدودسازی unresolved:** همه items جاری باید resolved باشند. automation حق resolve ندارد.
6. **Fail-closed در اختلال:** قطعی GitHub، Rate Limit، سند خراب یا شاخه ناخوانا انتشار را متوقف می‌کند. هیچ کش محلی مجوز نمی‌دهد.
7. **بستن فوری اضطراری:** بستن به PR، Reviewer یا Workflow وابسته نیست. مالک در یک اقدام مستقیم سند را `CLOSED` می‌کند. اگر GitHub در دسترس نباشد، Workerها به‌علت خطای خواندن خودشان متوقف می‌شوند، اما ثبت incident در سند ممکن نیست؛ طبق توالی، Restore نباید با Control Store ناخوانا شروع شود.
8. **کاهش سطح حمله:** Workerها فقط خواندن دارند و از توکن نوشتن مالک استفاده نمی‌کنند. توکن خواندن محلی باید مختص Gate باشد. این کنترل ریسک سرقت Credential مالک را کاهش می‌دهد، نه ریسک compromised شدن خود حساب مالک.
9. **حداقل‌سازی داده حساس:** مخزن عمومی است؛ سند نباید Token، Secret، متن پیام یا داده حساس کاربر داشته باشد. فقط شناسه، وضعیت، زمان و ارجاع شواهد ثبت شود.

## 5. مدل پیشنهادی GitHub Control Store

### 5.1 واقعیت فعلی (از P2.46.2/P2.46.3، بدون تغییر در این فاز)

- مخزن عمومی است، مالک آن یک User است و شاخه پیش‌فرض `main` است.
- فقط یک Collaborator با نقش Admin وجود دارد؛ Ruleset فعال صفر است؛ `main` حفاظت ندارد؛ شاخه `publication-control` وجود ندارد.
- Permission پیش‌فرض Workflowهای Actions برابر `read` است. `cron.yml` و `daily_card_test.yml` بلوک `permissions` ندارند؛ `keepalive.yml` دسترسی `contents: write` و `actions: write` دارد؛ `audit-export-270.yml` و `restore-drill.yml` فقط `contents: read` دارند.
- توکن محلی موجود `GH_TOKEN` یک Classic PAT با Scopeهای `repo, workflow` و Permission مدیریت مخزن است و برای Worker قابل استفاده نیست.
- Commitهای فعلی امضا نشده‌اند (`verified=false`, reason `unsigned`).

هیچ‌کدام از این تنظیمات در این فاز تغییر نکرده و هیچ Ruleset یا شاخه‌ای ساخته نشده است.

### 5.2 آیا Ruleset در مدل تک‌نفره قابل استفاده است؟

بله، اما فقط برای کنترل‌های حفاظتی که به Reviewer دوم نیاز ندارند:

| کنترل | وضعیت در مدل تک‌نفره | توضیح |
|---|---|---|
| Block deletion | قابل استفاده | حذف ناخواسته شاخه `publication-control` را از مسیر push معمولی مسدود می‌کند |
| Block force push / non-fast-forward | قابل استفاده | بازنویسی تاریخچه را از مسیر push معمولی سخت می‌کند |
| Restrict branch creation | قابل استفاده، UNVERIFIED | برای جلوگیری از ساخت شاخه هم‌الگو؛ رفتار واقعی پس از ایجاد Ruleset باید بررسی شود |
| Pull request required + required approvals | **نباید فعال شود** | مالک نمی‌تواند PR خودش را تأیید کند؛ این قاعده بستن و بازکردن را مسدود می‌کند و نفر دومی وجود ندارد |
| Require last-push approval / stale review dismissal | **کاربرد ندارد** | وابسته به Reviewer دوم است |
| Required signed commits | اختیاری | فقط اگر مالک بعداً امضا را فعال کند؛ در آن صورت باید واقعی بودن امضا بررسی شود |
| Bypass list | فقط مالک/Admin | چون تنها کاربر مالک است، Ruleset نمی‌تواند مالک را از تغییر Ruleset بازدارد |

**نتیجه:** الزام «یک approval از نفر دیگر» باید به‌طور کامل حذف شود. Ruleset نباید PR یا Review را برای شاخه کنترل الزام کند. کنترل اصلی OPEN به اعتبارسنجی سند و اقدام صریح مالک منتقل می‌شود.

### 5.3 مسیر نوشتن CONTROL

- بستن Gate و بازکردن Gate با نوشتن مستقیم `gate-state.json` روی شاخه `publication-control` از طریق Contents API و با توکن مالک انجام می‌شود؛ هر نوشتن یک commit تک‌فایلی با blob `sha` فعلی است.
- Workerها فقط خواندن دارند. آن‌ها نمی‌توانند سند را تغییر دهند.
- Ruleset مانع Force Push و حذف می‌شود، اما جلوی push معمولی مالک را نمی‌گیرد؛ بنابراین OPEN بدون PR ممکن است، اما فقط با اعتبارسنجی اتمی و ثبت attestation.
- اگر نوشتن با خطای 409 رد شد، یعنی سند در این فاصله تغییر کرده است. ابزار باید سند را دوباره بخواند و فقط پس از اعتبارسنجی کامل، اقدام را آگاهانه تکرار کند. Retry خودکار برای OPEN مجاز نیست.
- پس از هر نوشتن، ابزار باید سند را دوباره بخواند و از `status` و فیلدهای مورد انتظار مطمئن شود. اگر نتیجه نامعلوم یا ناخوانا باشد، Gate عملاً `CLOSED` است و نباید OPEN فرض شود.

### 5.4 دسترسی Worker و GitHub Actions

- **GitHub Actions:** از `GITHUB_TOKEN` استفاده شود. Permission پیش‌فرض مخزن `read` است. در فاز پیاده‌سازی باید روی `cron.yml`، `daily_card_test.yml` و هر Workflow انتشار دیگری `permissions: { contents: read }` صریح گذاشته شود. Workflowهای انتشار نباید `contents: write` یا `pull-requests: write` بگیرند.
- **Worker محلی/دستی:** به یک Credential جدا فقط با دسترسی Contents Read-only روی همین مخزن نیاز دارد (Fine-grained PAT با Scope فقط همین مخزن یا GitHub App با دسترسی خواندن). این Credential هنوز وجود ندارد و ساخت آن کار فاز پیاده‌سازی با مجوز جداگانه است. تا آن زمان دسترسی خواندن محلی **UNVERIFIED** است. توکن Broad مالک هرگز نباید به‌عنوان Credential Worker استفاده شود.
- **`keepalive.yml`:** این Workflow دسترسی نوشتن دارد و مسیر انتشار نیست. باید مطمئن شد که برای تغییر `publication-control` استفاده نمی‌شود و در صورت امکان Scope آن محدود شود، اما این تغییر خارج از این فاز است.
- **Rate Limit:** سقف `GITHUB_TOKEN` برابر ۱٬۰۰۰ درخواست در ساعت برای هر مخزن و مشترک میان Workflowهاست؛ توکن کاربر تأییدشده ۵٬۰۰۰ درخواست در ساعت دارد. حجم واقعی خواندن در Production اندازه‌گیری نشده است (**UNVERIFIED**). در صورت 403/429، Worker باید fail-closed کند و هدرهای `retry-after` و `x-ratelimit-reset` را رعایت کند.

### 5.5 محدودیت‌های باقی‌مانده GitHub

- Admin/مالک از نظر فنی می‌تواند Ruleset را تغییر دهد، حذف کند، شاخه را حذف کند یا تاریخچه را بازنویسی کند. GitHub در برابر خود مالک محافظت تضمینی نمی‌دهد.
- رفتار واقعی Ruleset (Force Push، حذف، Bypass Admin، ساخت شاخه) در این مخزن ساخته و آزمایش نشده است؛ بنابراین **UNVERIFIED** است.
- Commit امضاشده نیست و امضا اختیاری است؛ metadata commit و زمان آن attribution است، نه اثبات رمزنگاری‌شده هویت. اگر امضا فعال نشود، گزارش‌ها نباید «signed» یا «cryptographically verified» نامیده شوند.
- GitHub می‌تواند در زمان incident در دسترس نباشد؛ در آن حالت Gate عملاً `CLOSED` است.
- فاصله TOCTOU میان آخرین خواندن Gate و ارسال درخواست شبکه باقی می‌ماند. توقف Workerها و انتظار پیش از Restore الزامی است.

## 6. چرخه عملیاتی Restore تا OPEN

همه مراحل زیر الزامی است. هر خطا، توقف یا نقص باعث می‌ماند Gate `CLOSED` بماند.

| مرحله | اقدام | مسئول / کنترل |
|---|---|---|
| 1 | مالک Gate را به `CLOSED` تغییر می‌دهد؛ incident_id تازه، epoch افزایشی، approval پاک می‌شود | مالک؛ نوشتن مستقیم؛ بدون انتظار برای PR |
| 2 | همه مسیرهای انتشار متوقف یا مسدود می‌شوند | مالک؛ Gate بسته است و Workerها باید توقف/انتظار را کامل کنند |
| 3 | وضعیت Workerها و فرایندهای در حال اجرا بررسی می‌شود؛ تا پایان یا timeout درخواست‌های در حال ارسال صبر می‌شود | مالک؛ هیچ Restore تا پایان این مرحله شروع نمی‌شود |
| 4 | Backup و Restore طبق رویه مصوب انجام می‌شود | مالک؛ Gate بسته می‌ماند |
| 5 | صحت دیتابیس بازیابی‌شده و سازگاری برنامه بررسی می‌شود | مالک؛ نتیجه در شواهد ثبت می‌شود |
| 6 | تاریخچه انتشار Telegram و وضعیت Telegraph بررسی و با شواهد محلی/خارجی قابل دسترس تطبیق داده می‌شود | مالک؛ عدم تطابق یا ابهام باید ثبت شود |
| 7 | هر مورد مبهم یا حل‌نشده به‌عنوان `unresolved` در سند ثبت می‌شود | مالک یا automation؛ automation فقط افزودن مجاز است |
| 8 | تا زمانی که هر مورد unresolved باقی است، Gate `CLOSED` می‌ماند | اعتبارسنجی ابزار و Worker؛ resolve فقط انسانی با شاهد |
| 9 | مالک شواهد و چک‌لیست همان Restore را بررسی و تکمیل می‌کند | مالک؛ `evidence_ref`، `checklist_ref` و `evidence_reviewed` ثبت می‌شود |
| 10 | مالک به‌صورت صریح و آگاهانه OPEN را تأیید می‌کند | فقط اقدام مالک؛ بدون خودکارسازی؛ `approved_by` و زمان ثبت می‌شود |
| 11 | سامانه پیش از پذیرش OPEN دوباره Restore ID، incident_id، epoch، شواهد، کامل بودن چک‌لیست و نبود unresolved را بررسی می‌کند | اعتبارسنجی اتمی نوشتن + خواندن مجدد؛ هر نقصی = `CLOSED` |
| 12 | فقط پس از موفقیت همه کنترل‌ها، Worker با خواندن تازه سند `OPEN` معتبر را می‌پذیرد و انتشار مجاز می‌شود | Worker؛ پیش از هر side effect دوباره بررسی می‌کند؛ هر خطای خواندن = `CLOSED` |

**نکته Race:** اگر هنگام نوشتن OPEN، سند تغییر کرده باشد، نوشتن باید رد شود. اگر Restore جدید هم‌زمان incident و epoch را عوض کند، attestation قدیمی بی‌اعتبار است و Worker آن را رد می‌کند. اگر نتیجه نوشتن نامعلوم باشد، فقط خواندن مجدد و تأیید سند معتبر `OPEN` مجوز می‌دهد؛ در غیر این صورت Gate `CLOSED` است.

**اگر Control Store در مرحله ۱ یا ۲ در دسترس نباشد:** Workerها با خطای خواندن متوقف می‌شوند، اما ثبت incident ممکن نیست. طبق P2.46.1، Restore نباید با Control Store ناخوانا شروع شود.

## 7. محدودیت‌ها و ریسک‌های باقی‌مانده

| ریسک | واقعیت | کاهش / رفتار |
|---|---|---|
| به خطر افتادن حساب یا Credential مالک | جداسازی وظایف وجود ندارد؛ مهاجم می‌تواند Gate را باز کند یا Ruleset را بردارد | کاهش سطح دسترسی Workerها، حداقل‌سازی Token، چرخش و ابطال سریع، بررسی تاریخچه و شواهد؛ ریسک اصلی پذیرفته‌شده و حذف‌نشدنی است |
| بازنویسی تاریخچه یا حذف شاخه توسط Admin | Admin می‌تواند Ruleset را تغییر دهد | Ruleset تا حد امکان مانع Force Push/حذف است؛ بازیابی از آخرین commit تأییدشده و بازبینی شواهد؛ تضمین در برابر Admin وجود ندارد |
| تأیید مالک بدون بازبینی مستقل | خطای انسانی یا شتاب‌زدگی ممکن است | چک‌لیست اجباری، ثبت شواهد، اعتبارسنجی اتمی، unresolved اجباری، و بازخوانی پیش از OPEN |
| Credential خواندن محلی موجود نباشد یا منقضی شود | امروز وجود ندارد؛ **UNVERIFIED** | ساخت در فاز پیاده‌سازی با مجوز جداگانه؛ انقضا یا خطا = `CLOSED`؛ هیچ fallback به توکن Broad |
| رفتار واقعی Ruleset آزمایش نشده | **UNVERIFIED** | باید در فاز پیاده‌سازی ساخته و با تست‌های غیرProduction تأیید شود |
| حجم خواندن و Rate Limit | تخمینی است؛ اندازه‌گیری نشده **UNVERIFIED** | خواندن فشرده و بدون کش؛ رعایت هدرهای محدودیت؛ خطای محدودیت = `CLOSED` |
| قطعی GitHub | در زمان incident ممکن است رخ دهد | fail-closed؛ Restore با Control Store ناخوانا شروع نشود |
| TOCTOU | درخواست ارسال‌شده قابل لغو نیست | توقف Workerها و انتظار پیش از Restore؛ تازه‌خوانی پیش از هر side effect |
| نبود تاریخچه کامل Telegram | Bot API تاریخچه کامل کانال را برنمی‌گرداند | موارد مبهم unresolved می‌مانند؛ ادعای exactly-once وجود ندارد |
| مخزن عمومی | `gate-state.json` برای همه قابل خواندن است | سند فقط شناسه و شواهد ارجاعی داشته باشد؛ بدون Secret، متن پیام یا داده حساس |
| تغییرات بعدی مالک یا ابزارها | ممکن است قاعده را دور بزنند | پوشش همه مسیرها، ممنوعیت اسکریپت‌های جایگزین، بازبینی کد و تست در فاز پیاده‌سازی |

## 8. شروط لازم برای درخواست مجوز پیاده‌سازی

این گزارش مجوز پیاده‌سازی Gate، اجرای Restore، Merge یا Deploy نیست. برای درخواست مجوز پیاده‌سازی، این شروط باید برآورده یا صریحاً توسط مالک پذیرفته شود:

1. **پذیرش رسمی ریسک تک‌نفره:** مالک تأیید کند که جداسازی وظایف وجود ندارد و در صورت compromised شدن حساب مالک، OPEN کنترل‌شده تضمین نمی‌شود.
2. **تأیید طراحی Ruleset:** حذف کامل الزام PR/Approval؛ فعال‌کردن Block deletion و Block force push روی `publication-control`؛ تصمیم درباره Branch creation restriction؛ تصمیم درباره Commit signing (اختیاری).
3. **تأیید مدل Credential:** Workerها فقط خواندن داشته باشند؛ برای Actions در فاز پیاده‌سازی `permissions: contents: read` صریح اضافه شود؛ Credential خواندن محلی جدا با مجوز جداگانه ساخته شود؛ `GH_TOKEN` Broad برای Worker استفاده نشود.
4. **پیاده‌سازی Gate مشترک:** یک ماژول واحد برای خواندن تازه پیش از هر side effect، بدون کش OPEN، fail-closed در همه خطاها، اعتبارسنجی کامل Schema و incident/epoch/restore_id/approval/unresolved، و پوشش همه مسیرهای بخش 7 گزارش P2.46.1 و مسیرهای دستی.
5. **اعتبارسنجی اتمی و Race:** پیاده‌سازی بررسی نبود unresolved و اعتبار attestation در همان نوشتن OPEN، رد کردن `sha` قدیمی، و رفتار امن در نتیجه نامعلوم نوشتن. تست‌ها باید در محیط غیرProduction و با مجوز جداگانه اجرا شوند.
6. **Runbook و شواهد:** چرخه بخش ۶ به‌صورت Runbook با چک‌لیست، شواهد، ثبت incident/epoch و رفتار توقف در هر مرحله پیاده شود.
7. **تست‌های ایمنی Gate:** تست‌های غیرProduction برای سناریوهای CLOSED، خطای خواندن، JSON خراب، approval قدیمی، unresolved، ناسازگاری epoch، شبیه‌سازی Race و تلاش برای نوشتن با Credential خواندن.
8. **مجوز صریح و جداگانه:** درخواست مجوز برای فاز پیاده‌سازی به‌صورت جداگانه ثبت شود؛ Restore، Merge و Deploy هر یک مجوز جداگانه لازم دارند.

### تصمیم نهایی فاز

**READY WITH CONDITIONS**

- طراحی تک‌نفره کامل است و دیگر به Approver مستقل، حساب دوم یا Collaborator اضافی وابسته نیست.
- بستن Gate فوری و مستقیم است.
- OPEN فقط با اقدام صریح مالک، attestation متصل به Restore جاری، و پس از بررسی کامل شواهد و نبود unresolved ممکن است.
- وضعیت نامعلوم همیشه `CLOSED` است.
- کنترل‌های تک‌نفره و محدودیت‌های آن شفاف ثبت شدند.
- وضعیت‌های تأییدنشده: دسترسی خواندن محلی Worker، رفتار واقعی Ruleset، حجم Production و Rate Limit، و رفتار قطعی GitHub همگی **UNVERIFIED** هستند و در فاز پیاده‌سازی بررسی می‌شوند.
- تنظیمات GitHub تغییر کرد: **خیر**. Credential یا Secret ساخته یا تغییر کرد: **خیر**. کد یا تست تغییر کرد: **خیر**. دیتابیس، Worker، Telegram، Telegraph یا Restore اجرا شد: **خیر**. Merge یا Deploy انجام شد: **خیر**.
- Gate implementation authorized: **No**. Restore authorized: **No**. Candidate C status: **BLOCKED**.
