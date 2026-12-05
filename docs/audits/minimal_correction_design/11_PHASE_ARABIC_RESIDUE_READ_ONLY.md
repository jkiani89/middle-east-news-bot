# Phase READ-ONLY — Arabic Residue / Language Repair Investigation (Record 12754)

**Status:** READ-ONLY. No source, test, configuration, or existing documentation was modified. No test suite was executed. No API or database access. No commit/push. `arabic_residue_mode` remains `log`. `BLOCKING_CODES` untouched. No corrective implementation performed.

**Target record:** 12754 — «هدنه شمله» + Arabic residue «قوات الدعم السريع» / «البرهان».

**Branch:** `freebuff/lxml-pip`, HEAD `5db4f4aa1af0c08d4e3cae83affc039f567c7de6`. Dirty tree (≈60 entries) preserved; no new git changes introduced by this investigation beyond this new report file.

---

## 1. Scope and constraints honored

- Investigated only the execution path: `detect_arabic_residue` → `language_repair` → `_repair_field_decision`.
- No edits to `app/ai/persian_lint.py`, `app/ai/summarizer.py`, `app/processors/pipeline.py`, `app/config.py`, or any test.
- Reproduction performed by importing the real functions in a read-only Python invocation (no model call, no DB).
- Evidence classification used throughout: **CONFIRMED / LIKELY / UNKNOWN**.

---

## 2. Execution path (code-derived)

### 2.1 Stage A — `detect_arabic_residue` (summarizer)

File: `app/ai/summarizer.py`, lines 796–803:

```python
_source_text = f"{title or ''}\n{(body or '')[:MODEL_BODY_CHAR_LIMIT]}"
residue = detect_arabic_residue(
    analysis.headline_fa, analysis.summary_fa, source_text=_source_text
)
```

`MODEL_BODY_CHAR_LIMIT = 16000` (shared with prompt). `residue` is stored in `analysis._prompt_meta["language_repair"]` as `blocking_before`, `source_overlap_before`, `signals`.

**Trigger condition** (line 816): `if residue["blocking"] and MAX_LANGUAGE_REPAIR_ATTEMPTS:` where `MAX_LANGUAGE_REPAIR_ATTEMPTS = 1` (line 33). So repair fires **only when `residue["blocking"] is True`**. `arabic_residue_mode` does **not** gate the repair call; it only gates pipeline status/alerts (§5).

### 2.2 Stage B — `language_repair` (bounded, 1 attempt)

File: `app/ai/summarizer.py`, lines 816–890. Only entered when `residue["blocking"]` is True. Steps:

1. `ai_provider.generate_json(..., purpose="language_repair", ...)` with `_build_language_repair_prompt(analysis, residue, title, body)`.
2. `_normalize_model_payload(repair_data)`.
3. Require **both** `headline_fa` and `summary_fa` as non-empty strings in `supplied` (line 846–850); else `rejection = "repair payload must supply both headline_fa and summary_fa"`.
4. Validate `NewsAnalysis.model_validate({**analysis.model_dump(), **supplied})`; on `ValidationError`, `rejection = str(exc)[:200]`.
5. `_normalize_structured_names(candidate)`.
6. For each field in `("headline_fa", "summary_fa")`: call `_repair_field_decision(current, candidate, source_text, flagged)` where `flagged = _flagged_arabic_tokens(residue)` (line 862). Collect `updates` only for accepted fields.
7. `changed = {field: value for field, value in updates.items() if value != getattr(analysis, field)}`. `merged = analysis.model_copy(update=changed) if changed else analysis`. "applied" means text actually changed.
8. `after = detect_arabic_residue(merged.headline_fa, merged.summary_fa, source_text=_source_text)` stored as `blocking_after`, `signals_after`.
9. `analysis = merged`.

`source_text` for `_repair_field_decision` is recomputed as `f"{title or ''}\n{(body or '')[:MODEL_BODY_CHAR_LIMIT]}"` (line 860), same as `_source_text`.

### 2.3 Stage C — `_repair_field_decision` rejection gates

File: `app/ai/summarizer.py`, lines 647–676. Returns `(accepted: bool, reason: str)`. Gates in order:

| # | Gate | Condition | Reason |
|---|------|-----------|--------|
| 1 | empty | `not candidate.strip()` | `"empty"` |
| 2 | still_arabic (flagged token overlap) | `flagged and words & flagged` where `words = {normalize_letters(w).casefold() for w in candidate.split()}` | `"still_arabic"` |
| 3 | still_arabic (detector blocking) | `detect_arabic_residue(candidate, "")["blocking"]` | `"still_arabic"` |
| 4 | ungrounded_number | `_introduces_ungrounded_numbers(current, candidate, source_text)` | `"ungrounded_number"` |
| 5 | truncated | `len(candidate.strip()) < max(20, len(current.strip()) // 2)` | `"truncated"` |
| 6 | negation_lost | `loses_negation(current, candidate)` (from `app/ai/faithfulness.py`) | `"negation_lost"` |
| 7 | expanded | `len(candidate.strip()) > max(int(len(current.strip()) * 1.4), len(current.strip()) + 80)` | `"expanded"` |

Otherwise `("accepted", "accepted")`.

`_introduces_ungrounded_numbers` (lines 633–644): any number in `candidate` (via `extract_numbers`) whose value is not in `extract_numbers(f"{before}\n{source}")` values → True (gate fires). `extract_numbers` from `app/ai/number_check.py`.

`loses_negation` (faithfulness.py): `negation_count(after) < negation_count(before)` using regex over negation markers.

### 2.4 `_flagged_arabic_tokens`

File: `app/ai/summarizer.py`, lines 595–600. Builds the set from `residue["signals"]`: `al_tokens`, `markers`, `parenthetical_gloss`, each passed through `normalize_letters(...).casefold()`. These are the tokens the repair is told to translate (embedded in `_build_language_repair_prompt` as `hint`).

---

## 3. Detector reproduction — Record 12754

### 3.1 Reconstructed inputs

From `docs/audits/minimal_correction_design/01_FOUR_DEFECTS_REMEDIATION_DESIGN.md` (forensic table) and `docs/audits/local_evidence_recovery/FOUR_MAJOR_DEFECTS_EVIDENCE.md`:

- **Headline (observed):** `هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله`
- **Summary (observed, partial):** `به گزارش الجزیره عربی، عبدالفتاح البرهان ... نیروهای پشتیبانی سریع ... آتش‌بس که به تجزیه کشور منجر نشود ...` (full text not available — see §7)
- **Original Arabic title (DS-C):** `البرهان يتوعد مساندي الدعم السريع بثمن "باهظ" وقوى تدعو لهدنة لا تقسّم السودان`

### 3.2 Reproduction command

```bash
cd <project-root>
PYTHONPATH=. python - <<'PY'
import json
from app.ai.persian_lint import detect_arabic_residue

headline = "هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله"
summary  = "به گزارش الجزیره عربی، عبدالفتاح البرهان نیروهای پشتیبانی سریع آتش‌بس که به تجزیه کشور منجر نشود"
source   = 'البرهان يتوعد مساندي الدعم السريع بثمن "باهظ" وقوى تدعو لهدنة لا تقسّم السودان'

print("WITHOUT source_text:")
print(json.dumps(detect_arabic_residue(headline, summary), ensure_ascii=False, indent=2))
print("WITH source_text=title:")
print(json.dumps(detect_arabic_residue(headline, summary, source_text=source), ensure_ascii=False, indent=2))
PY
```

### 3.3 Raw output (WITHOUT source_text)

```json
{
  "level": "log",
  "score": 1,
  "blocking": false,
  "signals": {
    "markers": [],
    "al_tokens": [
      "البرهان",
      "الدعم",
      "السریع"
    ],
    "parenthetical_gloss": [],
    "leak_phrases": [],
    "foreign_script": [],
    "source_overlap_tokens": [],
    "source_overlap_phrases": [],
    "marker_density": 0.0938
  },
  "source_overlap_would_block": false
}
```

### 3.4 Raw output (WITH source_text = Arabic title)

