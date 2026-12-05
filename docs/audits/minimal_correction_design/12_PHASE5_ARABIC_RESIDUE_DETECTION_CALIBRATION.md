# Phase 5 — Arabic Residue Detection Calibration (Record 12754)

**Status:** READ-ONLY. No source, test, configuration, or existing documentation was modified. No test suite was executed. No API or database access. No commit/push. `arabic_residue_mode` remains `log`. `BLOCKING_CODES` untouched. No corrective implementation performed.

**Target record:** 12754 — «هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله».

---

## 1. Scope & constraints

This phase investigates *why* three clearly detected Arabic tokens (`البرهان`, `الدعم`, `السریع`) produce `blocking=False`, `score=2`, `level=warn` (not `block`) in `detect_arabic_residue`, and why the language-repair path is never triggered for this record. It is a calibration investigation only.

Constraints honored:
- No source, test, configuration, or existing documentation changes.
- No test-suite execution (only isolated, read-only Python invocations of the detector).
- No API/DB access.
- No commit/push.
- `arabic_residue_mode` remains `log`; `BLOCKING_CODES` untouched.
- Full summary/body for 12754 is still unavailable → blocking status for the full article remains UNKNOWN.

---

## 2. Reproduction

### 2.1 Reconstructed input (headline only, summary empty)

The only verified headline for 12754 (from prior evidence, DS-A/DS-C):

```
هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله
```

The full Persian summary and the Arabic source text are not available in this workspace (DB/DS-C access blocked).

### 2.2 Raw detector output — WITHOUT source_text

Command:

```bash
python -c "
from app.ai.persian_lint import detect_arabic_residue
import json
headline = 'هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله'
r = detect_arabic_residue(headline, '')
print(json.dumps(r, ensure_ascii=False, indent=2))
"
```

Raw output:

```json
{
  "level": "warn",
  "score": 2,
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
    "marker_density": 0.2
  },
  "source_overlap_would_block": false
}
```

### 2.3 Raw detector output — WITH approximate source_text

