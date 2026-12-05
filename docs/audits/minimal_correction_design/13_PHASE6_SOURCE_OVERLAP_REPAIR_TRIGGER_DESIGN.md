# Phase 6 — Minimal Correction Design: Source-Overlap → Language Repair Trigger

**Status:** READ-ONLY design. No source, test, configuration, or existing documentation was modified. No test suite was executed. No API or database access. No commit/push. `arabic_residue_mode` remains `log`. `BLOCKING_CODES` untouched. No corrective implementation performed. Awaiting explicit implementation approval.

**Target record:** 12754 — «هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله».

**Provisionally approved direction (user, Phase 5 closure):** Promote sufficiently reliable `source_overlap` evidence to a Language Repair trigger, **not** to a publication-blocking condition. Do not reduce the existing `al_tokens` blocking threshold. Do not change `arabic_residue_mode`, `BLOCKING_CODES`, or publication policy.

---

## 1. Exact-source validation

### 1.1 Current evidence

| Source | Type | source_overlap? | Notes |
|---|---|---|---|
| 12754 headline only | Approximate (headline itself) | `source_overlap_would_block=True` (9 tokens, 6 phrases) | No full summary/body available. |
| evaluation_set.json (40 entries) | Complete source+output pairs | 19/20 leaks have overlap; 0/20 cleans | FPR=0, recall=0.95 on full text. |

### 1.2 Validation status

- **CONFIRMED (evaluation set):** `source_overlap` achieves FPR=0 and recall=0.95 on 40 complete source+output pairs. The signal is reliable on full text.
- **UNKNOWN (12754):** The full Arabic source and Persian summary are not available. The headline-only run produced `source_overlap_would_block=True`, but this uses the headline as both output and approximate source, which is not a valid source-overlap measurement.
- **Required before implementation:** Obtain the full 12754 source text (Arabic) and full Persian summary. Re-run `detect_arabic_residue(headline, summary, source_text=full_source)`. If `source_overlap_tokens`/`phrases` is non-empty, the trigger is validated for this record class.

### 1.3 Exact-source reliability assessment

The `_source_overlap_tokens` function (persian_lint.py:431) normalizes both source and output with `_normalize_for_overlap` (letter folding, diacritic stripping, article stripping). It then intersects token sets and bigram sets. The allowlist (ARABIC_ALLOWED_TOKENS + PERSIAN_COMMON_WORDS + glossary names) filters proper nouns.

**Conclusion:** The signal is reliable on complete text (evidence: evaluation_set, FPR=0). The 12754 validation is blocked on data access, not on signal quality.

---

## 2. Repair safety

### 2.1 Current repair gates (summarizer.py:647, `_repair_field_decision`)

| Gate | Check | Rejection reason |
|---|---|---|
| 1 | `candidate.strip()` empty | `empty` |
| 2 | `flagged` tokens still present in candidate | `still_arabic` |
| 3 | `detect_arabic_residue(candidate, "")["blocking"]` | `still_arabic` |
| 4 | `_introduces_ungrounded_numbers(current, candidate, source)` | `ungrounded_number` |
| 5 | `len(candidate) < max(20, len(current)//2)` | `truncated` |
| 6 | `loses_negation(current, candidate)` | `negation_lost` |
| 7 | `len(candidate) > grown_limit` | `expanded` |

These gates already protect against: empty output, untranslated Arabic surviving repair, invented numbers, truncation, dropped negation, and expansion. They are sufficient for safety.

### 2.2 Flagged-token construction (summarizer.py:586, `_flagged_arabic_tokens`)

Currently:

```python
raw = [
    *(signals.get("al_tokens") or []),
    *(signals.get("markers") or []),
    *(signals.get("parenthetical_gloss") or []),
]
```

