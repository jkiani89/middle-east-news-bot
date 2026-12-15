# 07 — Lessons Learned

## 1. Failed Approaches

### 1.1 Lowering Blocking Threshold to `al_tokens>=2` Alone

**What was tried:** Considered changing `blocking` to fire when `len(al_tokens) >= 2` without requiring `markers >= 2`.

**Why it failed:** Would cause false positives on legitimate proper nouns:
- `lex-veterans-affairs` (`القدامى`, `المحاربين`) → currently `warn`, would become `block`
- `lex-doha-film-festival` (`الدوحة`, `السينمائي`) → currently `warn`, would become `block`
- Any article mentioning Arabic proper nouns would be parked for review.

**Lesson:** Precision over recall for `al`-prefixed tokens. The `markers>=2` requirement provides the necessary precision.

**Classification:** REJECTED by evidence (confirmed false-positive risk)

**Source:** `docs/audits/minimal_correction_design/12_PHASE5_ARABIC_RESIDUE_DETECTION_CALIBRATION.md` §7.2

### 1.2 Global Allowlisting of 12754 Tokens

**What was tried:** Considered allowlisting `البرهان`, `الدعم`, `السریع` globally.

**Why it failed:** These are proper nouns/titles that may genuinely appear as untranslated Arabic in other contexts. Global allowlisting would suppress detection even when they are genuinely untranslated.

**Lesson:** Per-context evidence required before allowlisting. Never allowlist based on a single record.

**Classification:** REJECTED by evidence

**Source:** `docs/audits/minimal_correction_design/12_PHASE5_ARABIC_RESIDUE_DETECTION_CALIBRATION.md` §7.3

### 1.3 Promoting Source Overlap to Blocking

**What was tried:** Considered making `source_overlap` a blocking condition (not just diagnostic).

**Why it failed:** RC-A contract explicitly forbids this. Source overlap is measurement-only. Promoting it would change publication policy and require separate approval.

**Lesson:** Measurement and gating are separate concerns. Don't conflate diagnostic signals with publishing decisions.

**Classification:** REJECTED by evidence (RC-A contract)

**Source:** `docs/audits/minimal_correction_design/13_PHASE6_SOURCE_OVERLAP_REPAIR_TRIGGER_DESIGN.md` §3.4

### 1.4 Repair Without Field Independence (Pre-Phase 18)

**What was tried:** Single merged repair decision (all fields accepted or all rejected).

**Why it failed:** A repair could drop a denial (`نیست`) or grow the field into an extra sentence and still pass. Good headline thrown away because summary repair failed.

**Lesson:** Field-level decisions prevent "all or nothing" failures. Each field must be evaluated independently.

**Fix:** Phase 18 added `loses_negation()` and `grown_limit` checks. Phase 20-A uses field-independent decisions.

**Source:** `app/ai/summarizer.py:_repair_field_decision()` (Phase 18 comments)

### 1.5 Repair Metadata Lost Across Fallback (Pre-b3cc34e)

**What was tried:** Attempt 2's `language_meta.update()` overwrote Attempt 1's `fields` (decisions).

**Why it failed:** When Attempt 2 ran, Attempt 1's per-field decisions were lost. Admin alerts and diagnostics showed only Attempt 2's decisions.

**Lesson:** When updating shared metadata across multiple attempts, preserve earlier attempt's data. Use separate keys (`fields` vs `fields_attempt_2`).

**Fix:** b3cc34e — `fields` preserves Attempt 1's decisions, `fields_attempt_2` stores Attempt 2's.

**Source:** Commit `b3cc34e`, `tests/test_language_repair.py` (metadata preservation tests)

### 1.6 Schema Repair on Truncated JSON

**What was tried:** Automatic schema repair on malformed JSON from model.

**Why it failed (partially):** If raw output exceeds `SCHEMA_REPAIR_RAW_MAX_CHARS`, repair is skipped and article fails for human inspection. This is intentional — prevents infinite retry on huge malformed outputs.

