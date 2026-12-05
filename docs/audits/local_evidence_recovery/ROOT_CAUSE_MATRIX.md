# ROOT_CAUSE_MATRIX — ماتریس علل ریشه (Code-derived + Observed)

## ۴ Major defect

| ID | defect | root cause (Code-derived) | evidence (Observed) | label |
|---|---|---|---|---|
| 12754 | هدنه شمله + Arabic residue | arabic_residue_mode=log → فقط ثبت، block نمی‌کند؛ language_repair ممکن است fail شود | number_status=mismatch, al_tokens suspect | CONFIRMED (شواهد) / LIKELY (علت) |
| 12695 | مباحث حملات | ترجمه نادرست source→Persian؛ number_check mismatch (2 unmatched) | DS-A + DS-C | CONFIRMED |
| 12703 | تیتر پارافراز Rand | model paraphrase؛ guard only Arabic residue، نه semantic fidelity | DS-A + DS-C | CONFIRMED (شواهد) / LIKELY (علت) |
| 12515 | تیتر پارافراز جنوب | model paraphrase؛ unverifiable number | DS-A | CONFIRMED (شواهد) / LIKELY (علت) |

## ۳ True Positive numbers (Minor)

| ID | issue | root cause | label |
|---|---|---|---|
| 12834 | ۶۰ vs ده‌ها | number not in source | CONFIRMED |
| 12697 | ۱.۴M vs ده‌ها هزار چادر | scale mismatch | CONFIRMED |
| 12984 | ۱۰۴ vs ۱۰۴.۱ | rounding/truncation (tolerance 1% باید match شود) | LIKELY |

## Systemic causes (Code-derived)

1. `number_check_mode=log` → mismatch منتشر می‌شود (نه block).
2. `arabic_residue_mode=log` → Arabic residue منتشر می‌شود (نه block).
3. `fact_status_enabled=False` → fact coverage غیرفعال.
4. source truncated at 16000 chars → unverifiable numbers.
5. language_repair فقط ۱ attempt و gating سختگیرانه (negation_lost, expanded) → repair ممکن است reject شود.

## Deferred to daily report (دستهٔ مستقل، نه خطا)

- events deferred به daily report. Observed از artifacts. نام IDها بازیابی نشد → UNKNOWN.

## Telegraph

- خارج از معیار اجرای دستی. ۵ پیام Telegram شاهد فعالیت انتشار (Observed از artifacts).

## M1–M5

- امتیازهای اصلی در هیچ فایل محلی یافت نشد → UNKNOWN (غیرقابل بازیابی، نه ساختگی).