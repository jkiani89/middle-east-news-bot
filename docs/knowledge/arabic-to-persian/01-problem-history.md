# 01 — Problem History

## 1. Original Problem

Persian output from Gemini models contained untranslated Arabic words and phrases. The problem manifested in three forms:

1. **Arabic script contamination**: Arabic function words (`وقال`, `اعلن`, `بحسب`, `خلال`, `هذا`) surviving in Persian output.
2. **Arabic proper nouns retained**: Military unit names (`قوات الدعم السریع`), person names (`البرهان`), and titles appearing in Arabic instead of Persian transliteration.
3. **Semantic drift**: Model paraphrasing instead of translating — e.g., conditional ceasefire (`هدنة لا تقسّم السودان`) becoming vague comprehensive ceasefire (`هدنه شمله`).

**Source:** `docs/audits/local_evidence_recovery/FOUR_MAJOR_DEFECTS_EVIDENCE.md`, `docs/audits/minimal_correction_design/01_FOUR_DEFECTS_REMEDIATION_DESIGN.md`

## 2. Historical Investigation

### Phase Y-3 (Initial Gate) — Commit `d54046a`
- Added Arabic-to-Persian terminology block to prompt (Phase P1).
- Added untranslated-Arabic gate (`detect_arabic_residue`) as diagnostic.
- `ARABIC_ALLOWED_TOKENS`: 7 clubs/outlets (`الجزیره`, `الاهلی`, `الهلال`, `النصر`, `الاتحاد`, `الشباب`).
- `ARABIC_FUNCTION_WORDS`: Arabic function words that indicate untranslated content.
- `arabic_residue_mode` default: `"log"` (record only, no publish effect).

### Phase Y-4 (Repair) — Commit `3f00cf8`
- Added `_attempt_repair()` and `_repair_field_decision()` in `app/ai/summarizer.py`.
- Bounded retranslation prompt (`_build_language_repair_prompt`).
- 7 per-field gates: empty, still_arabic, ungrounded_number, truncated, negation_lost, expanded, accepted.
- Fields decided independently (headline can be accepted while summary rejected).

### Phase 6 (Source Overlap) — Commit `075ec41`
- Added `_source_overlap_tokens()` in `app/ai/persian_lint.py` (RC-A).
- Source-overlap detection: token/phrase overlap between Arabic source and Persian output.
- **Design decision**: Source overlap never changes `residue["blocking"]` (publication gate field), but **does** trigger language repair when overlap tokens/phrases exist (implemented since `075ec41`).
- Evaluation: FPR=0, recall=0.95 on 40 complete source+output pairs.

### Phase 14 (Language Repair Audit)
- Audit: `docs/audits/v2_final_readiness/PHASE14_LANGUAGE_REPAIR_AUDIT.md`
- Experiment plan: `docs/audits/v2_final_readiness/PHASE14_REPAIR_EXPERIMENT_PLAN.md`
- Verified repair prompt construction and field-level decisions.

### Phase 18 (Faithfulness)
- Added `loses_negation()` check in `_repair_field_decision`.
- Added `grown_limit` check (repair cannot expand field beyond 1.4× original + 80 chars).
- Fixed: before Phase 18, a repair could drop a denial or grow the field and still pass.

### Phase 19 (Arabic Contamination Audit)
- Audit: `docs/audits/v2_final_readiness/phase19_arabic_contamination_audit/`
- Root cause fix report: `ARABIC_CONTAMINATION_ROOT_CAUSE_FIX_REPORT.md`
- Pilot 3 human review package: `PILOT_3_HUMAN_REVIEW_PACKAGE.md`
- Verified: `ARABIC_ALLOWED_TOKENS` allowlist prevents false positives on proper nouns.

### Phase 20-A (Repair Gate) — Commits `b325be9`, `3f25694`, `d35854d`, `075df1b`, `4a708e8`, `b3cc34e`
- Two-attempt recovery: Attempt 1 (current provider) → Attempt 2 (fallback model).
- `arabic_residue_blocked` status for Publication Gate.
- Enriched `flag_alerts` with recovery metadata.
- Repair metadata preservation fix (b3cc34e): attempt 1's `fields` preserved when attempt 2 runs.
- Merged to main via PR #30 (`e96a9cc`).

## 3. Root Cause Analysis — Record 12754

**Target:** Article "هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله"

| Defect | Description | Classification |
|--------|-------------|----------------|
| A (CONFIRMED) | Paraphrase: conditional ceasefire (`هدنة لا تقسّم السودان`) → vague comprehensive ceasefire (`هدنه شمله`) | VERIFIED |
| B (CONFIRMED) | Arabic proper nouns retained: `قوات الدعم السریع`, `البرهان` instead of Persian forms | VERIFIED |
| C (CONFIRMED) | `al_tokens` reported: `البرهان`, `الدعم`, `السریع` | VERIFIED (reproduced) |
| D (CONFIRMED) | `blocking=False`, `score=2`, `level=warn` for reconstructed headline+summary | VERIFIED (reproduced) |
| E (UNKNOWN) | Whether full summary contains ≥2 Arabic function words (would flip blocking to True) | UNKNOWN — full text unavailable |
| F (UNKNOWN) | Whether repair was triggered for actual stored article | UNKNOWN — `ai_payload` not accessible |

