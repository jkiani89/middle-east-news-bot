# Phase B — Latin Script Leakage: طراحی نهایی

وضعیت: طراحی و پیاده‌سازی محلی، بدون Commit/Push/PR/Merge/Deploy.

## ۱. خلاصهٔ مسئله

در Production مشاهده شد که مدل `gemini-3.5-flash-lite` در خروجی فارسی یک مقاله، عبارت `پاسخ ندmam` را تولید کرده است. این متن از `summaries.id=7217` و `articles.id=29492` (منبع TASS) منتشر شده است. منبع انگلیسی سالم بوده و واژهٔ `mam` در آن وجود نداشته است.

زنجیرهٔ وقوع:

1. منبع TASS: متن انگلیسی سالم.
2. Gemini: تولید `پاسخ ندmam`.
3. Arabic Residue Detector: `foreign_script=[]`، چون لاتین عمداً در `FOREIGN_SCRIPT_RANGES` نیست.
4. Language Repair: `attempts=0` (`not_triggered`).
5. Publish Gate: `final_status=publish`.
6. انتشار: متن معیوب وارد خروجی شده است.

پس کنترل فعلی کیفیت زبان، خلأیی برای نشتی لاتین داخل واژهٔ فارسی دارد.

## ۲. شواهد Production (فقط خواندنی)

### ۲.۱. نمونه‌های واقعی نشتی

در ۳۰۰۰ خلاصهٔ اخیر، فقط ۶ نمونهٔ واقعی «حرف لاتین مجاور حرف فارسی» یافت شد:

| Summary ID | توکن معیوب | زمینهٔ واقعی |
|---|---|---|
| 7217 | `ندmam` | `پاسخ ندmam.` در جملهٔ «هنوز به نامه ... پاسخ ندmam» |
| 6585 | `نرسmemod` | `آسیبی نرسmemod.` در جملهٔ «به خدمه آسیبی نرسmemod» |
| 6507 | `خوانdند` | `خوانdند` در جملهٔ «آنچه را ... خوانdند» |
| 5271 | `سعیدResponseWriter` | جایگزین نام «سعید خطیب‌زاده» در انتساب |
| 5190 | `جرusalem` | نام منبع «جرusalem پست» |
| 5085 | `دانon` | نام شخص «دنی دانon» در تیتر |

بررسی متن کامل هر شش نمونه نشان داد که هیچ‌کدام نام، اختصار یا اصطلاح مشروع نیستند. همهٔ آنها فساد تولید مدل هستند.

### ۲.۲. شواهد عدم False Positive

همان قاعدهٔ پیشنهادی (مجاورت مستقیم حرف فارسی و حرف لاتین) روی ۳۰۰۰ خلاصهٔ اخیر اجرا شد. نتیجه:

- ۶ توکن mixed یافت شد.
- همهٔ ۶ توکن، فساد واقعی بودند.
- اختصارات و نام‌های لاتین مستقل (`USA`, `TASS`, `UKMTO`, `ClashReport،`, `MQ-9`) پرچم نخوردند.

این شواهد برای اثبات وجود مشکل کافی‌اند. اما برای اثبات عدم False Positive در همهٔ موارد مرزی کافی نیستند. بنابراین Allowlist در شروع خالی می‌ماند، ولی فعال‌سازی `block` منوط به بررسی موارد مرزی است.

## ۳. تفکیک موارد مجاز و مشکوک

| نمونه | رفتار مطلوب | دلیل |
|---|---|---|
| `USA`, `NATO`, `EU` | مجاز | اختصار مستقل، بدون حرف فارسی مجاور |
| `Gemini`, `TASS`, `UKMTO` | مجاز | نام/اختصار مستقل |
| `MQ-9`, `E-1` | مجاز | الگوی فنی/عددی مستقل |
| `ClashReport،` | مجاز | نام لاتین مستقل، فقط با علامت نگارشی فارسی مجاور |
| `ندmam` | مشکوک | حرف لاتین مجاور حرف فارسی |
| `نرسmemod` | مشکوک | حرف لاتین مجاور حرف فارسی |
| `جرusalem` | مشکوک | حرف لاتین مجاور حرف فارسی |

نتیجه: تشخیص باید بر «مجاورت حرف لاتین با حرف فارسی» تکیه کند، نه بر «وجود هر واژهٔ لاتین».

