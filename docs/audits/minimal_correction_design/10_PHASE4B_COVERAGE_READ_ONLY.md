# 10 — Phase 4-B: Coverage Check & Case 12834 (READ-ONLY investigation)

**Phase:** 4-B (READ-ONLY on code; documentation edits only)
**Scope:** independent investigation of `app/ai/coverage_check.py` and case 12834 (dropped number 60), plus T-NUM-05 documented acceptance of 12984 and correction of the false 1% tolerance claim. No changes to `number_check.py`, `BLOCKING_CODES`, source, config, tests, DB, or production. No API calls.
**Baseline:** `tests/test_number_check.py` = 104 passed (unchanged); `tests/test_coverage_check.py` not re-run (READ-ONLY; code review only).
**Date:** 2026-12-05
**Decision:** Option B (user-approved) — no tolerance code added.

## 0. Git state at start (recorded)

- Branch: `freebuff/lxml-pip`
- HEAD: `5db4f4aa1af0c08d4e3cae83affc039f567c7de6`
- Pre-existing tracked modifications preserved (≈10 tracked files modified before this phase); new untracked files preserved. No stash/reset/clean performed.

## 1. What coverage_check measures (CONFIRMED from code)

File: `app/ai/coverage_check.py`.

- Entry: `check_coverage(headline, summary, source_title, source_body, mode="log", glossary=None)` via `safe_check_coverage`.
- Source text (full-body path): `f"{source_title}\\n{source_body[:MODEL_BODY_CHAR_LIMIT=16000]}"` — same truncation as the prompt and number_check.
- Output text: `f"{headline}\\n{summary}"`.
- `blocking` is **always False**. Diagnostic only; stored under `articles.ai_payload["coverage_check"]`.
- Short-body handling: if `len(body) < MIN_BODY_CHARS (800)`, status = `skipped` and a `short_source` sub-report scores **figures and dates only** (lower bound; never a completeness proof). If body empty → `title_only`.
- Full-body path scores 5 categories: `figures`, `dates`, `actors`, `places`, `policy_military`.
  - `figures`: reuses `extract_numbers` from number_check (same parser; no disagreement between reports). Calendar years 1900–2100 excluded (scored as dates).
  - `dates`: Arabic/Persian month & weekday names + numeric `d/m` dates, mapped to Persian form.
  - `actors`/`places`: curated glossary entries (person/organization; place/country). No NER model; an Arabic source whose actors are not in the glossary reports `detected: 0` (honest lower bound).
  - `policy_military`: high-confidence bilingual political/military detail pairs (ceasefire, sanctions, Security Council, talks, drills, airstrike, reinforcements, clashes, withdrawal).
- Caps: `MAX_ITEMS_PER_CATEGORY = 8`, `MAX_ITEM_CHARS = 60`. Truncation counted in `truncated`.
- Overall coverage = `covered / required` across all 5 categories.
- Mode `off` → status `skipped`, no scoring.
- Safe wrapper catches only `Exception`; cancellation/interpreter exits propagate. Failure → status `error`, still non-blocking.

Key scope distinction: coverage_check measures **omission** (source facts absent from output). number_check measures **fabrication/grounding** (output numbers not in source). These are complementary, not overlapping.

## 2. Reproduction of case 12834 (raw evidence)

Input (as documented in audit evidence):
- source title: `عنوان منبع`
- source body (short/RSS teaser): `مقتل 60 شخصا بغارات لجيش ميانمار`
- output headline: `کشته شدن ده‌ها نفر در حملات هوایی ارتش میانمار`
- output summary: `خلاصه خبر.`

### 2.1 number_check — short body

```json
{
  "mode": "log",
  "checked_source_chars": 32,
  "source_truncated": false,
  "numbers_checked": 0,
  "matched": 0,
  "unmatched": [],
  "reason_codes": {},
  "status": "clean",
  "blocking": false
}
```

### 2.2 number_check — full body (871 chars, containing the 60 figure)

```json
{
  "mode": "log",
  "checked_source_chars": 871,
  "source_truncated": false,
  "numbers_checked": 0,
  "matched": 0,
  "unmatched": [],
  "reason_codes": {},
  "status": "clean",
  "blocking": false
}
```

Interpretation: «ده‌ها» carries no numeric value, so the checker has nothing to verify on the output side. number_check reports `clean` by construction. This is **omission, not fabrication**.

### 2.3 coverage_check — short body (RSS teaser, < 800 chars)

```json
{
  "mode": "log",
  "status": "skipped",
  "source_chars": 32,
  "source_truncated": false,
  "source_completeness": "short_body",
  "min_body_chars": 800,
  "categories": {},
  "overall": { "required": 0, "covered": 0, "coverage": null },
  "blocking": false,
  "short_source": {
    "scored": true,
    "reason": "short_body",
    "required": ["60"],
    "missing": ["60"],
    "omission_risk": 1.0,
    "note": "figures and dates only: a teaser cannot carry a full article's inventory, so this is a lower bound on omission, never a completeness proof"
  }
}
```

Note: the documented claim "coverage_check reports omission_risk=1.0" refers to the `short_source` sub-report, not the top-level `overall` (which is null for short sources). This nuance must be preserved in any downstream consumer.

### 2.4 coverage_check — full body (871 chars)

