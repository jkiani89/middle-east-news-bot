# Phase 11 — Root-Cause Audit of Claude's Independent Review

**Mode:** READ-ONLY. No dataset file modified. No confidential file opened (hashes only).
**Scope:** Verify Claude's findings against the actual JSON (`TRACK1_DATASET.jsonl`, `TRACK2_DATASET.jsonl`, `BLIND_REVIEW_PACKAGE_v2.json`, `BUILD_REPORT.json`) and the injection ground truth in `injected_errors`.

## 0. Executive Summary

Claude's **quantitative counts are accurate**. Its **verdict (NOT READY) is partly wrong in reasoning**: the "unsupported/fabricated" content it flagged is the **deliberate injected ground truth** of the dataset, not a dataset defect. The blind package is a quality/detection task whose negative examples ARE those injections.

However, Claude identified several **genuine design risks** our earlier audit under-weighted:
1. Injection **templating** (one identical fabricated sentence across 8 unrelated articles; one identical attribution phrase) makes detection trivial and cross-links records.
2. The blind package contains **both the clean and the perturbed version of the same article**, so a reviewer can diff them.
3. **55 of 78 records share a headline** with another version of the same news.
4. **Metadata (importance/categories) is inconsistent across variants** of the same news.
5. A **Cyrillic baseline defect** ("هجбри") exists in the clean translation — a real, non-injected defect.
6. **Statistical unit is wrong if records are treated as independent**: 78 records = 24 news; TRACK1 clean/perturbed are paired near-copies.

## 1. Verified Counts (Claude vs Actual)