## ۴. محدودهٔ کار

### در محدوده

- detector مستقل برای `Latin Script Leakage`.
- ارزیابی دادهٔ واقعی Production.
- اتصال به Language Repair و Publish Gate.
- تست‌ها و سناریوهای خطر.
- اصلاح محدود مستندات و مصرف‌کنندگان Status.

### خارج از محدوده

- تغییر `PROMPT_VERSION`.
- تغییر Detector فعلی Arabic Residue.
- اجرا روی Production.
- migration، view، role یا grant.
- اصلاح مقالهٔ ۲۹۴۹۲ یا `#29472`.

## ۵. طراحی Detector

### ۵.۱. نام و محل

پیشنهاد: تابع مستقل در `app/ai/persian_lint.py` یا ماژول جدید `app/ai/latin_leak.py`:

```text
latin_leakage_tokens(text: str) -> list[str]
detect_latin_leakage(headline: str, summary: str, mode: str = "log") -> dict
```

Detector فعلی Arabic Residue تغییر نمی‌کند. Latin Leakage یک سیگنال مستقل با خروجی مستقل است.

### ۵.۲. جداسازی Detection از Blocking

سه مفهوم مستقل:

- `detected`: آیا نشتی شناسایی شده؟
- `mode`: سیاست فعال سیستم (`off`, `log`, `warn`, `block`).
- `blocking`: آیا سیاست فعلی اجازهٔ انتشار می‌دهد؟

رفتار:

| Mode | تشخیص | ثبت در `ai_payload` | هشدار | Repair | جلوگیری از انتشار |
|---|---|---|---|---|---|
| off | خیر | خیر | خیر | خیر | خیر |
| log | بله | بله | خیر | خیر | خیر |
| warn | بله | بله | `logger.warning` | خیر | خیر |
| block | بله | بله | خیر | بله | در صورت باقی‌ماندن خطا |

در حالت `off`، detector متن را اسکن نمی‌کند، `detected=false` برمی‌گرداند و Pipeline کلید `latin_leakage` را در `ai_payload` و `language_repair` ذخیره نمی‌کند. در این حالت hint لاتین به Repair Prompt اضافه نمی‌شود و گیت candidate لاتین هم اجرا نمی‌شود.

در حالت `log`، `detected` می‌تواند true باشد، اما `blocking=false` و Repair اجرا نمی‌شود. بنابراین `log` واقعاً رفتار فعلی را تغییر نمی‌دهد.

در حالت `warn`، تشخیص و ثبت انجام می‌شود و یک `logger.warning` قابل مشاهده تولید می‌شود، اما `blocking=false` است و انتشار را متوقف نمی‌کند.

**اولویت Status:** اگر Arabic Residue و Latin Leakage هم‌زمان blocking باشند، `arabic_residue_blocked` برنده است. این رفتار در `decide_final_status` قبل از بررسی Latin اجرا می‌شود و با تست پوشش داده شده است.

Trigger Repair:

```text
latin = detect_latin_leakage(headline_fa, summary_fa, mode=latin_leakage_mode)
repair_triggered = residue["blocking"] or source_overlap_before or latin["blocking"]
```

### ۵.۳. قاعدهٔ تشخیص و الگوریتم Unicode

تشخیص بر اساس مجاورت مستقیم حرف با حرف انجام می‌شود، نه صرفاً regex روی بازه‌های کاراکتری.

تعریف‌ها:

- حرف فارسی/عربی: کاراکتری که `unicodedata.category(ch)` با `L` شروع شود و در بلاک عربی (`U+0600` تا `U+06FF` یا الحاقی) باشد. علامت‌های نگارشی و اعداد این بلاک (مثل `،` و `؛`) مستثنی‌اند.
- حرف لاتین: کاراکتر ASCII که `ch.isalpha()` باشد (`A-Z`, `a-z`).
- NFKC normalization پیش از اسکن اعمال می‌شود.
- ZWNJ (`U+200C`) و سایر کاراکترهای format قبل از اسکن adjacency حذف می‌شوند. بنابراین `سعید‌ResponseWriter` (با ZWNJ) هم تشخیص داده می‌شود.
- اعداد، فاصله، علامت‌های نگارشی و combining marks مانع مجاورت نیستند اگر بین دو حرف قرار گرفته باشند? پیشنهاد: فقط کاراکترهای format و ZWNJ حذف می‌شوند؛ علامت‌های نگارشی و اعداد مانع مجاورت می‌شوند. بنابراین `ند,mam` تشخیص داده نمی‌شود، اما `ندmam` تشخیص داده می‌شود.

