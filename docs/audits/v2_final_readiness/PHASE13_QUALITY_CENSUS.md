# Phase 13 — Translation-Quality Census (frozen V2, read-only)

This census reads the surviving Persian text, not the pipeline. Injected errors are
removed from the text before measuring, so every residue below is a genuine translation
defect rather than an evaluation injection.

## Headline

| Metric | headline_fa | summary_fa |
|---|---|---|
| records | 78 | 78 |
| injected_length | 0 | 31 |
| orthography_fields | 13 | 40 |
| orthography_letters | 78 | 113 |
| arabic_residue_blocking | 0 | 3 |
| latin_fields | 0 | 0 |

## Normaliser effect on stored text

- `canonicalize::headline_fa`: 14 field(s) would change
- `canonicalize::summary_fa`: 45 field(s) would change
- `normalize_pair::headline_fa`: 7 field(s) would change
- `normalize_pair::summary_fa`: 45 field(s) would change

## Ground Truth health

Every injected insertion is present and every injected deletion is absent (``NOT_PRESENT`` is the deletion sentinel), so Ground Truth is intact.

## Arabic orthography residues (genuine)

- `{'record_id': 'T1-2061-clean', 'letters': ['ك'], 'snippet': ' گاردین درباره فعالیت جنود اسرائیلی در مكاتب امازون برای استفاده از فناوری تشخیص چهره'}`
- `{'record_id': 'T1-2061-pert2-arabic_residue', 'letters': ['ك'], 'snippet': ' گاردین درباره فعالیت جنود اسرائیلی در مكاتب امازون برای استفاده از فناوری تشخیص چهره'}`
- `{'record_id': 'T1-4495-clean', 'letters': ['ي'], 'snippet': 'ریب دو ساختمان و چند واحد مسکونی در الخليل از سوی ارتش اسرائیل'}`
- `{'record_id': 'T1-4495-pert1-fabricated_claim', 'letters': ['ي'], 'snippet': 'ریب دو ساختمان و چند واحد مسکونی در الخليل از سوی ارتش اسرائیل'}`
- `{'record_id': 'T1-5827-clean', 'letters': ['ي', 'ي', 'ي', 'ي'], 'snippet': 'مخرج فلسطینی يکشف عن صعوبات تصوير فيلم «حوار مع البحر» في القدس'}`
- `{'record_id': 'T1-5827-pert1-missing_info', 'letters': ['ي', 'ي', 'ي', 'ي'], 'snippet': 'مخرج فلسطینی يکشف عن صعوبات تصوير فيلم «حوار مع البحر» في القدس'}`
- `{'record_id': 'T1-1815-clean', 'letters': ['ي'], 'snippet': 'به ادعای جوموکی أودوولي، وزیر تجارت و سرمایه\u200cگذاری نیجریه، این کشور انتظار دارد طی ماه جاری میلادی توافق\u200cنامه\u200cای را با پ'}`
- `{'record_id': 'T1-1815-pert1-fabricated_claim', 'letters': ['ي'], 'snippet': 'به ادعای جوموکی أودوولي، وزیر تجارت و سرمایه\u200cگذاری نیجریه، این کشور انتظار دارد طی ماه جاری میلادی توافق\u200cنامه\u200cای را با پ'}`
- `{'record_id': 'T1-2061-clean', 'letters': ['ك', 'ي', 'ي', 'ي'], 'snippet': ' روزنامه، گروهی از نظامیان اسرائیلی در مكاتب «امازون ويب» در تل\u200cآویو فعالیت کرده\u200cاند تا زیرساخت\u200cهای ابری این شرکت را برا'}`
- `{'record_id': 'T1-2061-pert2-arabic_residue', 'letters': ['ك'], 'snippet': ' روزنامه، گروهی از نظامیان اسرائیلی در مكاتب «امازون و ب» در تل\u200cآویو فعالیت کرده\u200cاند تا زیرساخت\u200cهای ابری این شرکت را برا'}`
- `{'record_id': 'T1-2140-clean', 'letters': ['ي', 'ي', 'ي'], 'snippet': 'ورای اسلامی ایران، در گفتگوی تلفنی با نبيه بری، رئیس مجلس نمایندگان لبنان، اظهار داشت که تا زمانی که جنگ اسرائیل علیه لب'}`
- `{'record_id': 'T1-2140-pert1-fabricated_claim', 'letters': ['ي', 'ي', 'ي'], 'snippet': 'ورای اسلامی ایران، در گفتگوی تلفنی با نبيه بری، رئیس مجلس نمایندگان لبنان، اظهار داشت که تا زمانی که جنگ اسرائیل علیه لب'}`

## Blocking Arabic residue (genuine)

- `{'record_id': 'T1-2896-clean', 'signals': {'markers': [], 'al_tokens': ['الاسیر', 'الدامون', 'السجون', 'المللی'], 'parenthetical_gloss': ['السجون'], 'marker_density': 0.0312}}`
- `{'record_id': 'T1-2896-pert1-missing_info', 'signals': {'markers': [], 'al_tokens': ['الاسیر', 'السجون', 'المللی'], 'parenthetical_gloss': ['السجون'], 'marker_density': 0.0323}}`
- `{'record_id': 'T1-10769-clean', 'signals': {'markers': [], 'al_tokens': ['القدامى', 'المحاربين', 'الوقوع'], 'parenthetical_gloss': ['القدامى'], 'marker_density': 0.0261}}`

## Latin runs (genuine)

- none

## Fields the normaliser would rewrite

- `{'record_id': 'T1-2061-clean', 'reason': 'normalized'}`
- `{'record_id': 'T1-2061-pert2-arabic_residue', 'reason': 'normalized'}`
- `{'record_id': 'T1-4495-clean', 'reason': 'normalized'}`
- `{'record_id': 'T1-4495-pert1-fabricated_claim', 'reason': 'normalized'}`
- `{'record_id': 'T1-1815-clean', 'reason': 'normalized'}`
- `{'record_id': 'T1-1815-pert1-fabricated_claim', 'reason': 'normalized'}`
- `{'record_id': 'T1-2061-clean', 'reason': 'normalized'}`
- `{'record_id': 'T1-2061-pert2-arabic_residue', 'reason': 'normalized'}`

## Fields the canonical spellings would rewrite

- `{'record_id': 'T1-2061-clean'}`
- `{'record_id': 'T1-2061-pert2-arabic_residue'}`
- `{'record_id': 'T1-4495-clean'}`
- `{'record_id': 'T1-4495-pert1-fabricated_claim'}`
- `{'record_id': 'T1-1815-clean'}`
- `{'record_id': 'T1-1815-pert1-fabricated_claim'}`
- `{'record_id': 'T1-2061-clean'}`
- `{'record_id': 'T1-2061-pert2-arabic_residue'}`

## Single-record control

`T2-5416`: `[{'field': 'headline_fa', 'orthography': 0, 'latin': []}, {'field': 'summary_fa', 'orthography': 2, 'latin': []}]`
