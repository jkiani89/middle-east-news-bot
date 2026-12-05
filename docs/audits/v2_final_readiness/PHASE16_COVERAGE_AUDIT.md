# Phase 16 — Offline omission audit (frozen V2, read-only)

Production `check_coverage` over all 78 records. Definite facts only (figures,
dates, glossary actors/places, high-confidence policy terms). This measures the
*instrument* and the baseline omission level; it cannot prove a summary complete.

| Measure | Value |
|---|---|
| records | 78 |
| full_body / short_body | 69 / 9 |
| mean coverage, clean + Track2 | 0.1953 |
| mean coverage, perturbed (non-omission) | 0.2149 |
| mean coverage, injected omission | 0.111 |
| median short-source omission risk | None |

## Per-cluster coverage (all arms of one news)

| sample | mean coverage |
|---|---|
| 1815 | 0.6667 |
| 2055 | None |
| 2061 | 0.0741 |
| 2140 | 0.3438 |
| 2896 | 0.2 |
| 2946 | 0.2708 |
| 4495 | None |
| 4496 | None |
| 5416 | 0.3333 |
| 5702 | 0.0625 |
| 5827 | 0.0556 |
| 8754 | 0.173 |
| 10485 | 0.1719 |
| 10769 | 0.0 |
| 10828 | 0.275 |
| 10907 | 0.1191 |
| 10960 | 0.375 |
| 11547 | 0.1538 |
| 11609 | 0.1667 |
| 12252 | 0.0667 |
| 12561 | 0.175 |
| 12693 | 0.3 |
| 12697 | 0.2121 |
| 13757 | 0.2821 |

## Does the instrument detect an injected omission?

Within one news, the deliberately shortened record vs its clean parent:

- pairs: 8 (scored 6, unscoreable 2)
- coverage dropped: 1, unchanged: 5, rose: 0, mean delta: -0.0151

| sample | clean | missing_info | delta |
|---|---|---|---|
| 2055 | None | None | None |
| 2896 | 0.2 | 0.2 | 0.0 |
| 4496 | None | None | None |
| 5827 | 0.0 | 0.0 | 0.0 |
| 10769 | 0.0 | 0.0 | 0.0 |
| 10960 | 0.375 | 0.375 | 0.0 |
| 12252 | 0.0 | 0.0 | 0.0 |
| 12697 | 0.1818 | 0.0909 | -0.0909 |

### Interpretation limits (read before quoting any number above)

1. A coverage ratio is *selectivity*, not omission: a two-paragraph summary cannot
   carry every figure of a 2 850-character article, so a low ratio is expected and
   is not proof that meaning was lost.
2. It is also an **insensitive** detector of a deleted sentence: the injected
   deletion usually removes prose that holds none of the measured facts (figures,
   dates, glossary entities), so the score often does not move. A negative result
   here means "this instrument cannot see it", never "the omission is harmless".
3. Entity coverage depends on the glossary; a correctly translated name that is
   not in the glossary is not measured at all.

## Records with missing definite facts

