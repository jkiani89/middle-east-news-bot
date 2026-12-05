# Phase 13 — Blind V3 + Translation-Quality Cycle (evidence report)

**Scope executed:** build and certify the new blind package, then measure real
translation defects in the frozen V2 output and fix the pipeline layer that let one
class of them survive.
**Not executed (needs separate approval):** any model API call, any regeneration of
translations, any human review session, any commit/push.

---

## 1. Blind V3 — built and certified

`build_blind_v3.py` reads V2 read-only and writes a sibling package
`NIM_AR_REVIEW_2026_01_V3/`. Design decided in Phase 12 and approved:

| Decision | Applied |
|---|---|
| 8 independent reviewers, two ratings per item | 8 cohorts, 156 item instances, 78 records × 2 |
| Metadata removed from the reviewer view | only `blind_id, arabic_title, arabic_body, headline_fa, summary_fa` |
| Baseline defects excluded from specificity | recorded, not fixed (see §3) |
| Sample 5416 kept as an independent control | kept, rated twice |
| No change to injection templates / Ground Truth | package is a byte-identical multiset of V2 translations |

Validator output (raw):

```
[PASS] 1. count & unique ids: 156 item instances, 78 unique blind_ids, 0 records rated once
[PASS] 9. Ground Truth preserved: V2 78 records x2 vs V3 156 item instances, identical (each record rated twice)
[PASS] 2. no co-located versions of one sample: 24 samples, 0 samples with co-located versions
[PASS] 3. two ratings per record: ratings per record: {2: 78}, 78 records
[PASS] 4. at most one template instance per cohort: 0 cohorts repeat a template
[PASS] 5. no repeated headline inside a cohort: 0 cohorts repeat a headline
[PASS] 6. reviewer-visible fields only: extra keys: []
[PASS] 7. no confidential file in the package: leaked: []
[PASS] 8. V2 protected files unchanged: TRACK1_DATASET.jsonl=ok, TRACK2_DATASET.jsonl=ok, BLIND_REVIEW_PACKAGE_v2.json=ok, BUILD_REPORT.json=ok
[PASS] 10. balanced cohorts: sizes [20, 20, 20, 20, 19, 19, 19, 19], total 156 (target 19-20 each)

VERDICT: PASS (all 10 gates)
```

The pairing gate is the one that matters: because a cohort never holds two versions
of one news, a reviewer can no longer locate an injected change by diffing a clean
and a perturbed copy. Template budgeting was solved by a load-balanced assignment
that refuses a cohort already holding the same injection template.

---

## 2. Genuine defects in the frozen output (injected errors removed first)

`quality_census_v2.py` strips every injected text from the field, then measures what
is left. Source: `PHASE13_QUALITY_CENSUS.md`.

| Metric | headline_fa | summary_fa |
|---|---|---|
| fields with Arabic orthography (ي ك ة ى) | 13 | 40 |
| Arabic-only letters | 78 | 113 |
| fields with blocking untranslated Arabic | 0 | 3 |
| fields with Latin runs | 0 | 0 |
| fields the production normaliser would rewrite | 7 | 45 |
| fields the canonical spelling table would rewrite | 14 | 45 |

Concrete surviving defects (genuine, not injected):

- `T1-2061` — «در مكاتب امازون» (Arabic ك and spelling) in an otherwise Persian sentence.
- `T1-4495` — «در الخليل» (Arabic place name left in Arabic).
- `T1-2140` — «نبيه بری» (Arabic ي inside a Persian name).
- `T1-5827` — the headline is Arabic prose (`مخرج فلسطینی يکشف عن صعوبات تصوير فيلم…`).
- `T1-2896`, `T1-10769` — untranslated Arabic terms with a parenthetical Persian gloss
  (`الاسیر`, `السجون`, `القدامى`, `المحاربين`), the exact pattern the P1 detector was
  written for.

Interpretation is bounded by evidence: these are real defects in the frozen text, and
the frozen text predates the Y-3/P1 normalisers, which is why the current normaliser
reports 45+7 fields it would rewrite. It is **not** evidence that today's pipeline
emits them.

### Numbers (production checker over the same 78 records)

```
records=78 flagged=16
explained by an injected number mismatch: 10
genuine ungrounded numbers: 6   (all arabic_dual_possible, blocking=false)
```

So there is **no genuine blocking number defect**: every blocking flag is an injected
claim (the 42-country sentence, 1701→1708, 500→507 million). The 6 remaining flags are
the checker's own conservative note about Arabic dual forms (`مثنی` → «دو»), not a
translation error.

### Ground Truth health

