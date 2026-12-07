# 09 — Open Issues

## 1. Open Decisions (Require Human Approval)

### OD-1: Measure Effectiveness of Existing Source-Overlap-Triggered Repair

**Status:** Repair trigger already implemented (since commit `075ec41`). This is a measurement/validation question, not an implementation task.

**Context:** The repair trigger condition is `residue["blocking"] or _source_overlap_before` (see `app/ai/summarizer.py`). Source overlap has triggered repair calls since Phase 4-6. However:

- `source_overlap` never modifies `residue["blocking"]` (the publication gate field).
- `source_overlap` does trigger language repair when overlap tokens or phrases exist.
- It does NOT directly activate the publication blocking gate.

**Question:** Is the existing source-overlap-triggered repair effective at reducing residual Arabic overlap in real production articles?

**Measurement needed:**
- 7-day measurement window for RC-A (not confirmed complete) to collect sufficient data.
- Track `repair_triggered_by` field (`"blocking"` vs `"source_overlap"`) in `ai_payload`.
- Measure repair success rate (blocking resolved after repair) for source-overlap-triggered repairs specifically.
- Compare pre-repair and post-repair source overlap token/phrase counts.

**Required before any policy change:**
- Complete 7-day measurement window (RC-A).
- 3-5 test cases for trigger/no-trigger/safety/elimination (see OD-5).
- Explicit approval for any change to repair trigger policy or publication gate.

**Do not change code or trigger policy based on this question alone.**

**Source:** `docs/audits/minimal_correction_design/13_PHASE6_SOURCE_OVERLAP_REPAIR_TRIGGER_DESIGN.md` §3, §7, `app/ai/summarizer.py` (repair trigger implementation)

### OD-2: Change `arabic_residue_mode` Default

**Status:** Not proposed for change. Default remains `"log"`.

**Options:**
- `"log"` (current): Record only, no publish effect.
- `"warn"`: Raise into quality report.
- `"block"`: Park article as `flagged_for_review`, send admin alert.

