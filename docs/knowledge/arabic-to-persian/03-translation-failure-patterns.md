# 03 — Translation Failure Patterns

## 1. Arabic Script Contamination

### 1.1 Pattern: Arabic Function Words Surviving

Persian output contains Arabic function words (`وقال`, `اعلن`, `بحسب`, `خلال`, `هذا`, `ان`, `من`, `الى`).

**Detection:** `markers` signal in `detect_arabic_residue()`. These words are in `ARABIC_FUNCTION_WORDS` set.

**Blocking condition:** `len(markers) >= 2 AND len(al_tokens) >= 1` (requires BOTH markers and al_tokens).

**Why markers alone don't block:** A single Arabic function word could appear in a legitimate Persian sentence (e.g., a quoted Arabic phrase). Two or more indicate systematic untranslated content.

**Source:** `app/ai/persian_lint.py:157-180` (ARABIC_FUNCTION_WORDS), `app/ai/persian_lint.py:591` (markers computation)

### 1.2 Pattern: Arabic `ال`-Prefixed Tokens

Persian output retains Arabic words starting with `ال` (e.g., `البرهان`, `الدعم`, `السریع`, `قوات`).

**Detection:** `al_tokens` signal. `_al_shaped(token, allowed)` predicate: `len >= 5 AND starts with ال/بال/وال/لل/فال/کال AND not in allowed AND not in PERSIAN_AL_WORDS`.

**Why al_tokens alone don't block:** `الجزیره`, `الاهلی`, `الهلال` are correct Persian usage. Blocking on al_tokens alone would cause false positives on proper nouns.

**Score impact:** +1 if `len(al_tokens) >= 2`. Never blocks alone.

**Source:** `app/ai/persian_lint.py:250-256` (`_al_shaped`), `app/ai/persian_lint.py:592` (al_tokens computation)

### 1.3 Pattern: Parenthetical Self-Gloss

Model outputs a Persian translation followed by the Arabic original in parentheses: `پوتین (بوتين)`.

**Detection:** `parenthetical_gloss` signal via `_parenthetical_gloss_hits(text, allowed)`.

**Blocking:** Yes (any occurrence). +3 score.

**Source:** `app/ai/persian_lint.py:259-277` (`_parenthetical_gloss_hits`)

### 1.4 Pattern: Multi-Word Arabic Leak Phrases

Specific Arabic phrases that should never appear: `في هذا`, `وقد`, `كما`, `الذي`, `التي`.

**Detection:** `leak_phrases` signal. `ARABIC_LEAK_PHRASES` set (9 phrases).

**Blocking:** No (+2 score). Report-only.

**Source:** `app/ai/persian_lint.py:182-193` (ARABIC_LEAK_PHRASES)

### 1.5 Pattern: Foreign Script

Non-Arabic, non-Persian script (Latin, Cyrillic, etc.) in Persian output.

**Detection:** `foreign_script` signal via `FOREIGN_SCRIPT_RANGES`.

**Blocking:** Yes (any occurrence). +3 score.

**Source:** `app/ai/persian_lint.py:595` (foreign_script computation)

## 2. Source Overlap (Untranslated Content)

### 2.1 Pattern: Arabic Source Words Surviving in Persian

Arabic content words from the source appear verbatim in the Persian output (e.g., `فواتیر`, `موقف`).

**Detection:** `_source_overlap_tokens()` computes token/phrase overlap between Arabic source and Persian output.

**Normalization:** `_normalize_for_overlap` (letter folding, diacritic stripping). Article stripping is applied separately via `_strip_article()` in `_source_overlap_tokens`. Intersects token sets and bigram sets. Filters through allowlists.

**Blocking field:** No — `source_overlap` never modifies `residue["blocking"]` (the publication gate field). RC-A contract forbids promotion to a gate.

**Repair trigger:** Yes — `source_overlap` **does** trigger language repair when overlap tokens or phrases exist. The repair trigger condition is `residue["blocking"] or _source_overlap_before` (implemented since commit `075ec41`). Source overlap alone never authorizes acceptance; `_repair_field_decision` gates still decide per field.

**Why not a publication gate:** RC-A contract explicitly forbids promoting source overlap to a publication gate. Source overlap is measurement-only with respect to blocking. It affects repair invocation, not publication status.

**Source:** `app/ai/persian_lint.py:485-574` (`_source_overlap_tokens`)

### 2.2 Evaluation Results (PARTIALLY VERIFIED)

| Metric | Value | Classification |
|--------|-------|----------------|
| FPR | 0% | VERIFIED (40-entry eval set) |
| Recall | 0.95 | VERIFIED (19/20 leaks have overlap; 0/20 cleans) |
| Production trigger | Implemented (since commit `075ec41`) | Repair fires when overlap tokens/phrases exist; Production effectiveness not yet measured |

**Source:** `tests/fixtures/arabic_contamination/evaluation_set.json`, `docs/audits/minimal_correction_design/13_PHASE6_SOURCE_OVERLAP_REPAIR_TRIGGER_DESIGN.md`

## 3. Semantic Drift

### 3.1 Pattern: Paraphrase Instead of Translation

