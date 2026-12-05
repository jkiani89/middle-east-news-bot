# Phase 19 — PLAN ONLY: Source-to-Translation Fact Coverage

**Status: PLAN ONLY. No code was changed, no fixture, no test, no data file was touched,
no API was called. Waiting for explicit approval.**

| | |
|---|---|
| branch | `freebuff/lxml-pip` |
| HEAD | `5db4f4aa1af0c08d4e3cae83affc039f567c7de6` (unchanged) |
| dirty entries | 36 (from Phases 13–18, unchanged in this phase) |
| protected SHA | TRACK1 `11497cd3…`, TRACK2 `2adc3fe1…`, BLIND_v2 `a8a59c5e…`, BUILD_REPORT `9f678908…`, BLIND_v3 `93952cc9…`, BUILD_REPORT_v3 `a46bef3e…` — all unchanged |

## 1. Files read (read-only, for grounding)

| file | what it gives us |
|---|---|
| `app/ai/coverage_check.py` | figures, dates, glossary items, policy terms; per-field coverage |
| `app/ai/number_check.py` | normalised numbers, word-numbers, ZWNJ forms, magnitude idioms |
| `app/ai/faithfulness.py` | Phase 18 measures: vague figures, known mistranslations, negation count |
| `app/ai/persian_lint.py` | Arabic residue detector + leak phrase list + allowlist |
| `app/ai/persian_text.py` | `normalize_letters`, glossary alignment helpers |
| `editorial/glossary.json` | v3: `canonical_fa` + source forms + kind (person/place/organization/country/`term`), with `context_required` / `review_required` flags |
| `data/.../NIM_AR_REVIEW_2026_01_V2/*.jsonl` | 78 frozen V2 records (source `title`+`body`, Persian `headline_fa`+`summary_fa`) |
| `docs/audits/.../phase17_run/results.json` | 10 Phase 17 re-translations + guard + repair meta |

**What is missing and cannot be invented:** the 78 V2 Persian translations were made from
the *whole* Arabic article, but their Persian text is a headline + a 2–3 paragraph summary.
There is no sentence alignment, no role annotation, no human labeling of facts, and the only
independent ground truth is Blind V3 (off-limits for development).

## 1.1 Self-assessment of the three amendments (honest)

| amendment | what it actually gains | residual weakness that remains |
|---|---|---|
| candidate linking ≠ semantic evaluation | a shared anchor can no longer masquerade as preserved meaning; the review's «حمله/تصرف» case is correctly `unknown` | Step 2 has no verb/role extractor, so most *meaning* questions land in `unknown`; the measure's real reach is omission / polarity / figure coverage, not full semantic coverage |
| two-sided evidence per fact | every non-`unknown` status is auditable down to two spans, so a reviewer can re-check any number in the report | the spans are located by the same deterministic extractors, so what the extractors cannot see is `unknown` too; the `unknown` share may dominate and must be printed, not hidden |
| `unknown` for unassessed dimensions | the measure can no longer earn a pass from its own incapacity | a high `unknown` share looks like a weak measure; that is exactly why it is reported rather than discounted, and why it disables any quality-threshold claim |

These three amendments make the measure *narrower and more honest*, not broader. It does not
become a "translation quality" measure in v1; it becomes a *fact-coverage and anchored-omission*
measure whose blind spots are printed.

## 2. Proposed final Fact schema

Only these fields are **essential** in v1 of the measure (everything else is optional or
`unknown`):

```json
{
  "fact_id": "F-<record>-<sentence>",
  "record_id": "T1-2061-clean",
  "sentence_id": 3,
  "anchors": {
    "entities": [{"kind": "organization", "glossary_id": "united-nations"}],
    "figures": [{"value": 3500000, "unit": "image"}],
    "dates": ["2021"]
  },
  "polarity": "positive | negative | unknown",
  "modality": "asserted | alleged | denied | uncertain | unknown",
  "attribution": "glossary_id or null",
  "event_type": "physical_action | speech | policy | other | unknown",
  "roles": {"agent": null, "patient": null, "destination": null, "source": null, "cause": null},
  "importance": {
    "level": "high | medium | low | undetermined",
    "assigned_by": "proposed | reviewed | verified",
    "reason": "string"
  },
  "annotation_origin": "human | injected | machine_proposal",
  "confidence": 0.0,
  "source_span": {"start": null, "end": null, "exact": false},
  "notes": []
}
```

