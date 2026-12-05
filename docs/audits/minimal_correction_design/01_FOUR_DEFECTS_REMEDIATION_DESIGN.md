# 01_FOUR_DEFECTS_REMEDIATION_DESIGN

Scope: design only. No code changes. Evidence labels: CONFIRMED / LIKELY / UNKNOWN.

## Common context (CONFIRMED)

- Source: `.cloud-attachments/9c5ae1cc70a1e6e42ac57faea092dffe42a3365d27dd3a4597f2870c6107ad7e.txt` (DS-A production query).
- Prompt contract: `app/ai/summarizer.py::EDITORIAL_SYSTEM_PROMPT` rules 9, 10, 12, 12.1, 12.2; `PROMPT_VERSION = v2-{hash}` computed from system prompt + schema + glossary contract.
- Post-processing: `canonicalize_approved_names` (`app/editorial/glossary.py`), `_normalize_model_payload` (`normalize_pair`), `_normalize_structured_names`, language repair (`_build_language_repair_prompt`, `_repair_field_decision`).
- Guard: `detect_arabic_residue` (`app/ai/persian_lint.py`) with `arabic_residue_mode=log` (`app/config.py`).
- Model chain: gemini-3.5-flash-lite (primary) -> gemini-3.1-flash-lite (fallback) -> gemini-3.8-flash (tertiary). Not changed in this phase.

---

## 12754 — «هدنه شمله» + Arabic residue «قوات الدعم السريع» / «البرهان»

### Forensic table

| Field | Value |
|---|---|
| Article ID | 12754 |
| Original Arabic title | البرهان يتوعد مساندي الدعم السريع بثمن "باهظ" وقوى تدعو لهدنة لا تقسّم السودان |
| Persian headline | هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله |
| Persian summary | به گزارش الجزیره عربی، عبدالفتاح البرهان ... نیروهای پشتیبانی سریع ... آتش‌بس که به تجزیه کشور منجر نشود ... |
| event_title_fa | هشدار البرهان به حامیان قوات الدعم السریع ودعوه قوی سودانیه لهدنه |
| Observed defect A | Headline phrase «هدنه شمله» changes source meaning: source asks for a ceasefire that does not divide Sudan; headline implies a call for a comprehensive ceasefire. |
| Observed defect B | Headline retains Arabic proper-noun tokens «قوات الدعم السريع» and «البرهان» instead of Persian forms. |
| Defect category | A: paraphrase/semantic. B: entity rendering (proper noun). |
| Pipeline stage | A: prompt/model (generation). B: model output + absence of proper-noun normalization for these names. |
| Evidence | DS-A row 12754; DS-C block «البرهان يتوعد مساندي الدعم السريع...»; `app/ai/summarizer.py` prompt rule 12/12.1; `app/ai/persian_lint.py::ARABIC_ALLOWED_TOKENS` does not include these tokens. |
| Confidence | A CONFIRMED. B CONFIRMED. Shared cause: UNKNOWN (do not assume). |

### Special handling A — «هدنه شمله»

- Source phrase: «هدنة لا تقسّم السودان» (a ceasefire that does not divide Sudan).
- Observed headline: «دعوت قوای سودانی به هدنه شمله».
- Assessment: the headline is an unsupported paraphrase that shifts the condition (no division) into a vague comprehensive ceasefire.
- Minimal correction: add a narrowly scoped prompt rule under rule 12/12.1 prohibiting rephrasing a conditional ceasefire into a broader ceasefire, plus preserving exact qualification ("that does not divide Sudan"). Do not rewrite the whole prompt.
- Regression risk: model may over-copy source wording; but exact qualification is required. Need blind-review check.

### Special handling B — Arabic residue «قوات الدعم السريع» / «البرهان»

- Current conventions:
  - Prompt rule 10: Arabic club/org names should be written in common Persian official form (e.g. «الأهلی»).
  - Prompt rule 12.2: proper names (persons, organizations, media, places, official titles) should be preserved in standard Persian form; shared Arabic word alone is not an error.
  - `canonicalize_approved_names` only replaces a closed set of approved entities (Putin, Trump, etc.); these Sudan names are not in that set.
  - `detect_arabic_residue` allowlist includes only «الجزیره», «الاهلی», «الهلال», «النصر», «الاتحاد», «الشباب».
- Determination (LIKELY, not decided without more evidence):
  - «قوات الدعم السريع» should be translated to the established Persian form «نیروهای پشتیبانی سریع» (already appears in the summary), not retained as Arabic.
  - «البرهان» should be rendered as «عبدالفتاح البرهان» (transliterated name) or «البرهان» as an accepted proper noun; the summary already uses «عبدالفتاح البرهان».
- Minimal correction options (choose one in implementation phase, not now):
  1. Prompt-only: instruct that organization names with known Persian equivalents must use the Persian equivalent; personal names may remain transliterated.
  2. Post-processing: add a narrow canonicalization entry only if a human-approved canonical form exists. Do not auto-remove «ال» from all tokens.
- Regression risk: blind removal of «ال» would corrupt «الجزیره», «الاهلی», «الهلال» and personal names. Must use allowlist/negative controls.

---

## 12695 — «مباحث حملات» semantic substitution