Command (source text approximated from the headline's own Arabic tokens, since the real source is unavailable):

```bash
python -c "
from app.ai.persian_lint import detect_arabic_residue
import json
headline = 'هشدار عبدالفتاح البرهان به حامیان قوات الدعم السریع و دعوت قوای سودانی به هدنه شمله'
source = 'عبدالفتاح البرهان حامیان قوات الدعم السریع قوای سودانی هدنه شمله'
r = detect_arabic_residue(headline, '', source_text=source)
print(json.dumps(r, ensure_ascii=False, indent=2))
"
```

Raw output (abridged to the decision-relevant fields):

```json
{
  "level": "warn",
  "score": 2,
  "blocking": false,
  "signals": {
    "al_tokens": ["البرهان", "الدعم", "السریع"],
    "markers": [],
    "source_overlap_tokens": ["برهان", "حامیان", "سریع", "سودانی", "شمله", "عبدالفتاح", "قوات", "قوای", "هدنه"],
    "source_overlap_phrases": ["حامیان قوات", "دعم سریع", "عبدالفتاح برهان", "قوات دعم", "قوای سودانی", "هدنه شمله"],
    "marker_density": 0.2
  },
  "source_overlap_would_block": true
}
```

**Key observation:** `source_overlap_would_block` flips to `True` when a source text is supplied, but `blocking` stays `False`. The overlap signal is diagnostic only (RC-A) and never feeds the blocking decision.

---

## 3. Exact scoring trace

### 3.1 Code references (app/ai/persian_lint.py)

| Symbol | Line | Role |
|---|---|---|
| `ARABIC_ALLOWED_TOKENS` | 136 | Allowlist of correct Persian usage (clubs, outlets). |
| `ARABIC_FUNCTION_WORDS` | 157 | Unambiguous Arabic function words (markers). |
| `ARABIC_LEAK_PHRASES` | 182 | Multi-word Arabic leaks (phrase-level). |
| `PERSIAN_COMMON_WORDS` | 285 | Persian words/loans identical to Arabic. |
| `_al_shaped` | 250 | `_al_shaped(token, allowed)` predicate. |
| `_parenthetical_gloss_hits` | 259 | Self-gloss detection. |
| `_source_overlap_tokens` | 431 | Source↔output token/phrase overlap. |
| `detect_arabic_residue` | 512 | Main detector. |
| `markers` computation | 528 | `sorted({token for token in tokens if token in ARABIC_FUNCTION_WORDS})`. |
| `al_tokens` computation | 529 | `sorted({token for token in tokens if _al_shaped(token, allowed)})`. |
| `density` computation | 543 | `(len(markers) + len(al_tokens)) / len(tokens)`. |
| `score` increments | 545–559 | See §3.2. |
| `blocking` decision | 561 | See §3.3. |
| `level` mapping | 562–569 | See §3.4. |
| `source_overlap_would_block` | 586 | Diagnostic only. |

### 3.2 Scoring weights (exact, from lines 545–559)

| Condition | Points |
|---|---|
| `gloss` non-empty (parenthetical self-gloss) | +3 |
| `foreign` non-empty (foreign script) | +3 |
| `leaks` non-empty (multi-word leak phrase) | +2 |
| `len(markers) >= 2` | +2 |
| `len(al_tokens) >= 2` | +1 |
| `density >= 0.15` | +1 |

Maximum possible score for 12754 with the current input: `al_tokens>=2` (+1) + `density>=0.15` (+1) = **2**. No other signal fires.

### 3.3 Blocking threshold (line 561)

```python
blocking = bool(gloss) or bool(foreign) or (len(markers) >= 2 and len(al_tokens) >= 1)
```

For 12754: `gloss=[]`, `foreign=[]`, `markers=[]` (none of `البرهان`/`الدعم`/`السریع` is in `ARABIC_FUNCTION_WORDS`), so `blocking=False`. The `al_tokens` count (3) is irrelevant to blocking on its own.

### 3.4 Level mapping (lines 562–569)

```python
if blocking:      level = "block"
elif score >= 2:  level = "warn"
elif score == 1:  level = "log"
else:             level = "none"
```

12754: `blocking=False`, `score=2` → `level="warn"`.

### 3.5 `_al_shaped` predicate (lines 250–256)

```python
def _al_shaped(token: str, allowed: frozenset[str]) -> bool:
    return (
        len(token) >= 5
        and token.startswith(_AL_PREFIXES)
        and token not in allowed
        and token not in PERSIAN_AL_WORDS
    )
```

`_AL_PREFIXES = ("ال", "بال", "وال", "لل", "فال", "کال")`. Thus any token ≥5 chars starting with `ال` (or a clitic+`ال`) that is not in `ARABIC_ALLOWED_TOKENS` or `PERSIAN_AL_WORDS` becomes an `al_token`. `البرهان` (7), `الدعم` (5), `السریع` (7) all qualify.

---

## 4. Treatment of al_tokens, allowlisted tokens, and multiword leak phrases

### 4.1 al_tokens
- Counted as a *weak* signal: +1 to score only when `len(al_tokens) >= 2`.
- Never blocks on their own. The design intent (docstring, line 514–520) is that a bare `ال` prefix is useless evidence (`الجزیره`, `الاهلی`, `الهلال`, `النصر` are correct Persian usage).
- 12754's three tokens are therefore *measured but not acted upon*.

### 4.2 Allowlisted tokens (`ARABIC_ALLOWED_TOKENS`, lines 136–147)
Only 7 clubs/outlets: `الجزیره`, `الجزیره‌نت`, `الاهلی`, `الهلال`, `النصر`, `الاتحاد`, `الشباب`. `البرهان`/`الدعم`/`السریع` are **not** allowlisted, so they are reported. This is correct (they are not in the allowlist by design), but it also means they are not suppressed.

### 4.3 `PERSIAN_COMMON_WORDS` (lines 285–400)
A large loan/proper-noun set (countries, institutions, common Persian words). `البرهان`/`الدعم`/`السریع` are not in it. `PERSIAN_AL_WORDS` (line 149–154) contains Persian words that merely start with `ال` (`البته`, `التماس`, …). None of 12754's tokens match.

### 4.4 Multiword leak phrases (`ARABIC_LEAK_PHRASES`, lines 182–193)
Phrase-level, report-only (+2 score). None of 12754's phrases (`قوات الدعم السریع`, etc.) are in the list, so `leaks=[]`. Adding them would require evidence and would only raise the score to `warn`-level (+2), still not blocking unless combined with `markers>=2`.

### 4.5 Source overlap (RC-A, diagnostic only)
- `_source_overlap_tokens` (lines 431–498) computes token/phrase overlap between Arabic source and Persian output.
- It is **never** allowed to change `blocking` (comment at lines 522–526 and `source_overlap_would_block` at line 586 is explicitly "Report-only diagnostic").
- For 12754 with an approximate source, `source_overlap_would_block=True` (9 tokens, 6 phrases), but `blocking` remains `False`.

---

## 5. Source overlap vs. actual blocking decision

| Condition | 12754 (headline only) | 12754 (+ approx source) |
|---|---|---|
| `blocking` (actual gate) | `False` | `False` |
| `source_overlap_would_block` | `False` (no source) | `True` |
| Effect on pipeline status | none (mode=log anyway) | none |
| Effect on language repair | none (repair triggers on `residue["blocking"]` only) | none |

**Conclusion:** Even if the source overlap signal were promoted to a gate, it would not change the 12754 outcome unless the promotion also changed the *blocking* predicate. The current RC-A contract explicitly forbids that promotion.

---

## 6. Intentional policy vs. implementation gap

### 6.1 Intentional (by design)
- The docstring of `detect_arabic_residue` (lines 514–520) states: "It never blocks on a bare «ال» count." and "blocks only on the two high-precision ones (a parenthetical self-gloss, or Arabic function words together with Arabic-shaped tokens)."
- `blocking` (line 561) requires `markers>=2` (Arabic function words) AND `al_tokens>=1`. This is a deliberate precision choice to avoid false positives on proper nouns.
- `source_overlap` is explicitly measurement-only (RC-A, lines 522–526, 586). This is a documented, intentional non-gate.
- `arabic_residue_mode="log"` (config.py:167) is the default; blocking is a separate, explicitly approved mode change.

### 6.2 Implementation gap (observed)
- 12754 has **zero** Arabic function words (`markers=[]`), so even though it has 3 `al_tokens`, the blocking condition is unreachable. The detector *sees* the tokens but cannot *act* on them.
- The language-repair trigger (`summarizer.py:816`) requires `residue["blocking"]` to be `True`. Since blocking is `False`, repair is never attempted. `_repair_field_decision` (summarizer.py:647) is never called.
- `source_overlap_would_block=True` (with source) is a strong diagnostic signal that is currently **discarded** — it does not feed repair, blocking, or even a warn-level escalation beyond the existing `score=2 → warn`.

### 6.3 Classification
- The behavior is **intentional policy** at the detector level (precision over recall for `al`-prefixed tokens).
- The gap is that `source_overlap` (a high-recall signal) is computed but never used to *trigger* repair or escalation, even in `warn` mode. This is a documented measurement phase (RC-A), not a bug, but it means 12754-class records are published with `level=warn` and no repair attempt.

---

## 7. False-positive analysis (Arabic proper names / legitimate terminology)

### 7.1 Existing test coverage (read, not executed)
- `tests/test_arabic_residue.py::test_outlet_and_club_names_never_block`: `الجزیره`, `الاهلی`, `الهلال`, `النصر`, `الاتحاد`, `الشباب` must never block or be reported as `al_tokens`. **Confirmed by allowlist.**
- `tests/test_arabic_contamination_audit.py`: proper nouns (`name-aljazeera`, `name-ahli-hilal`) assert `blocking=False`, `level in {none, log}`. **Confirmed.**
- `tests/test_arabic_contamination_evaluation.py`: 40-entry evaluation set asserts FPR=0 and recall≥0.8 for `source_overlap`. **Confirmed (measurement only).**

### 7.2 Risk of lowering the blocking threshold
If `blocking` were changed to fire on `al_tokens>=2` alone (without `markers>=2`), the following would become false positives:
- `lex-veterans-affairs` (`القدامى`, `المحاربين`) → currently `warn`, would become `block`.
- `lex-doha-film-festival` (`الدوحة`, `السينمائي`) → currently `warn`, would become `block`.
- Any article mentioning `البرهان`-class names (proper nouns, titles) → would be parked for review.

This is a **real false-positive risk** and is the reason the current threshold requires `markers>=2`.

### 7.3 Risk of allowlisting 12754's tokens
Allowlisting `البرهان`, `الدعم`, `السریع` individually would suppress them globally, including when they genuinely appear as untranslated Arabic (e.g., `قوات الدعم السریع` as a military unit name that should have been translated). This is unsafe without per-context evidence.

---

## 8. Frozen evaluation set (existing evidence)

The existing evaluation sets are sufficient for calibration measurement:

| Set | File | Size | Purpose |
|---|---|---|---|
| Arabic contamination samples | `tests/fixtures/arabic_contamination/samples.json` | 12 | Script contamination + proper nouns + translation-required lexemes. |
| Source-overlap evaluation | `tests/fixtures/arabic_contamination/evaluation_set.json` | 40 | TP/FP/TN/FN of `source_overlap` (FPR=0, recall≥0.8). |

A 12754-specific frozen set cannot be constructed without the full summary/body and Arabic source (blocked). The headline alone is insufficient because `detect_arabic_residue` operates on `headline + summary`.

**Recommendation:** If the user provides the full 12754 summary and source text, a frozen 3-field set (headline, summary, source) should be added to a new fixture file for regression testing. No such file is created in this phase.

---

## 9. Classification summary

| Item | Classification | Evidence |
|---|---|---|
| `detect_arabic_residue` reports 3 `al_tokens` for 12754 | **CONFIRMED** | Raw output §2.2. |
| `blocking=False` for 12754 | **CONFIRMED** | Raw output §2.2; blocking predicate §3.3. |
| `score=2`, `level=warn` for 12754 | **CONFIRMED** | Raw output §2.2. |
| `markers=[]` (no Arabic function words) | **CONFIRMED** | Raw output §2.2. |
| Language repair never triggered for 12754 | **CONFIRMED** | `summarizer.py:816` requires `residue["blocking"]`; blocking is False. |
| `_repair_field_decision` never called for 12754 | **CONFIRMED** | Same gate. |
| `source_overlap_would_block=True` with source | **CONFIRMED** (approx source) | Raw output §2.3. |
| `source_overlap` never affects `blocking` | **CONFIRMED** | RC-A contract, `persian_lint.py:522–526`, `586`. |
| Behavior is intentional policy, not a bug | **CONFIRMED** | Docstring §6.1; blocking predicate design. |
| Full 12754 summary/body content | **UNKNOWN** | DB/DS-C access blocked. |
| Whether full summary contains ≥2 markers (would make it blocking) | **UNKNOWN** | Requires full summary. |
| Whether 12754's `al_tokens` are proper nouns vs. untranslated Arabic | **LIKELY** proper nouns (given `قوات الدعم السریع` / `البرهان` are military titles/names), but **UNKNOWN** without source context. |
| Whether lowering threshold would cause false positives | **CONFIRMED** (risk) | `lex-veterans-affairs`, `lex-doha-film-festival` would become blocking. |

---

## 10. Smallest evidence-supported correction proposal

**No implementation is recommended in this phase.** The following are the only evidence-supported, low-risk directions for a future (separately approved) phase:

1. **Promote `source_overlap` from diagnostic to a repair trigger (not a block).** Since `source_overlap_would_block=True` for 12754-class records, the language-repair path could be triggered when `source_overlap_tokens` or `source_overlap_phrases` is non-empty, *in addition to* the existing `blocking` trigger. This would spend one repair call on records that are currently published with `level=warn` and no repair attempt. **Risk:** increases repair calls; requires measurement of repair success rate. **Not recommended without a 7-day measurement window.**

2. **Add `قوات الدعم السریع`-class phrases to `ARABIC_LEAK_PHRASES`** only if evidence shows they recur as untranslated. This would raise the score to `warn`-level (+2) but still not block. **Risk:** phrase-level only; no blocking. Safe but low impact.

3. **Do NOT lower the `blocking` threshold to `al_tokens>=2` alone.** Confirmed false-positive risk on `lex-veterans-affairs` and `lex-doha-film-festival`. Rejected by evidence.

4. **Do NOT allowlist `البرهان`/`الدعم`/`السریع` globally.** They are proper nouns/titles that may genuinely be untranslated in other contexts. Rejected by evidence.

**Decision required from user:** Whether to (a) keep current behavior (measurement phase, no change), (b) approve a future phase to promote `source_overlap` to a repair trigger, or (c) request the full 12754 summary/source to complete the UNKNOWN items.

---

## 11. Open questions / blockers

1. Full Persian summary and Arabic source text for 12754 (DB/DS-C access).
2. Whether the full summary contains ≥2 Arabic function words (would make it blocking under current rules).
3. Whether `arabic_residue_mode` should ever be set to `warn` or `block` globally (separate approval required).
4. Whether the 7-day measurement window for RC-A has been completed.

---

**Phase 5 READ-ONLY investigation complete. Awaiting explicit approval before any implementation.**