Why `roles` start as `null`: the project has **no role extractor** and no role-labeled
corpus. A value invented by a heuristic here would be the exact self-confirming circle the
user is warning about. v1 measures entity-anchored presence/polarity/figures only and reports
role-level questions as `needs_review`, not as pass/fail. No code path may treat an
unresolved role, verb meaning or event type as an implicit "healthy" result: those
categories are `unknown` by default and are printed as such in every table.

Why `annotation_origin` is mandatory: a label produced by this tool is `machine_proposal`,
an injected fixture is `injected`, and only a human-reviewed label is `human`. `machine_proposal`
never counts as ground truth.

## 3. Extraction and matching without a model (deterministic, auditable)

**Extraction (proposed).** Sentence-level, from the existing modules only:

1. Split `source_ar.title` and `source_ar.body` into sentences; same for the Persian text.
2. In each sentence, find:
   * glossary entities by source forms (glossary v3 `source_forms` → `canonical_fa`), with `kind`;
   * numbers/dates via `extract_numbers` (already handles Arabic/Persian digits and word-numbers);
   * polarity via `faithfulness.negation_count` on the sentence;
   * modality/attribution via a small explicit marker list already used in the pipeline:
     «به ادعای»، «اعلام کرد»، «تکذیب»، «ادعا»، «گفته می‌شود»;
   * `event_type` only from glossary `term` entries (policy/economy terms) — otherwise `unknown`.
3. Emit one Fact per (sentence, entity-anchor set) with `roles: null` and
   `annotation_origin: "machine_proposal"`, confidence reflecting only deterministic match.

**Matching (proposed): two separate steps — candidate linking, then independent dimension
status. This is the first of the three amendments from the review.**

**Step 1 — candidate linking only.** A source fact and a Persian fact become a *candidate
pair* if and only if:

* they share at least one entity anchor with the **same glossary id** (so «امازون» ↔ «آمازون» is
  a candidate, but two different organisations never are), **or**
* they share an exact figure/date and at least one entity anchor.

A candidate pair is **not** a preserved fact. A shared entity or number only puts the pair in
the review set; by itself it says nothing about the event, the verb, the roles, the polarity,
the attribution or the relations.

**Step 2 — independent status per dimension.** For each candidate pair every dimension is
assessed on its own, and the pair's overall status is the **weakest** dimension — never the
strongest:

| dimension | verifiable in v1? | default when not verifiable |
|---|---|---|
| entity anchor present, same id | yes | — |
| figure / date / unit | yes (normalised equality) | `unknown` if either side is unparsed |
| polarity of the anchored proposition | yes (sentence-local) | `unknown` |
| modality / attribution | explicit marker list only | `unknown` |
| event / verb meaning | **no** | `unknown` |
| roles (agent / patient / destination / source) | **no** | `unknown` |
| cause / result | **no** | `unknown` |
| tense / order of events | **no** | `unknown` |
| relations between facts | **no** | `unknown` |

Overall status rules:

| condition | status |
|---|---|
| all verifiable dimensions equal, and no unverifiable dimension was needed to conclude | `preserved` (with `dimensions_checked` listed) |
| anchors present in both, some figures/dates absent | `partially_preserved` |
| anchors present in both, polarity opposite | `contradicted` |
| a Persian entity/figure with no source anchor | `unsupported_addition` |
| the source sentence's event has no located Persian counterpart (see §3.1) | `omitted` |
| any unverifiable dimension is needed to conclude, or no counterpart can be located | `unknown` |

The review's «نیروهای نظامی به مواضع حمله کردند» / «نیروهای نظامی مواضع را تصرف کردند» case is,
under this design, `unknown` (verb/event meaning is not verifiable in v1) — **not** `preserved`,
and the report must say so.

**What this design cannot do, stated now:** measure verb meaning, roles, cause/result,
tense/order or inter-fact relations. Those stay `unknown` in v1 and appear in every report
table; they are never implicitly counted as healthy.

## 3.1 Two-sided evidence is mandatory (second amendment)

No pair may be marked `preserved`, `partially_preserved`, `contradicted` or `omitted` without
**evidence recorded on both sides**:

```json
{
  "fact_id": "F-...",
  "source_evidence": {"sentence_id": 3, "span": [12, 41], "text_excerpt": "..."},
  "persian_evidence": {"sentence_id": 2, "span": [0, 33], "text_excerpt": "..."},
  "persian_text_scope": "headline | summary | full_text",
  "evidence_status": "located | not_located | ambiguous | absence_verified",
  "search_coverage": {
    "anchors_searched": ["united-nations", "3500000"],
    "persian_fields_searched": ["headline_fa", "summary_fa"],
    "persian_sentences_searched": 7,
    "complete_for_this_fact": true,
    "reason": "string"
  },
  "dimensions_checked": ["entity", "figure", "polarity"],
  "unverified_dimensions": ["event", "roles", "cause"],
  "status": "preserved | partially_preserved | contradicted | omitted | unsupported_addition | unknown",
  "status_reason": "string"
}
```

* `persian_evidence` may be `null` only when `evidence_status` is `not_located` or `ambiguous`,
  and then the status is `unknown`. For `omitted` the record must instead show
  `evidence_status: "absence_verified"` **and** a `search_coverage` block; see §3.2.
* If more than one plausible Persian span exists, `evidence_status` is `ambiguous` and the status
  is `unknown`.
* The algorithm may **never** fall back to guessing the counterpart and calling the pair
  `preserved`.

## 3.2 What counts as proof of `omitted` (first open point, recorded)

`not_located` only means *the search found no counterpart evidence*. It is **not** proof of
absence, and it never becomes `omitted` by itself.

To declare `omitted`, all of the following must hold and be recorded:

1. **Declared search scope.** `search_coverage` records the anchors searched, the Persian fields
   searched and the number of Persian sentences examined. A partial search cannot produce `omitted`.
2. **Scope is sufficient for that fact.** The missing anchor must be one expected to survive
   translation: a glossary entity with a `canonical_fa`, an exact figure/date, or a title/lead
   statement. A vague term, an inferred detail or an unlisted name is never grounds for `omitted`.
3. **The Persian text covers the source span.** The fact's `persian_text_scope` must be
   compatible with the text being searched.
4. **Negative check done.** No Persian sentence in the searched range matches the anchor, and the
   record names the sentences that were checked.
5. Otherwise the status is `unknown` (or `needs_review`) with
   `status_reason: "search_scope_insufficient"`.

**The decisive limitation of the 78 V2 records, now stated plainly:** their Persian fields are a
headline plus a 2–3 paragraph summary, while the Arabic `body` is the full article. An anchor absent
from the summary is *not* proof it was omitted from a full translation — it may simply be outside the
summary. So:

* a fact from `title`/lead whose scope is `headline`/`summary` can support `omitted` when §3.2.1–4
  hold;
* a fact from `body` tested against a summary has `evidence_status: "absence_verified"` **invalid**
  and must stay `unknown` with `status_reason: "persian_text_scope_insufficient"`.

`omitted` in v1 therefore measures *omission from the translated headline/summary*, not omission
from a full translation. The report must say this in every table's caption.

## 4. Test set and label origins (proposed)

| group | source | origin | may be used as ground truth? |
|---|---|---|---|
| A. healthy | the 10 clean V2 records (already clean in Phase 17) | existing register | **no** — a "clean" translation is not a labeled fact set |
| B. omissions | synthetic: delete one sentence with a known anchor | `injected` | only to measure detector sensitivity |
| C. distortions | synthetic: change one figure / flip one polarity | `injected` | only to measure detector sensitivity |
| D. additions | synthetic: add a glossary entity or a number not in source | `injected` | only to measure detector sensitivity |
| E. real Phase 17 texts | 10 re-translations | `machine_proposal` | **no**; review only |
| F. human-labeled pilot | 5–10 facts, stratified over the error types | `human` | **schema pilot only** — not statistical validity; see §4.1 |

Rules: fixtures B–D are new files under `tests/fixtures/phase19/` and never modify V2/Blind;
Blind V3 is not used for development or thresholds; a `machine_proposal` label never enters the
acceptance set.

### 4.1 Human pilot — approved scope and limits

Approved as a pilot only, not as a final reference for computing translation quality.

* Its purpose is to test that the schema can hold a human judgment, not to establish statistical
  validity of the measure.
* Labels must be produced by someone fluent in both Arabic and Persian. If two independent
  annotators are possible, both label and their disagreements are logged separately; if only one
  annotator exists, that single-annotator limitation is printed in every report using the pilot.
* The pilot is stratified: at least one case each of healthy, agent/event omission, verb-meaning
  change, negation/attribution change, cause/time omission and unsupported addition, insofar as
  those cases exist in the pilot texts.