Model rewrites meaning instead of translating. Example: conditional ceasefire (`هدنة لا تقسّم السودان`) → vague comprehensive ceasefire (`هدنه شمله`).

**Detection:** Not directly detected by `detect_arabic_residue`. Detected by human review or semantic comparison.

**Mitigation:** Repair prompt includes "Keep every fact, number, name, role and attribution exactly as it is in the source and add nothing that the source does not say."

**Source:** `docs/audits/local_evidence_recovery/FOUR_MAJOR_DEFECTS_EVIDENCE.md` (Defect A), `app/ai/summarizer.py:_build_language_repair_prompt()`

### 3.2 Pattern: Negation Loss

Repair drops a denial (`نیست`, `نمی‌شود`) from the output.

**Detection:** `loses_negation(current, candidate)` in `_repair_field_decision()` (gate 6).

**Mitigation:** Gate rejects repair if negation count decreases.

**Source:** `app/ai/summarizer.py:_repair_field_decision()` (gate 6), `app/ai/faithfulness.py`

### 3.3 Pattern: Text Expansion

Repair grows the field beyond reasonable bounds (adds extra sentences).

**Detection:** `grown_limit = max(int(len(current) * 1.4), len(current) + 80)`. Gate 7 rejects if exceeded.

**Source:** `app/ai/summarizer.py:_repair_field_decision()` (gate 7)

## 4. Number and Entity Issues

### 4.1 Pattern: Ungrounded Numbers

Repair introduces a number not present in the original draft or source.

**Detection:** `_introduces_ungrounded_numbers(current, candidate, source)` in `_repair_field_decision()` (gate 4).

**Method:** Extracts numbers from `current + source` and checks if any number in `candidate` is not in that set.

**Source:** `app/ai/summarizer.py:_introduces_ungrounded_numbers()`, `app/ai/number_check.py`

### 4.2 Pattern: Canonical Name Misspelling

Arabic-origin names spelled with Arabic letters instead of Persian canonical forms (e.g., `طهران` instead of `تهران`, `واشنطن` instead of `واشنگتن`).

**Mitigation:** `canonicalize_approved_names()` applies 23 regex entries deterministically before storage. Idempotent.

**Rules include:** Putin, Trump, Xi Jinping, Shenzhen, APEC, Tehran, Washington, massacre→killing, intensification, naval force, colonialism, path, discoveries, guards, plus 4 Phase 1 fixes (SpaceX, Washington, commando, trial).

**Source:** `app/editorial/glossary.py:_CANONICAL_REPLACEMENTS`, `app/editorial/glossary.py:canonicalize_approved_names()`

### 4.3 Pattern: Stale Office Titles

Model uses "former president" for current office holders (e.g., "رئیس‌جمهور پیشین" for Trump).

**Detection:** `STALE_OFFICE_TITLES` + `_stale_title_findings()` in `persian_lint.py`. Only reports if text contains "ترامپ".

**Classification:** Log-only. Not a blocking condition. Post-hoc correction could corrupt historical news.

**Source:** `app/ai/persian_lint.py` (STALE_OFFICE_TITLES), `docs/EDITORIAL_PIPELINE.md` §8.3

## 5. Proper Noun Handling

### 5.1 Protected Proper Nouns

`_protected_proper_nouns()` returns a set of multi-word proper nouns from `ARABIC_ALLOWED_TOKENS` and glossary entries. These are never flagged as Arabic residue.

**Suppression rule:** A protected phrase's constituents are only suppressed when the full protected phrase is present.

**Source:** `app/ai/summarizer.py:_flagged_arabic_tokens()`, `app/ai/persian_lint.py:_protected_proper_nouns()`

### 5.2 Glossary System

`editorial/glossary.json` provides spelling guidance. Entries have:
- `id`, `kind` (person/place/organization/country/term/other)
- `canonical_fa`, `source_forms`, `variants_fa`
- `review_required` (never injected until human approves)
- `context_required` (guidance only, never auto-replaced)

**Injection:** Only entries whose source form appears in the article text. Names and terms injected as separate blocks with separate budgets (Phase P1).

**Source:** `app/editorial/glossary.py` (full module)

## 6. False Positive Risks

### 6.1 Lowering Blocking Threshold

If `blocking` were changed to fire on `al_tokens>=2` alone (without `markers>=2`):

| Record | Current | Would Become |
|--------|---------|-------------|
| `lex-veterans-affairs` (`القدامى`, `المحاربين`) | warn | block |
| `lex-doha-film-festival` (`الدوحة`, `السينمائي`) | warn | block |
| Any article with Arabic proper nouns | warn | block |

**Classification:** REJECTED by evidence. False-positive risk confirmed.

**Source:** `docs/audits/minimal_correction_design/12_PHASE5_ARABIC_RESIDUE_DETECTION_CALIBRATION.md` §7

### 6.2 Global Allowlisting

Allowlisting `البرهان`, `الدعم`, `السریع` individually would suppress them globally, including when they genuinely appear as untranslated Arabic.

**Classification:** REJECTED by evidence. Unsafe without per-context evidence.

**Source:** `docs/audits/minimal_correction_design/12_PHASE5_ARABIC_RESIDUE_DETECTION_CALIBRATION.md` §7.3