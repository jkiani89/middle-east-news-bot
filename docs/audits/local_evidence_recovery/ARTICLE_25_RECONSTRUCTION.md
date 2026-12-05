# ARTICLE_25_RECONSTRUCTION — بازسازی ۲۵ خبر DS-A (Observed)

منبع: `.cloud-attachments/9c5ae1cc70a1e6e42ac57faea092dffe42a3365d27dd3a4597f2870c6107ad7e.txt` (production query 300-row). ۲۵ ردیف summarized/rejected با `text_source` full_body/rss_summary. هیچ ترکیب با DS-B…DS-F.

## جدول ۲۵ ردیف (Observed)

| # | id | status | number_status | number_unmatched | lint_hits | glossary_entries | al_tokens_suspect | arabic_char_hits | content_quality | model_name |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 13057 | collected | — | 0 | 0 | 0 | {} | 0 | — | — |
| 2 | 13070 | summarized | clean | 0 | 0 | 0 | {السلام,السلام»} | 0 | full_text | gemini-3.5-flash-lite |
| 3 | 13071 | rejected | mismatch | 1 | 0 | 0 | {الصدیقی} | 0 | full_text | gemini-3.5-flash-lite |
| 4 | 13009 | rejected | mismatch | 1 | 0 | 1 | {الاحمد،,الجزیره،,الاحمد,الاحمد،,الاحمد} | 0 | full_text | gemini-3.1-flash-lite |
| 5 | 13010 | summarized | clean | 0 | 0 | 1 | {} | 0 | full_text | gemini-3.1-flash-lite |
| 6 | 12980 | summarized | mismatch | 1 | 0 | 1 | {الجزیره،} | 0 | full_text | gemini-3.1-flash-lite |
| 7 | 12984 | rejected | mismatch | 2 | 0 | 0 | {} | 0 | full_text | gemini-3.1-flash-lite |
| 8 | 12929 | summarized | clean | 0 | 0 | 0 | {} | 0 | full_text | gemini-3.5-flash-lite |
| 9 | 12834 | rejected | mismatch | 1 | 0 | 0 | {} | 0 | full_text | gemini-3.5-flash-lite |
| 10 | 12746 | summarized | mismatch | 1 | 0 | 0 | {الدین,البطه،} | 0 | full_text | gemini-3.5-flash-lite |
| 11 | 12754 | rejected | mismatch | 1 | 0 | 0 | {البرهان,الدعم,السریع,الجزیره,البرهان،} | 0 | full_text | gemini-3.5-flash-lite |
| 12 | 12695 | summarized | mismatch | 2 | 0 | 1 | {الجزیره} | 0 | full_text | gemini-3.5-flash-lite |
| 13 | 12697 | summarized | mismatch | 1 | 0 | 2 | {} | 0 | full_text | gemini-3.5-flash-lite |
| 14 | 12703 | rejected | mismatch | 1 | 0 | 0 | {الجزیره} | 0 | full_text | gemini-3.5-flash-lite |
| 15 | 12515 | rejected | unverifiable | 1 | 0 | 1 | {الجزیره,الشیخ} | 0 | full_text | gemini-3.5-flash-lite |
| 16 | 12519 | summarized | unverifiable | 2 | 0 | 0 | {} | 0 | full_text | gemini-3.5-flash-lite |
| 17 | 12476 | summarized | clean | 0 | 0 | 0 | {} | 0 | insufficient_content | gemini-3.5-flash-lite |
| 18 | 12333 | rejected | unverifiable | 3 | 0 | 0 | {} | 0 | full_text | gemini-3.1-flash-lite |
| 19 | 12253 | rejected | unverifiable | 2 | 0 | 1 | {} | 0 | full_text | gemini-3.1-flash-lite |
| 20 | 12252 | summarized | clean | 0 | 0 | 1 | {الحویزه,العبودی،} | 0 | full_text | gemini-3.5-flash-lite |
| 21 | 12111 | rejected | clean | 0 | 0 | 0 | {الجزیره} | 0 | insufficient_content | gemini-3.5-flash-lite |
| 22 | 11892 | summarized | unverifiable | 1 | 0 | 2 | {الجزیره،} | 0 | full_text | gemini-3.5-flash-lite |
| 23 | 11894 | summarized | unverifiable | 2 | 0 | 3 | {الجزیره،} | 0 | full_text | gemini-3.5-flash-lite |
| 24 | 11900 | summarized | unverifiable | 1 | 0 | 1 | {المطیری,الحوثی‌ها,الزویری،,البیاری،,الجدید»،} | 0 | full_text | gemini-3.5-flash-lite |
| 25 | 11683 | rejected | unverifiable | 6 | 0 | 1 | {المندب،} | 0 | full_text | gemini-3.5-flash-lite |

## آمار خلاصه (Observed, DS-A)

- number_status: clean 6 (13070, 13010, 12929, 12476, 12252, 12111)، mismatch 9 (13071, 13009, 12980, 12984, 12834, 12746, 12754, 12695, 12697, 12703)، unverifiable 9 (12515, 12519, 12333, 12253, 11892, 11894, 11900, 11683 + 12984? لا) — توجه: 12984 = mismatch. unverifiable: 12515, 12519, 12333, 12253, 11892, 11894, 11900, 11683 = 8.
- mismatch + unverifiable = 17؛ clean = 6؛ collected (13057) = 1 بدون status.
- content_quality: full_text 22، insufficient_content 2 (12476, 12111)، short_summary 0 در این ۲۵.
- model_name: gemini-3.5-flash-lite 17، gemini-3.1-flash-lite 8.
- arabic_char_hits = 0 در هر ۲۵ ردیف (Observed) — توجه: پارسینگ قبلی «arabic_char_hits» را اشتباه گزارش کرده بود؛ مقدار واقعی ۰.

## ۴ Major defect (DS-C) — IDهای شناسایی‌شده

| ID | headline_fa (Observed) | defect |
|---|---|---|
| 12754 | هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله | هدنه شمله (پارافراز) + Arabic residue قوات الدعم السریع / البرهان |
| 12695 | تهدید ایران به هدف قراردادن مباحث حملات، شرط‌گذاری برای بازگشایی تنگه هرمز… | «مباحث حملات» (پارافراز/ترجمه نادرست) |
| 12703 | تحلیلی پیرامون اسناد استراتژیک موسسه راند و تاثیر آن بر تحولات فکری و فرهنگی در خاورمیانه | تیتر پارافراز (Rand) |
| 12515 | بررسی ابعاد روابط آذربیجان و ترکیه … در برنامه جنوب | تیتر پارافراز («جنوب») |

## True Positive numbers (Minor) — ۳ مورد

- 12834: «۶۰ نفر» vs منبع «ده‌ها نفر» (number mismatch).
- 12697: «۱.۴ میلیون» آواره در خیمه vs منبع «ده‌ها هزار چادر» (scale mismatch).
- 12984: «۱۰۴» vs «۱۰۴.۱» (rounding).

## False Positive numbers

- ۳۰ مورد False Positive (Observed از 300-row). نام IDها در این audit بازیابی نشد → UNKNOWN برای لیست دقیق.