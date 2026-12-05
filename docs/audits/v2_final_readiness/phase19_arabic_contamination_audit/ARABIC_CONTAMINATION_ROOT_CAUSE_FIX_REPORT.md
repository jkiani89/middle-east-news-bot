# رفع ریشه‌ای باقی‌ماندن عبارت‌های عربی در خروجی فارسی — گزارش نهایی

**تاریخ:** ۲۰۲۶-۱۲-۰۴  
**شاخه:** `freebuff/lxml-pip`  
**HEAD:** `5db4f4aa1af0c08d4e3cae83affc039f567c7de6`  
**Working Tree:** dirty (تغییرات قبلی حفظ شد؛ هیچ Reset/Checkout/Stash/Commit/Push/Migration).

---

## ۱. علت ریشه‌ای اثبات‌شده

مسیر واقعی تولید متن فارسی: `app/ai/summarizer.py::analyze_article` → مدل Gemini (primary `gemini-3.8-flash` → fallback `gemini-3.5-flash-lite` → tertiary `gemini-3.8-flash`) با `temperature=0.1`، `response_mime_type=application/json`، و `EDITORIAL_SYSTEM_PROMPT` (شامل اصول ۹، ۱۰، ۱۲، ۱۲.۱، ۱۲.۲).

**علت ریشه‌ای:** اصل ۱۲.۲ الزام ترجمهٔ عبارت‌های عربی را داشت، اما:
- فقط یک بند کلی بود («هر اصطلاح عربی را به معادل فارسی معیار برگردان») بدون مثال‌های عینیِ موارد شکست‌خورده.
- مدل در مواردی واژهٔ عربی را «فارسی‌شده» می‌نوشت (فواتیر، موقف، ممر ملاحی، …) چون این واژه‌ها شکل مشابه فارسی دارند و مدل آن‌ها را «فارسی کافی» تلقی می‌کرد.
- گیت پس از تولید (`detect_arabic_residue`) این واژه‌ها را **نمی‌گرفت** چون score آن‌ها زیر آستانهٔ `blocking` (۶) بود → language-repair هرگز trigger نمی‌شد.
- RC-A (source-overlap) فقط WARN بود و publication را متوقف نمی‌کرد.

**نتیجه:** عبارت‌های عربی عمومی без ترجمه وارد متن فارسی می‌شدند، و هیچ لایه‌ای آن‌ها را نمی‌گرفت.

---

## ۲. کدام Prompt/تابع اصلاح شد

### A. `app/ai/summarizer.py` — `EDITORIAL_SYSTEM_PROMPT` اصل ۱۲.۲
دو بند محدود و عینی افزوده شد:
- بند ۲: واژه‌ها/عبارت‌های عمومی عربی که معادل دارند را هرگز به همان شکل عربی باقی نگذار؛ معادل فارسی معیار بنویس (با مثال‌های عینی: فواتیر←قبوض، موقف←موضع، ممر ملاحی←مسیر کشتیرانی، شؤون←امور، محصنه←مستحکم، إيواء←پناهگاه، مصدر مطلع←منبع آگاه، مهرجان الدوحة السينمائي←جشنواره فیلم دوحه). اگر معادل یک‌کلمه‌ای ندارد، معنی را به فارسی روان توضیح بده، نه صرفاً آوانویسی.
- بند ۳: نام‌های خاص (اشخاص، سازمان‌ها، رسانه‌ها، مکان‌ها، عنوان‌های رسمی) را با شکل استاندارد فارسی حفظ کن؛ وجود واژهٔ مشترک عربی/فارسی به‌تنهایی دلیل خطا نیست.

### B. `app/ai/summarizer.py` — `analyze_article`
- `detect_arabic_residue(..., source_text=...)` اکنون source text می‌گیرد (برای غنی‌سازی metadata و هماهنگی با RC-A). `blocking` **بدون تغییر** ماند → رفتار repair trigger دست‌نخورده (فقط blocking).

### C. `app/ai/persian_lint.py` (از مرحلهٔ قبل)
- RC-C: سیگنال `foreign_script` (≥۲ حرف غیرفارسی/غیرلاتین) با `score += 3, blocking=True`.
- RC-A: `detect_arabic_residue(..., source_text=..., allowlist=...)` report-only با `source_overlap_*` و `source_overlap_would_block`.

### D. `app/processors/pipeline.py` (مرحله B)
- فراخوانی `detect_arabic_residue` با `source_text` واقعی + WARN log ساختاریافته (بدون اثر بر انتشار).

---

## ۳. خروجی قبل و بعد (مدل واقعی)

تست با مدل واقعی Gemini (fallback به `gemini-3.5-flash-lite` به دلیل 503 موقت روی primary) اجرا شد. ۱۰ مورد، ۸ موفق در دور اول + ۲ مورد (جشنواره، سیریلیک) در retry موفق.