**Lesson:** Bounded repair is safer than unbounded. Some failures should be human-reviewed, not auto-fixed.

**Source:** `app/ai/summarizer.py:analyze_article()` (schema repair section)

## 2. Design Principles Established

### 2.1 Precision Over Recall
- `al_tokens` alone never block (would false-positive on proper nouns).
- `markers` require ≥2 (single could be a quoted phrase).
- Source overlap never blocks (measurement only).

### 2.2 Field Independence
- Headline and summary repaired independently.
- A good headline survives even if summary repair fails.
- Per-field gates prevent partial corruption.

### 2.3 Bounded Repair
- Single repair attempt per provider (`MAX_LANGUAGE_REPAIR_ATTEMPTS=1`).
- Second attempt is separate recovery, not a retry.
- Each attempt has 7 deterministic gates.
- Repair cannot expand, truncate, lose negation, or introduce ungrounded numbers.

### 2.4 Measurement Before Gating
- Source overlap computed and stored before any gating decision.
- `arabic_residue_mode` defaults to `"log"` (record only).
- Promotion to `"warn"` or `"block"` requires explicit approval.

> **Updated 2026-12-15 (PR #38, local only — not committed, not merged):** the default is now `"block"`. The setting is now actually read (05 §8.2), so `off`, `log` and `warn` are real modes. `block` preserves the behaviour production already had, so no article that is parked today starts publishing. The rule below still holds for any *new* gate: measure first, then gate with approval.

### 2.5 Metadata Preservation
- Every decision stored in `ai_payload` for auditability.
- Repair metadata includes attempts, outcomes, models, fields, blocking status.
- Admin alerts carry recovery metadata.

## 3. What NOT to Repeat

1. **Don't lower blocking threshold without evidence** — false positives on proper nouns.
2. **Don't allowlist tokens globally** — context-dependent; may suppress real contamination.
3. **Don't promote diagnostic signals to gates** — measurement ≠ gating.
4. **Don't merge repair decisions across fields** — field independence prevents corruption.
5. **Don't overwrite metadata across attempts** — preserve earlier attempt's data.
6. **Don't assume CI success = Production verification** — different environments, different code paths.
7. **Don't present experimental results as production guarantees** — classify honestly.
8. **Don't change `arabic_residue_mode` without approval** — publishing policy decision.
9. **Don't change publication gate without approval** — affects what gets published.
10. **Don't modify reference docs without approval** — R-07 in AGENTS.md.
11. **Don't let a raw detector result decide a report** — the policy that ran must travel with the finding (`ai_payload.arabic_residue.policy`). Without it, an article published under `log`/`warn` keeps `blocking=true` and silently disappears from the daily and Telegraph reports.

## 4. Key Insights

### 4.1 Detection Sensitivity Gap
The detector sees `al_tokens` but cannot act on them alone. For 12754-class records (3 `al_tokens`, 0 `markers`), the detector reports `warn` but never triggers repair. This is intentional (precision) but means some untranslated Arabic survives.

### 4.2 Source Overlap Reliability
Source overlap achieves FPR=0 on 40 complete pairs. It is the most reliable signal for detecting untranslated content. However, it requires a real Arabic source text (not available for all records).

### 4.3 Model Chain Resilience
The three-layer chain (primary → fallback → tertiary) with independent circuit breakers survives simultaneous unavailability of both Lite models. Production Run #47685687806 confirmed: 429 → fallback to gemini-3.1-flash-lite succeeded.

### 4.4 Field-Level Gates Are Effective
The 7 gates prevent: empty output, untranslated Arabic, invented numbers, truncation, dropped negation, and text expansion. No false accepts observed in testing.

### 4.5 Metadata Is Essential for Debugging
Without `ai_payload["language_repair"]`, it would be impossible to distinguish "repair not triggered" from "repair attempted and failed" from "repair succeeded but blocking persisted." The metadata enables post-hoc analysis.