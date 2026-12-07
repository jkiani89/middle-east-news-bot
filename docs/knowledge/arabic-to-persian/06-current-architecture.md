# 06 — Current Architecture

## 1. Overview

The Arabic-to-Persian translation quality system consists of four layers:

1. **Detection** (`persian_lint.py`): Multi-signal Arabic residue detector.
2. **Repair** (`summarizer.py`): Bounded retranslation with field-level decisions.
3. **Recovery** (`summarizer.py`): Two-attempt repair with fallback model.
4. **Gate** (`pipeline.py`): Publication blocking and admin alerts.

## 2. Detection Layer

### 2.1 Entry Point
`detect_arabic_residue(headline, summary, source_text=None)` in `app/ai/persian_lint.py:575`

### 2.2 Signal Computation
```
Input: headline (str), summary (str), source_text (str | None)
  │
  ├── Tokenize headline + summary
  ├── markers = tokens ∩ ARABIC_FUNCTION_WORDS
  ├── al_tokens = tokens where _al_shaped(token, allowed)
  ├── parenthetical_gloss = _parenthetical_gloss_hits(text)
  ├── leak_phrases = tokens matching ARABIC_LEAK_PHRASES
  ├── foreign_script = tokens with FOREIGN_SCRIPT_RANGES
  ├── source_overlap = _source_overlap_tokens(persian, arabic_source)  [if source_text provided]
  │
  ├── score = weighted sum (see 01-problem-history.md §4)
  ├── blocking = bool(gloss) or bool(foreign) or (len(markers)>=2 and len(al_tokens)>=1)
  └── level = blocking?"block" : score>=2?"warn" : score==1?"log" : "none"
```

### 2.3 Allowlist Filtering
`_al_shaped` checks against: `ARABIC_ALLOWED_TOKENS`, `PERSIAN_COMMON_WORDS`, `PERSIAN_AL_WORDS`, glossary names.

### 2.4 Source Overlap (Measurement + Repair Trigger)
`_source_overlap_tokens()` computes token/phrase overlap. Filtered through allowlists. Never changes `residue["blocking"]` (publication gate field). However, source overlap **does** trigger language repair when overlap tokens or phrases exist (condition: `residue["blocking"] or _source_overlap_before`). Implemented since commit `075ec41`. `source_overlap_would_block` is report-only with respect to the publication gate.

**Source:** `app/ai/persian_lint.py` (full module)

## 3. Repair Layer

### 3.1 Trigger Condition
```python
if (residue["blocking"] or _source_overlap_before) and MAX_LANGUAGE_REPAIR_ATTEMPTS:
```
This condition fires repair when **either** `residue["blocking"]` is True **or** `_source_overlap_before` is True (overlap tokens or phrases exist). Source overlap has triggered repair since commit `075ec41`.

**Important distinction:** Source overlap never modifies `residue["blocking"]` (the publication gate field). It triggers repair invocation but does not directly activate the publication blocking gate. The gate only fires when `residue["blocking"]` is True AND `arabic_residue_mode == "block"`.

> **⚠️ Corrected 2026-12-07 (Phase 20 Production audit)** — the first sentence stands; the second does not. The gate is `elif arabic_residue["blocking"]:` (`app/processors/pipeline.py:1127`) with no mode check at all. See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §6.

**Source:** `app/ai/summarizer.py:analyze_article()` (repair trigger section)

### 3.2 Repair Attempt Flow
```
_attempt_repair(analysis, residue, title, body, source_text, provider, ...)
  │
  ├── generate_json(repair_prompt, purpose="language_repair")
  ├── _normalize_model_payload(repair_data)
  ├── Require both headline_fa and summary_fa in supplied
  ├── Validate NewsAnalysis.model_validate({**analysis.model_dump(), **supplied})
  ├── _normalize_structured_names(candidate)
  ├── flagged = _flagged_arabic_tokens(residue)
  │
  ├── For each field (headline, summary):
  │   ├── _repair_field_decision(current, candidate, source, flagged)
  │   └── If accepted: updates[field] = candidate value
  │
  ├── changed = {field: value for accepted and changed}
  ├── merged = analysis.model_copy(update=changed) if changed else analysis
  ├── after = detect_arabic_residue(merged, source_text)
  │
  ├── Post-repair validation (Phase 20-A):
  │   ├── For each changed field: detect_arabic_residue(field_text) + _source_overlap_tokens
  │   └── If field still blocking or has overlap: remove from changed
  │
  ├── repair_validated = bool(changed_before) and all(changed_field_valid)
  └── return (merged, outcome, validated, decisions, changed, after, model, supplied, rejection)
```

### 3.3 Outcome Classification
- `accepted`: changed and validated
- `rejected_post_validation`: updates existed but post-validation failed
- `unchanged`: no changes applied
- `invalid_payload`: repair payload missing fields or failed validation
- `error`: exception during repair

