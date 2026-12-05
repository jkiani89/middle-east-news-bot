# RECOVERY_LIMITATIONS — محدودیت‌های بازیابی (Observed)

## غیرقابل بازیابی (UNKNOWN)

1. **DB Production**: `.env` محلی باز نشد؛ DATABASE_URL فقط GitHub Secret → اتصال DB در دسترس نیست. آمار 138/271 از artifacts است، نه DB مستقیم.
2. **M1–M5 امتیازهای اصلی**: در هیچ فایل محلی (docs/tests/scripts/attachments) یافت نشد → غیرقابل بازیابی (نه ساختگی).
3. **۳۰ False Positive numbers**: لیست دقیق IDها در این audit بازیابی نشد.
4. **۵ پیام Telegram شاهد فعالیت انتشار**: Observed از artifacts؛ نام IDها بازیابی نشد.
5. **Deferred to daily report**: دستهٔ مستقل؛ IDها بازیابی نشد.
6. **12515**: شواهد بیشتری در artifacts نداشت → UNKNOWN مگر جستجوی بیشتر.

## شکست‌های تست از قبل

- ۶۹ شکست تست (۵ فایل backup/restore) مستقل و خارج از scope این audit.

## محدودیت‌های خواندن

- `summarizer.py` بزرگتر از limit خواندن یک‌باره → خواندن هدفمند (tail + بخش language repair) انجام شد.
- Attachments بزرگ (301 خط) → grep هدفمند.

## محدودیت‌های ابزار

- هیچ تغییر در کد/DB/config/commit/push انجام نشد (READ-ONLY).
- هیچ فراخوانی API پولی (Gemini/Telegram/RSS) انجام نشد.
- هیچ نصب پکیج انجام نشد.

## Label

- همه موارد بالا: CONFIRMED (محدودیت‌ها) / UNKNOWN (داده‌های بازیابی‌نشده).