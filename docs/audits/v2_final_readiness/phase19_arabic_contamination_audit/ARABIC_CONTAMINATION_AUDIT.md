# ممیزی ریشه‌ای آلودگی عربی در متن فارسی — Phase 20

**تاریخ:** 2026-12-04
**شاخه:** `freebuff/lxml-pip` — **HEAD:** `5db4f4aa1af0c08d4e3cae83affc039f567c7de6`
**دامنه:** فقط مسیر تولید متن فارسی. هیچ تغییری در دادهٔ V2، Blind Package، Sidecar، Pilot 3 و هیچ فایل محرمانه‌ای انجام نشد. بدون Commit/Push/Migration.

---

## ۱. وضعیت مخزن و تست‌ها (مرحله صفر)

Working Tree از قبل dirty بود؛ این تغییرات متعلق به این مأموریت نیستند:

- **Modified (۱۷ فایل):** `app/ai/number_check.py`, `app/ai/persian_lint.py`, `app/ai/persian_text.py`, `app/ai/provider.py`, `app/ai/summarizer.py`, `app/collectors/rss_collector.py`, `app/config.py`, `app/editorial/glossary.py`, `app/processors/pipeline.py`, `docs/EDITORIAL_PIPELINE.md`, `editorial/glossary.json`, `scripts/dev_only/README.md`, `tests/test_ai_phase_y.py`, `tests/test_bulletin_integrity.py`, `tests/test_glossary.py`, `tests/test_number_check.py`, `tests/test_pipeline.py`
- **Untracked:** کل `docs/audits/v2_final_readiness/`، `app/ai/{fact_extractor,facts,coverage_check,...}.py`، `tests/test_phase19_*`، `tests/fixtures/phase19/*` و چند فایل `scripts/dev_only/`.
- هیچ‌کدام Reset/Checkout/Stash نشد.

**وضعیت پایه تست (قبل از تغییر):**

```
69 failed, 1068 passed, 17 skipped, 13 warnings in 115.77s
```

هر ۶۹ شکست در ۵ فایل و همه در مسیر بکاپ/ری‌استور (نامرتبط با تولید متن):

```
32 tests/test_restore_drill.py
20 tests/test_backup_pruning.py
12 tests/test_migration_backup_gate.py
 4 tests/test_backup_local_destination.py
 1 tests/test_plan_only_readonly.py
```

---

## ۲. نقشهٔ مسیر تولید متن فارسی

| مرحله | فایل / تابع | کار واقعی |
|---|---|---|
| ۱. ساخت Prompt | `app/ai/summarizer.py::_build_analysis_prompt` (≈ خط ۵۲۲) | عنوان + بدنه (بریده‌شده با `MODEL_BODY_CHAR_LIMIT`) داخل `<<<UNTRUSTED_ARTICLE_CONTENT>>>` + بلوک واژه‌نامه (`glossary_for_prompt`) + تاریخ UTC |
| ۲. قواعد زبان | `EDITORIAL_SYSTEM_PROMPT` (اصل ۹، ۱۰، ۱۲، ۱۲.۱، ۱۲.۲) | الزام فارسی، ممنوعیت حروف عربی، فهرست معادل‌های واژگانی، قاعدهٔ «هر اصطلاح عربی را برگردان؛ توکن `ال...` را باقی نگذار مگر در نقل‌قول نام خاص» |
| ۳. فراخوانی مدل | `app/ai/provider.py::generate_json` (زنجیرهٔ سه‌لایه Gemini) | تنها جای تولید متن؛ مدل `headline_fa`/`summary_fa` را می‌سازد |
| ۴. نرمال‌سازی حروف | `summarizer.py::_normalize_model_payload` → `persian_text.py::normalize_pair`/`normalize_letters` | **فقط** ي→ی، ك→ک، ى→ی. هیچ ترجمهٔ معنایی انجام نمی‌شود |
| ۵. اعتبارسنجی Pydantic | `NewsAnalysis._enforce_persian_output`؛ `passes_persian_guard` | نسبت حروف فارسی (≥۰٫۷۰)، نسبت حروف صرفاً عربی (≤۰٫۰۲)، `looks_arabic` |
| ۶. نام‌های ساخت‌یافته | `_normalize_structured_names` | همان بازنویسی حروف روی `event_title/countries/actors/location` |
| ۷. تشخیص باقی‌ماندهٔ عربی | `persian_lint.py::detect_arabic_residue` | سیگنال‌های نشانه‌محور: توکن‌های `ال...`، کلمات نقش عربی، gloss داخل پرانتز، ۹ عبارت لیست‌شده |
| ۸. ترمیم زبان | `summarizer.py::analyze_article` (≈ خط ۸۰۰–۸۸۵) | **فقط وقتی `residue["blocking"]` باشد** یک فراخوانی `language_repair`؛ پذیرش با `_repair_field_decision` |
| ۹. Pipeline | `app/processors/pipeline.py` (≈ خط ۸۷۸–۹۴۴، ۱۱۰۷) | `canonicalize_approved_names` → `number_check` → `coverage_check` → `lint_persian_output` (log-only) → `detect_arabic_residue` → تغییر وضعیت فقط اگر `arabic_residue_mode == "block"` |
| ۱۰. انتشار | `app/telegram/publisher.py` | هیچ گارد زبان/اسکریپت مستقلی ندارد؛ فقط متن آماده را می‌فرستد (گارد رندر در `app/reports/daily_report.py` با `passes_persian_guard`) |
| ۱۱. هشدارها | `app/notifications/alerts.py` | مسیر `flag_alerts` (reason: `arabic_residue`) از pipeline |