**Source:** `app/ai/summarizer.py:_attempt_repair()`

## 4. Recovery Layer (Phase 20-A)

### 4.1 Two-Attempt Flow
```
analyze_article()
  │
  ├── residue = detect_arabic_residue(analysis, source_text)
  ├── language_meta = {blocking_before, source_overlap_before, signals, ...}
  │
  ├── if (residue["blocking"] or _source_overlap_before) and MAX_LANGUAGE_REPAIR_ATTEMPTS:
  │   │
  │   ├── Attempt 1: _attempt_repair(analysis, residue, ..., ai_provider)
  │   │   ├── analysis = merged1
  │   │   ├── language_meta updated with attempt 1 results
  │   │   ├── fields = decisions1 (preserved)
  │   │
  │   ├── if after1["blocking"]:
  │   │   │
  │   │   ├── Create fallback_provider (GeminiProvider with gemini_fallback_model)
  │   │   │   └── If not GeminiProvider: reuse same provider
  │   │   │
  │   │   ├── Attempt 2: _attempt_repair(analysis, residue2, ..., fallback_provider)
  │   │   │   ├── analysis = merged2
  │   │   │   ├── language_meta updated (applied=OR, repair_validated=attempt2)
  │   │   │   ├── fields_attempt_2 = decisions2 (new key, attempt1's fields preserved)
  │   │   │   ├── repair_fields_supplied = supplied2
  │   │
  │   ├── language_meta["attempts"] = 1 or 2
  │   ├── language_meta["outcomes"] = [outcome1] or [outcome1, outcome2]
  │   ├── language_meta["models_used"] = [model1] or [model1, model2]
  │   ├── language_meta["final_blocking"] = _final_after["blocking"]
  │   └── language_meta["recovery_path"] = "initial_repair" or "fallback_repair"
  │
  └── analysis._prompt_meta = {prompt_meta, normalization, language_repair: language_meta}
```

### 4.2 Fallback Provider Creation
```python
if isinstance(ai_provider, GeminiProvider):
    fallback_provider = GeminiProvider(
        primary_model=_settings.gemini_fallback_model,
        enable_fallback=True,
    )
else:
    fallback_provider = ai_provider  # Non-Gemini (test/mock)
```

### 4.3 Metadata Keys

> **⚠️ Corrected 2026-12-07 (Phase 20 Production audit)** — the §4.2 call above **raises `ValueError` on every invocation**: `GeminiProvider` defaults `fallback_model` to `settings.gemini_fallback_model` (`provider.py:235`), so `primary_model == fallback_model`, which the constructor rejects (`provider.py:242-246`). The exception is swallowed at `summarizer.py:921`, so `provider_creation_failed` is recorded and attempt 2 never reaches a model. Production evidence: 9/9 blocked articles, one `language_repair` row each, `models_used=["gemini-3.5-flash-lite", "none"]`. See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §4.

| Key | Set By | Description |
|-----|--------|-------------|
| `attempted` | Attempt 1 | Whether repair was attempted |
| `applied` | Both (OR) | Whether text actually changed |
| `repair_validated` | Last attempt | Whether repair passed all gates |
| `repair_outcome` | Last attempt | Outcome string |
| `blocking_before` | Initial | Detector blocking before repair |
| `blocking_after` | Last attempt | Detector blocking after repair |
| `fields` | Attempt 1 | Per-field decisions (preserved) |
| `fields_attempt_2` | Attempt 2 | Per-field decisions (attempt 2) |
| `repair_fields_supplied` | Last attempt | Fields supplied by repair model |
| `attempts` | Recovery | Total attempt count (0, 1, or 2) |
| `outcomes` | Recovery | List of outcome strings |
| `models_used` | Recovery | List of model names used |
| `final_blocking` | Recovery | Final blocking status |
| `recovery_path` | Recovery | "none", "initial_repair", or "fallback_repair" |

> **⚠️ Corrected 2026-12-07:** `fields_attempt_2` (and its row above) does not exist in the code. Attempt 2 updates `repair_fields_supplied` and overwrites `repair_outcome` / `blocking_after` / `signals_after`; attempt 1's outcome is preserved only inside `outcomes`. Also note that `recovery_path="fallback_repair"` is currently recorded for articles whose attempt 2 failed at provider creation, so the value overstates what happened. See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §7 (F8).

**Source:** `app/ai/summarizer.py:analyze_article()` (two-attempt section, lines 800-990)

## 5. Publication Gate Layer

