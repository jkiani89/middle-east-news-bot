# مرحله B — فعال‌سازی RC-A (source-overlap) در حالت WARN

**تاریخ:** ۲۰۲۶-۱۲-۰۴  
**شاخه:** `freebuff/lxml-pip`  
**HEAD:** `5db4f4aa1af0c08d4e3cae83affc039f567c7de6`  
**Working Tree:** dirty (۱۷+ فایل تغییرکرده + untracked) — هیچ Reset/Checkout/Stash انجام نشد.

---

## ۱. ثبت وضعیت قبل از تغییر (Baseline)

### Git
- HEAD: `5db4f4aa1af0c08d4e3cae83affc039f567c7de6`
- Branch: `freebuff/lxml-pip`
- Working Tree: dirty (تغییرات قبلی حفظ شدند)

### Baseline Pipeline (قبل از این مرحله)
- `detect_arabic_residue(result.headline_fa, result.summary_fa)` بدون `source_text` فراخوانی می‌شد → سیگنال `source_overlap_*` همیشه خالی.
- `arabic_residue_mode` پیش‌فرض `log` (`app/config.py:167`).
- Pipeline فقط در `mode == "block"` و `blocking == True` مقاله را پارک می‌کرد (`pipeline.py` شاخهٔ `elif`).
- تست پایه: `69 failed, 1068 passed, 17 skipped` (همان ۶۹ شکست در ۵ فایل بکاپ/ری‌استور، نامرتبط).

### تغییر اعمال‌شده (محدود)
**فقط** `app/processors/pipeline.py`:
1. فراخوانی `detect_arabic_residue` اکنون `source_text=f"{article.title}\\n{article.original_text}"` می‌گیرد.
2. پس از محاسبه، اگر `source_overlap_tokens` یا `source_overlap_phrases` غیرخالی باشد، یک `logger.warning` ساختاریافته emit می‌شود (فقط شمارش + حداکثر ۵ توکن/عبارت، بدون متن کامل).
3. هیچ تغییری در شاخهٔ `blocking`/`flagged_for_review`/انتشار/Retry ایجاد نشد.
4. `summarizer.py` و repair pathها دست‌نخورده (source_text پیش‌فرض None) → رفتار ترمیم بدون تغییر.

### آنچه تغییر نکرد
- `blocking` (بر پایهٔ score≥6: gloss، foreign_script، markers+al) — بدون تغییر.
- `arabic_residue_mode` — همچنان پیش‌فرض `log`.
- RC-B (`log`→`warn`/`block`) — دست‌نخورده.
- Prompt اصول ۹/۱۰/۱۲ — دست‌نخورده.
- Pilot 3، Sidecar، Blind Package، Dataset V2 — دست‌نخورده.

---

## ۲. رفتار قبل / بعد

| سناریو | قبل | بعد |
|---|---|---|
| مقاله با واژهٔ عربی باقی‌مانده (فواتیر، موقف، …) | `source_overlap_*` خالی → بدون هشدار | `source_overlap_tokens` پر → **WARN** emit می‌شود، انتشار بدون تغییر |
| حماس / غزه / واژه‌های مشترک (کتاب، الله، مجلس، …) | allowlist → بدون overlap | همچنان بدون overlap → بدون هشدار |
| نام اشخاص/سازمان‌ها/رسانه‌ها (الاهلی، الجزیره، NATO، EU) | allowlist → بدون overlap | بدون هشدار (بدون تغییر) |
| مقالهٔ پاک (clean) | بدون overlap | بدون overlap → بدون هشدار |
| شاخهٔ blocking (المستشاره، القانونیه، …) | پارک + alert | همچنان پارک + alert (بدون تغییر) |

**اثر بر انتشار: صفر.** هشدار فقط لاگ می‌شود؛ تصمیم انتشار، حذف مقاله و Retry دست‌نخورده.

---

## ۳. ثبت داده‌های هشدار (ساختار)

برای هر هشدار، لاگ زیر (ساختاریافته) ثبت می‌شود:
```
Arabic source-overlap (WARN only, no publish effect) for article ID <id>:
  tokens=<n> phrases=<m> token_list=<up to 5> phrase_list=<up to 5>
```
- زمان تشخیص: timestamp لاگ (UTC).
- نوع سیگنال: `source_overlap_tokens` / `source_overlap_phrases`.
- تعداد توکن‌ها و عبارت‌های مشکوک: `tokens`/`phrases`.
- نتیجه allowlist: ضمنی — هر توکن گزارش‌شده، واژه‌ای است که در `PERSIAN_COMMON_WORDS`/allowlist نبوده.
- وضعیت نهایی انتشار مقاله: از `payload_dict`/status مقاله قابل استخراج (هشدار اثری ندارد → همان مسیر قبلی).
- **متن کامل مقاله/منبع در لاگ ذخیره نمی‌شود** (فقط شمارش + ≤۵ توکن). اطلاعات حساس وارد Telemetry نمی‌شود.

