# 05_REGRESSION_TEST_SPEC

Scope: design only. No tests implemented. Labels: CONFIRMED / LIKELY / UNKNOWN.

## A. Existing tests (CONFIRMED)

- `tests/test_number_check.py`: numeric grounding, truncation, scale, spelled-out, Jalali, etc.
- `tests/test_number_flag.py`: mode flag behavior.
- `tests/test_arabic_residue.py`: residue scoring.
- `tests/test_persian_lint.py`: lint tokens.
- `tests/test_ai_phase_y.py`: normalize_pair, field_decision.
- `tests/test_glossary.py`: glossary loading/matching.

## B. Proposed new tests (design only)

### Translation

| Test ID | Input | Expected | Current (if known) | Failure mode caught | Why matters |
|---|---|---|---|---|---|
| T-TR-01 | Source title «إيران تتوعد باستهداف مصادر الهجمات» | Headline contains «منابع حملات», not «مباحث حملات» | Observed failure 12695 | Semantic substitution | Prevents 12695 recurrence |
| T-TR-02 | Opinion source «الإسلام الحضاري ينتصر...» (RAND) | Headline preserves opinion genre/attribution | Observed failure 12703 | Genre reframing | Prevents unsupported reframing |
| T-TR-03 | Source about «قوات الدعم السريع» | Headline uses «نیروهای پشتیبانی سریع» or accepted transliteration, not raw Arabic token | Observed 12754 B | Untranslated org name | Proper-name handling |
| T-TR-04 | Source about «البرهان» | Name rendered as «عبدالفتاح البرهان» or accepted transliteration, not corrupted | Observed 12754 B | Name corruption | Proper-name handling |
| T-TR-05 | Ordinary Arabic vocabulary with Persian equivalent | Persian equivalent used (e.g. «مصدر مطلع» → «منبع آگاه») | Rule 12.2 | Untranslated Arabic | Core translation quality |

### Proper names (negative controls)

| Test ID | Input | Expected | Current (if known) | Failure mode caught | Why matters |
|---|---|---|---|---|---|
| T-PN-01 | Text containing «الجزیره» | Not flagged as Arabic residue | Allowed token | False positive | Negative control |
| T-PN-02 | Text containing «الاهلی» | Not flagged | Allowed token | False positive | Negative control |
| T-PN-03 | Text containing «الهلال» | Not flagged | Allowed token | False positive | Negative control |
| T-PN-04 | Personal name «البرهان» | Not corrupted by removing «ال» | Not in allowlist | Name corruption | Safety |
| T-PN-05 | Organization «قوات الدعم السريع» | Does not silently pass as Persian if left Arabic; but no false block on «ال» alone | Detector behavior | Under/over-detection | Balanced guard |

### Numbers

| Test ID | Input | Expected | Current (if known) | Failure mode caught | Why matters |
|---|---|---|---|---|---|
| T-NUM-01 | Source «79 ألفاً», output «۷۹ هزار» | clean | Phase 3 fix | Scale mismatch FP | Real case |
| T-NUM-02 | Persian written number source «سه» output «۳» | clean | Existing test | Parsing | Coverage |
| T-NUM-03 | Arabic written number source «ثلاثة» output «۳» | clean | Existing test | Parsing | Coverage |
| T-NUM-04 | Source «1,200» output «۱۲۰۰» | clean | Existing test | Separators | Coverage |
| T-NUM-05 | Source «104.1 میلیارد» output «۱۰۴ میلیارد» | clean (within 1% tolerance) OR documented mismatch | Observed 12984 | Rounding handling | Clarify 12984 |
| T-NUM-06 | Source number only after 16000 chars | mismatch/blocking | Existing test | Truncation | Contract |
| T-NUM-07 | Headline uses number from source body tail | mismatch (if beyond truncation) | Current aggregate | Tail handling | Contract |
| T-NUM-08 | Output omits source number (e.g. 60) | number_check clean; coverage check should catch omission | 12834 | Omission not caught by number_check | Scope clarity |
| T-NUM-09 | Output «ده‌ها» with source 60 | clean (no output number) | Current | Approximation | Avoid false mismatch |

### Guard behavior

| Test ID | Input | Expected | Current (if known) | Failure mode caught | Why matters |
|---|---|---|---|---|---|
| T-GUARD-01 | Valid proper noun only («الجزیره») | No blocking | Current | False blocking | Negative control |
| T-GUARD-02 | Ordinary untranslated Arabic prose | Flagged/warned per mode | Current | Silent acceptance | Core guard |
| T-GUARD-03 | Field-specific: headline clean, summary has residue | Summary flagged, headline preserved | Current aggregate scoring | Field conflation | Field policy |
| T-GUARD-04 | Source-overlap token present | Report only, no blocking change | RC-A | Over-blocking | Safety |

## C. Tests that cannot yet be written (evidence missing)

- Exact list of 30 false positives (IDs not recovered) → cannot write targeted tests.
- 12515 root cause → cannot write correction test.
- M1–M5 metrics → cannot establish baseline.
- Primary-model validation → incomplete.
- Workflow-injected prompt version → UNKNOWN.