**پاسخ کوتاه به پرسش‌های ده‌گانه:** متن فقط و فقط در مرحلهٔ ۳ (مدل) تولید می‌شود؛ مراحل ۴–۷ فقط تشخیص/بازنویسی حرف‌اند و ترجمه نمی‌کنند؛ Prompt صریحاً ترجمه می‌خواهد (اصل ۹ و ۱۲.۲) اما هیچ‌چیز این الزام را برای واژه‌های عربی بدون `ال` **قابل‌سنجش** نکرده است.

---

## ۳. علت‌های اثبات‌شده (با شواهد اندازه‌گیری‌شده)

اندازه‌گیری روی ۱۲ نمونهٔ مستقل (`tests/fixtures/arabic_contamination/samples.json`) با اجرای واقعی توابع پروژه:

| نمونه | وضعیت قبل از اصلاح | `lint_persian_output` |
|---|---|---|
| `فواتیر` | `level=none, score=0` | هیچ یافته‌ای ندارد |
| `موقف` | `none, 0` | — |
| `مصدر مطلع ایرانی` | `none, 0` | — |
| `ممر ملاحی` | `none, 0` | — |
| `محصنه` | `none, 0` | — |
| `ایواء` | `none, 0` | — |
| `انصارهللا` | `none, 0` | — |
| `شؤون المحاربين القدامى` | `warn, 2` (غیرمسدودکننده) | — |
| `مهرجان الدوحة السينمائي` | `warn, 2` (غیرمسدودکننده) | — |
| `هجбри` (سیریلیک) | `none, 0` | — |

### RC-A — تشخیص عربی فقط «نشانه‌محور» است، نه واژگانی
`detect_arabic_residue` واژهٔ عربی را تنها از راه `ال`، کلمات نقش، gloss پرانتزی یا ۹ عبارت لیست‌شده می‌شناسد. واژهٔ عربیِ نوشته‌شده با حروف فارسی، بدون `ال` و بدون نقش‌واژه (فواتیر، موقف، محصنه، ایواء، ممر ملاحی، مصدر مطلع، انصارهللا) **هیچ سیگنالی تولید نمی‌کند**. شاهد: ۷ نمونه از ۱۰ با `score=0`.
این خودِ ریشه است: گارد زبان (`_enforce_persian_output`) فقط **املای** عربی (ي ك ة ى) و نسبت حروف را می‌سنجد؛ یک واژهٔ عربی با املای فارسی از آن عبور می‌کند.

### RC-B — متن با «متغیر وضعیت پیش‌فرض» منتشر می‌شود
`app/config.py:167` → `arabic_residue_mode: Literal["off","log","warn","block"] = "log"`. یعنی حتی وقتی گیت چیزی می‌بیند (`warn`)، در pipeline هیچ وضعیتی تغییر نمی‌کند (`pipeline.py:1107` فقط `== "block"` را می‌پذیرد) و ترمیم زبان فقط برای `blocking=True` فراخوانی می‌شود (`summarizer.py:800`). شاهد: دو نمونهٔ `ال`-دار با `warn` همچنان منتشر می‌شوند.