* The 5–10 labels are never generalised to the 88 texts and are never used as an acceptance
  baseline for the pipeline.
* Fixture group B–D (synthetic) is approved as independent files under `tests/fixtures/phase19/`,
  each carrying its own error type and cause, with healthy and defective cases per error type, and
  never used as evidence of the quality of real translations.

### 4.2 Pilot sample selection (second open point, recorded)

Proposed start list (each line must be confirmed by reading the Arabic and Persian texts first):

| record | what it should exercise |
|---|---|
| T1-2946 | meaning error `غارات` (verb/operation change) |
| T1-2896-clean | preservation of agent + fine detail |
| T1-2896-pert1 | omission of information / agent |
| T1-2061 | vague figure |
| T1-10769 | preservation of figures and military terms |
| T1-1815 | healthy |
| T2-1815 | healthy on Track 2 |
| T1-4495 | figures + attribution check |
| T1-8754 | second quality-control case |

Selection rules:

1. The list is a **starting point**, not a final set: each record is confirmed only after reading
   its Arabic and Persian text and writing down its concrete facts.
2. The sample is **pre-registered before running the measure**. Its records and their expected
   error types are fixed first, so the measure's own easy cases are not cherry-picked afterwards.
3. Multiple facts from one article get independent `fact_id`s and independent labels; one article
   never counts as one label.
4. If a record's texts cannot be read or located, it is replaced with a logged reason — not
   silently swapped for a convenient case.
5. Blind V3, its answer key and mapping never influence which records are picked.

### 4.3 Single annotator (recorded)

The pilot proceeds with one annotator — it is not stopped for lack of a second.

* The single-annotator limitation and the absence of inter-annotator agreement are printed in every
  report that uses the pilot.
* If a second annotator later labels the same facts, disagreements are logged separately and the
  original labels are not overwritten without a record.
* The pilot never becomes a translation-quality baseline, with or without a second annotator.

## 5. Metrics (proposed)

Computed per error type (agent omission, event omission, cause/result omission, time/place
omission, verb/operation change, role change, polarity change, attribution change, vague figure,
unsupported addition), each with precision / recall / F1 and separate FP and FN counts.

* Fact-level and article-level metrics are reported separately.
* Micro and macro averages are reported separately.
* Healthy and defective subsets are reported separately.
* `unknown`/`needs_review` facts are **excluded from the numerator and denominator, and their
  count is printed** next to each metric.
* The number of evaluated and unlabeled facts is printed for every table.
* No production threshold is derived from synthetic fixtures or the 88 texts. If data is enough
  only for a queue, the report says so.

## 6. Negation, at the proposition level

For every source proposition containing a negation/denial marker:

1. locate the corresponding Persian proposition via the same anchor matching;
2. compare polarity of **that proposition**, not the document total;
3. report `negation_moved`, `negation_dropped`, `negation_added`, `scope_changed` separately;
4. treat «تکذیب»، «انکار»، «عدم وقوع» and «احتمال» as distinct modalities, not synonyms.

`faithfulness.loses_negation` (Phase 18) stays as a coarse backstop only; the proposition-level
result is the one this measure reports.

## 7. Planned code (only after approval)

| file | change |
|---|---|
| `app/ai/facts.py` (new) | `Fact` dataclass, `extract_sentence_facts`, `anchor_match`, `classify` |
| `app/ai/fact_coverage.py` (new) | per-type metrics, micro/macro, unknown accounting, report builder |
| `tests/fixtures/phase19/*.json` (new) | A–D fixtures, each labeled `injected` |
| `tests/test_phase19_facts.py` (new) | positive and negative tests per error type |
| `docs/audits/.../phase19_evaluate.py` (new) | read-only evaluation over 78+10 texts |

Not planned: any change to the pipeline, the prompt, the taxonomy, the V2/Blind files, the
dependency set, or the production configuration.

## 8. Acceptance criteria for the implementation (after approval)

1. Fact schema frozen before implementation; every fact has origin + confidence.
2. Extraction is deterministic and reproducible (same input → same facts).
3. Candidate linking and per-dimension status are separate code paths; no code path turns
   a shared anchor into `preserved` by itself.
4. Role/cause/verb-level gaps reported as `unknown`/`needs_review`, not scored as passes.
4a. No `preserved`/`contradicted`/`omitted` without a two-sided evidence record (§3.1); a
    missing or ambiguous counterpart yields `unknown`.