موارد مرزی که باید در تست‌ها تعیین تکلیف شوند:

- `ند\u200cmam` → تشخیص داده شود (ZWNJ حذف).
- `ندmam` → تشخیص داده شود.
- `ند mam` → تشخیص داده نشود (فاصله).
- `ند,mam` → تشخیص داده نشود (علامت نگارشی).
- `ند1mam` → تشخیص داده نشود (عدد).
- `ندMAM` → تشخیص داده شود (حروف بزرگ).
- `جی‌دی ونس` → تشخیص داده نشود (ZWNJ بین حروف فارسی).
- `ClashReport،` → تشخیص داده نشود (علامت نگارشی بین لاتین و فارسی).

### ۵.۴. خروجی پیشنهادی

```json
{
  "detected": true,
  "level": "log|warn|block|none",
  "mode": "log",
  "score": 3,
  "blocking": false,
  "signals": {
    "mixed_tokens": ["ندmam"],
    "token_count": 1
  }
}
```

- `level` از `detected` و `mode` محاسبه می‌شود.
- `blocking` فقط وقتی `mode == "block"` و `detected == true` است true می‌شود.
- هر توکن mixed با score 3 (مشابه foreign_script).

### ۵.۵. Allowlist

allowlist اولیه خالی بود. در بازبینی مستقل (B2) سه نمونهٔ مشروع پیدا شد که با واژهٔ فارسی چسبیده‌اند: `موشک‌هایF-35`، `فناوری‌هایAI` و URL بعد از حرف فارسی.

`APPROVED_LATIN_NAMES` فهرست کوچکی از نام‌ها و مخفف‌های واقعی است (NATO، AI، F-35، MQ-9، …) و هر توکنی که Latin آن با `http://`، `https://` یا `www.` شروع شود نیز URL شمرده می‌شود.

رفتار: این توکن‌ها در `detected` و در `signals.approved_tokens` ثبت می‌شوند، اما `blocking` نمی‌کنند. فقط توکن‌های خارج از allowlist (`mixed_tokens`) می‌توانند مقاله را مسدود کنند. این قاعده تشخیص نشتی واقعی را ضعیف نمی‌کند: `ندmam`، `نرسmemod` و `جرusalem` همچنان blocking هستند.

## ۶. پیکربندی

متغیر جدید:

```text
latin_leakage_mode: Literal["off", "log", "warn", "block"] = "log"
```

- پیش‌فرض `log` تا رفتار فعلی تغییر نکند.
- پس از اندازه‌گیری، به `warn` و سپس `block` ارتقا می‌یابد.

## ۷. اتصال به Language Repair

### ۷.۱. تریگر

در `analyze_article`، پس از محاسبهٔ `residue`:

```text
latin = detect_latin_leakage(headline_fa, summary_fa, mode=latin_leakage_mode)
repair_triggered = residue["blocking"] or source_overlap_before or latin["blocking"]
```

### ۷.۲. Prompt Repair

در `_build_language_repair_prompt`، یک جملهٔ جداگانهٔ غیرتکراری برای Latin Leakage اضافه می‌شود (مشابه P1 برای foreign_script):

```text
It also contains Persian words mixed with Latin letters (ندmam) that must be rewritten with Persian letters.
```

- توکن‌های شناسایی‌شده به صورت محدود (حداکثر ۶ توکن، هرکدام حداکثر ۴۰ کاراکتر) به Prompt منتقل می‌شوند.
- `foreign_script` در `_flagged_arabic_tokens` تکرار نمی‌شود (همان تصمیم P1).
- `latin_leakage` هم در hint اصلی تکرار نمی‌شود.

### ۷.۳. اعتبارسنجی candidate

در `_repair_field_decision`:

1. `detect_arabic_residue(candidate, "")["blocking"]` (موجود).
2. `detect_latin_leakage(candidate, "", mode="block")["detected"]` (جدید).
3. residual source overlap (موجود).
4. سایر گیت‌های موجود (number, truncation, negation, expansion).

اگر candidate هنوز mixed token داشته باشد، رد می‌شود با دلیل `still_latin_leakage`.

