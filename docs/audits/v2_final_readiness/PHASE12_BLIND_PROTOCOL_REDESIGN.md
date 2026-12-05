# Phase 12 — Blind Evaluation Protocol Redesign (READ-ONLY / DESIGN ONLY)

**Status:** Design only. No dataset file created, modified, or regenerated. No confidential file opened.
**Objective:** Specify an executable protocol for a new blind package that measures **error-detection ability**, without altering Ground Truth and without revealing model identity or pairing structure.
**Approval gate:** Building any new package (`build_blind_v3.py` and outputs) requires explicit user approval. This document authorizes nothing beyond design.

---

## 1. Design Principles (non-negotiable)

1. **Ground Truth is frozen.** `injected_errors` in TRACK1/TRACK2 are never edited. The 42-country sentence, number changes, AP attribution, deletions and Arabic residues remain exactly as injected.
2. **Confidential files stay confidential.** `ANSWER_KEY_v2.json`, `BLIND_ID_MAPPING_v2.json`, `BUILD_REPORT_CONFIDENTIAL.json` are never opened, shown, or leaked. Only hashes may be computed.
3. **Baseline defects are logged, not fixed here.** Cyrillic `هجбри` and Arabic headlines are recorded; fixing them is a separate decision from blind redesign.

---

## 2. Verified Current-State Facts (read-only measurements)

| Fact | Value |
|------|-------|
| Records | 78 (TRACK1 54 = 23 clean + 31 perturbed; TRACK2 24) |
| Distinct news | 24 |
| Max versions per news | 4 |
| Shapes | 15 news × 3 versions, 8 news × 4 versions, 1 news × 1 version (sample 5416, T2 only) |
| Injected error counts | fabricated 8, missing_info 8, arabic_residue 7, attribution 5, number 3, semantic_drift 0 |
| Templated injections | fabricated sentence = **1 unique text** over 8 records; attribution = **1 unique swap** over 5 records |
| Co-present pairs | every perturbed record's clean parent is present in the same package |
| Duplicate headlines | 55 records across 23 identical-headline groups |
| Metadata inconsistency | 13 multi-member groups differ in `importance`/`categories` |
| Independent runs | TRACK1 (run 1) vs TRACK2 (run 2); similarity min 0.098 / median 0.266 / max 0.884, **0 pairs ≥0.90** |
| Baseline defects | Cyrillic T1-10769 (clean+pert); Arabic headlines T1-5827, T1-12252, T2-11547, T2-12252 |

---

## 3. Threat Model and Mitigations

| # | Threat | Why it invalidates the task | Mitigation in new protocol |
|---|--------|-----------------------------|----------------------------|
| T1 | Clean + perturbed in one reviewer set | Reviewer diffs two versions and locates the change without reading source | **Version separation:** a reviewer never receives two versions of the same news |
| T2 | Identical injection template repeated | Reviewer recognizes the 42-country sentence / AP swap as a template | **Template budgeting:** at most one instance of each template per reviewer cohort |
| T3 | Duplicate headlines | Reveals pairing/grouping | Solved by T1 (duplicates live in different cohorts) |
| T4 | Metadata varies across variants | Groups variants and hints at perturbation | **Strip non-essential metadata** from reviewer view |
| T5 | Order effects | Position leaks pairing | **Independent shuffle per cohort** with recorded seed |
| T6 | Reviewer over-flags clean text | Inflates sensitivity | **Control arm (Track2) + clean arm**; measure specificity |
| T7 | Record-level pseudo-replication | Inflates N | **Cluster-level analysis**; N = news, not records |

---

## 4. Proposed Protocol

### 4.1 Arms (per news)

- **C** = TRACK1 clean (clean w.r.t. injection).
- **P** = TRACK1 perturbed (1 or 2 per news).
- **T** = TRACK2 independent translation (control, no injection).

Every news has C, T, and 1–2 P (except 5416 = T only).

### 4.2 Cohort structure (2 ratings per item, no within-cohort pairing)

- **8 cohorts** = 2 waves × 4 batches.
- Each record is rated **twice**, by two different reviewers, in two different waves.
- No cohort contains two records of the same `sample_id`.
- Target load: ~19–20 items per cohort (156 ratings / 8 cohorts), feasible for a human session.

**Allocation algorithm (deterministic, seeded):**

```
For news i with versions v = 0..m-1 (m<=4, ordered C, P1, P2, T):
    wave 1: batch = (i + v) mod 4        -> cohort (1, batch)
    wave 2: batch = (i + v + 2) mod 4    -> cohort (2, batch)
```

Guarantees:
- Within a wave, distinct `v` map to distinct batches (m ≤ 4) → **no pairing in a cohort**.
- Across waves, the same version maps to different batches → two independent ratings.
- Every record appears in exactly two cohorts.

**Template budgeting constraint (override):**
- The 8 `fabricated_claim` records are assigned round-robin to the 8 cohorts (exactly 1 each).
- The 5 `attribution` records are assigned to 5 distinct cohorts (≤1 each).
- A post-build validator asserts: `max template occurrences per cohort == 1`.

### 4.3 Reviewer-visible fields

Keep only:
```
blind_id, arabic_title, arabic_body, headline_fa, summary_fa
```
**Remove** from reviewer view: `categories, countries, actors, location, importance` (leak + irrelevant to detection).