```json
{
  "level": "log",
  "score": 1,
  "blocking": false,
  "signals": {
    "markers": [],
    "al_tokens": [
      "البرهان",
      "الدعم",
      "السریع"
    ],
    "parenthetical_gloss": [],
    "leak_phrases": [],
    "foreign_script": [],
    "source_overlap_tokens": [
      "برهان",
      "سریع"
    ],
    "source_overlap_phrases": [
      "دعم سریع"
    ],
    "marker_density": 0.0938
  },
  "source_overlap_would_block": true
}
```

### 3.5 Allowlist behavior (CONFIRMED)

`ARABIC_ALLOWED_TOKENS` (`app/ai/persian_lint.py`, lines 116–126) contains only: `الجزیره`, `الجزیره‌نت`, `الاهلی`, `الهلال`, `النصر`, `الاتحاد`, `الشباب`.

- `الجزیره` → allowed (present in summary "به گزارش الجزیره عربی" → not reported).
- `البرهان`, `الدعم`, `السریع` → **not allowed** → reported as `al_tokens`.
- `قوات` (in headline) is not an `_al_shaped` token (does not start with `ال`/`بال`/… prefixes) → not in `al_tokens`. It is reported only via source-overlap (not in source verbatim as standalone → filtered out; source has `مساندي الدعم السريع`, no standalone `قوات`).

Additional allowlists consulted inside `_source_overlap_tokens` (measurement only, not a gate): `PERSIAN_COMMON_WORDS` (large Persian/loan set), `ARABIC_ALLOWED_TOKENS`, and glossary name entries (`app/editorial/glossary.py::load_glossary`, `usable_entries()` for kinds person/place/organization/country/other). These suppress proper nouns and everyday Persian words. `برهان` and `سریع` survive because they are not in those allowlists and have no Persian-specific letters (`پچژگ`).

### 3.6 Blocking condition analysis (CONFIRMED for this input shape)

`blocking = bool(gloss) or bool(foreign) or (len(markers) >= 2 and len(al_tokens) >= 1)`.

For the reconstructed 12754 headline+summary: `markers=[]`, `gloss=[]`, `foreign=[]`, `al_tokens=3`. Therefore **`blocking = False`**, `score = 1` (from `len(al_tokens) >= 2 → +1`), `level = "log"`.

**Important boundary:** blocking flips to `True` if the full summary contains ≥2 Arabic function words from `ARABIC_FUNCTION_WORDS` (e.g., `وقال`, `اعلن`, `بحسب`, `خلال`, `هذا`). A worst-case test confirmed: injecting `وقال مسؤول ان هذا جيد.` into the summary makes `markers=['هذا','وقال']`, `blocking=True`, `score=3`, `level=block`. Whether the actual stored summary for 12754 contained such markers cannot be verified (full text unavailable — §7). The observed DS-A evidence lists only `al_tokens_suspect`, not markers.

---

## 4. Language repair execution for 12754

### 4.1 Trigger decision

Because `residue["blocking"]` is `False` for the reconstructed input (§3.6), the guard in `analyze_article` (line 816) is **not satisfied**. Therefore:

- **No `language_repair` model call is made** for 12754.
- `_repair_field_decision` is **not invoked**.
- `language_meta["applied"]` remains `False` (default), `attempted` not set, `blocking_before = False`.
- No `repair_rejected` entry.

This is consistent with the code contract: `MAX_LANGUAGE_REPAIR_ATTEMPTS = 1` but gated on `residue["blocking"]`.

### 4.2 What would happen if blocking were True (for reference only)

If the full summary contained ≥2 markers (§3.6 boundary), repair would fire and could be rejected by any of the 7 gates in §2.3. The flagged set passed to `_repair_field_decision` would be `_flagged_arabic_tokens(residue)` = normalized forms of `al_tokens` + `markers` + `parenthetical_gloss` = `{البرهان, الدعم, السریع}` (normalized/casefolded). Gate 2 (`still_arabic` flagged overlap) would reject any candidate field still containing those tokens. Gate 3 (`detect_arabic_residue(candidate, "")["blocking"]`) would reject if the repaired field still blocks (e.g., gloss/foreign/markers+al_tokens). The remaining gates (ungrounded_number, truncated, negation_lost, expanded) apply per field independently.