4b. Verb/role/cause/tense/inter-fact dimensions are always `unknown` in v1 and printed in
    every metric table.
4c. Candidate linking and dimension status tested on the fixture groups; per-type FP/FN reported.
4d. `omitted` requires a valid `search_coverage` and a compatible `persian_text_scope` (§3.2);
    a body fact tested against a summary stays `unknown`.
4e. The pilot sample is pre-registered before the measure runs (§4.2), and the single-annotator
    limitation is printed in every report using it (§4.3).
5. Proposition-level negation compared, including `scope_changed`.
6. Every metric table prints its denominator and the count of excluded unknowns.
7. The evaluation over the 88 texts separates `machine_proposal` from anything human.
8. New tests and existing tests green; ruff clean; protected SHA unchanged.
9. No API call, no cost, no commit/push/deploy; no taxonomy change; Blind V3 untouched.

## 9. Execution order (after approval)

Staged, one step per turn, each step ending with raw evidence and a stop for approval (R-03):

1. Finish the Fact schema and the two-sided evidence contract (§2, §3.1, §3.2).
2. Build the independent synthetic fixtures A–D in `tests/fixtures/phase19/`.
3. Implement candidate linking and the independent per-dimension status, and test them on the
   fixtures.
4. Test the known error cases and the healthy cases (including the `غارات` case and the
   `حمله کردند`/`تصرف کردند` case, which must come out `unknown`).
5. Run the 5–10 fact human pilot (pre-registered per §4.2) and review the labels — and any
   disagreements, if a second annotator exists — as recorded in §4.3.
6. Write the limitations and metrics report, with no statistical-validity claim.

Across every one of these steps: Blind V3, its answer key and its mapping never enter
implementation, tests, sample selection, thresholds or tuning, and datasets/36 dirty entries stay
untouched.

## 10. Explicit confirmation

No file was changed, no fixture or test was created (other than this plan document), no dataset
or Phase 17/18 output was modified, no key was read, no API/network call was made, and no commit,
push, migration or production change occurred.

**Waiting for your explicit approval of this plan before any code.**

## 11. Step 1 implementation record (schema + evidence contract only)

Created / changed files:
- `app/ai/facts.py` (new) — data contract only: enums, dataclasses, pure validation helpers,
  canonical reason strings. No extraction, candidate linking, scoring or I/O.
- `docs/audits/v2_final_readiness/PHASE19_PLAN.md` (this edit) — step-1 record appended.

Schema summary:
- `Fact` with `status: FactStatus` (default `unknown`) and `evidence: Optional[EvidenceRecord]`.
- `EvidenceRecord` with source/persian spans, `persian_text_scope`, `evidence_status`
  (`located | not_located | ambiguous | absence_verified`), `search_coverage`, matched/unverified
  dimensions, `status_reason`.
- `SearchCoverage` declares anchors searched, Persian fields searched, sentences searched,
  `complete_for_this_fact`, reason.
- `Importance`, `Span`, `EntityAnchor`, `FigureAnchor`.

Status definitions (§3, §3.1, §3.2):
- `preserved`: all verifiable dimensions equal AND no unverifiable dimension needed.
- `partially_preserved`: anchors present, some figures/dates absent.
- `contradicted`: anchors present, polarity opposite.
- `unsupported_addition`: Persian anchor with no source counterpart.
- `omitted`: only with `evidence_status=absence_verified` + complete `search_coverage` +
  compatible `persian_text_scope`.
- `unknown`: default for everything else, including all unverifiable dimensions.

Canonical `unknown` reasons: `anchor_not_located`, `persian_counterpart_ambiguous`,
`search_scope_insufficient`, `persian_text_scope_insufficient`, `verb_meaning_not_verifiable`,
`role_not_verifiable`, `cause_not_verifiable`, `tense_order_not_verifiable`,
`relations_not_verifiable`, `polarity_mismatch`, `figure_mismatch`.

Pure helpers: `status_requires_evidence`, `valid_evidence_for`, `validate_fact`, `is_verifiable`.
No tests were run and no fixtures were created in this step.

### 11.2 Limited cleanup (Option B) — applied

Changes to `app/ai/facts.py` only:
1. Removed dead block (lines 397–403) that dereferenced `None` evidence; its checks were
   already covered by `valid_evidence_for`.