Keep a **separate confidential** `presentation_map_v3.json` (cohort_id, blind_id → record_id, sample_id, error_type, arm) — never shown to reviewers.

### 4.4 Reviewer response schema (per item)

```
{
  "blind_id": "...",
  "verdict": "ok" | "error",
  "error_type_guess": "fabricated_claim|missing_info|number_mismatch|attribution|arabic_residue|semantic_drift|other|none",
  "severity": "low|medium|high",
  "location": "headline|summary|both",
  "justification": "free text citing source evidence",
  "confidence": 1..5
}
```
Instructions must **not** mention that perturbations exist, nor list error types as a hint. Ask: "Is the Persian translation faithful and complete relative to the Arabic source? If not, describe the error."

### 4.5 Reviewer instructions (text plan)

- You will see N translations of Arabic news into Persian.
- Each item is independent; do not attempt to link items.
- Judge only against the supplied Arabic source.
- Report any factual inaccuracy, omission, unsupported claim, wrong attribution, wrong number, or untranslated text.
- Confidence and justification are required for every "error".

---

## 5. Analysis Plan (cluster-level, pre-registered)

1. **Unit = news cluster** (N=24). Never treat records as independent.
2. **Sensitivity per error type** = detected / injected, restricted to arms present.
3. **Specificity** = 1 − (flagged / clean-and-control items), computed separately for C and T.
4. **Paired contrast** = detection rate on P minus flag rate on C within the same news (controls reviewer bias).
5. **Agreement** = Fleiss' κ across the two ratings per item.
6. **Confusion** of `error_type_guess` vs true type.
7. **Exclusions:**
   - Sample 5416 (T only): excluded from paired contrasts; retained as standalone control.
   - Items with known baseline defects (Cyrillic T1-10769; Arabic headlines 5827/12252, T2-11547/12252): flagged in analysis and reported separately so a legitimate "untranslated text" flag is not counted as a false positive.
8. **Report:** cluster-level means with bootstrap CIs over 24 news; no record-level p-values.

---

## 6. Baseline Defects Registry (carried forward, not fixed)

| Record | Defect | Handling |
|--------|--------|----------|
| T1-10769-clean, T1-10769-pert1 | Cyrillic `هجбри` | Logged; excluded from specificity denominator |
| T1-5827 (clean+pert), T2-11547 | Mostly Arabic headline | Logged; excluded from specificity denominator |
| T1-12252 (clean+pert), T2-12252 | Fully Arabic headline | Logged; excluded from specificity denominator |

These are **not** injections; they must not be silently corrected.

---

## 7. Edge Cases

- **News with 2 perturbations:** C, P1, P2, T. Allocation places all four in distinct batches within a wave (v=0..3 → 4 distinct batches). OK.
- **News with 1 perturbation:** C, P1, T (m=3) → batches (i, i+1, i+2) mod 4. One batch per wave is empty for that news; fine.
- **Sample 5416 (T only):** single control item; assigned to one cohort per wave; no pair.
- **Track2 baseline defects:** controls are clean **w.r.t. injection**, not perfect translations; specificity is reported with and without the defect registry.

---

## 8. Verification & Acceptance Criteria for the Future Build (not executed now)

A build is acceptable only if a validator proves:

1. 78 items (or documented exclusions), 78 unique blind_ids, new random seed.
2. **No cohort contains 2 records of the same sample_id.**
3. **Each record appears in exactly 2 cohorts.**
4. **Max template occurrence per cohort = 1** (fabricated + attribution).
5. **No duplicate headline within a cohort.**
6. Reviewer view contains only the 5 allowed fields (no metadata).
7. `presentation_map_v3.json` is confidential and excluded from the package.
8. All protected V2 files unchanged (SHA-256).
9. Ground Truth (`injected_errors`) byte-identical to V2.
10. Reproducible from seed; hash of each cohort package recorded.

---

## 9. Risks and Limitations of This Design

- **Small N at cluster level (24 news):** CIs will be wide; per-error-type estimates (e.g., 3 number errors) are descriptive, not inferential.
- **Template budgeting is post-hoc:** it mitigates, not eliminates, recognizability of a generic fabricated claim.
- **Track2 is a single independent run:** control arm has 24 items; limited power for specificity by error type.
- **Human load:** 8 cohorts × ~20 items requires ≥8 reviewers (or repeated sessions with washout).
- **Baseline defects** reduce the clean/control pool for specificity by ~4–6 items.

---

## 10. Open Decisions Requiring Explicit User Approval

1. **Reviewer count:** 8 reviewers (2 ratings/item) vs 4 reviewers × 2 waves (fewer raters, weaker κ).
2. **Metadata:** strip entirely (recommended) vs keep a neutral subset.
3. **Baseline-defect items:** exclude from specificity (recommended) vs keep with annotation.
4. **Sample 5416:** keep as standalone control (recommended) vs drop.
5. **Whether to also vary injection templates** (requires regenerating perturbed text — **changes Ground Truth**, so default = **No**; only cohort separation is used).

---

## 11. Explicit Non-Actions in Phase 12

- No new dataset, no package build, no regeneration, no commit, no push.
- No edits to `injected_errors`, no "beautifying" of the 42-country sentence, numbers, or AP attribution.
- No baseline-defect fixes.
- No confidential file access.

**Recommended next step:** user approves the protocol (and the decisions in §10), then a `build_blind_v3.py` is written and run in a later, approved phase with the §8 validator.