### 5.1 Pipeline Integration
```python
# app/processors/pipeline.py
arabic_residue = detect_arabic_residue(
    result.headline_fa, result.summary_fa,
    source_text=f"{article.title}\n{article.original_text}"
)
payload_dict["arabic_residue"] = arabic_residue

# Source-overlap WARN (diagnostic only)
if overlap_tokens or overlap_phrases:
    logger.warning("Arabic residue: source overlap detected ...")

# Status branch
if settings.arabic_residue_mode == "block" and arabic_residue["blocking"]:
    article.status = "flagged_for_review"
    flag_alerts.append({reason: "arabic_residue", ...})
    # Parked Event tagged [FLAGGED: AR]
```

### 5.2 Telegraph Exclusion

> **⚠️ Corrected 2026-12-07 (Phase 20 Production audit)** — the §5.1 snippet shows the pre-Phase-20-A2 branch. The live branch is `elif arabic_residue["blocking"]:` → `article.status = "arabic_residue_blocked"` (`pipeline.py:1127-1141`), independent of `arabic_residue_mode`. The original snippet is kept above as the historical design.
```python
COUNT_ONLY_STATUSES = frozenset({"rejected", "failed", "arabic_residue_blocked"})
```
Articles with these statuses are counted in `articles_represented` but produce no page, no title, no content.

### 5.3 Daily Report Exclusion
- `arabic_residue_blocked` events excluded entirely (not marked) in `include_all` mode.
- Legacy payload exclusion: events with `arabic_residue["blocking"]=True` in `ai_payload` excluded from both `include_all` and normal modes.

**Source:** `app/processors/pipeline.py:943-1141`, `app/reports/telegraph_report.py:197`, `app/reports/daily_report.py:351-473`

## 6. Admin Alert Layer

### 6.1 Flag Alert Format
```python
format_flag_alert()  # in app/telegram/publisher.py
```
Extended with recovery metadata for `arabic_residue` reason:
- `reason_code == "arabic_residue"` → includes recovery info (attempts, models, outcomes).

### 6.2 Alert Throttling
- `flag_alert_enabled=True` (default)
- `flag_alert_max_per_run=5` (at most 5 alerts per run)

**Source:** `app/telegram/publisher.py:915-924`, `app/config.py:flag_alert_enabled`

## 7. Data Flow Summary

```
RSS Feed → collect_new_articles → process_collected_articles
  │
  ├── _ConcurrentAnalysis (parallel I/O: fetch body + analyze_article)
  │   └── analyze_article()
  │       ├── AI model call (3-layer chain)
  │       ├── detect_arabic_residue() → residue
  │       ├── if (residue["blocking"] or _source_overlap_before): _attempt_repair() (×1 or ×2)
  │       └── return analysis with _prompt_meta
  │
  ├── Serial: editorial gate (5 stages)
  │   ├── is_injection_attempt → flagged_for_review
  │   ├── number_check → flagged_for_review (if mode=flag)
  │   ├── editorial_exclusion → rejected
  │   ├── is_relevant / nexus → rejected
  │   ├── primary_actor → rejected (unless topic match)
  │   └── EventMatcher → Event + Summary
  │
  ├── arabic_residue gate (if mode=block and blocking)
  │   └── flagged_for_review + admin alert
  │
  └── Store: article.ai_payload = {arabic_residue, language_repair, ...}
```

> **⚠️ Corrected 2026-12-07:** in the live flow the gate line reads `arabic_residue gate (if blocking)` — the mode condition is gone — and it sets `arabic_residue_blocked`, not `flagged_for_review`. It also runs **before** the relevance rejection, so an irrelevant article with residue is parked as `arabic_residue_blocked` instead of `rejected`, and its summary has already been cleared by `_suppress_irrelevant_summary()` (`pipeline.py:89-113`, `:1034`). See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §5, §7 (F4, F5).

## 8. Configuration

| Setting | Default | Production (cron.yml) | Description |
|---------|---------|----------------------|-------------|
| `arabic_residue_mode` | `"log"` | `"log"` (assumed) | Detection mode: off/log/warn/block |
| `gemini_primary_model` | `gemini-3.8-flash` | `gemini-3.5-flash-lite` | Primary model |
| `gemini_fallback_model` | `gemini-3.5-flash-lite` | `gemini-3.1-flash-lite` | Fallback model |
| `gemini_tertiary_model` | `gemini-3.8-flash` | `gemini-3.8-flash` | Tertiary model |
| `gemini_enable_fallback` | `True` | `True` | Enable fallback chain |
| `MAX_LANGUAGE_REPAIR_ATTEMPTS` | `1` | `1` | Repair attempt limit (constant, not config) |

**Note:** The discrepancy between code defaults and Production configuration is documented in `02-model-evaluation.md` §1.2 (OD-3).

> **⚠️ Corrected 2026-12-07:** the `arabic_residue_mode` row is misleading — Production was observed running `"log"` (no `cron.yml` override) while the gate still parked 9 articles, because the gate no longer reads the setting. Treat the row as "recorded but not consulted". See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §6.