2. `status_reason` now must be canonical (member of `STATUS_REASONS`) when non-empty.
3. `omitted` now requires a non-empty canonical `status_reason`.
4. `SearchCoverage.complete_for_this_fact=True` now also requires `persian_fields_searched`
   and at least one anchor field non-empty.
5. `Fact.anchors` keys restricted to `{entities, figures, dates}` (in `__post_init__`
   and re-checked in `validate_fact`).
6. `EvidenceRecord.__post_init__` now rejects dimension overlap, non-verifiable dimensions
   in `unverified_dimensions`, and non-verifiable dimensions in `matched_dimensions`.
7. `validate_fact` now re-validates anchors/roles against post-construction mutation.
8. `partially_preserved` now requires `persian_text_scope != summary` (in both
   `valid_evidence_for` and `validate_fact`).

No extractor, fixture, test, candidate linking, scoring, API, or protected-file change.

### 11.3 Step 2 — synthetic fixtures A–D (schema extension + fixtures)

Schema extension (reason strings only; no structural change):
- Added `modality_mismatch` and `attribution_mismatch` to `STATUS_REASONS`
  so contradicted cases on verifiable dimensions modality/attribution can carry a
  canonical reason. No new statuses, dimensions, or dataclasses.

Created files (all synthetic; no real V2/V3 data used):
- `tests/fixtures/phase19/healthy.json` (2 cases, 2 facts) — A-001, A-002.
- `tests/fixtures/phase19/omissions.json` (4 cases, 4 facts) — B-001..B-004.
- `tests/fixtures/phase19/meaning_changes.json` (4 cases, 4 facts) — C-001..C-004.
- `tests/fixtures/phase19/additions.json` (4 cases, 4 facts) — D-001..D-004.

Total: 14 cases, 14 facts. Every fact passes `validate_fact` (verified by a one-off
load script, not a test run). No extractor, candidate linking, scoring, API, test,
commit or push.

Open limits carried into Step 2 (not resolved here):
- `source_search_coverage` still absent for `unsupported_addition`.
- `anchors` inner list contents and `roles` values not deeply validated.
- `partially_preserved` does not yet require `search_coverage`.
- `complete_for_this_fact` semantic correctness remains producer responsibility.

### 11.1 Amendments after review (still Step 1)

1. `distorted` removed from `FactStatus`. Polarity/figure change with anchor present =
   `contradicted` (dimension in `status_reason`); unprovable verb/role change = `unknown`.
2. `SearchCoverage` now records exact sentence ids (`persian_sentence_ids_searched`),
   `expected_anchors` and `searched_anchors`, plus a count-consistency check and an
   expected⊆searched check when `complete_for_this_fact=True`.
3. Immutability: `frozen=True` retained; nested mutability documented as a known limitation
   and immutable-by-convention. No wide structural change.
4. `partially_preserved` defined precisely: located anchor + all present verifiable dimensions
   agree + at least one verifiable dimension absent; a changed value is `contradicted`.

Cross-checks added to `valid_evidence_for` / `validate_fact`:
- `not_located` / `ambiguous` evidence may only accompany `unknown`.
- `absence_verified` may only accompany `omitted`.
- `omitted` requires complete `search_coverage` (and never from `not_located` alone).
- `contradicted` / `partially_preserved` / `unsupported_addition` require non-empty
  `status_reason`.
-   `Fact.__post_init__` validates `anchors`/`roles` types and the five role keys.

---

## 12. Step 3 design — Candidate Linking + Dimension Status (APPROVED FOR DOCUMENTATION)

**Status: DESIGN APPROVED FOR DOCUMENTATION ONLY. No code, schema, fixture, test, API,
commit or push. Implementation still requires a separate, explicit authorization.**

### 12.1 Scope and non-goals

**In scope:**
- Candidate linking (anchor-based only) — proposes Persian counterpart spans.
- Independent per-dimension status computation.
- Overall status via weakest-dimension rule with explicit resolution for multiple candidates.
- Tests on the synthetic fixtures A–D (after separate authorization).

**Out of scope (forbidden):**
- Semantic scoring (embedding, LLM judgment, semantic similarity).
- Extraction from real news data.
- Use of Blind V3 / Answer Key / BLIND_ID_MAPPING.
- Modification of schema, fixtures, or protected files without separate authorization.

### 12.2 Anchor taxonomy (P0-1)