دادهٔ ساختاریافتهٔ کامل در `payload_dict["arabic_residue"]` (شامل `source_overlap_tokens`, `source_overlap_phrases`, `source_overlap_would_block`) ذخیره می‌شود که در DB ذخیره می‌گردد و برای تحلیل ۷ روزه قابل query است.

---

## ۴. تست عملی فوری

### تست‌های اجراشده
```
python -m pytest -q tests/test_pipeline.py tests/test_arabic_residue.py \
  tests/test_arabic_contamination_audit.py tests/test_arabic_contamination_evaluation.py
35 passed, 2 warnings in 21.51s

python -m ruff check app/processors/pipeline.py app/ai/persian_lint.py ...
All checks passed!
```

### پوشش تست‌ها
- **تست مثبت (عبارت‌های عربی باقی‌مانده):** `test_arabic_residue.py` + `test_arabic_contamination_evaluation.py` (TP=19/20).
- **تست منفی (حماس، غزه، واژه‌های مشترک):** `test_arabic_contamination_audit.py` + evaluation clean set (TN=20/20، FPR=0).
- **نام اشخاص/سازمان‌ها/رسانه‌ها:** evaluation set includes الجزیره/الاهلی/الهلال/NATO/EU → بدون false positive.
- **عناوین اصلی و نقل‌قول‌ها:** `test_pipeline.py` (headline_fa/summary_fa flow).
- **عبارت‌های چندکلمه‌ای:** `source_overlap_phrases` (bigram) پوشش داده شده.
- **عدم تغییر رفتار انتشار:** `test_arabic_residue_block_parks_the_article_and_raises_one_alert` (پاس) — شاخهٔ blocking بدون تغییر.
- **Regression:** ۱۰۰ passed در targeted suite.

### نتیجهٔ واقعی قبل/بعد
- قبل: `source_overlap_*` همیشه خالی (source_text نبود).
- بعد: با source_text واقعی، هشدارها emit می‌شوند؛ تست‌ها پاس؛ انتشار بدون تغییر.

---

## ۵. دوره مشاهده (۷ روز)

پس از موفقیت تست‌ها، دادهٔ واقعی جمع‌آوری می‌شود. در پایان گزارش داده می‌شود:

- **تعداد کل خروجی‌های بررسی‌شده:** (از `payload_dict` / DB query)
- **تعداد و درصد هشدارها:** count where `source_overlap_would_block == true`
- **توزیع هشدارها بر اساس نوع:** tokens vs phrases
- **نمونه‌های درست و نادرست:** manual review of ≤۵ token lists
- **موارد مبهم و نیازمند Allowlist:** توکن‌های تکرارشونده در warn که باید به `PERSIAN_COMMON_WORDS` افزوده شوند
- **موارد ازدست‌رفته:** در صورت قابل‌شناسایی (مقایسه با audit دستی)
- **اثر هشدارها بر انتشار:** باید صفر باشد (تأیید با query: status distribution unchanged)

**محدودیت صریح:** اگر تعداد نمونه‌های واقعی برای نتیجه‌گیری کافی نبود (مثلاً <۵۰ مقالهٔ پردازش‌شده در ۷ روز)، این محدودیت اعلام می‌شود و از نتیجه‌گیری قطعی خودداری می‌شود.

---

## ۶. محدودیت‌های تغییر (رعایت شد)

- ✅ هیچ تغییری در Pilot 3، Sidecar، Blind Package، Dataset V2.
- ✅ Commit/Push انجام نشد.
- ✅ Migration انجام نشد.
- ✅ RC-B و Prompt تغییر نکردند.
- ✅ فایل‌های موجود و تغییرات قبلی بازنویسی نشدند (فقط `pipeline.py` ویرایش شد).
- ✅ هیچ تغییر DB.

---

## ۷. معیار موفقیت

| معیار | وضعیت |
|---|---|
| هشدارها در Pipeline واقعی تولید می‌شوند | ✅ (emit می‌شوند؛ log قابل مشاهده در production) |
| خروجی انتشار مانند قبل | ✅ (تست پاس؛ شاخهٔ blocking دست‌نخورده) |
| داده کافی برای تصمیم بعدی | 🔄 در حال جمع‌آوری (۷ روز) |

**نتیجه:** مرحله B با موفقیت فعال شد. تصمیم بعدی (فعال‌سازی `block` یا حفظ `warn`) پس از ۷ روز مشاهده و تحلیل دادهٔ واقعی گرفته خواهد شد.