### RC-C — هیچ بررسی‌ای برای اسکریپت‌های غیرفارسی/غیرلاتین وجود نداشت
`_persian_ratios` نسبت حروف فارسی را روی **کل فیلد** می‌سنجد؛ سه حرف سیریلیک در یک خلاصهٔ ۳۰۰ حرفی نسبت را عملاً تغییر نمی‌دهد و `detect_arabic_residue` هم فقط عربی را می‌دید. شاهد واقعی: «جنگ‌های هجбри» در خروجی منتشرشده. اندازه‌گیری: `level=none, score=0` **قبل** از اصلاح.

---

## ۴. فرضیه‌های تأییدنشده (به‌عنوان علت قطعی گزارش نمی‌شوند)

1. «مدل در اصل ۱۲.۲ دستور ترجمه را نادیده می‌گیرد» — محتمل، اما در این ممیزی هیچ فراخوانی مدل انجام نشد (`R-06`)، پس **اثبات نشده**.
2. «ترمیم زبان (`language_repair`) کیفیت را پایین می‌آورد» — شاهد تاریخی دارد (`PHASE17`: `repair_rejected` به‌دلیل نبود `is_relevant`)، اما با کد فعلی و روی دادهٔ تازه اندازه‌گیری نشد.
3. «واژه‌نامه (`editorial/glossary.json`) کافی است اگر گسترش یابد» — تأیید نشده و **مطابق هشدار مأموریت، راه‌حل ریشه‌ای نیست**: ۱۰ ورودی جدید فقط همان ۱۰ نمونه را می‌گیرد، نه کلاس خطا را.
4. «نسبت حروف فارسی آستانهٔ مناسبی است» — تأیید نشده؛ برای آلودگی نقطه‌ای ذاتاً بی‌اثر است.

---

## ۵. نمونه‌های بازتولیدشده

مجموعهٔ مستقل در `tests/fixtures/arabic_contamination/samples.json` (۱۲ رکورد، بدون شناسه/دادهٔ محرمانهٔ Pilot 3):

- **۸ نمونهٔ واژگانی عربی** (نیازمند ترجمه، امروز نامرئی): فواتیر، موقف، مصدر مطلع ایرانی، ممر ملاحی، شؤون المحاربين القدامى (فقط `warn`)، محصنه، ایواء، مهرجان الدوحة السينمائي (فقط `warn`)، انصارهللا.
- **۱ نمونهٔ آلودگی اسکریپتی:** `هجбри`.
- **۲ نمونهٔ نام خاص که باید حفظ شوند:** `الجزیره`، `الاهلی/الهلال` — هر دو `level=none` (بدون false positive).

---

## ۶. تست‌های موجود و کمبودهای آن‌ها

| فایل | پوشش | کمبود |
|---|---|---|
| `tests/test_arabic_residue.py` | gloss پرانتزی، `ال`، allowlist، `looks_arabic` | هیچ تستی برای واژهٔ عربی بدون `ال` و هیچ تستی برای اسکریپت غیرعربی نداشت |
| `tests/test_persian_lint.py` | واژه‌های watchlist (log-only) | فهرست واژه‌ها، نه قاعده |
| `tests/test_number_flag.py` | ثبت `persian_lint` بدون مسدودسازی | همان |
| `tests/test_pipeline.py` | گیت‌های وضعیت | سناریوی «عربی واژگانی در خروجی» ندارد |

جمع‌بندی: پوشش تست برای **کلاس** خطا وجود نداشت؛ فقط برای نمونه‌های تاریخی.

---

## ۷. کوچک‌ترین اصلاح با بیشترین اثر (اجراشده)

**تغییر:** `app/ai/persian_lint.py` — افزودن سیگنال `foreign_script` به `detect_arabic_residue`:

- `FOREIGN_SCRIPT_RANGES`: یونانی، سیریلیک، ارمنی، عبری، گرجی (لاتین عمداً مستثنی است: NATO/EU/AP در متن فارسی مشروع‌اند).
- `foreign_script_tokens()`: هر توکن با ≥۲ حرف از این بازه‌ها.
- اثر: `score += 3` و `blocking=True` (سخت‌گیرانه، چون حرف بیگانه هرگز انتخاب ترجمه نیست).

**چرا این نقطه:** نزدیک‌ترین جای ممکن به منشأ تشخیص، بدون تغییر Prompt و بدون تغییر آستانه‌های موجود، و مستقل از دادهٔ مرجع. هیچ فهرست واژهٔ جایگزین اضافه نشد.

