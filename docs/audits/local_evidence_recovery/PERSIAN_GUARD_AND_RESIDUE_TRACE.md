# PERSIAN_GUARD_AND_RESIDUE_TRACE — ردیابی guard فارسی و residue عربی (Code-derived + Observed)

## کد (Observed در repo)

### `app/ai/persian_text.py`
- `normalize_pair(headline, summary)` → نرمال‌سازی orthography Arabic→Persian (ي→ی، ك→ک، ة→ه، ۀ→ه) + field_decision مستقل (Phase 3 C-1).
- `field_decision` → هر فیلد جداگانه تصمیم گرفته می‌شود (headline نمی‌تواند Arabic summary را عبور دهد).
- `looks_arabic(text)` → تشخیص متن عربی.
- `normalize_structured_field/list` → event_title, countries, actors, location.

### `app/ai/persian_lint.py`
- `SUSPECT_WORDS`, `ARABIC_ALLOWED_TOKENS`, `PERSIAN_AL_WORDS`, `ARABIC_FUNCTION_WORDS`.
- `detect_arabic_residue(headline, summary, source_text)` → score, signals (al_tokens, markers, parenthetical_gloss, source_overlap_tokens/phrases), blocking.
- `foreign_script_tokens`, `ARABIC_LEAK_PHRASES`.
- `normalize_letters`.

### `app/ai/summarizer.py`
- `EDITORIAL_SYSTEM_PROMPT` rule 12/12.1/12.2 (Persian letters, no Arabic residue).
- `_normalize_model_payload` → normalize_pair before guard.
- `_normalize_structured_names` → Phase Y-8 letter rewrite.
- `analyze_article` → detect_arabic_residue → if blocking → language_repair (bounded, 1 attempt) → `_repair_field_decision` (accept only if measurably better; checks: empty, still_arabic, ungrounded_number, truncated, negation_lost, expanded).
- `arabic_residue_mode` (config): off/log/warn/block. پیش‌فرض log.

## آمار Observed (DS-A)

- arabic_char_hits = 0 در هر ۲۵ ردیف (Observed) — پارسینگ قبلی اشتباه.
- al_tokens_suspect (AL tokens) = 138/271 suspect tokens در 300-row (Observed از artifacts) — توجه: این آمار از artifacts است، نه DB.
- مدل‌ها: gemini-3.5-flash-lite (221)، gemini-3.1-flash-lite (50) در 300-row.

## config (Observed)

- `arabic_residue_mode = "log"` (پیش‌فرض) — فقط ثبت، block نمی‌کند.
- `number_check_mode = "log"` (پیش‌فرض).
- `fact_status_enabled = False` (پیش‌فرض).

## محدودیت‌های recovery

- M1–M5 امتیازهای اصلی در هیچ فایل محلی یافت نشد → UNKNOWN.
- DB Production غیرقابل دسترس → آمار 138/271 از artifacts است، نه DB مستقیم.

## Label

- کد: CONFIRMED.
- آمار: LIKELY (از artifacts، نه DB مستقیم).