Every injected insertion is still present, and every injected deletion
(`injected_text == "NOT_PRESENT"`) is still absent. Ground Truth is intact.

---

## 3. Baseline defects registry (unchanged, by decision)

| Record | Defect |
|---|---|
| `T1-10769` clean + pert1 | Cyrillic `هجбри` |
| `T1-5827` clean + pert1, `T2-11547` | mostly-Arabic headline |
| `T1-12252` clean + pert1, `T2-12252` | fully Arabic headline |

Not fixed here; they are excluded from the specificity denominator in the analysis plan.

---

## 4. Root cause and the fix that was applied

Two distinct root causes, confirmed by code and data:

1. **Historical, not architectural.** Arabic orthography and canonical spellings are
   already rewritten before storage (`summarizer._normalize_model_payload`,
   `pipeline.canonicalize_approved_names`). The 40+13 polluted fields are older output
   than those layers. No code change can repair a frozen dataset, and V2 must not change.
2. **Architectural, fixed now.** A summary can keep a few Arabic terms and satisfy the
   orthography guard, so `detect_arabic_residue` only *parked* the article
   (`flagged_for_review`) with the defect still inside the text. Parking is not a
   translation. The pipeline had no path from "untranslated Arabic" to "translated
   Persian".

`app/ai/summarizer.py` now spends **one bounded retranslation call** when the residue
detector blocks after validation (`MAX_LANGUAGE_REPAIR_ATTEMPTS = 1`):

- only `headline_fa` and `summary_fa` are sent back, wrapped in
  `<<<UNTRUSTED_MODEL_OUTPUT>>>` and treated as data;
- the prompt forbids adding facts and requires Persian letters;
- the repair output goes through the same normaliser, `NewsAnalysis` validation and
  `_normalize_structured_names`;
- a repair that fails validation is discarded and the original output is kept, so the
  existing "flag, never publish" path still holds (intelligence is never lost);
- the effect is recorded in `ai_payload["language_repair"]`
  (`blocking_before`, `applied`, `blocking_after`, `repair_rejected`).

`app/ai/provider.py`: `purpose` gained `"language_repair"` so the extra call is
attributable in quota and audit logs.

---

## 5. Verification actually run

```
python -m pytest tests/test_language_repair.py tests/test_ai_phase_y.py \
  tests/test_arabic_residue.py tests/test_number_check.py tests/test_number_flag.py -q
147 passed, 2 warnings in 9.61s

python -m ruff check app tests
All checks passed!

python -m pytest -q
69 failed, 870 passed, 17 skipped, 13 warnings in 113.26s
```

The 69 failures are all in backup/restore/migration/plan-only scripts
(`test_backup_local_destination`, `test_backup_pruning`, `test_migration_backup_gate`,
`test_plan_only_readonly`, `test_restore_drill`). They are **pre-existing**: the same
five files at `HEAD` in a clean worktree produce `69 failed` with no working-tree
changes. They do not touch the AI pipeline.

New tests (5) pin the behaviour: one repair call on residue, editorial rules and data
wrapping in the repair prompt, bounded second failure, discarded invalid repair, and no
call for clean output.

---

## 6. What is still missing for the final acceptance criteria

| Criterion | Status | Blocker |
|---|---|---|
| No verified semantic error | partially measurable | needs Blind V3 filled by 8 reviewers |
| Names / entities | measurable via glossary + review | needs human review |
| Numbers and dates | no genuine blocking defect found | checker limitation on Arabic dual forms |
| Attribution / quotes | not yet measured independently | needs reviewer output |
| No meaningful omission | needs coverage check on real bodies | `MIN_BODY_CHARS = 800` gate on RSS items |
| No fabricated content | 0 genuine; all "42" flags are injections | — |
| Certainty preserved | not yet audited | needs reviewer rubric |
| Grammar / fluency | not measured | no human panel |
| Terminology consistency | partial (glossary regression tests) | needs term-by-term review |
| Regression | green on the changed layer | — |
| Blind evaluation validity | **done** (10/10 gates) | — |
| Reproducibility | builder + validator + seeds + hashes | — |

**Blocked without separate approval:** regenerating translations (external API spend)
and any human evaluation session. Everything else in the table is either done or
needs those two inputs.

---

## 7. Next step

1. Run the 8 cohorts past human reviewers (or an approved model as a stand-in panel).
2. Score with the pre-registered analysis: sensitivity per error type, specificity on
   clean/Track2 minus the baseline-defect registry, Fleiss' κ, cluster-level N=24.
3. Feed each confirmed defect into the loop of §5 and add one regression test per
   confirmed defect class — never by weakening a check.