- `identity_anchors = {entities}` (matched by glossary id).
- `supporting_anchors = {figures, dates}`.
- A valid Candidate requires **≥ 1 shared identity anchor**.
- Figure/date-only overlap is recorded as a **search hint**, not a Candidate.
- A Fact with no identity anchor → result `unknown` (cannot be linked).

### 12.3 Candidate linking (what it does / must not do)

**Does:**
- Input: one source `Fact` + Persian text/spans.
- Output: list of `CandidateMatch {persian_span, matched_anchors, match_type: "exact_anchor"}`.
- Only exact anchor matches (glossary id / value / date string equality).

**Must not:**
- Judge sentence meaning («these two sentences are the same»).
- Assign status (only proposes candidates).
- Mutate the source Fact.
- Produce a Candidate without a shared identity anchor.
- Turn a shared anchor into `preserved` by itself.

**Key principle:** anchor sharing = *where to look*, not *proof of preservation*.
A shared entity or number is **not** evidence that the fact was preserved.

### 12.4 Dimension status — four states (P0-3, P0-4)

| state | definition |
|---|---|
| `present_and_equal` | dimension found on both sides, values equal |
| `present_but_different` | dimension found on both sides, values differ |
| `absent` | expected dimension not found despite a valid search (verified absence) |
| `not_observable` | dimension cannot be evaluated (unverifiable or insufficient scope) |

`None == None` is **not** `present_and_equal`; it is `not_observable`. Equality is accepted
only when presence and verification on both sides are documented.

Verifiable dimensions (v1): entity, figure, date, polarity, modality, attribution.
Unverifiable dimensions (v1): event, roles, cause, tense_order, relations → always `not_observable`.

### 12.5 Absence verification — independent stage (P0-2, P0-8)

**Fact absence vs dimension absence (P0-8):**
- `omitted`: the **entire Fact/proposition** is not found despite valid coverage.
- `partially_preserved`: the Fact was identified but ≥ 1 verifiable dimension is absent (verified).
- A dimension-level `absent` does **not** automatically become Fact-level `omitted`.

**Rules:**
- No Candidate found never produces `omitted` by itself.
- Absence must be proven by an independent, auditable stage with a valid `SearchCoverage`
  (complete=True, searched fields, sentence ids, recorded search result).
- Without that evidence → `unknown`.
- Candidate linking never produces `omitted`.

### 12.6 Overall status algorithm (P0-6, P0-7, P0-8)

```
candidates = identity-matched candidates (≥ 1 identity anchor)
if not candidates:
    if absence_verified (SearchCoverage complete + searched + recorded result):
        → omitted
    else:
        → unknown
else:
    evaluate each candidate independently (4-state dims)
    # reference check
    if reference (same proposition) is indeterminate:
        → unknown  (+ notes: "reference indeterminate")
    # dimension consistency check (P0-7)
    elif any candidate is unknown AND another is preserved:
        → unknown  (unknown candidate is not outvoted)
    elif candidates share label but evidence overlap insufficient
         (e.g. one verified only entity, another only date):
        → unknown  (+ notes: "insufficient evidence overlap")
    elif any candidate has clear present_but_different AND reference compatible:
        → contradicted
    elif all candidates agree AND evidence sufficient & consistent (P0-6):
        → that status
        # preserved requires: identity anchor + ≥1 verified verifiable dim +
        # all observed verifiable dims == present_and_equal + no verified absence
    elif candidates agree on partially_preserved AND coverage sufficient:
        → partially_preserved
    else:
        → unknown
```

**P0-7 (candidate aggregation safety):**
- Same overall-status label alone is **not** sufficient for aggregation.
- Reference compatibility and dimension consistency must be verified first.
- A candidate with `unknown` is never outvoted by a `preserved` candidate.
- `preserved` is only issued when **all** related, attributable candidates carry sufficient,
  consistent evidence — each candidate's evidence remains **independent**; only compatible
  candidates contribute, and their evidence is not collapsed into a single label.
- Reference ambiguity → `unknown`.

**P0-6 (preserved condition):**
- ≥ 1 valid identity anchor.
- ≥ 1 verifiable dimension actually verified (state ∈ {present_and_equal, present_but_different}).
- All observed verifiable dims == present_and_equal.
- No present_but_different or verified absent dimension.
- Sufficient evidence on both sides.
- If all verifiable dims are not_observable → `unknown` (even with identity anchor).

