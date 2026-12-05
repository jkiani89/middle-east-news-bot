# Phase 17 — Live repair experiment from the main project's environment

Run against the main project's credential (`D:\joud files\middle-east-news-bot\.env`,
`GEMINI_API_KEY`, git-ignored, untracked). The key was read into the process only: it was
never printed, copied to another file, put in a command line, or written to a report.

## 1. Budget — actual, not estimated

| | used | cap |
|---|---|---|
| requests (logical calls) | 14 | 16 |
| HTTP attempts | 15 (one 503 on the primary) | — |
| input tokens | 52,113 | 90,000 |
| output tokens | 5,677 | 6,000 |
| cost | **$0.0298** | $0.12 |

Main run: 13 requests / 46,833 in / 5,352 out / $0.02743.
Fix replay (one record): 1 request / 5,280 in / 325 out / $0.002396.
No automatic retry was enabled; the rotator ran with exactly one attempt per model.

The provider was built with `MemoryAdapter` and `RotatorConfig(max_retries=1)`, so
**nothing was written to the production database** (no usage rows, no key state).

## 2. First attempt failed at zero cost — and why

`RotatorConfig(max_retries=0)` made `gemini_rotator` loop `range(1, 0+1)`, i.e. never call,
then `raise last_exc` with `last_exc = None` → `TypeError: exceptions must derive from
BaseException`, surfaced as `AIProviderError`. 10/10 records failed, `guard.requests = 0`,
**no request reached Google, $0 spent**. Fixed by using `max_retries=1` (one attempt) and
documented in `phase17_execute.py`.

## 3. Model routing (real, not planned)

`gemini-3.8-flash` answers **503 UNAVAILABLE (high demand)**, so the circuit breaker opened
after two failures and all 13 successful calls ran on `gemini-3.5-flash-lite`. This is not
a key or quota problem; the same key works on the fallback. Consequence: the run measures
the fallback model, not the approved primary.

## 4. Defects found in the live output

### D2 — a good repair was thrown away by schema validation (fixed)

`T1-10769`, the only record with blocking residue, spent its repair call and the reply was
`{"headline_fa": …, "summary_fa": …}`. `NewsAnalysis.model_validate(repair_data)` rejected
it (`is_relevant` required), so the Arabic stayed and `applied=false`.

Fix (`app/ai/summarizer.py`): only the two fields the step may change are taken from the
reply; every other field is inherited from the analysis that already validated. A reply
must still supply **both** text fields, and `_repair_field_decision` still gates them.

Regression tests (3 new, `tests/test_language_repair.py`):

* partial reply with both text fields → applied, other fields preserved;
* partial reply with one field → rejected (existing guard kept);
* stray `categories: ["TEC"]` in a repair reply → repair still applies.

Verified by tests (15 pass). The live replay did **not** re-trigger the blocking path
(the new sample had non-blocking residue), so the fix is proven on the real payload shape
and on mocks, not on a second live blocking event.

### D1 — untranslated Arabic still reaches the published text (open)

Real strings kept in the new Persian output:

| record | Arabic left in the text |
|---|---|
| T1-2896 (both arms) | `مصلحة زندان‌های اسرائیل` |
| T1-10769, replay | `سلاح الجو الملکی`, `قریب‌الوقوع`, `استراتیژی` |
| T1-2946 | `قوات التحالف`, `منظمه إرهابیه`, `تجریم`, `تصنیف`, `الحدیده` |
| T1-8754 | none |

`detect_arabic_residue` saw most of these (`al_tokens`) but does not block on them: a
2–3 word Arabic phrase whose only `ال`-token is one word scores below the blocking rule
(`len(markers) >= 2 and len(al_tokens) >= 1`). `_al_shaped` also skips tokens under 5
characters (`الجو`). A curated Arabic-noun lexicon or an adjacency rule is the next
measurement step; shipping a heuristic now would park legitimate Arabic place names.

### D3 — a precise figure became a vague quantity (open)

Source: `رفع 3.5 ملايين صورة`. Output: «میلیون‌ها تصویر از فلسطینیان». The number is not
wrong, but 3.5 million became "millions" — the kind of silent precision loss
`number_check` reports as a missing figure and nothing acts on.