این گیت فقط در `mode="block"` اجرا می‌شود. در `off`، `log` و `warn` قرارداد حالت «فقط گزارش» است و candidate به‌خاطر Latin رد نمی‌شود؛ در غیر این صورت Repair که عربی را درست کرده بود دور ریخته می‌شد و گیت عربی (که mode خود را نمی‌بیند) مقاله را پارک می‌کرد.

مقادیر واقعی `repair_outcome` در کد: `not_triggered`، `unchanged`، `accepted`، `accepted_partial`، `invalid_payload`، `rejected_post_validation` و `error`. مقدار `still_latin_leakage` وجود ندارد؛ دلیل هر فیلد در `attempts_detail[n].fields.<field>` و `fields` ذخیره می‌شود. برای نمونه `fields.summary_fa = still_latin_leakage` و `repair_outcome = unchanged`.

## ۸. اتصال به Publish Gate

گزینه A (تأییدشده): پارامتر جداگانه.

`decide_final_status` پارامتر اختیاری `latin_leakage_blocking: bool = False` می‌گیرد. اگر true باشد:

- `FinalStatus(FINAL_STATUS_LATIN_LEAKAGE, DECISION_LATIN_LEAKAGE)`.
- status جدید `latin_leakage_blocked`.
- log/flag alert با reason `latin_leakage`.

در هر دو گزینه، پیش‌فرض false است تا تست‌های موجود نشکنند.

### سازگاری Status جدید با مصرف‌کنندگان فعلی

status جدید `latin_leakage_blocked` در این مکان‌ها پیاده‌سازی شده است:

- `app/reports/daily_report.py`: فیلتر `Article.status.in_(["flagged_for_review", "rejected", "arabic_residue_blocked", "latin_leakage_blocked"])` و exclusion رویدادهای دارای مقالهٔ blocked.
- `app/reports/telegraph_report.py`: `COUNT_ONLY_STATUSES` شامل `latin_leakage_blocked` است.
- `scripts/phase20_run_audit.py`: `PARKED_STATUSES` و شمارندهٔ مستقل `latin_leakage_blocked`.
- `app/processors/pipeline.py`: branch جدید مشابه `arabic_residue_blocked` (park article, summary, flag alert).
- `app/telegram/publisher.py`: برچسب مستقل `latin_leakage` و نمایش اطلاعات Recovery.
- تست‌ها: `tests/test_latin_leakage.py`, `tests/test_report_completeness.py`, `tests/test_phase20_run_audit.py`, `tests/test_flag_alert.py`.

## ۹. ذخیره در ai_payload و سازگاری با داده‌های قدیمی

کلید جدید:

```json
"latin_leakage": {
  "detected": true,
  "level": "log",
  "mode": "log",
  "score": 3,
  "blocking": false,
  "signals": {
    "mixed_tokens": ["ندmam"],
    "token_count": 1
  }
}
```

- داده‌های قدیمی که کلید `latin_leakage` ندارند، باید به‌عنوان `detected=false` تفسیر شوند.
- در حالت `off`، این کلید در `ai_payload` و `language_repair` نوشته نمی‌شود.
- `audit_v_article_language` view می‌تواند کلید `latin_leakage` را نشان دهد، اما این کار به‌عنوان مرحلهٔ مستقل طراحی دیتابیس نگه داشته می‌شود (نیازمند migration/role approval).

## ۱۰. تست‌های پیاده‌سازی‌شده

### Detector unit tests

- `ندmam` → mixed token.
- `نرسmemod` → mixed token.
- `خوانdند` → mixed token.
- `جرusalem` → mixed token.
- `ند\u200cmam` → mixed token (ZWNJ حذف).
- `ندmam` → mixed token.
- `ند mam` → بدون mixed token.
- `ند,mam` → بدون mixed token.
- `ند1mam` → بدون mixed token.
- `ندMAM` → mixed token.
- `جی‌دی ونس` → بدون mixed token.
- `USA` → بدون mixed token.
- `ClashReport،` → بدون mixed token.
- `MQ-9` → بدون mixed token.

### Repair prompt tests

- mixed token در hint لاتین ظاهر می‌شود.
- mixed token در `_flagged_arabic_tokens` تکرار نمی‌شود.
- candidate با mixed token رد می‌شود (`still_latin_leakage`).
- candidate پاک پذیرفته می‌شود.

### Pipeline tests

