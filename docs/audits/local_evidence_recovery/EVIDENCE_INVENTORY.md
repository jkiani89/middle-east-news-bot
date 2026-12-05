# EVIDENCE_INVENTORY — بازیابی شواهد محلی (READ-ONLY)

تاریخ audit: 2026-12-05 (local). هیچ تغییری در کد/DB/config/commit انجام نشده.

## 1. Baseline گیت (Observed)

- Branch: `freebuff/lxml-pip`
- HEAD: `5db4f4aa1af0c08d4e3cae83affc039f567c7de6`
- Working tree: dirty (۱۸ tracked modified + متعدد untracked)، بدون staged change.
- ابزارها: Freebuff Desktop روشن، shell فعال، DB Production غیرقابل دسترس (DATABASE_URL فقط GitHub Secret، `.env` محلی باز نشد).

## 2. منابع شواهد (Observed)

### 2.1 Attachments محلی (`.cloud-attachments/`)

| فایل | محتوا |
|---|---|
| `9c5ae1cc...txt` | production query 300-row (۲۵ خبر + ۴ Major defect) |
| `de1f444...txt` | ۸ بلوک خطای ترجمه (DS-C) |
| `082ae5a5...txt` | Blind Review v2 (DS-B) |
| `56fc35f6...txt` | sources (Al Jazeera Arabic) |
| `b722fdf1...txt` | JSON eval NIM-AR-FA-2026-01 (Phase 3) |

### 2.2 Artifacts (خوانده‌شده)

- `01a22bba` — Phase 0
- `01a22c8d` — Phase 1
- `01a22c9c` — Phase 2 RCA
- `01a23c74` — Phase 19 3f-A
- `01a24332` — Phase 19 Live Validation

### 2.3 فایل‌های کد خوانده‌شده (Code-derived)

- `app/ai/number_check.py` (کامل)
- `app/ai/persian_text.py` (کامل)
- `app/ai/persian_lint.py` (کامل)
- `app/ai/summarizer.py` (کامل، ~۹۰۷ خط)
- `app/editorial/glossary.py` (کامل)
- `app/config.py` (بخش‌های مرتبط: `number_check_mode`, `arabic_residue_mode`, `fact_status_enabled`)
- `tests/test_number_check.py`, `tests/test_persian_text.py`, `tests/test_arabic_residue.py`, `tests/test_glossary.py` (بررسی شد)

### 2.4 جستجوهای انجام‌شده

- `M1|M2|M3|M4|M5` در کل repo (docs/tests/scripts/attachments): یافت نشد → غیرقابل بازیابی.
- `number_status`, `number_unmatched`, `lint_hits`, `glossary_entries`, `content_quality`, `al_tokens_suspect`, `arabic_char_hits` در attachments: یافت شد (۲۵ ردیف).

## 3. Datasets (جدا نگه داشته شدند — ترکیب نشدند)

| DS | منبع | توضیح |
|---|---|---|
| DS-A | 300-row production query (`9c5ae...txt`) | ۲۵ خبر + ۴ Major defect + آمار number_check |
| DS-B | Blind Review v2 (`082ae...txt`) | بررسی کور |
| DS-C | ۸ بلوک خطای ترجمه (`de1f444...txt`) | Major defects |
| DS-D | Phase 19 Live Validation artifact | اعتبارسنجی زنده |
| DS-E | Phase 19 3f-A artifact | fact coverage |
| DS-F | JSON eval NIM-AR-FA-2026-01 (`b722...txt`) | Phase 3 eval |

## 4. برچسب‌های اطمینان

- CONFIRMED: شواهد مستقیم در کد/attachment/artifact.
- LIKELY: استنباط منطقی از شواهد موجود.
- UNKNOWN: غیرقابل بازیابی از شواهد موجود (نامشخص، نه ساختگی).

## 5. محدودیت‌های بازیابی (خلاصه — جزئیات در RECOVERY_LIMITATIONS.md)

- DB Production غیرقابل دسترس → M1–M5 امتیازهای اصلی یافت نشد.
- ۶۹ شکست تست از قبل (۵ فایل backup/restore) مستقل و خارج از scope.
- `summarizer.py` بزرگتر از limit خواندن یک‌باره → خواندن هدفمند انجام شد.