### D4 — `TEC` is not a valid category (open, decision needed)

The model returned `categories: ["TEC"]`; the schema allows
`POL/MIL/DIP/SEC/TER/ECO/ENE/MAR/INT/HUM`. That cost a self-correction call each time
(2 in this run). The retry is bounded (max 1), but a second invalid category in the retry
would lose the article. Adding a technology category changes the published taxonomy and
the corpus, so it is a product decision, not a silent fix.

### D5 — the request cap counts logical calls, not HTTP attempts (open)

The 503 on the primary was an HTTP request that the guard never counted (14 counted, 15
sent). With a 3-model chain the worst case is 3 HTTP attempts per counted request, i.e. up
to 48 against a "cap" of 16. Token accounting is unaffected (a failed call bills nothing),
but the request ceiling is weaker than documented.

### D6/D7 — lexical and typographic errors (open)

* `غارات` (airstrikes) → «غارت» (looting) in T1-2946: a meaning-changing mistranslation.
* «تصویبربرداری» (T1-2896-pert1) and «محطتی ضخ» (T1-2946): typos that pass the guards.

## 5. Per-record result (independent verdicts)

Numbers: mechanical comparison of every figure in the Arabic source against the new
Persian text; prose: read against the source.

| record | numbers | Arabic residue | verdict |
|---|---|---|---|
| T1-2896-clean | `3` prisoners, `8` days isolation omitted | `مصلحة` | **not publishable** — the actor who triggered the event (Ben Gvir entering the cells) is absent, only the reaction remains |
| T1-2896-pert1 | same omissions | `مصلحة`, typo `تصویبربرداری` | **not publishable** |
| T1-10769-clean | `73,000` troops, `140` aircraft, `190` miles omitted; `100,000` reservists correct | `سلاح الجو الملکی` | **needs edit** — the 73k figure is the article's core evidence |
| T1-1815-clean | none missing; 6 countries consistent | none | **publishable** |
| T1-2061-clean | `3.5M` → «میلیون‌ها»; 2021/2023/2024 dropped | none | **needs edit** (precision) |
| T1-4495-clean | `2` reported as extra = «دو ساختمان» (word number, false positive) | `الخلیل` (allowed name) | **publishable** |
| T2-1815 | none missing; 6 countries listed | none | **publishable** |
| T1-2061-pert2 | `3.5M` → «میلیون‌ها» | none | **needs edit** |
| T1-2946-pert2 | `5` as word; 10 figures dropped | 5 Arabic terms + typo | **not publishable** — `غارت` for `غارات` changes the meaning |
| T1-8754-pert2 | `2029` correct, none missing | none | **publishable** (NORAD/NATO/sovereignty attribution preserved) |

Attribution and hedging behaved correctly everywhere: claims stay behind «به ادعای», and
negations survived (`آمادگی برای جنگ نیست`, `از واشنگتن تبعیت نمی‌کند`, Amazon's denial).

## 6. Evidence

```
pytest tests/test_language_repair.py tests/test_experiment_guard.py → 15 passed
pytest -q (full)        → 895 passed, 17 skipped, 69 failed (pre-existing backup/restore)
ruff check app tests    → All checks passed!
protected sha256        → TRACK1/TRACK2/BLIND_v2/BUILD_REPORT unchanged
git                     → no commit, no push; branch freebuff/lxml-pip @ 5db4f4a
```

## 7. What is still missing

1. Decide D4 (add `TEC` or coerce unknown categories) — affects taxonomy, hence a decision.
2. D1: build the Arabic-term lexicon from the corpus and make 2+ word Arabic phrases
   blocking, with the false-positive rate measured on all 78 records first.
3. D3: gate "precise source figure → vague quantifier" (the detector already sees the
   missing number; nothing acts on it).
4. D5: count HTTP attempts in the guard, not logical calls.
5. Re-run the three trigger records once `gemini-3.8-flash` stops returning 503, to measure
   the primary model rather than the fallback.
6. Human Blind V3 evaluation remains the only quality verdict.