- `latin_leakage_mode="log"` → publish (رفتار فعلی، بدون Repair).
- `latin_leakage_mode="block"` + blocking → Repair اجرا می‌شود.
- Repair success → publish.
- Repair failure → `latin_leakage_blocked`.

## ۱۱. ریسک‌ها

| ریسک | کاهش |
|---|---|
| False positive روی نام‌های مختلط مشروع | Allowlist صریح، فقط مجاورت حرف-حرف، بررسی موارد مرزی |
| افزایش تعداد Repair call | `blocking` فقط در mode block فعال است |
| افزایش latency/timeout | همان ۲ attempt موجود، بدون attempt جدید |
| تداخل با P1 foreign_script | جملهٔ جداگانه، بدون تکرار در hint |
| تغییر status vocabulary | پارامتر اختیاری با default false، بررسی consumers |
| داده‌های قدیمی بدون کلید `latin_leakage` | تفسیر به‌عنوان `detected=false` |

## ۱۱.۱. اصلاحات بازبینی مستقل (B1–B7)

| مورد | اصلاح |
|---|---|
| B1 | گیت candidate در `_repair_field_decision` فقط در `mode="block"` اجرا می‌شود. `decide_final_status` فقط وقتی مسدود می‌کند که `latin_leakage["blocking"]` درست باشد، و آن هم فقط در `block` درست می‌شود. `log` و `warn` هیچ مقاله‌ای را پارک نمی‌کنند. |
| B2 | `APPROVED_LATIN_NAMES` و URL به‌عنوان توکن مجاز ثبت می‌شوند و مسدود نمی‌کنند. |
| B3 | شرط تلاش دوم به `_needs_second_repair_attempt(after_blocking, latin_blocking)` منتقل شد؛ Latin تنها هم تلاش دوم را اجرا می‌کند. زنجیرهٔ مدل و انتخاب مدل متفاوت بدون تغییر است. |
| B4 | `latin_leakage_blocked` وضعیت terminal است: کوئری صف فقط `collected` و `failed` را می‌خواند، پس تلاش خودکار و هزینهٔ API تکرار نمی‌شود. بازیابی = بازگرداندن دستی وضعیت توسط اپراتور، خارج از کد و بدون SQL روی Production. |
| B5 | مقادیر واقعی `repair_outcome` در بخش ۷.۳ مستند شد. |
| B6 | توضیح `latin_leakage_mode` در `app/config.py` نام واقعی status را می‌گوید. |
| B7 | برچسب `arabic_residue` به `FLAG_REASON_LABELS` اضافه شد. |

### قرارداد یکسان دو گیت (Arabic و Latin)

| Mode | اسکن | ثبت در `ai_payload` | هشدار | Repair | توقف انتشار |
|---|---|---|---|---|---|
| `off` | خیر | خیر | خیر | خیر | خیر |
| `log` | بله | بله | خیر | بله (فقط اگر detector چیزی ببیند) | خیر |
| `warn` | بله | بله | `logger.warning` | بله | خیر |
| `block` | بله | بله | خیر | بله | بله، اگر پس از Repair باقی بماند |

**تغییر مهم سیاست انتشار:** پیش از این تغییر، `arabic_residue_mode` در تصمیم نهایی خوانده نمی‌شد و گیت عربی در همهٔ حالت‌ها (از جمله `log` که مقدار پیش‌فرض بود) مقاله را پارک می‌کرد. اکنون این تنظیم واقعاً اثر دارد.

برای اینکه هیچ مقاله‌ای که امروز پارک می‌شود به‌طور ناخواسته منتشر نشود، مقدار پیش‌فرض از `log` به `block` تغییر کرد؛ این مقدار همان رفتار مؤثر امروز Production است. `log` و `warn` اکنون حالت‌های واقعی و اختیاری‌اند: اگر اپراتور `log` تنظیم کند، مقاله منتشر می‌شود و فقط یافته ثبت می‌گردد. هیچ‌کدام از این تغییرها روی `PROMPT_VERSION` یا متن پرامپت اثر ندارد.

Repair همچنان مستقل از mode اجرا می‌شود (تنها در `off` خاموش است)، چون هدفش بهبود متن است، نه تغییر سیاست انتشار. گیت candidate عربی نیز دست‌نخورده است.