| Field | Value |
|---|---|
| Article ID | 12695 |
| Original Arabic title | إيران مباشر.. طهران تتوعد باستهداف مصادر الهجمات وتتمسك بشروطها لإعادة فتح مضيق هرمز |
| Persian headline | تهدید ایران به هدف قراردادن مباحث حملات، شرط‌گذاری برای بازگشایی تنگه هرمز و تحولات امنیتی منطقه |
| Persian summary | بر اساس گزارش الجزیره عربی، ایران تهدید کرد که هر سایبری یا محلی در جهان را که حمایتی از آن برای حمله به اراضی این کشور صورت گیرد، هدف قرار خواهد داد ... |
| event_title_fa | تطورات امنیه وعسکریه واقتصادیه مرتبطه بإیران ومضیق هرمز |
| Observed defect | Headline uses «مباحث حملات» instead of «منابع حملات» (sources of attacks). |
| Defect category | Semantic substitution. |
| Pipeline stage | Prompt/model generation. |
| Evidence | DS-A row 12695; DS-C block «إيران مباشر.. طهران تتوعد باستهداف مصادر الهجمات...»; prompt rule 12.2 has examples like «مصدر مطلع» ← «منبع آگاه». |
| Confidence | CONFIRMED (evidence). Root cause exact model substitution: LIKELY. |

### Narrowest correction

- Do not force literal translation globally.
- Add a targeted prompt example in rule 12.2: «مصادر الهجمات» ← «منابع حملات» (not «مباحث حملات»), alongside existing «مصدر مطلع» ← «منبع آگاه».
- Add a regression test with this exact phrase (see 05).
- Possible regression: model may overfit to example and produce «منابع» in unrelated contexts; negative control: a sentence using «مباحث» legitimately (e.g. «مباحث سیاسی») must remain «مباحث».

---

## 12703 — genre and attribution preservation (RAND)

| Field | Value |
|---|---|
| Article ID | 12703 |
| Original Arabic title | الإسلام الحضاري ينتصر في أصعب معاركه مع الغرب |
| Persian headline | تحلیلی پیرامون اسناد استراتژیک موسسه راند و تاثیر آن بر تحولات فکری و فرهنگی در خاورمیانه |
| Persian summary | به گزارش الجزیره عربی، مقاله‌ای به بررسی اسناد راهبردی موسسه پژوهشی «راند» از سال ۲۰۰۳ میلادی تاکنون پرداخته و ادعا می‌کند که این اسناد به دنبال مهندسی مجدد دین و تغییر ساختارهای فکری و آموزشی در جوامع اسلامی بوده‌اند... |
| event_title_fa | بررسی تاثیرات و پیامدهای اسناد استراتژیک موسسه راند درباره جهان اسلام |
| Observed defect | Headline reframes an opinion piece about RAND documents as a neutral analytical summary; source title is an opinion/claim («الإسلام الحضاري ينتصر...»). |
| Defect category | Genre/attribution/claim strength. |
| Pipeline stage | Prompt/model generation. |
| Evidence | DS-A row 12703; DS-C block «الإسلام الحضاري ينتصر في أصعب معاركه مع الغرب»; prompt rule 3 (attribution), rule 12 (translation quality). |
| Confidence | CONFIRMED (evidence). Whether genre changed: LIKELY. |

### Minimal rule

- Proposed prompt addition (narrow): "If the source is an opinion/analysis article, the Persian headline must preserve the article's genre and the author's claim strength; do not convert an opinion title into a neutral descriptive summary. Preserve attribution markers («به ادعای...», «به گزارش...»)."
- Post-processing guard: none proposed now (would require semantic classification beyond current deterministic tools).
- Regression risk: model may retain overly rhetorical titles; acceptable under neutrality rules. Need blind review.

---

## 12515 — insufficient evidence

| Field | Value |
|---|---|
| Article ID | 12515 |
| Original Arabic title | "أمة واحدة في دولتين".. ماذا كشفت أزمة الحجاب عن علاقات أذربيجان وتركيا؟ |
| Persian headline | بررسی ابعاد روابط آذربیجان و ترکیه و چالش‌های منطقه‌ای پیرامون موضوع حجاب و مناسبات با اسرائیل در برنامه جنوب |
| Persian summary | برنامه «جنوب» شبکه الجزیره ... جیحون محمدوف ... یاسین أقطای ... |
| event_title_fa | بررسی روابط آذربیجان و ترکیه و چالش‌های منطقه‌ای در برنامه جنوب الجزیره |
| Observed defect | Headline paraphrases/renames the source (TV program «جنوب») and reframes as a review; number_status=unverifiable. |
| Defect category | Paraphrase (LIKELY). |
| Pipeline stage | UNKNOWN. |
| Evidence | DS-A row 12515 only. No DS-C block for this ID. |
| Confidence | Evidence CONFIRMED; root cause UNKNOWN. |

### Required additional source material before decision

- Full original Arabic body (not just RSS summary) for 12515.
- The Al Jazeera program «جنوب» episode transcript or description.
- Model raw output and prompt version used for this record.
- Any glossary entries matched for this article.
- Whether «برنامه جنوب» is the intended Persian rendering of the show name.

No correction should be proposed for 12515 until these are available. Report gap, do not guess.