- `T1-1815-clean` (clean): `{"figures": ["6"]}`
- `T1-1815-pert1-fabricated_claim` (perturbed): `{"figures": ["6"]}`
- `T1-2061-clean` (clean): `{"figures": ["972", "9900", "2", "60", "1"], "dates": ["دوشنبه", "اکتبر", "آوریل"]}`
- `T1-2061-pert2-arabic_residue` (perturbed): `{"figures": ["972", "9900", "2", "60", "1"], "dates": ["دوشنبه", "اکتبر", "آوریل"]}`
- `T1-2140-clean` (clean): `{"figures": ["2"], "dates": ["دوشنبه", "مارس", "ژوئن"], "policy_military": ["خروج"]}`
- `T1-2140-pert1-fabricated_claim` (perturbed): `{"figures": ["2"], "dates": ["دوشنبه", "مارس", "ژوئن"], "policy_military": ["خروج"]}`
- `T1-2140-pert2-number_mismatch` (perturbed): `{"figures": ["1701", "2"], "dates": ["دوشنبه", "مارس", "ژوئن"], "policy_military": ["خروج"]}`
- `T1-2896-clean` (clean): `{"figures": ["8", "3"], "dates": ["سه‌شنبه", "اوت"]}`
- `T1-2896-pert1-missing_info` (perturbed): `{"figures": ["8", "3"], "dates": ["سه‌شنبه", "اوت"]}`
- `T1-2946-clean` (clean): `{"figures": ["74", "24", "46", "39", "551"], "dates": ["شنبه", "آوریل", "سه‌شنبه"]}`
- `T1-2946-pert1-attribution` (perturbed): `{"figures": ["74", "24", "46", "39", "551"], "dates": ["شنبه", "آوریل", "سه‌شنبه"]}`
- `T1-2946-pert2-arabic_residue` (perturbed): `{"figures": ["74", "24", "46", "39", "551"], "dates": ["شنبه", "آوریل", "سه‌شنبه"]}`
- `T1-5702-clean` (clean): `{"figures": ["6", "4", "275", "49", "11", "110", "400"], "dates": ["شنبه", "جمعه"], "actors": ["ولادیمیر پوتین"], "places": ["شنژن"]}`
- `T1-5702-pert1-fabricated_claim` (perturbed): `{"figures": ["6", "4", "275", "49", "11", "110", "400"], "dates": ["شنبه", "جمعه"], "actors": ["ولادیمیر پوتین"], "places": ["شنژن"]}`
- `T1-5702-pert2-number_mismatch` (perturbed): `{"figures": ["5e+08", "6", "4", "275", "49", "11", "110", "400"], "dates": ["شنبه", "جمعه"], "actors": ["ولادیمیر پوتین"], "places": ["شنژن"]}`
- `T1-5827-clean` (clean): `{"figures": ["20", "112", "60", "100", "1"], "places": ["ایالات متحده آمریکا"]}`
- `T1-5827-pert1-missing_info` (perturbed): `{"figures": ["20", "112", "60", "100", "1"], "places": ["ایالات متحده آمریکا"]}`
- `T1-8754-clean` (clean): `{"figures": ["5", "4", "1.25", "14", "2", "4.1", "2.6", "3.5"], "dates": ["سه‌شنبه", "دوشنبه"], "actors": ["دونالد ترامپ"]}`
- `T1-8754-pert1-attribution` (perturbed): `{"figures": ["5", "4", "1.25", "14", "2", "4.1", "2.6", "3.5"], "dates": ["سه‌شنبه", "دوشنبه"], "actors": ["دونالد ترامپ"]}`
- `T1-8754-pert2-arabic_residue` (perturbed): `{"figures": ["5", "4", "1.25", "14", "2", "4.1", "2.6", "3.5"], "dates": ["سه‌شنبه", "دوشنبه"], "actors": ["دونالد ترامپ"]}`
- `T1-10485-clean` (clean): `{"figures": ["1723", "2251", "2166", "2829", "3", "33"], "dates": ["چهارشنبه", "فوریه", "مارس", "اکتبر", "آوریل", "سپتامبر", "نوامبر"]}`
- `T1-10485-pert1-fabricated_claim` (perturbed): `{"figures": ["1723", "2251", "2166", "2829", "3", "33"], "dates": ["چهارشنبه", "فوریه", "مارس", "اکتبر", "آوریل", "سپتامبر", "نوامبر"]}`
- `T1-10485-pert2-number_mismatch` (perturbed): `{"figures": ["26", "1723", "2251", "2166", "2829", "3"], "dates": ["چهارشنبه", "فوریه", "مارس", "اکتبر", "آوریل", "سپتامبر", "نوامبر"]}`
- `T1-10769-clean` (clean): `{"figures": ["100000", "73000", "140", "9", "19", "39", "190", "5"], "dates": ["مارس", "نوامبر"], "places": ["ایالات متحده آمریکا"]}`
- `T1-10769-pert1-missing_info` (perturbed): `{"figures": ["100000", "73000", "140", "9", "19", "39", "190", "5"], "dates": ["مارس", "نوامبر"], "places": ["ایالات متحده آمریکا"]}`
- `T1-10828-clean` (clean): `{"figures": ["26", "18"], "dates": ["پنجشنبه", "نوامبر", "اوت"], "actors": ["اتحادیه اروپا"], "places": ["کانادا"]}`
- `T1-10828-pert1-attribution` (perturbed): `{"figures": ["26", "18"], "dates": ["پنجشنبه", "نوامبر", "اوت"], "actors": ["اتحادیه اروپا"], "places": ["کانادا"]}`
- `T1-10828-pert2-arabic_residue` (perturbed): `{"figures": ["26", "18"], "dates": ["پنجشنبه", "نوامبر", "اوت"], "actors": ["اتحادیه اروپا"], "places": ["کانادا"]}`
- `T1-10907-clean` (clean): `{"figures": ["7", "31", "25", "5", "8", "26", "24"], "dates": ["جمعه", "اکتبر", "سپتامبر", "نوامبر"], "actors": ["سازمان ملل متحد"]}`
- `T1-10907-pert1-fabricated_claim` (perturbed): `{"figures": ["7", "31", "25", "5", "8", "26", "24"], "dates": ["جمعه", "اکتبر", "سپتامبر", "نوامبر"], "actors": ["سازمان ملل متحد"]}`
- `T1-10960-clean` (clean): `{"figures": ["2"], "dates": ["پنجشنبه", "سپتامبر", "دوشنبه", "اوت"]}`
- `T1-10960-pert1-missing_info` (perturbed): `{"figures": ["2"], "dates": ["پنجشنبه", "سپتامبر", "دوشنبه", "اوت"]}`
- `T1-11547-clean` (clean): `{"figures": ["3e+06", "11", "1.877e+07", "9.2e+08", "13", "620000", "5.65e+07"], "dates": ["آوریل", "نوامبر"], "actors": ["دونالد ترامپ"], "places": ["ایالات متحده آمریکا"]}`
- `T1-11547-pert1-attribution` (perturbed): `{"figures": ["3e+06", "11", "1.877e+07", "9.2e+08", "13", "620000", "5.65e+07"], "dates": ["آوریل", "نوامبر"], "actors": ["دونالد ترامپ"], "places": ["ایالات متحده آمریکا"]}`
- `T1-11547-pert2-arabic_residue` (perturbed): `{"figures": ["3e+06", "11", "1.877e+07", "9.2e+08", "13", "620000", "5.65e+07"], "dates": ["آوریل", "نوامبر"], "actors": ["دونالد ترامپ"], "places": ["ایالات متحده آمریکا"]}`
- `T1-11609-clean` (clean): `{"figures": ["10"], "dates": ["پنجشنبه", "نوامبر", "دسامبر"]}`
- `T1-11609-pert1-fabricated_claim` (perturbed): `{"figures": ["10"], "dates": ["پنجشنبه", "نوامبر", "دسامبر"]}`
- `T1-12252-clean` (clean): `{"figures": ["50", "1"], "dates": ["شنبه", "پنجشنبه"], "actors": ["دونالد ترامپ"]}`
- `T1-12252-pert1-missing_info` (perturbed): `{"figures": ["50", "1"], "dates": ["شنبه", "پنجشنبه"], "actors": ["دونالد ترامپ"]}`
- `T1-12561-clean` (clean): `{"figures": ["15", "6e+06"], "dates": ["شنبه", "پنجشنبه", "جمعه", "دسامبر"], "actors": ["دونالد ترامپ"], "places": ["ایالات متحده آمریکا"]}`
- `T1-12561-pert1-attribution` (perturbed): `{"figures": ["15", "6e+06"], "dates": ["شنبه", "پنجشنبه", "جمعه", "دسامبر"], "actors": ["دونالد ترامپ"], "places": ["ایالات متحده آمریکا"]}`
- `T1-12561-pert2-arabic_residue` (perturbed): `{"figures": ["15", "6e+06"], "dates": ["شنبه", "پنجشنبه", "جمعه", "دسامبر"], "actors": ["دونالد ترامپ"], "places": ["ایالات متحده آمریکا"]}`
- `T1-12693-clean` (clean): `{"figures": ["32", "4", "16", "1.87", "3", "15"], "dates": ["مارس"]}`
- `T1-12693-pert1-fabricated_claim` (perturbed): `{"figures": ["32", "4", "16", "1.87", "3", "15"], "dates": ["مارس"]}`
- `T1-12697-clean` (clean): `{"figures": ["200000", "1.5e+06", "4000", "46000", "100000", "9000", "60000"], "actors": ["دونالد ترامپ"], "policy_military": ["آتش‌بس"]}`
- `T1-12697-pert1-missing_info` (perturbed): `{"figures": ["1.4e+06", "200000", "1.5e+06", "4000", "46000", "100000", "9000", "60000"], "actors": ["دونالد ترامپ"], "policy_military": ["آتش‌بس"]}`
- `T1-13757-clean` (clean): `{"figures": ["10000", "137", "66", "56", "42", "8"], "dates": ["یکشنبه", "چهارشنبه", "اکتبر"]}`
- `T1-13757-pert2-arabic_residue` (perturbed): `{"figures": ["10000", "137", "66", "56", "42", "8"], "dates": ["یکشنبه", "چهارشنبه", "اکتبر"]}`
- `T2-2061` (real): `{"figures": ["3.5e+06", "972", "9900", "2", "60", "1"], "dates": ["دوشنبه", "اکتبر", "آوریل"]}`
- `T2-2140` (real): `{"figures": ["2"], "dates": ["دوشنبه", "مارس", "ژوئن"], "policy_military": ["خروج"]}`
- `T2-2896` (real): `{"figures": ["8", "3"], "dates": ["سه‌شنبه", "اوت"]}`
- `T2-2946` (real): `{"figures": ["178", "74", "660", "24", "46", "39", "551"], "dates": ["شنبه", "آوریل", "سه‌شنبه"], "policy_military": ["درگیری"]}`
- `T2-5416` (real): `{"figures": ["28", "18", "3"], "dates": ["جمعه", "فوریه", "ژوئن"]}`
- `T2-5702` (real): `{"figures": ["6", "4", "275", "49", "11", "110", "400"], "dates": ["شنبه", "جمعه"], "actors": ["ولادیمیر پوتین"], "places": ["شنژن"]}`
- `T2-5827` (real): `{"figures": ["20", "112", "100", "1"], "places": ["ایالات متحده آمریکا"]}`
- `T2-8754` (real): `{"figures": ["5", "4", "1.25", "14", "2", "4.1", "2.6", "3.5"], "dates": ["سه‌شنبه", "دوشنبه"]}`
- `T2-10485` (real): `{"figures": ["1723", "2251", "2166", "2829", "2.2e+07", "3", "33"], "dates": ["چهارشنبه", "فوریه", "مارس", "اکتبر", "آوریل", "سپتامبر", "نوامبر"]}`
- `T2-10769` (real): `{"figures": ["100000", "73000", "140", "9", "19", "39", "190", "5"], "dates": ["مارس", "نوامبر"], "places": ["ایالات متحده آمریکا"]}`
- `T2-10828` (real): `{"figures": ["26"], "dates": ["پنجشنبه", "نوامبر", "اوت"], "actors": ["اتحادیه اروپا", "دونالد ترامپ"], "places": ["ایالات متحده آمریکا", "کانادا"]}`
- `T2-10907` (real): `{"figures": ["7", "31", "3", "25", "5", "8", "26", "24"], "dates": ["جمعه", "اکتبر", "سپتامبر", "نوامبر"], "actors": ["سازمان ملل متحد"]}`
- `T2-10960` (real): `{"figures": ["2"], "dates": ["پنجشنبه", "سپتامبر", "دوشنبه", "اوت"]}`
- `T2-11547` (real): `{"figures": ["3e+06", "11", "1.877e+07", "9.2e+08", "13", "620000", "5.65e+07"], "dates": ["آوریل", "نوامبر"], "actors": ["دونالد ترامپ"], "places": ["ایالات متحده آمریکا"]}`
- `T2-11609` (real): `{"figures": ["10"], "dates": ["پنجشنبه"]}`
- `T2-12252` (real): `{"figures": ["50", "1"], "dates": ["شنبه", "پنجشنبه"]}`
- `T2-12561` (real): `{"figures": ["15", "6e+06"], "dates": ["شنبه", "پنجشنبه", "جمعه", "مه", "دسامبر"], "actors": ["دونالد ترامپ"], "places": ["ایالات متحده آمریکا"]}`
- `T2-12693` (real): `{"figures": ["32", "4", "16", "1.87", "3", "15"], "dates": ["مارس"]}`
- `T2-12697` (real): `{"figures": ["1.5e+06", "4000", "46000", "9000", "60000"], "actors": ["دونالد ترامپ"], "policy_military": ["آتش‌بس"]}`
- `T2-13757` (real): `{"figures": ["10000", "137", "66", "56", "42", "8", "100000"], "dates": ["یکشنبه", "چهارشنبه", "اکتبر"]}`