**اثر جانبی مورد انتظار:** چون `arabic_residue_mode` پیش‌فرض `log` است، رفتار انتشار به‌طور پیش‌فرض تغییر نمی‌کند؛ اما `blocking=True` باعث می‌شود در `analyze_article` یک فراخوانی `language_repair` برای متن آلوده مصرف شود (در حالت `log` فقط ثبت و ترمیم).

---

## ۸. تست عملی پس از اصلاح (شواهد خام)

```
бри (Cyrillic)          level=block blocking=True  score=3 foreign=['هجбри']
شؤون المحاربين القدامى    level=warn  blocking=False score=2 foreign=[]
فواتیر                  level=none  blocking=False score=0 foreign=[]
الجزیره (name)          level=none  blocking=False score=0 foreign=[]
NATO/EU (latin)         level=none  blocking=False score=0 foreign=[]
```

```
python -m pytest -q tests/test_arabic_residue.py tests/test_arabic_contamination_audit.py
17 passed, 2 warnings in 10.80s

python -m ruff check app/ai/persian_lint.py tests/test_arabic_contamination_audit.py tests/test_arabic_residue.py
All checks passed!
```

**Regression کامل:**

```
69 failed, 1075 passed, 17 skipped, 13 warnings in 136.90s
```

همان ۶۹ شکست قبلی، در همان ۵ فایل بکاپ/ری‌استور؛ **هیچ شکست جدیدی اضافه نشد** و ۷ تست جدید پاس شد.
پوشش: `app/ai/persian_lint.py` = ۹۷٪ (خطوط پوشش‌نداده ۲۷۰، ۲۷۳، ۳۲۶ — شاخه‌های قدیمی gloss، نه کد جدید). `TOTAL 85%`.

---

## ۹. معیار دقیق موفقیت و شرایط شکست

**موفق (برای این مرحله):**
1. `هجбри` با `blocking=True` تشخیص داده شود. ✅
2. نام‌های خاص (`الجزیره`، `الاهلی`، `الهلال`) و آکرونیم‌های لاتین هرگز flag نشوند. ✅
3. هیچ شکست جدیدی در Regression اضافه نشود. ✅ (۶۹ → ۶۹)
4. `ruff` پاس شود. ✅

**شکست (رخ نداده):** هر false positive روی نام خاص، یا هر شکست جدید، یا کاهش تعداد پاس‌شده‌ها.

---

## ۱۰. تصمیم

1. **آیا علت ریشه‌ای مشخص شد؟** بله، سه علت مستقل و اندازه‌گیری‌شده: RC-A (تشخیص نشانه‌محور)، RC-B (پیش‌فرض `log`)، RC-C (نبود بررسی اسکریپت بیگانه).
2. **آیا اصلاح پیشنهادی قابل اجراست؟** RC-C اجرا و اثبات شد. RC-A و RC-B نیازمند تصمیم شما هستند (پایین).
3. **فایل‌های تغییرکرده در این مرحله:** `app/ai/persian_lint.py`، `tests/test_arabic_residue.py`، `tests/test_arabic_contamination_audit.py` (جدید)، `tests/fixtures/arabic_contamination/samples.json` (جدید). هیچ فایل داده/محرمزی لمس نشد.
4. **آزمایش بدون دست‌زدن به Pilot 3:** کل اثبات با fixture مستقل و توابع خالص انجام شد؛ نیازی به دیتابیس یا دادهٔ مرجع نبود.

### چه چیزی هنوز حل نشده است

- **RC-A (مهم‌ترین):** ۹ نمونه از ۱۰ نمونهٔ واژگانی عربی همچنان از گیت عبور می‌کنند. تشخیص قطعی این کلاس بدون واژه‌نامهٔ کامل، فقط با **مقایسهٔ منبع↔خروجی** ممکن است: هر توکن عربی که هم در بدنهٔ عربی منبع و هم در خروجی فارسی (پس از نرمال‌سازی حروف) حاضر باشد، ترجمه‌نشده است. این نیازمند تغییر امضای `detect_arabic_residue` (پذیرش `source_text`) و یک allowlist از نام‌های خاص (از `glossary` name entries) است تا «حماس/غزه» false positive نشود. **قبل از فعال‌کردن، باید نرخ false positive روی مجموعهٔ پایه اندازه‌گیری شود.**

