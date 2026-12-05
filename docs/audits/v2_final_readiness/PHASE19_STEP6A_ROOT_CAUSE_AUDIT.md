# Phase 19 — Step 6A Root Cause Audit: Over-Contradiction & Over-Unknown

Date: 2026-12 (Pilot evidence: `phase19_pilot.json`, 8 samples)
Scope: audit only. No code, dataset, blind package, schema, or test changes.

## 1. Method
- Re-ran the machine pipeline (`extract_facts` → `find_candidates` → `assess_dimensions` → `aggregate_status`) on the 8 pilot facts.
- Inspected per-candidate dimension statuses and machine labels.
- Mapped each mismatch to specific code paths in `app/ai/*`.
- Classified root cause as: **Algorithm flaw**, **Design limitation**, or **Data limitation**.

## 2. Over-Contradiction (4 False Positives)

### Common mechanism
`overall_status.aggregate_status` (lines ~160-170) returns `CONTRADICTED` when **any** candidate has a `present_but_different` on a verifiable dimension, using `_changed_reason` (lines ~55-65). It does not require that the same proposition be contradicted; a single dimension mismatch on a loosely linked candidate is enough.

`dimension_status.assess_dimension` (lines ~88-110) returns `PRESENT_BUT_DIFFERENT` when:
- source present, persian present, values differ; OR
- **source absent, persian present** (signals "addition").

`source_dimension_values` (lines ~195-220) only emits a dimension when the source fact has a non-unknown value. Therefore a source fact with unknown polarity/modality produces *no* source polarity/modality value, while the Persian counterpart (if it has any polarity/modality token) produces one → `source absent, persian present` → `PRESENT_BUT_DIFFERENT` → contradicted.

### C1 — T1-10828-clean:s15:f5 (machine: polarity_mismatch, date)
- Source polarity: UNKNOWN (no negative/positive lexicon hit; "انتقادات" not in lexicon).
- Persian counterpart polarity: POSITIVE (lexicon hit "حمایت" in candidate sentence).
- Result: polarity `source absent → persian present` → `PRESENT_BUT_DIFFERENT`.
- Date: source date "مارس"; Persian date extraction yields a different normalized form (date dimension mismatch) → `PRESENT_BUT_DIFFERENT`.
- Human: **preserved**.
- Root cause: **Algorithm flaw** — polarity treated as changed when source polarity is merely unknown; date normalization mismatch.

### C2 — T1-10960-clean:s7:f3 (machine: polarity_mismatch)
- 2 candidates. Candidate 0: all dimensions `not_observable` (no Persian fact values).
- Candidate 1: polarity `present_but_different` (source unknown vs Persian negative), modality `present_but_different` (source unknown vs Persian alleged).
- `aggregate_status` sees one contradicted candidate → overall contradicted.
- Human: **preserved**.
- Root cause: **Algorithm flaw** — a single loosely-linked candidate (candidate 1 is a different sentence) overrides; polarity/modality unknown→present mismatch.

### C3 — T1-12697-clean:s8:f5 (machine: polarity_mismatch)
- Source entity tuple: `('united-nations',)`.
- Persian entity tuple: includes `united-nations` **plus** extra entities (e.g. Donald Trump) → tuple equality fails → `PRESENT_BUT_DIFFERENT`.
- Source polarity: UNKNOWN vs Persian polarity present → `PRESENT_BUT_DIFFERENT`.
- Human: **omitted** (weather damage 46k homes absent; Persian discusses aid blockade).
- Root cause: **Algorithm flaw** — entity dimension compares entire anchor tuples (extra Persian entities cause false mismatch); plus polarity unknown→present.

### C4 — T1-5702-clean:s8:f2 (machine: figure_mismatch)
- Source figures: [6, 4]. Persian counterpart has a different figure set (summary) → tuple equality fails → `PRESENT_BUT_DIFFERENT`.
- Human: **partially_preserved** (casualties mentioned, exact figures omitted).
- Root cause: **Algorithm flaw** — figure dimension requires full tuple equality; partial overlap / omission is reported as contradiction instead of absence.

## 3. Over-Unknown (4 unnecessary unknowns)