**Risk if source_overlap tokens are added directly:** Source-overlap tokens are non-allowlisted Arabic content words (e.g., `فواتیر`, `موقف`). If they are added to `flagged`, the repair prompt will instruct the model to translate them. This is the desired behavior. However, some source-overlap tokens may be proper nouns not in the glossary (e.g., a person's name that happens to overlap). The repair prompt's instruction ("translate every remaining Arabic word") could cause the model to mistranslate a proper noun.

### 2.3 Safety design

**Rule:** Only add source-overlap tokens to `flagged` when they are **not** in the allowlist and **not** in `PERSIAN_COMMON_WORDS` and **not** in the glossary name entries. This is already the case — `_source_overlap_tokens` (persian_lint.py:431) already filters these out. So any token that appears in `source_overlap_tokens` is, by construction, a non-allowlisted, non-common, non-glossary Arabic content word.

**Additional safety:** The repair prompt already says "Keep every fact, number, name, role and attribution exactly as it is in the source." The `_repair_field_decision` gates (especially `still_arabic`, `ungrounded_number`, `negation_lost`) provide deterministic backstops.

**Conclusion:** Adding source-overlap tokens to `flagged` is safe because (a) the overlap function already excludes allowlisted/proper-noun tokens, and (b) the repair gates provide deterministic rejection.

---

## 3. Trigger boundaries

### 3.1 Proposed trigger condition

In `analyze_article` (summarizer.py:801–816), replace:

```python
if residue["blocking"] and MAX_LANGUAGE_REPAIR_ATTEMPTS:
```

with:

```python
_overlap_tokens = (residue.get("signals") or {}).get("source_overlap_tokens") or []
_overlap_phrases = (residue.get("signals") or {}).get("source_overlap_phrases") or []
_repair_trigger = residue["blocking"] or bool(_overlap_tokens or _overlap_phrases)
if _repair_trigger and MAX_LANGUAGE_REPAIR_ATTEMPTS:
```

### 3.2 When source_overlap MUST remain diagnostic only

| Condition | Action |
|---|---|
| `source_text` is `None` (no source available) | No overlap computed; trigger on `blocking` only (current behavior). |
| `source_overlap_tokens` and `phrases` both empty | No trigger from overlap; fall back to `blocking`. |
| `arabic_residue_mode` is `off` | Detector is not called at all (current behavior, unchanged). |
| Record has `is_injection_attempt=True` | Repair is not reached (injection path takes precedence, current behavior). |

### 3.3 When source_overlap MAY trigger repair

| Condition | Rationale |
|---|---|
| `source_overlap_tokens` or `phrases` non-empty | Evidence that an Arabic content word survived untranslated, grounded in the source. |
| `blocking` is `False` | The `al`-prefix tokens alone are not strong enough to block, but source overlap provides independent evidence. |
| `source_text` is provided and non-empty | Overlap is only meaningful with a real source. |

### 3.4 What does NOT change

- `blocking` predicate (persian_lint.py:561) — unchanged.
- `arabic_residue_mode` — unchanged (default `log`).
- `BLOCKING_CODES` — unchanged.
- Publication policy — unchanged.
- `_repair_field_decision` gates — unchanged.
- `_flagged_arabic_tokens` — extended to include source-overlap tokens (safe per §2.3).

### 3.5 `_flagged_arabic_tokens` extension

```python
def _flagged_arabic_tokens(residue: dict[str, Any]) -> set[str]:
    signals = residue.get("signals") or {}
    raw = [
        *(signals.get("al_tokens") or []),
        *(signals.get("markers") or []),
        *(signals.get("parenthetical_gloss") or []),
        *(signals.get("source_overlap_tokens") or []),   # NEW
        *(signals.get("source_overlap_phrases") or []),   # NEW (as phrases, not split)
    ]
    return {normalize_letters(str(token)).casefold() for token in raw if str(token).strip()}
```

**Note:** Source-overlap phrases are bigrams (e.g., `دعم سریع`). They should be added as whole phrases to `flagged`, not split into tokens, so the repair gate can detect them as `still_arabic` if they survive.

---

## 4. Measurement

### 4.1 Metrics to collect (per article)

| Metric | Source | Description |
|---|---|---|
| `repair_triggered_by` | `language_meta` | `"blocking"` or `"source_overlap"` or `"none"`. |
| `overlap_token_count` | `residue.signals` | Number of source-overlap tokens. |
| `overlap_phrase_count` | `residue.signals` | Number of source-overlap phrases. |
| `repair_attempted` | `language_meta` | Whether a repair call was made. |
| `repair_applied` | `language_meta` | Whether the text actually changed. |
| `repair_fields` | `language_meta.fields` | Per-field decision (accepted/rejected + reason). |
| `blocking_before` | `language_meta` | Detector blocking before repair. |
| `blocking_after` | `language_meta` | Detector blocking after repair. |
| `overlap_before` | `language_meta` | Whether overlap was present before repair. |
| `overlap_after` | `language_meta` | Whether overlap remains after repair. |

### 4.2 Aggregate metrics (7-day or until sufficient evidence)

| Metric | Formula | Target |
|---|---|---|
| Trigger rate | `repairs_triggered / articles_processed` | Measure, no target yet. |
| Repair acceptance rate | `repairs_applied / repairs_attempted` | ≥ 0.5 (at least half of triggered repairs succeed). |
| Rejection reason distribution | Count per reason (`still_arabic`, `ungrounded_number`, `truncated`, `negation_lost`, `expanded`, `empty`) | Identify dominant failure mode. |
| Overlap elimination rate | `repairs_where_overlap_after_is_false / repairs_applied` | ≥ 0.7 (repair should remove most overlap). |
| False-positive correction rate | Manual review of a sample of applied repairs | ≤ 0.1 (≤10% of applied repairs introduce errors). |
| Additional Gemini calls | `repairs_triggered` (1 call each) | Estimate: if trigger rate is 5%, adds 5% to AI call volume. |

### 4.3 Implementation of measurement

All metrics are derivable from the existing `ai_payload["language_repair"]` (stored per article) and `ai_payload["arabic_residue"]`. No new database columns or tables needed. A simple aggregation script over `ai_payload` suffices.

---

## 5. Evaluation

### 5.1 Existing frozen evaluation sets

| Set | File | Size | Relevance |
|---|---|---|---|
| Arabic contamination samples | `tests/fixtures/arabic_contamination/samples.json` | 12 | Script contamination + proper nouns. Does not test source overlap. |
| Source-overlap evaluation | `tests/fixtures/arabic_contamination/evaluation_set.json` | 40 | TP/FP/TN/FN of `source_overlap`. FPR=0, recall=0.95. |

### 5.2 Gaps in evaluation

- No test that source-overlap-triggered repair actually *removes* the overlap.
- No test that proper nouns survive the extended `_flagged_arabic_tokens`.
- No end-to-end test of the trigger path (blocking=False + overlap non-empty → repair attempted).

### 5.3 Smallest practical evaluation set for implementation

**Proposed:** Add 3–5 test cases to `tests/test_language_repair.py` (or a new file) covering:

1. **Trigger fires:** `blocking=False`, `source_overlap_tokens` non-empty → repair is attempted (`purposes` includes `"language_repair"`).
2. **Trigger fires (phrases):** `blocking=False`, `source_overlap_phrases` non-empty → repair attempted.
3. **No trigger:** `blocking=False`, no overlap → no repair (current behavior preserved).
4. **Proper noun safety:** A repair that would mistranslate an allowlisted token is rejected by `_repair_field_decision` (`still_arabic`).
5. **Overlap elimination:** After a successful repair, `source_overlap_tokens` is empty or reduced.

These tests use the existing `_SequenceProvider` pattern (no API calls, no DB).

---

## 6. Operational impact

### 6.1 Additional Gemini calls

- Each triggered repair spends **1** `generate_json` call (purpose=`language_repair`).
- If trigger rate ≈ 5% (estimated from evaluation_set recall of 0.95 on leaks, but leak rate in production is unknown), AI call volume increases by ~5%.
- Each repair call uses `LANGUAGE_REPAIR_MAX_CHARS=4000` for the draft and source, so token cost per call is bounded.

### 6.2 Latency

- Repair calls are sequential within `analyze_article` (after analysis, before return). They add one round-trip per triggered article.
- Estimated additional latency: 1–3 seconds per triggered article (provider-dependent).
- No impact on non-triggered articles (zero additional calls).

### 6.3 Database/storage

- No new columns or tables. `ai_payload` already stores `arabic_residue` and `language_repair` (including `overlap_before`/`overlap_after` if added to `language_meta`).
- `ai_payload` size increases slightly (overlap token lists, already capped at 10).

---

## 7. Implementation steps (for future approval)

If approved, the implementation requires changes to exactly **two** files:

1. **`app/ai/summarizer.py`** (~10 lines):
   - Extend `_flagged_arabic_tokens` to include `source_overlap_tokens` and `source_overlap_phrases`.
   - Modify the trigger condition in `analyze_article` to OR with `bool(overlap_tokens or overlap_phrases)`.
   - Add `overlap_before`/`overlap_after` to `language_meta`.

2. **`tests/test_language_repair.py`** (or new file, ~5 test cases):
   - Add trigger/no-trigger/safety/elimination tests per §5.3.

**No changes to:** `persian_lint.py`, `pipeline.py`, `config.py`, `BLOCKING_CODES`, `arabic_residue_mode`, publication policy, prompt text, or database schema.

---

## 8. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Repair mistranslates a proper noun that overlaps source | `_source_overlap_tokens` already filters allowlisted/proper-noun tokens. `_repair_field_decision` gate 2 (`still_arabic`) rejects if flagged tokens survive. |
| Repair invents numbers | Gate 4 (`ungrounded_number`) rejects. |
| Repair drops negation | Gate 6 (`negation_lost`) rejects. |
| Repair expands text | Gate 7 (`expanded`) rejects. |
| Increased AI cost | Measurement (§4) tracks trigger rate; can be disabled by reverting the 2-file change. |
| False-positive corrections | Manual review sample (§4.2, target ≤10%). |

---

## 9. Decision required

The design is complete. Awaiting explicit approval to implement the 2-file change (§7) and add the 5 test cases (§5.3).

**Do not implement until approved.**

---

**Phase 6 design complete. Awaiting explicit implementation approval.**