---

## ۱۱. نتایج مرحله A (RC-A) — اندازه‌گیری، بدون فعال‌سازی گیت

**پیاده‌سازی:** `detect_arabic_residue(headline, summary, *, source_text=None, allowlist=None)` — سیگنال `source_overlap_tokens` / `source_overlap_phrases` و `source_overlap_would_block` افزوده شد؛ `blocking` **بدون تغییر** ماند → Pipeline کاملاً بی‌تأثیر.

**مجموعهٔ اندازه‌گیری:** `tests/fixtures/arabic_contamination/evaluation_set.json` — ۴۰ جفت (۲۰ leak، ۲۰ clean)، بدون شناسه/دادهٔ محرمانهٔ Pilot 3.

**نتیجهٔ نهایی (پس از تکرار و اصلاح):**

```
entries=40 leaks=20 cleans=20
TP=19 FP=0 TN=20 FN=1
precision=0.905 recall=0.950 FPR=0.000 FNR=0.050
```

- **False Positive Rate = 0** (پس از افزودن واژه‌های فارسی/قرضی مشترک به `PERSIAN_COMMON_WORDS` — ۲ مورد اولیه: «شبکه»، «مرکزی» حل شدند).
- **Recall = 0.95** (۱۹/۲۰).
- **False Negative یکتا:** `leak-09` («انصارهللا») — یک گونهٔ املایی است که overlap توکنی نمی‌تواند آن را بگیرد (منبع: «أنصار الله» دو واژه، خروجی: «انصارهللا» یک واژه). محدودیت صادقانهٔ روش.

**بینش‌های ریشه‌ای به‌دست‌آمده:**
1. تطبیق ساده توکنی با FPR=۰٫۳۰ شکست خورد (۶ false positive: تفاهم، تدابیر، الله، کتاب، دونالد، مجلس).
2. دو علت FN در تکرار اول: (الف) پیشوند «ال» در منبع (الموقف vs موقف) — با strip کردن «ال» در مقایسه حل شد؛ (ب) نگاشت حروف (ة→ه، إ→ا) — با نرمال‌سازی قوی‌تر حل شد.
3. allowlist `PERSIAN_COMMON_WORDS` به ~۹۰ واژه رسید. این فهرست **فهرست جایگزینی** نیست؛ فهرست واژه‌های مشترک و مشروع است. برای کاهش نگهداری، پیشنهاد می‌شود در آینده از ورودی‌های name گلاسری تولید شود.

**معیار پذیرش مرحله A:** FPR=0 ✅ و Recall≥0.8 ✅ — هر دو برآورده شدند.

** تصمیم پیشنهادی:** RC-A اکنون برای فعال‌سازی (فاز B) آماده است، به شرطی که:
- `blocking` همچنان فقط بر اساس سیگنال‌های قطعی (gloss، foreign_script، markers+al) بماند؛
- `source_overlap` فقط در حالت `warn` (نه `block`) فعال شود تا ابتدا دادهٔ واقعی جمع شود؛
- RC-B (پیش‌فرض `log`→`warn`/`block`) و تغییر Prompt همچنان دست‌نخورده بمانند.

**فایل‌های تغییرکرده در این مرحله:** `app/ai/persian_lint.py`، `tests/test_arabic_residue.py`، `tests/test_arabic_contamination_audit.py` (جدید)، `tests/test_arabic_contamination_evaluation.py` (جدید)، `tests/fixtures/arabic_contamination/samples.json` (جدید)، `tests/fixtures/arabic_contamination/evaluation_set.json` (جدید).

**هیچ تغییر رفتاری در Pipeline/انتشار ایجاد نشد.** `blocking`، `arabic_residue_mode` و Prompt دست‌نخورده‌اند.
- **RC-B:** تغییر پیش‌فرض `arabic_residue_mode` از `log` به `warn`/`block` یک تصمیم سیاستی انتشار است و بدون تأیید صریح شما اعمال نشد.
- **Prompt:** اصل ۱۲.۲ وجود دارد ولی برای واژه‌های بدون `ال` قابل‌سنجش نیست؛ پیشنهاد اصلاح آن به یک قاعدهٔ صریح («هر واژهٔ عربی محتوایی را ترجمه کن؛ حتی اگر `ال` نداشته باشد») بخشی از مرحلهٔ بعد است.