### Common mechanism
`candidate_linking.find_candidates` (lines ~209-360) requires **≥1 identity anchor (glossary_id)** shared between source fact and Persian span. Figure/date-only overlaps are recorded as `search_hints` only, never candidates (line ~340-355: `if mi:` → candidate; `elif ms:` → hint). Facts with no glossary entity (only figures/dates) therefore yield zero candidates → `aggregate_status` no-candidate branch → UNKNOWN (`anchor_not_located`).

### U1 — T1-10485-clean:s2:f1 (26% price cap)
- Anchors: figure 26 + date "Wednesday". No glossary entity.
- Persian text contains "۲۶ درصد" and "ژانویه ۲۰۲۷" explicitly.
- Machine: unknown (no candidate). Human: **preserved**.
- Root cause: **Design limitation** — figure/date-only matches are hints, not candidates.

### U2 — T1-10769-clean:s7:f1 (~100k reservists)
- Anchor: figure 100000. No glossary entity.
- Persian text mentions "هزاران نفر" (thousands), not 100k.
- Machine: unknown. Human: **partially_preserved** (event preserved, figure changed).
- Root cause: **Design limitation** — no identity anchor; figure-only overlap not a candidate.

### U3 — T1-10828-clean:s3:f1 (Infantino/March 2027)
- Anchor: date "March". No glossary entity ("إنفانتينو" not in glossary?).
- Persian text explicitly contains "مارس ۲۰۲۷" and Infatino.
- Machine: unknown. Human: **preserved**.
- Root cause: **Design limitation** — date-only match is a hint; no identity anchor.

### U4 — T1-10907-clean:s3:f1 (Mecca Pact meeting)
- Anchor: date "Friday". No glossary entity.
- Persian text explicitly contains "سومین نشست" and "اتفاقیه مکه".
- Machine: unknown. Human: **preserved**.
- Root cause: **Design limitation** — date-only match is a hint; no identity anchor.

## 4. Classification summary

| Issue | Type | Location |
|---|---|---|
| Polarity unknown→present counted as mismatch | Algorithm flaw | `dimension_status.assess_dimension` (source absent, persian present branch); `source_dimension_values` omits unknown polarity |
| Modality unknown→present counted as mismatch | Algorithm flaw | same as above |
| Entity tuple equality fails on extra Persian entities | Algorithm flaw | `dimension_status._values_equal` / `assess_dimensions` |
| Figure tuple equality fails on partial overlap/omission | Algorithm flaw | same; `aggregate_status` contradicted on any mismatch |
| Any single contradicted candidate → overall contradicted | Algorithm flaw | `overall_status.aggregate_status` lines ~160-170 |
| No identity anchor → no candidate → unknown | Design limitation | `candidate_linking.find_candidates` (identity required) |
| Figure/date-only overlaps are hints only | Design limitation | `candidate_linking` lines ~340-355 |
| Weak polarity/modality lexicons | Data limitation | `fact_extractor._polarity`, `_modality` lexicons |

## 5. Prioritized fixes (minimal architectural change)

1. **P0 — Stop false polarity/modality contradiction when source side is unknown.**  
   In `assess_dimension`, when source is absent *because the source fact did not assert that dimension* (unknown), and persian is present, classify as `not_observable` rather than `present_but_different`. Requires distinguishing "source did not assert" from "source asserted absence". Minimal: treat source polarity/modality UNKNOWN as not present (already done in `source_dimension_values`), and in `assess_dimension` source-absent/persian-present for polarity/modality should be `not_observable` unless source explicitly asserted a value. This removes C1/C2 false contradictions without weakening real contradictions.

2. **P1 — Entity dimension should check subset containment, not full tuple equality.**  
   Change entity comparison: if all source entities are present in Persian entity set (superset allowed), treat as `PRESENT_AND_EQUAL` for the shared subset; extra Persian entities alone do not constitute contradiction (they are separate facts/additions). Reduces C3 false entity mismatch.

3. **P1 — Figure/date dimension: distinguish changed vs omitted.**  
   If source figures are a subset of persian figures → equal. If some source figures absent but no conflicting value → absent (not_observable without absence verification; candidate-level should signa