The repair prompt (`_build_language_repair_prompt`) embeds the flagged tokens as `hint` (first 300 chars) and wraps source + draft as untrusted data.

---

## 5. Pipeline stage — `arabic_residue_mode` and publishing

File: `app/processors/pipeline.py`, lines 943–948 (detection) and 1126–1128 (status branch).

- Detection (line 943): `detect_arabic_residue(result.headline_fa, result.summary_fa, source_text=f"{article.title}\n{article.original_text}")`. Result stored in `payload_dict["arabic_residue"]`.
- Source-overlap WARN (lines 952–962): if `source_overlap_tokens` or `source_overlap_phrases` non-empty → `logger.warning(...)` with counts/lists. **Diagnostic only, no publish effect.**
- Status branch (line 1126): `elif settings.arabic_residue_mode == "block" and arabic_residue["blocking"]:` → sets `article.status = "flagged_for_review"`, appends a flag alert with `reason="arabic_residue"`, creates a parked `Event` tagged `[FLAGGED: AR]`.

Config: `app/config.py` line 167: `arabic_residue_mode: Literal["off","log","warn","block"] = "log"`.

For 12754:
- `arabic_residue_mode = "log"` (default, preserved).
- `arabic_residue["blocking"] = False` (§3.6).
- Therefore: **no status change**, no flag alert, no parked event. Article proceeds through the normal pipeline (number_check/coverage_check branches separately).
- Source-overlap WARN **would fire** for 12754 (tokens `برهان`, `سریع`; phrase `دعم سریع`) → a structured warning is logged, but publishing is unaffected (RC-A diagnostic, measurement-only).

---

## 6. Correlation with DS-A / DS-C / ROOT_CAUSE_MATRIX

### 6.1 DS-A (observed)

From `docs/audits/local_evidence_recovery/FOUR_MAJOR_DEFECTS_EVIDENCE.md` and `docs/audits/minimal_correction_design/01_FOUR_DEFECTS_REMEDIATION_DESIGN.md`:

- Observed headline: `هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله`.
- Observed `number_status`: mismatch, `number_unmatched = 1`.
- Observed `al_tokens_suspect`: `{البرهان, الدعم, السریع, الجزیره, البرهان،}` (matches detector's `al_tokens` subset; `الجزیره` allowed).
- Observed `arabic_char_hits`: 0 (prior parsing was wrong; orthography guard passed).
- Observed `model_name`: `gemini-3.5-flash-lite`.
- Observed `content_quality`: `full_text`.
- Defect A (CONFIRMED): paraphrase «هدنه شمله» shifts conditional ceasefire («هدنة لا تقسّم السودان») into vague comprehensive ceasefire.
- Defect B (CONFIRMED): Arabic proper-noun tokens «قوات الدعم السريع», «البرهان» retained instead of Persian forms (summary already uses «عبدالفتاح البرهان», «نیروهای پشتیبانی سریع»).

### 6.2 DS-C (source)

Original Arabic title: `البرهان يتوعد مساندي الدعم السريع بثمن "باهظ" وقوى تدعو لهدنة لا تقسّم السودان`. Full article body not available locally (§7). The detector's source-overlap comparison uses the full article text in production (`article.original_text`), not just the title; our reproduction used only the title, so production overlap may be richer.

### 6.3 ROOT_CAUSE_MATRIX

`docs/audits/local_evidence_recovery/ROOT_CAUSE_MATRIX.md` row 12754: `arabic_residue_mode=log → فقط ثبت، block نمی‌کند؛ language_repair ممکن است fail شود`; evidence `number_status=mismatch, al_tokens suspect`; label `CONFIRMED (شواهد) / LIKELY (علت)`.

Our code-derived finding refines this: for the reconstructed headline+summary, `blocking=False` so language_repair is **not even attempted** (not "attempted and failed"). The "may fail" clause applies only to cases where blocking is True. Whether 12754's stored summary pushed blocking to True is UNKNOWN (§3.6, §7).

---

## 7. Evidence boundaries (UNKNOWN / limitations)

1. **Full summary text not available.** Only a partial summary (`به گزارش الجزیره عربی، عبدالفتاح البرهان ...`) is recorded. The `markers` count, and therefore `blocking`, cannot be confirmed for the actual stored output. Classification of repair trigger for 12754 is **UNKNOWN**; LIKELY False given the partial summary is Persian prose with no visible Arabic function words.
2. **Full article body not available** (DS-C block not stored locally). Production source-overlap uses `article.original_text`; our reproduction used only the Arabic title. Production overlap may include additional tokens/phrases.
3. **No live model environment.** API keys unset; no `language_repair` call could be observed. The repair path is reasoned from code + tests only.
4. **No DB/production access.** Cannot retrieve the stored `ai_payload` for 12754 to confirm `blocking_before`/`signals`.
5. **`event_title_fa`** (`هشدار البرهان به حامیان قوات الدعم السریع ودعوه قوی سودانیه لهدنه`) is not fed to `detect_arabic_residue` (only `headline_fa` + `summary_fa`). It is not covered by this detector; any Arabic residue in event_title is outside this path.
6. **`_repair_field_decision` was not exercised** for 12754 (repair not triggered). Its gates are documented from code + tests, not from a 12754 run.

---

## 8. Evidence classification summary

| Claim | Classification |
|-------|----------------|
| `detect_arabic_residue` reports `al_tokens = {البرهان, الدعم, السریع}` for 12754 headline | CONFIRMED (reproduced) |
| `الجزیره` is allowlisted and not reported | CONFIRMED (code + reproduction) |
| `blocking = False`, `score = 1`, `level = "log"` for reconstructed headline+summary | CONFIRMED (reproduced) |
| `source_overlap_tokens = [برهان, سریع]`, `source_overlap_phrases = [دعم سریع]`, `source_overlap_would_block = True` | CONFIRMED (reproduced, title-only source) |
| No `language_repair` call for 12754 given `blocking=False` | CONFIRMED (code logic) |
| `_repair_field_decision` not invoked for 12754 | CONFIRMED (code logic) |
| No pipeline status change / no flag alert for 12754 under `arabic_residue_mode=log` | CONFIRMED (code logic) |
| Source-overlap WARN is logged for 12754 (diagnostic only) | CONFIRMED (code logic) |
| Full summary contained ≥2 Arabic function words → would flip blocking to True | UNKNOWN (full text unavailable) |
| Repair execution/decision for 12754 (if blocking were True) | UNKNOWN (not triggered; would depend on model output) |
| Whether production source-overlap is richer than title-only | LIKELY (body available in production) |
| Root cause label "language_repair may fail" | LIKELY (applies only when blocking=True; not confirmed for 12754) |

---

## 9. Smallest plausible correction (READ-ONLY recommendation, not implemented)

Consistent with prior phases: the path's defects are **measurement/gating**, not a crash. The two actionable observations, for future approval only:

1. **Detection sensitivity:** `al_tokens` alone never blocks (`blocking` requires `markers≥2 AND al_tokens≥1`, or gloss, or foreign). For 12754, only `al_tokens` are present → `level=log`, no repair. If the editorial goal is to translate `قوات الدعم السريع`/`البرهان`, either the prompt must instruct it (rule 12/12.1/12.2) or the allowlist/post-processing must be extended with human-approved canonical forms. Do **not** auto-strip `ال` (would corrupt `الجزیره`, `الاهلی`, etc.).
2. **Repair trigger is binary on `blocking`.** Source-overlap hits (`source_overlap_would_block=True`) are diagnostic only and do not trigger repair. Expanding the trigger would change WARN semantics and spend model calls; requires separate approval, frozen eval set, and tests.
3. **`arabic_residue_mode` default `log`** means even a `blocking=True` result does not park the article. Changing the default is a publishing-policy decision requiring explicit approval.

No code change is proposed or made here. Corrective implementation requires separate explicit approval.

---

## 10. Verification performed

- Imported `app.ai.persian_lint` and `app.ai.summarizer` functions; ran read-only Python invocations. No test suite executed. No files modified except this new report. Git status unchanged aside from this file (to be confirmed).

---

*End of report.*