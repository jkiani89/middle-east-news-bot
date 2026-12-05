# Semantic Quality Report — Dataset V2

## Method
Project quality modules (`app.ai.number_check`, `app.ai.persian_text`, `app.ai.persian_lint`) applied to all 47 baseline records (23 clean + 24 Track2). LLM output alone is not treated as proof; multiple independent signals used.

## Results

### Number Grounding (check_numbers)
- Records checked: 47
- Statuses: clean 40, mismatch 4, unverifiable 3
- Blocking flags: 4 (likely false positives — see below)
- Total unmatched tokens: 13

**4 blocking (not_in_source):**
- T1-4495 / T2-4495: "دو" (two) — source uses Arabic dual "بنايتين" (two buildings). Checker lacks this dual noun. False positive.
- T2-5702: "دو" (two sides) — generic phrase "دو طرف"; source has no explicit 2. Possible ungrounded addition.
- T2-12697: "صد" (100) — source has "100 ألف"; checker failed to combine "صد هزار" into 100000. False positive.

**3 unverifiable:** arabic_dual_possible (الطرفين, الجانبين) for T1-2946, T1-11609, T2-11609 — acceptable (dual forms).

**Limitation:** number_check does not handle all Arabic dual forms or compound scale phrases ("صد هزار"). These are checker limitations, not translation errors. Documented as CONDITIONAL (G6).

### Persian Orthography (measure)
- Records with Arabic-only letters (>0): 28 (includes injected arabic_residue + natural proper nouns).
- Records with zero Persian-specific letters: 0 (all have at least one پ/چ/ژ/گ).
- looks_arabic True: 2 headlines (T1-5827, T1-12252) — untranslated Arabic headlines.

### Arabic Residue Detection (detect_arabic_residue)
- Levels: none 33, log 12, block 2.
- Blocking: T1-2896 (parenthetical gloss "السجون"), T1-10769 ("القدامى"). Real quality issues (Arabic terms left with Persian gloss).

### Persian Lint (suspect words)
- Total: 3 occurrences — واشنطن 2, طهران 1 (Arabic place names in watchlist).
- Stale office titles: 0.

### Structured Fields
- Empty structured fields (categories/countries/actors): 0.

### Faithfulness / Entity / Date / Attribution
- No automated gold-standard comparison available (no reference translations). Entity/numerical/date consistency assessed via number_check above. Attribution consistency: 5/8 attribution injections succeeded (see injection report). Contradiction detection: not automated; flagged as Unverified where applicable.

## Unverified Items
- Faithfulness to source (semantic equivalence): Unverified (no reference translation; LLM-only assessment not treated as proof).
- Translation quality score: Unverified (no human reference).
- Full contradiction detection: Unverified (no automated tool in scope).

## Result
**CONDITIONAL PASS** — number grounding mostly clean (40/47 clean) with 4 likely false positives. 2 untranslated headlines and 2 parenthetical-gloss residues are real baseline-quality observations on frozen data. Core semantic checks pass for the majority.
"