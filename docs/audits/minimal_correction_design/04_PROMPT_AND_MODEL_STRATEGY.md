# 04_PROMPT_AND_MODEL_STRATEGY

Scope: design only. No prompt changes, no model changes. Evidence labels: CONFIRMED / LIKELY / UNKNOWN.

## 1. Prompt version separation (CONFIRMED from code)

- Repository default prompt: `app/ai/summarizer.py::EDITORIAL_SYSTEM_PROMPT` (rules 1–12.2).
- Prompt hash: `PROMPT_VERSION = v2-{_compute_prompt_hash()}` covering system prompt + NewsAnalysis schema + `GLOSSARY_PROMPT_VERSION="terms-v1"`.
- User prompt built by `_build_analysis_prompt(title, body, source_name)` with glossary injection via `glossary_for_prompt`.
- Language repair prompt: `_build_language_repair_prompt`.
- Schema repair prompt: `_build_schema_repair_prompt`.
- Per-record prompt version stored in DB (`summaries.prompt_version`) but DB is unavailable in this environment → actual per-record prompt version UNKNOWN.
- Workflow-injected prompt version: not found in repository → UNKNOWN (do not assume old audit prompt is current).

## 2. Model behavior (CONFIRMED from code/config)

- Three-layer chain: gemini-3.5-flash-lite -> gemini-3.1-flash-lite -> gemini-3.8-flash (tertiary, `GEMINI_TERTIARY_MODEL`).
- Only retryable errors (429/503) advance; duplicate names dropped; `GEMINI_ENABLE_FALLBACK=false` keeps primary only.
- Do not recommend model change based on isolated 503/504 failures.
- Primary-model validation remains incomplete → separate validation gap (UNKNOWN until measured).

## 3. Proposed narrowly targeted prompt rules (design only)

For each, provide current behavior, proposed rule, target defect, expected benefit, regression, negative control, evaluation.

### Rule A — Semantic preservation (target 12695)

- Current behavior: rule 12.2 gives examples («مصدر مطلع» ← «منبع آگاه») but not «مصادر الهجمات».
- Proposed rule (exact draft wording): "«مصادر الهجمات» ← «منابع حملات» (not «مباحث حملات»)."
- Target defect: 12695 semantic substitution.
- Expected benefit: fewer headline semantic substitutions.
- Regression: model may overuse «منابع»; negative control «مباحث سیاسی» must remain «مباحث».
- Evaluation: blind review + exact-match test.

### Rule B — Proper-name handling (target 12754 B)

- Current behavior: rule 12.2 says preserve proper names in standard Persian form; shared Arabic word alone is not an error.
- Proposed rule: "If an organization has an established Persian equivalent (e.g. «قوات الدعم السريع» → «نیروهای پشتیبانی سریع»), use the Persian equivalent; personal names may remain transliterated («البرهان»)."
- Target defect: 12754 B.
- Expected benefit: fewer Arabic tokens in headline.
- Regression: inconsistent transliteration; negative controls «الجزیره», «الاهلی», «الهلال» must remain.
- Evaluation: blind review + token tests.

### Rule C — Genre and attribution preservation (target 12703)

- Current behavior: rule 3 requires attribution; rule 12.1 prohibits level changes.
- Proposed rule: "If the source is an opinion or analysis article, preserve its genre and claim strength in the headline; do not convert an opinion title into a neutral descriptive summary. Preserve attribution markers."
- Target defect: 12703.
- Expected benefit: fewer unsupported reframings.
- Regression: overly rhetorical titles; negative control: factual news remains neutral.
- Evaluation: blind review.

### Rule D — Avoiding unsupported headline paraphrases (target 12515, 12703)

- Current behavior: rule 12.1 prohibits generalization and level changes.
- Proposed rule: "Do not replace the source title with a review/program description; preserve the source's main subject and qualification."
- Target defect: 12515, 12703.
- Expected benefit: fewer paraphrased headlines.
- Regression: verbose headlines; negative control: long source titles may need summarization.
- Evaluation: blind review.

### Rule E — Numerical precision (target 12984)

- Current behavior: rule 12.1 prohibits changing numbers/units/scales.
- Proposed rule: "Preserve numeric precision and units exactly; do not round 104.1 to 104."
- Target defect: 12984.
- Expected benefit: fewer rounding errors.
- Regression: model may over-copy; negative control: acceptable approximations («ده‌ها») remain allowed.
- Evaluation: number_checker tests.

### Rule F — Translation of ordinary Arabic vocabulary (target residue)

- Current behavior: rule 12.2 prohibits leaving Arabic tokens except in quotes for proper nouns.
- Proposed rule: no change; reinforce with examples for known failures («مباحث حملات» case already covered by Rule A).
- Target defect: ordinary Arabic residue.
- Expected benefit: fewer untranslated tokens.
- Regression: over-translation of proper nouns; negative controls.
- Evaluation: arabic_residue tests.

## 4. What is not recommended

- No model change based on isolated 503/504.
- No full prompt rewrite.
- No change to `arabic_residue_mode`.
- No change to number_checker blocking codes without tests.