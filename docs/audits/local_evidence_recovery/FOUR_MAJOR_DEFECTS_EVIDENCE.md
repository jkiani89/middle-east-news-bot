# FOUR_MAJOR_DEFECTS_EVIDENCE — شواهد ۴ Major defect (DS-A + DS-C)

## 12754 — «هدنه شمله» + Arabic residue قوات الدعم السریع / البرهان

- Observed headline_fa: «هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله»
- Observed number_status: mismatch، number_unmatched=1
- Observed al_tokens_suspect: {البرهان,الدعم,السریع,الجزیره,البرهان،}
- Observed arabic_char_hits: 0 (پارسینگ قبلی اشتباه)
- Observed model_name: gemini-3.5-flash-lite
- Observed content_quality: full_text
- Defect: پارافراز «هدنه شمله» (هدنه شمیله؟) + Arabic residue در output.
- Evidence source: DS-A row 12754 + DS-C (de1f444) بلوک «البرهان يتوعد مساندي الدعم السريع…».
- Root cause hypothesis (LIKELY): number_check mismatch + arabic_residue detection در mode=log (فقط ثبت، بدون block) → مقاله منتشر شد.
- Label: CONFIRMED (شواهد مستقیم در attachment).

## 12695 — «مباحث حملات» (ترجمه نادرست)

- Observed headline_fa: «تهدید ایران به هدف قراردادن مباحث حملات، شرط‌گذاری برای بازگشایی تنگه هرمز و تحولات امنیتی منطقه»
- Observed number_status: mismatch، number_unmatched=2
- Observed al_tokens_suspect: {الجزیره}
- Observed model_name: gemini-3.5-flash-lite
- Defect: «مباحث حملات» به‌جای «مقرهای حمله»/«منابع حملات» (ترجمه نادرست source).
- Evidence source: DS-A row 12695 + DS-C بلوک «إيران مباشر.. طهران تتوعد باستهداف مصادر الهجمات…».
- Label: CONFIRMED.

## 12703 — تیتر پارافراز (Rand)

- Observed headline_fa: «تحلیلی پیرامون اسناد استراتژیک موسسه راند و تاثیر آن بر تحولات فکری و فرهنگی در خاورمیانه»
- Observed number_status: mismatch، number_unmatched=1
- Observed al_tokens_suspect: {الجزیره}
- Observed model_name: gemini-3.5-flash-lite
- Defect: تیتر پارافراز/تجمیعی که با source («الإسلام الحضاري ينتصر في أصعب معاركه مع الغرب») مطابقت ندارد.
- Evidence source: DS-A row 12703 + DS-C بلوک «الإسلام الحضاري ينتصر في أصعب معاركه مع الغرب».
- Label: CONFIRMED.

## 12515 — تیتر پارافراز («جنوب»)

- Observed headline_fa: «بررسی ابعاد روابط آذربیجان و ترکیه و چالش‌های منطقه‌ای پیرامون موضوع حجاب و مناسبات با اسرائیل در برنامه جنوب»
- Observed number_status: unverifiable، number_unmatched=1
- Observed al_tokens_suspect: {الجزیره,الشیخ}
- Observed model_name: gemini-3.5-flash-lite
- Observed content_quality: full_text
- Defect: تیتر پارافراز با ارجاع به «برنامه جنوب» (برنامه تلویزیونی) به‌جای تیتر خبر.
- Evidence source: DS-A row 12515. DS-C مستقیماً بلوکی برای 12515 ندارد → شواهد کمتر.
- Label: CONFIRMED (DS-A) / LIKELY (علت دقیق).

## ۳ True Positive numbers (Minor)

- 12834: «۶۰ نفر» vs منبع «ده‌ها نفر».
- 12697: «۱.۴ میلیون» آواره vs «ده‌ها هزار چادر».
- 12984: «۱۰۴» vs «۱۰۴.۱».

## ۳۰ False Positive numbers

- Observed در 300-row. لیست دقیق IDها در این audit بازیابی نشد → UNKNOWN.