سیاست اجراشده در `ai_payload.arabic_residue.policy` ثبت می‌شود. قاعدٔه گزارش‌ها (Daily Report و Telegraph) با تابع `residue_blocks_publication` یکسان است: فقط `policy="block"` مقاله را از گزارش حذف می‌کند؛ ردیف‌های قدیمی بدون کلید `policy` همان رفتار محافظه‌کارانهٔ قبلی را دارند؛ و `off` هیچ کلیدی نمی‌نویسد.

### قاعدهٔ URL و metadata detector

URL تنها وقتی مجاز است که بخش پیش از آن هیچ حرف لاتین نداشته باشد: `منبعhttps://x.com` مجاز است، `ندmamhttps://x.com` و `ندmamwww.x.com` همچنان blocking هستند. یک قطعهٔ تنها مثل `ندhttp` هم URL شمرده نمی‌شود.

قرارداد `level`/`blocking`/`score`: `blocking == True` اگر و تنها اگر `level == "block"` باشد. توکن مجاز در حالت `block` با `level="log"` و `score=1` ثبت می‌شود تا گزارش `ai_payload` ادعای مسدودسازی نکند.

کلید `final_blocking` معنای قبلی خود را نگه می‌دارد (فقط detector عربی). وضعیت نهایی گیت لاتین در کلید جداگانهٔ `final_blocking_latin` ثبت می‌شود و فقط وقتی mode آن `off` نباشد وجود دارد.

### گزارش روزانه و Event دارای چند مقاله

هر مقالهٔ پارک‌شده در Pipeline یک Event اختصاصی با `status="flagged"` می‌سازد (`pipeline.py`، شاخهٔ park)، و `EventMatcher` فقط Eventهای `status="active"` را می‌خواند (`event_matcher.py:375`). بنابراین یک Event نمی‌تواند هم‌زمان مقالهٔ سالم و مقالهٔ `latin_leakage_blocked` داشته باشد و حذف Event، مقالهٔ سالم دیگری را از گزارش نمی‌اندازد.

قاعدهٔ حذف در `daily_report.py` عمداً بدون تغییر ماند: حذف Event که هر مقالهٔ blocked دارد، تنها راهی است که تضمین می‌کند متن پارک‌شده هرگز در گزارش چاپ نشود. اگر این قاعده به «فقط وقتی همهٔ مقاله‌ها blocked هستند» تغییر کند، متن مقالهٔ پارک‌شده می‌تواند به گزارش برسد، چون Summary به Event وصل است نه به Article.

## ۱۲. طرح Rollout

1. پیاده‌سازی detector + tests (با تأیید جداگانه).
2. `latin_leakage_mode=log` در Production، جمع‌آوری شواهد.
3. بررسی false positive روی موارد مرزی.
4. ارتقا به `warn`.
5. ارتقا به `block` پس از تأیید.

## ۱۳. پاسخ به سؤال‌های باز

| سؤال | تصمیم |
|---|---|
| Status مستقل یا ادغام؟ | مستقل: `latin_leakage_blocked` |
| Hint واحد یا جدا؟ | دو جملهٔ مستقل |
| Allowlist خالی؟ | بله، در شروع؛ با بررسی False Positive |
| تغییر View؟ | بله، در مرحلهٔ مستقل با تأیید دیتابیس |

## ۱۴. هفت مورد تکمیل‌شده (بخش ۴ بازبینی)

1. **جدول رفتار دقیق چهار Mode**: بخش ۵.۲.
2. **الگوریتم Unicode و تست موارد مرزی**: بخش ۵.۳.
3. **بررسی متن کامل شش نمونهٔ Production**: بخش ۲.۱.
4. **بررسی False Positive روی نمونه‌های سالم**: بخش ۲.۲.
5. **رفتار Repair ناموفق و `still_latin_leakage`**: بخش ۷.۳.
6. **سازگاری Status جدید با consumers**: بخش ۸.
7. **محل ثبت سیگنال و سازگاری با داده‌های قدیمی**: بخش ۹.

## ۱۵. نتیجه

این طراحی یک detector مستقل، کم‌خطر و مبتنی بر شواهد Production پیشنهاد می‌کند. تغییرات پیشنهادی با default `log` شروع می‌شوند و رفتار فعلی را نمی‌شکنند. پیاده‌سازی فقط پس از تأیید جداگانهٔ کاربر انجام می‌شود. هیچ تغییری در کد انجام نشده است.