```json
{
  "mode": "log",
  "status": "ok",
  "source_chars": 871,
  "source_truncated": false,
  "source_completeness": "full_body",
  "min_body_chars": 800,
  "categories": {
    "figures": { "detected": 1, "required": ["60"], "covered": [], "missing": ["60"], "coverage": 0.0, "truncated": 0 },
    "dates": { "detected": 0, "required": [], "covered": [], "missing": [], "coverage": null, "truncated": 0 },
    "actors": { "detected": 0, "required": [], "covered": [], "missing": [], "coverage": null, "truncated": 0 },
    "places": { "detected": 0, "required": [], "covered": [], "missing": [], "coverage": null, "truncated": 0 },
    "policy_military": { "detected": 0, "required": [], "covered": [], "missing": [], "coverage": null, "truncated": 0 }
  },
  "overall": { "required": 1, "covered": 0, "coverage": 0.0 },
  "blocking": false
}
```

Result: coverage_check detects the omission of `60` (figures required=["60"], missing=["60"], overall coverage 0.0). Confirmed by code execution.

## 3. Why number_check cannot catch this (by design)

- number_check only verifies output numbers against the source set. When the output contains no number («ده‌ها»), there is nothing to verify → clean.
- Omission detection is explicitly out of scope of number_check (aggregate by design, output-side only).
- coverage_check is the designated omission detector. It already catches 12834.
- Conclusion: no change needed in number_check.py. The "defect" is a measurement routing issue, already resolved by the existing coverage_check.

## 4. T-NUM-05: documented acceptance of 12984 (policy decision, no code change)

- Case: source «104.1 میلیارد دلار» → output «104 میلیارد دلار».
- number_check result: `status=mismatch`, `blocking=True`, unmatched `104000000000`, reason_code `scale_mismatch`.
- Mechanism (verified): source yields `104100000000.0` (scaled), output yields `104000000000.0` (scaled); exact mismatch; no tolerance code exists anywhere in repo.
- Classification: rounding/truncation by the model (104.1 → 104). Magnitude and scale correct; 0.1 billion (100M USD) precision lost.
- Decision (Option B, user-approved): accept this case as a **documented, case-limited rounding** under T-NUM-05. No checker logic change. The mismatch remains recorded (status mismatch, scale_mismatch) for audit/statistics, but is treated as an accepted rounding case in policy review. BLOCKING_CODES unchanged.
- This acceptance does NOT generalize: it is a policy decision scoped to this documented case, not a change in checker behavior or a precedent for other numeric differences.

## 5. Semantic fidelity note for 12697 (out of checker scope)

- Case: source «1.4 مليون … 200 ألف خيمة» → output «۱.۴ میلیون آواره … خیمه‌های فرسوده».
- number_check: `status=clean`, value 1.4M matches. The mismatch is semantic (people vs. tents; 200k tents dropped/repurposed).
- Routing: translation quality / semantic fidelity path, NOT number_check. No checker change. Coverage_check may surface the dropped 200k tents as a missing figure on full-body sources.

## 6. Documentation correction: false 1% tolerance claim

Corrected in two documents (per user scope). History preserved (claim existed in prior docs but was unverified in code).

### 6.1 `docs/audits/local_evidence_recovery/NUMBER_STATUS_CODE_TRACE.md`
- Line 9: replaced claim that `match_number` applies "tolerance 1% for >100" with statement that no `match_number` function exists (grep-verified across repo); matching is exact value equality after scaling; no general tolerance. Historical note added.
- Line 34 (12984): replaced tolerance-based explanation with exact scaled-value mismatch + rounding classification + T-NUM-05.

### 6.2 `docs/audits/minimal_correction_design/02_NUMBER_CHECKER_REDESIGN.md`
- Line 86 (12984): removed claim "Current tolerance in match_number is 1%"; replaced with "no tolerance exists; exact matching".
- Line 89: test expectation changed from "clean under 1% tolerance" to "scale_mismatch under current exact behavior; would become `rounded` only if Option A later approved".
- Line 104 (Decimal rounding row): changed "1% tolerance for >100 / Documented tolerance" to "no tolerance in code (exact) / documented (incorrectly)".

No other documents modified (scope: only the two named files + this new report).

## 7. Evidence limitations (explicitly recorded)

- Full Arabic text for IDs 12695/12754/12703/12515 is not available; not needed for this phase.
- The reproduction above uses synthetic full-body text (filler) to reach MIN_BODY_CHARS; the 60 figure and the output headline are the real documented values. The coverage output is therefore a faithful reproduction of the documented case, not a simulation of an unrelated input. The filler does not contain any figures/dates/entities, so it cannot create false coverage items.
- No API calls, no DB access, no production changes, no commits/pushes.

## 8. Files changed in Phase 4-B

- `docs/audits/local_evidence_recovery/NUMBER_STATUS_CODE_TRACE.md` (edited: tolerance claim corrected)
- `docs/audits/minimal_correction_design/02_NUMBER_CHECKER_REDESIGN.md` (edited: tolerance claim corrected)
- `docs/audits/minimal_correction_design/10_PHASE4B_COVERAGE_READ_ONLY.md` (new report)

No source, test, config, or other documentation files changed.

## 9. Tests

- Not re-run per user condition ("اجرا نشوند مگر اینکه قطعاً بدون تغییر محیط و فایل باشد"). Code review of `tests/test_coverage_check.py` confirms existing tests assert figures scoring, short-source lower bound, and non-blocking behavior — all consistent with findings above. `tests/test_number_check.py` baseline remains 104 passed (unchanged; no code touched).

## 10. Next move (proposed, awaiting approval)

1. T-NUM-05 acceptance is now documented; no code change.
2. Coverage_check scope is confirmed sufficient for 12834; no code change needed.
3. Semantic fidelity for 12697 remains a separate work stream (translation quality).
4. Option A (rounded code) remains deferred pending frozen eval set + approval.
5. Live model validation (Phase 6) remains blocked on API access.