**Source:** `docs/audits/minimal_correction_design/11_PHASE_ARABIC_RESIDUE_READ_ONLY.md` §3–§4

### Detector Behavior for 12754 (Reproduced)

```
Input: headline = "هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله"
       summary = "" (empty in reconstruction)
```

| Signal | Value |
|--------|-------|
| `al_tokens` | `["البرهان", "الدعم", "السریع"]` |
| `markers` | `[]` |
| `parenthetical_gloss` | `[]` |
| `leak_phrases` | `[]` |
| `foreign_script` | `[]` |
| `score` | 2 |
| `blocking` | `False` |
| `level` | `"warn"` |
| `source_overlap_would_block` | `False` (no source) / `True` (with approximate source) |

**Blocking predicate:** `bool(gloss) or bool(foreign) or (len(markers) >= 2 and len(al_tokens) >= 1)`

Since `markers=[]`, `blocking=False` regardless of `al_tokens` count. This is **intentional design** (precision over recall).

### 12754 Status Classification

**Classification:** `Repair trigger not demonstrated — blocking status UNKNOWN`

**Rationale:** Full summary and `ai_payload` are unavailable. The reconstructed headline+summary yields `blocking=False`, but the actual stored summary may differ. The ROOT_CAUSE_MATRIX label "language_repair may fail" is inaccurate for this record — it should read "repair not triggered (blocking=False) or trigger status unknown."

**Source:** `docs/audits/minimal_correction_design/11_PHASE_ARABIC_RESIDUE_READ_ONLY.md` §8

## 4. Detection Architecture

### `detect_arabic_residue()` — `app/ai/persian_lint.py:575`

Six signals computed:

| Signal | Source | Blocking? |
|--------|--------|-----------|
| `markers` | Arabic function words (`ARABIC_FUNCTION_WORDS`) | Yes (≥2 + al_tokens≥1) |
| `al_tokens` | `ال`-prefixed tokens (`_al_shaped`) | No (weak signal, +1 score) |
| `parenthetical_gloss` | Self-gloss patterns (`_parenthetical_gloss_hits`) | Yes (any) |
| `leak_phrases` | Multi-word Arabic leaks (`ARABIC_LEAK_PHRASES`) | No (+2 score) |
| `foreign_script` | Non-Arabic script (`FOREIGN_SCRIPT_RANGES`) | Yes (any) |
| `source_overlap` | Arabic source words in Persian output (`_source_overlap_tokens`) | No (does not change `blocking` field; triggers repair) |

**Scoring weights:**

| Condition | Points |
|-----------|--------|
| `gloss` non-empty | +3 |
| `foreign` non-empty | +3 |
| `leaks` non-empty | +2 |
| `len(markers) >= 2` | +2 |
| `len(al_tokens) >= 2` | +1 |
| `density >= 0.15` | +1 |

**Level mapping:** `blocking=True` → `"block"`; `score>=2` → `"warn"`; `score==1` → `"log"`; else `"none"`.

**Source:** `docs/audits/minimal_correction_design/12_PHASE5_ARABIC_RESIDUE_DETECTION_CALIBRATION.md` §3

## 5. Allowlist Design

### `ARABIC_ALLOWED_TOKENS` (7 entries)
`الجزیره`, `الجزیره‌نت`, `الاهلی`, `الهلال`, `النصر`, `الاتحاد`, `الشباب`

These are correct Persian usage of Arabic-origin club/outlet names. They must never be reported as `al_tokens`.

### `PERSIAN_COMMON_WORDS` (large set)
Persian words/loans identical to Arabic. Prevents false positives on common vocabulary.

### `PERSIAN_AL_WORDS`
Persian words that merely start with `ال` (`البته`, `التماس`, …). Prevents false positives on Persian words.

**Source:** `app/ai/persian_lint.py:136-148`, `app/ai/persian_lint.py:285-399`

## 6. Source Overlap (RC-A)

### `_source_overlap_tokens()` — `app/ai/persian_lint.py:485`

Computes token/phrase overlap between Arabic source and Persian output. Normalizes both with `_normalize_for_overlap` (letter folding, diacritic stripping). Article stripping is applied separately via a nested `_strip_article()` function. Intersects token sets and bigram sets. Filters through allowlists (`ARABIC_ALLOWED_TOKENS`, `PERSIAN_COMMON_WORDS`, glossary names).

**Evaluation results:**

| Metric | Value | Source |
|--------|-------|--------|
| FPR | 0% | `tests/fixtures/arabic_contamination/evaluation_set.json` (40 entries) |
| Recall | 0.95 | Same (19/20 leaks have overlap; 0/20 cleans) |
| `source_overlap_would_block` | True (with source) | Diagnostic only |

**Design decision (RC-A):** Source overlap is **never** allowed to change `residue["blocking"]` (the publication gate field). It is measurement-only with respect to blocking. However, source overlap **does** trigger language repair when overlap tokens or phrases exist (implemented since commit `075ec41`). Promoting source overlap to a publication gate requires separate approval (see OD-1 in `09-open-issues.md`).

**Source:** `docs/audits/minimal_correction_design/13_PHASE6_SOURCE_OVERLAP_REPAIR_TRIGGER_DESIGN.md` §1-§3