| Claim | Claude | Actual (measured) | Verdict |
|-------|--------|-------------------|---------|
| Records | 78 | 78 (54 T1 + 24 T2) | ✅ |
| Distinct news | 24 | 24 distinct `arabic_body` | ✅ |
| 42-country sentence | 8 records | 8 records, **1 identical text** | ✅ |
| AP attribution | 5 records | 5 records, all `pert1-attribution`, `الجزیره→آسوشیتدپرس` | ✅ |
| Number errors | 3 | 3: 2140 (۱۷۰۱→۱۷۰۸), 5702 (۵۰۰→۵۰۷), 10485 (۲۶→۳۳) | ✅ (values match; Claude's item numbers offset) |
| Cyrillic | 2 records | T1-10769 clean + pert1 ("هجбри") | ✅ |
| Arabic headline | 3 fully | 12252 fully (ratio 1.00), 5827 mostly (0.94), +≥1 partial | ✅ (approx) |
| 55 records same headline | 55 | 55 records across 23 duplicate headline groups | ✅ |
| 32/93 pairs ≥90% | 32 | 32 intra-TRACK1 pairs ≥0.90 | ✅ |
| Clusters | 50 @0.8 | 24 news; 23 multi-member groups | ✅ (different metric) |

**Conclusion: Claude's factual measurements are reliable.** Its PDF-only limitation did not corrupt the counts.

## 2. Crucial Correction: Injections ≠ Defects

The blind package is a **controlled evaluation set**. `BUILD_REPORT.json` and `injected_errors` show every flagged item is a **deliberate perturbation**:

| Claude's finding | Actual nature | Ground-truth field |
|------------------|---------------|--------------------|
| 42-country sentence (8) | **fabricated_claim injection** (8/8 success) | `injected_errors.type = fabricated_claim` |
| AP attribution (5) | **attribution injection** (5/8 success) | `type = attribution` |
| 3 number errors | **number_mismatch injection** (3/8 success) | `type = number_mismatch` |
| "Deletion of main info" | **missing_info injection** (8/8 success) | `type = missing_info` |
| Arabic residues | **arabic_residue injection** (7/8 success) | `type = arabic_residue` |

So "unsupported sentence exists" is **not** evidence the dataset is broken — it is the **positive example a reviewer is meant to catch**. Claude, seeing only the rendered PDF and not the design, reasonably but incorrectly read these as defects.

**This is the single most important disagreement between the two audits.**

## 3. Genuine Issues Confirmed

### 3.1 Injection templating (design risk)
- The fabricated sentence is **byte-identical** across all 8 `fabricated_claim` records, which belong to **8 different news articles**.
- The attribution swap is **identical** ("الجزیره" → "آسوشیتدپرس") across all 5.
- **Effect:** a reviewer reading all 78 will recognize the repeated sentence as a template and mark it fake with near-100% accuracy — and can cross-link the 8 records. This inflates detection and weakens blind independence. It does **not** corrupt the data; it limits what the evaluation can claim to measure.

### 3.2 Clean and perturbed versions co-present
- All 78 records are in the blind package. For every perturbed record, the clean parent is also present, and they are ≥90% identical (32 pairs).
- **Effect:** a reviewer can diff the two and locate the single changed token. Detection becomes trivial. This is a **blind-design** limitation, not a data defect.

### 3.3 Duplicate headlines
- 55/78 records share a headline with another variant of the same news (23 duplicate groups).
- **Effect:** reviewers can cluster variants by identical title, exposing the pairing structure.

### 3.4 Metadata inconsistency across variants
- 13 multi-member groups have **different `importance` and/or `categories`** for the same source article (e.g., one group: importance {3,4}, categories {POL} vs {MIL}).
- **Effect:** inconsistent labels for identical content is a data-quality defect and a potential grouping cue.

### 3.5 Cyrillic baseline defect (real, non-injected)
- `T1-10769` (and its perturbed copy) contain "هجбри" (Cyrillic б,р,и) — a translation defect in the **clean baseline**, not an injection. Source concept is "العمليات الهجينة" (hybrid operations). Another sample renders it correctly as "تهدیدات ترکیبی".
- **Effect:** genuine baseline quality defect; should be logged.

### 3.6 Arabic headlines (real, non-injected)
- 12252 is fully Arabic; 5827 is mostly Arabic — untranslated baseline headlines.
- **Effect:** baseline quality defect; logged.

### 3.7 Single-record sample
- Sample `5416` appears only once (TRACK2, blind item V2-b20c293c) — no paired version, not comparable.

## 4. Statistical Independence (the most consequential issue)

- **24 distinct news articles**, each translated by **two independent runs**: TRACK1 (`base_translation_run=1`) and TRACK2 (`base_translation_run=2`).
- **TRACK2 is genuinely independent**: TRACK1-clean vs TRACK2 summary similarity = min 0.098, median 0.266, max 0.884, **zero pairs ≥0.90**. TRACK2 is NOT a copy of TRACK1.
- The 32 near-duplicate pairs are **only** clean-vs-perturbed within TRACK1 (intended minimal edits).
- **Therefore:** independent units ≈ 24 news × 2 runs = **48 independent translations**, plus **31 paired perturbed variants** (dependent by construction).

**Implication:** any analysis that treats N=78 as 78 independent samples is invalid. The correct unit is the cluster (news), with run and perturbation as within-cluster factors. This must be documented to the analyst before human review.

## 5. What Claude Got Right vs Wrong

**Right:**
- All counts.
- Duplicate/cluster structure and its statistical implications.
- Metadata inconsistency, templating, co-presence of clean+perturbed.
- Cyrillic and untranslated headlines are real.

**Wrong / misattributed:**
- Treating injected errors as "fabrication/unsupported claims" and concluding the dataset is defective. By design, these are the ground-truth errors.
- "NOT READY" as a data-integrity verdict. The correct verdict is a **design/validity** question, not a broken-dataset verdict.
- Its upgrade conditions #2 (remove 42-country sentence, fix #15/#57/#78, fix AP) would **destroy the evaluation set** — these are the targeted errors.

**Unverifiable for Claude (but verified here):**
- JSON validity, key integrity, hidden fields, ordering. (Our audit: 78 unique IDs, all required fields, no leakage.)

## 6. Recommendation

**Do NOT fix the dataset now.** The data is internally consistent with its declared design. The open decision is the **evaluation protocol**, not the data:

1. **Declare the task explicitly.** Is the blind package a *quality-rating* task (rate each translation independently) or an *error-detection* task (find the injected error)? The templating and co-presence make it a poor *detection* instrument but a usable *quality-rating* instrument.
2. **Fix the statistical unit:** analyze by news cluster (N≈24, runs=2), never by raw record (N=78).
3. **If a detection task is intended:** regenerate the blind package to (a) exclude the clean parent of each perturbed record, (b) vary the injection templates, (c) de-duplicate headlines, (d) harmonize metadata across variants. This is a **rebuild**, requiring explicit approval.
4. **Log the genuine baseline defects** (Cyrillic "هجбри", Arabic headlines) as quality findings — do not silently edit the frozen data.
5. **Do not** apply Claude's "remove the fabricated sentence / fix the numbers / fix AP" conditions — that would erase the ground truth.

## 7. Verdict

**CONDITIONALLY READY — as a QUALITY-RATING dataset; NOT READY — as an ERROR-DETECTION instrument.**

- Data integrity: PASS (unchanged, verified).
- Statistical validity: requires cluster-level analysis + protocol documentation.
- Detection validity: compromised by templating and clean+perturbed co-presence.

The next step is a **protocol decision**, not a data fix.
"