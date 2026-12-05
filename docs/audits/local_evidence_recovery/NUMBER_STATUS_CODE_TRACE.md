# NUMBER_STATUS_CODE_TRACE — ردیابی کد number_check.py (Code-derived + Observed)

## کد (Observed در repo)

- فایل: `app/ai/number_check.py`
- `MODEL_BODY_CHAR_LIMIT = 16000` (متن source بریده می‌شود)
- `BLOCKING_CODES = {"not_in_source", "scale_mismatch"}` (فقط این‌ها mismatch حساب می‌شوند)
- `extract_numbers(text)` → `(value, raw, context)` با regex برای ارقام فارسی/عربی/انگلیسی + 단위 (میلیارد/میلیون/هزار/درصد/تومان/ریال/دلار/یورو/پوند).
- تطبیق عددی: هیچ تابع `match_number` در کد وجود ندارد (grep در کل repo تأیید شد). تطبیق با برابری دقیق مقدار پس از scaling انجام می‌شود (`_extract` + عضویت در set). هیچ tolerance عمومی وجود ندارد. (سابقه: نسخه‌های قبلی مستندات ادعا می‌کردند tolerance 1% برای >100 وجود دارد؛ این ادعا در کد تأیید نشد — Phase 4 READ-ONLY.)
- `check_numbers(output_text, source_text)` → status: clean / mismatch / unverifiable / n/a.
  - unverifiable: اگر source truncated یا هیچ عددی در source نباشد.
  - mismatch: اگر عدد output در source نباشد و scale مطابق نباشد.
- `number_check_mode` (config): off/log/flag. پیش‌فرض log → فقط ثبت در ai_payload، بدون block.

## آمار 300-row (Observed, DS-A)

- clean: 230
- mismatch: 33
- unverifiable: 8
- n/a: 29
- مجموع: 300

## ۲۵ ردیف DS-A

- clean: 6 (13070, 13010, 12929, 12476, 12252, 12111)
- mismatch: 10 (13071, 13009, 12980, 12984, 12834, 12746, 12754, 12695, 12697, 12703)
- unverifiable: 8 (12515, 12519, 12333, 12253, 11892, 11894, 11900, 11683)
- collected بدون status: 1 (13057)

## True Positive (۳) — Minor

- 12834: «۶۰» vs «ده‌ها» → mismatch (number not in source).
- 12697: «۱.۴M» vs «ده‌ها هزار چادر» → scale_mismatch.
- 12984: «۱۰۴» vs «۱۰۴.۱» → scale_mismatch (blocking). دلیل: برابری دقیق مقادیر scaled (104000000000 vs 104100000000) برقرار نیست؛ tolerance وجود ندارد. طبقه‌بندی: rounding/truncation (تصمیم سیاستی، T-NUM-05) — پذیرش موردی مستند، بدون تغییر منطق Checker.

## False Positive (۳۰)

- Observed. لیست دقیق IDها بازیابی نشد → UNKNOWN.

## محدودیت‌ها (Code-derived)

- source truncated at 16000 chars → اعداد در انتهای مقاله ممکن است unverifiable شوند.
- `arabic_residue_mode=log` → mismatch فقط ثبت می‌شود، block نمی‌کند.
- `number_check_mode=log` → article منتشر می‌شود حتی با mismatch.

## Label

- کد: CONFIRMED (خوانده شده).
- آمار: CONFIRMED (Observed).
- ۳۰ FP لیست: UNKNOWN.