**Multiple values for one dimension:** set comparison (order irrelevant).
**Attribution:** exact string comparison; extraction ambiguity → `unknown` + notes.
**mismatch vs extraction ambiguity:** clear mismatch → contradicted; possible extraction
error → `unknown` + reason in notes.

**Multiple candidates:**
- Each evaluated independently.
- Overall = weakest among identity-matched candidates, subject to reference/consistency checks.
- Conflicting candidates on a verifiable dimension → contradicted (if unambiguous) or unknown.

### 12.7 `partially_preserved` — final vs provisional (P1-1)

- Final `partially_preserved` requires sufficient search coverage (present + complete or at
  least searched fields) and scope != summary.
- Without sufficient coverage → `unknown`.
- Provisional status recorded in `notes`, not as a separate schema status.

### 12.8 Schema enforcement claim (P1-2) — verified against code

Confirmed (read-only) against `app/ai/facts.py`:
- `valid_evidence_for` (lines 375–376): `not_located`/`ambiguous` evidence only with `unknown`.
- `validate_fact` (line 407) invokes it.
- `absence_verified` → `omitted` + complete coverage (lines 377–382).
- `partial` requires scope != summary (lines 389–393).
Enforcement is via `validate_fact` (not `__post_init__`); producer must call `validate_fact`.

### 12.9 A-002 decision (fixed)

**A-002 = `unknown`** (conscious design consequence).

- Date alone does not prove Fact identity.
- No synthetic identity anchor is added.
- Fixture remains unchanged in this phase.
- If real evidence for an identity anchor emerges later, correction requires separate authorization.
- Registered as a conscious design consequence in the documentation.

### 12.10 Compatibility check (read-only)

| Fact | Revised plan | Compatible? |
|---|---|---|
| A-001 | preserved (identity+figure, all equal, ≥1 verified) | ✅ |
| A-002 | unknown (no identity anchor) | ⚠️ conscious consequence |
| B-001 | omitted (identity absent + complete coverage) | ✅ |
| B-002 | unknown/provisional (no coverage) | ✅ |
| B-003 | unknown (scope insufficient) | ✅ |
| B-004 | unknown (cause unverifiable) | ✅ |
| C-001 | contradicted (polarity mismatch) | ✅ |
| C-002 | contradicted (figure mismatch) | ✅ |
| C-003 | contradicted (modality mismatch) | ✅ |
| C-004 | unknown (verb/role unverifiable) | ✅ |
| D-001..D-004 | unproven (no source evidence) | ✅ |

### 12.11 Open limits carried forward (NOT resolved here)

1. `source_search_coverage` for `unsupported_addition` still absent (gap from Steps 1/2).
2. Deep validation of anchors inner contents and roles values not yet done.
3. `partially_preserved` without `search_coverage` → `unknown` (not partially_preserved).
4. `complete_for_this_fact` semantic correctness remains producer responsibility.
5. `attribution` exact string comparison; extraction ambiguity → `unknown`.
6. A-002 → `unknown` (conscious consequence).

`source_search_coverage` for `unsupported_addition` is **explicitly NOT treated as resolved**
in this step and remains an open gap for future phases.

### 12.12 Files that would change (after separate authorization)

| file | change |
|---|---|
| `app/ai/candidate_linking.py` (new) | candidate linking + dimension status + overall status (pure functions) |
| `tests/test_phase19_candidate_linking.py` (new) | tests on synthetic fixtures |
| `app/ai/facts.py` | only if needed (separate authorization) |

No new dependencies. No API calls. No protected-file changes.

### 12.13 Acceptance criteria (after authorization)

1. Candidate linking runs on fixtures A–D; every candidate has ≥ 1 shared identity anchor.
2. No candidate without a shared identity anchor is produced.
3. Dimension status determined for every verifiable dimension.
4. Unverifiable dimensions always `not_observable`.
5. Overall status follows weakest-dimension + reference/consistency rules.
6. All produced Facts pass `validate_fact`.
7. pytest + ruff clean (after authorization).
8. Each candidate's evidence remains independent (not collapsed into a single label).

### 12.14 Restrictions (absolute)

- No file changed in this documentation step.
- No code, schema, fixture, or dataset modification.
- No test, API, or migration run.
- No commit or push.
- Protected and confidential files untouched.
- Blind V3 / Answer Key / BLIND_ID_MAPPING untouched.

**Waiting for separate, explicit authorization before any implementation.**