> **⚠️ Updated 2026-12-07 (Phase 20 Production audit)** — this decision is now **moot as written**: the pipeline gate is `elif arabic_residue["blocking"]:` (`pipeline.py:1127`), so it runs in every mode, and it parks articles as `arabic_residue_blocked` (not `flagged_for_review`). Production proved it with the default `"log"`: 9 articles parked on 2026-12-07. OD-2 must therefore be re-scoped as a decision about whether to keep the unconditional gate or restore control to the setting — not about changing a default that no longer has any effect. No change made; see [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §6.

**Considerations:** Changing default affects all articles. Requires measurement of blocking rate on real data first.

**Source:** `app/config.py:170`, `docs/audits/minimal_correction_design/12_PHASE5_ARABIC_RESIDUE_DETECTION_CALIBRATION.md` §10

### OD-3: Resolve Model Chain Discrepancy

**Status:** Documented, not resolved.

**Discrepancy:** Code defaults (`app/config.py`) differ from deployment config (`.env.example`, `cron.yml`):

| Source | Primary | Fallback |
|--------|---------|----------|
| Code defaults | gemini-3.8-flash | gemini-3.5-flash-lite |
| Deployment (cron.yml) | gemini-3.5-flash-lite | gemini-3.1-flash-lite |
| AGENTS.md | gemini-3.5-flash-lite | gemini-3.1-flash-lite |

**Production evidence:** Run #47685687806 used gemini-3.1-flash-lite as fallback (confirmed in logs).

**Question:** Should code defaults be updated to match deployment config? Or is the discrepancy intentional (defaults for local dev, env vars for production)?

**Source:** `app/config.py:84-93`, `.env.example:22-24`, `.github/workflows/cron.yml:60-64`

### OD-4: Correct 12754 ROOT_CAUSE_MATRIX Label

**Status:** Identified, not corrected.

**Issue:** ROOT_CAUSE_MATRIX labels 12754 as "language_repair may fail." Code analysis shows repair was never attempted (blocking=False for reconstructed input). Label should be "repair not triggered (blocking=False) or trigger status unknown."

**Note:** Full summary and `ai_payload` unavailable. Definitive classification requires data access.

**Source:** `docs/audits/local_evidence_recovery/ROOT_CAUSE_MATRIX.md`, `docs/audits/minimal_correction_design/11_PHASE_ARABIC_RESIDUE_READ_ONLY.md` §6.3

### OD-5: Add Test Cases for Source-Overlap-Triggered Repair

**Status:** Proposed, not implemented.

**Proposal:** Add 3-5 test cases to `tests/test_language_repair.py`:
1. Trigger fires: blocking=False, source_overlap_tokens non-empty → repair attempted
2. Trigger fires (phrases): blocking=False, source_overlap_phrases non-empty → repair attempted
3. No trigger: blocking=False, no overlap → no repair
4. Proper noun safety: allowlisted token not in flagged set
5. Overlap elimination: after successful repair, overlap reduced

**Dependency:** OD-1 (trigger implementation) must be approved first.

**Source:** `docs/audits/minimal_correction_design/13_PHASE6_SOURCE_OVERLAP_REPAIR_TRIGGER_DESIGN.md` §5.3

## 2. Unresolved Problems

### 2.1 12754 Full Text Unavailable

**Problem:** Full Persian summary and Arabic source text for record 12754 are not accessible (DB/DS-C access blocked).

**Impact:** Cannot determine:
- Whether full summary contains ≥2 Arabic function words (would make it blocking)
- Whether repair was triggered for actual stored article
- Whether production source-overlap is richer than title-only reconstruction

**Classification:** UNKNOWN (data access blocked)

**Source:** `docs/audits/minimal_correction_design/11_PHASE_ARABIC_RESIDUE_READ_ONLY.md` §7

### 2.2 Production Attempt 2 Not Yet Verified

**Problem:** No Production run has triggered Attempt 2 (requires attempt 1 to fail to resolve blocking).

> **⚠️ Resolved 2026-12-07 — with a worse outcome than "unverified".** Attempt 2 was triggered 9 times and **never executed a single model call**: the fallback provider constructor raises `ValueError` because it is given the same model for `primary_model` and the default `fallback_model` (`provider.py:235,242-246`), the error is swallowed (`summarizer.py:921`), and `provider_creation_failed` is recorded. CI could not see it because the test mocks that constructor. Effective Production retry policy is one attempt. See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §4.

**Impact:** Attempt 2 logic verified only via CI tests with mock providers. Real Gemini behavior in attempt 2 is unverified.

**Classification:** PARTIALLY VERIFIED (CI only)

### 2.3 Production Blocking Gate Not Yet Verified

**Problem:** No Production run has triggered the blocking gate (requires blocking to persist after both repair attempts).

**Impact:** Gate logic verified only via CI tests. Real Production behavior (status change, admin alert, Telegraph exclusion) is unverified.

**Classification:** PARTIALLY VERIFIED (CI only)

### 2.4 Gemini 429 Frequency Unknown

**Problem:** Single 429 observation in Production Run #47685687806. No systematic frequency data.

**Impact:** Cannot assess fallback dependency or plan capacity.

**Classification:** OBSERVED (single data point)

### 2.5 7-Day Measurement Window Not Confirmed

**Problem:** RC-A measurement window completion not confirmed.

**Impact:** Source overlap → repair trigger (OD-1) cannot be approved without sufficient measurement data.

**Classification:** UNKNOWN

## 3. Future Recommendations

### 3.1 Short-Term (Next 1-2 Runs)

1. **Monitor** the 5 metrics listed in `08-production-evidence.md` §5.1.
2. **Collect** 3 consecutive successful runs to establish baseline.
3. **Track** Gemini 429 frequency and fallback dependency.
4. **Verify** attempt 1 success rate on real data.

### 3.2 Medium-Term (After 3+ Runs)

1. **Evaluate** OD-1 (source overlap → repair trigger) based on measurement data.
2. **Consider** OD-2 (arabic_residue_mode change) if blocking rate is measurable.
3. **Resolve** OD-3 (model chain discrepancy) by updating documentation or code defaults.
4. **Correct** OD-4 (12754 label) when data access is available.

### 3.3 Long-Term

1. **Human evaluation** of repair quality (semantic fidelity, not just Arabic removal).
2. **Frozen evaluation set** for 12754 (requires full text).
3. **Automated quality scoring** beyond Arabic residue (fluency, accuracy).
4. **Model comparison** (Gemini vs. alternatives) if quality plateaus.

## 4. Reference: Contradictions Preserved

The following contradictions are intentionally preserved (not silently reconciled):

1. **ROOT_CAUSE_MATRIX vs. code analysis for 12754**: Matrix says "language_repair may fail"; code analysis says "repair not triggered (blocking=False)." Resolution requires full text (OD-4).

2. **Code defaults vs. deployment config for model chain**: `app/config.py` defaults differ from `cron.yml`/`.env.example`. Both are "correct" in their context (defaults for local dev, env vars for production). Whether to align them is OD-3.

3. **`fields` schema across attempts**: Attempt 1's `fields` preserved, Attempt 2's in `fields_attempt_2`. Whether Attempt 2 should replace or supplement is an open question.

> **⚠️ Corrected 2026-12-07:** `fields_attempt_2` was never implemented — no writer exists in the code. Attempt 2 only sets `repair_fields_supplied` and overwrites `repair_outcome` / `blocking_after` / `signals_after`. See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §7 (F8).

4. **CI success vs. Production verification**: CI tests pass for all Phase 20-A paths, but Production has only triggered Attempt 1. The gap is expected (requires specific failure conditions) but should be monitored.