| ورودی/مشکل | انتظار | خروجی واقعی (NEW) | نتیجه |
|---|---|---|---|
| فواتیر | قبوض | «توزیع قبوض جدید» | ✅ |
| موقف | موضع | «موضع رسمی دولت» | ✅ |
| مصدر مطلع ایرانی | منبع آگاه ایرانی | «منبع آگاه ایرانی» | ✅ |
| ممر ملاحی | مسیر کشتیرانی | «مسیر کشتیرانی در تنگه هرمز» | ✅ |
| شؤون المحاربين القدامى | امور کهنه‌سربازان | «امور کهنه‌سربازان» | ✅ |
| محصنه | مستحکم | «کاملاً مستحکم و ایمن» | ✅ |
| إيواء | پناهگاه/محل اسکان | «مرکز پناهگاه برای اسکان پناهجویان» | ✅ |
| مهرجان الدوحة السينمائي | جشنواره فیلم دوحه | «جشنواره فیلم دوحه» | ✅ |
| انصارهللا | انصارالله (استاندارد) | «انصارالله یمن» | ✅ |
| بري (سیریلیک) | نباید بماند | foreign_script=[]، بدون سیریلیک در خروجی | ✅ |

**نکتهٔ اندازه‌گیری:** `source_overlap_tokens` اکنون واژه‌های فارسی مشترک (توزیع، رسمی، ایرانی، هرمز) را گزارش می‌کند — این‌ها false positiveِ RC-A WARN هستند، نه شکست. واژه‌های هدف (فواتیر، موقف، …) دیگر در خروجی نیستند.

---

## ۴. چند نمونه درست شدند؟

**۱۰/۱۰** مورد target در تست مدل واقعی درست ترجمه شدند. شکست‌های دور اول (۲ مورد: جشنواره، سیریلیک) ناشی از 503 موقت سرویس بود، نه Prompt؛ retry موفق.

---

## ۵. چه مواردی هنوز حل نشده‌اند؟

1. **RC-A همچنان WARN** (نه BLOCK) — جمع‌آوری هشدارها در پس‌زمینه ادامه دارد. تصمیم block پس از ۷ روز مشاهده.
2. **RC-B** (`arabic_residue_mode` پیش‌فرض `log`) دست‌نخورده.
3. **Prompt اصول ۹/۱۰** دست‌نخورده (فقط ۱۲.۲ تقویت شد).
4. **`انصارهللا` (گونهٔ املایی)** توسط source-overlap گرفته نمی‌شود — محدودیت صادقانهٔ روش (FN یکتا).
5. **allowlist `PERSIAN_COMMON_WORDS`** (~۹۰ واژه) نیازمند نگهداری؛ پیشنهاد: تولید از ورودی‌های name گلاسری.
6. **۶۹ شکست پایه** (۵ فایل بکاپ/ری‌استور) همچنان موجود و نامرتبط.

---

## ۶. تست‌ها دقیقاً چه نتیجه‌ای دادند؟

```
python -m ruff check app/ai/summarizer.py app/processors/pipeline.py app/ai/persian_lint.py
All checks passed!

python -m pytest -q tests/test_language_repair.py tests/test_ai_phase_y.py \
  tests/test_phase14_quality.py tests/test_ai.py tests/test_pipeline.py \
  tests/test_arabic_residue.py tests/test_arabic_contamination_audit.py \
  tests/test_arabic_contamination_evaluation.py
92 passed, 2 warnings in 10.03s
```

- `PROMPT_VERSION` بروزرسانی شد: `v2-a132c3cc` → `v2-80a81cc4` (hash سیستم Prompt تغییر کرد — طبیعی). دو assertion در `tests/test_ai_phase_y.py` و `tests/test_bulletin_integrity.py` به‌روز شدند (مقدار golden، نه حذف تست).
- هیچ تستی حذف/پرش نشد (R-09 رعایت شد).
- تست مدل واقعی: ۱۰/۱۰ مورد target درست ترجمه شدند (۸ دور اول + ۲ retry به دلیل 503 موقت).

---

## ۷. آیا نسخهٔ اصلاح‌شده واقعاً با مدل واقعی اجرا شد؟

**بله.** با کلید واقعی کاربر (`D:/joud files/middle-east-news-bot/.env`، بدون commit/print مقدار) روی مدل Gemini (fallback به `gemini-3.5-flash-lite` به دلیل 503 موقت) اجرا شد. خروجی‌های واقعی در بخش ۳ ثبت شدند.

---

## ۸. آیا RC-A همچنان در حالت WARN باقی مانده است؟

**بله.** RC-A (source-overlap) در حالت WARN باقی مانده؛ `blocking` در `detect_arabic_residue` و `_repair_field_decision` بدون تغییر. language-repair trigger همچنان فقط بر `blocking=True` است. هشدارها در Pipeline emit می‌شوند اما انتشار دست‌نخورده است.

---

## فایل‌های تغییرکرده (این مأموریت)

- `app/ai/summarizer.py` — Prompt ۱۲.۲ تقویت + analyze_article source_text
- `app/processors/pipeline.py` — source_text + WARN log (مرحله B)
- `app/ai/persian_lint.py` — RC-C + RC-A (مرحله قبل)
- `tests/test_ai_phase_y.py`, `tests/test_bulletin_integrity.py` — بروزرسانی golden hash
- `tests/test_arabic_residue.py`, `tests/test_arabic_contamination_audit.py`, `tests/test_arabic_contamination_evaluation.py` — تست‌های جدید
- `tests/fixtures/arabic_contamination/*` — fixture + evaluation set
- `docs/audits/v2_final_readiness/phase19_arabic_contamination_audit/*` — گزارش‌ها

**هیچ Commit/Push/Migration/DB تغییر/تغییر Pilot 3/Sidecar/Blind/Dataset V2 انجام نشد.**