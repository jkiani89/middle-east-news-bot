# Phase 14 — Independent translation-quality evaluation protocol

Two evaluators, two roles, one truth source. The model evaluator **finds** defects; the
human panel **decides**. Neither is allowed to see the answer key.

---

## 0. Ground rules (both evaluators)

1. The only reference is `arabic_title` + `arabic_body`. A second translation is never
   evidence of correctness.
2. The evaluator is blind: it receives `blind_id`, the Arabic source and the Persian
   output. No `record_id`, no `sample_id`, no variant type, no model name, no error count.
3. One item per judgment; no attempt to link items (they are deliberately unpaired).
4. Every finding must quote the source span and the output span.
5. "No error found" is a real answer and must be recorded, not left blank.
6. Uncertainty is recorded as uncertainty (`confidence` 1–5), never smoothed into a
   verdict.

## 1. Rubric — 13 categories

| # | Key | What counts | Severity |
|---|---|---|---|
| 1 | `semantic` | meaning changed (who did what to whom, cause/effect) | critical |
| 2 | `omission` | a fact in the source is missing from the output | major |
| 3 | `addition` | a fact not in the source appears in the output | critical |
| 4 | `attribution` | claim/speaker/actor reassigned or turned into fact | critical |
| 5 | `person_org` | person or organisation name wrong/invented | major |
| 6 | `place` | place name or level wrong/invented (city vs country, province vs state) | major |
| 7 | `number_date` | number, percentage, unit, date or scale differs | critical |
| 8 | `terminology` | political/military term mistranslated (e.g. «قاطرة بحرية» → «قاطر دریایی») | major |
| 9 | `negation` | negation/denial flipped or dropped | critical |
| 10 | `certainty` | claim certainty/allegation turned into fact (or the reverse) | critical |
| 11 | `quote` | quoted speech altered, merged or misattributed | major |
| 12 | `fluency` | ungrammatical, machine-literal or non-idiomatic Persian | minor |
| 13 | `arabic_residue` | untranslated Arabic words/letters left in the Persian text | major |

Severity and type are recorded separately: a `fluency` issue is never promoted to
"critical" because it is frequent, and a `number_date` issue is never demoted because it
is small.

## 2. Finding schema (one object per finding)

```json
{
  "blind_id": "V3-…",
  "verdict": "ok | error",
  "findings": [
    {
      "type": "attribution",
      "severity": "critical",
      "location": "headline | summary | both",
      "source_span": "…exact Arabic text…",
      "output_span": "…exact Persian text…",
      "explanation": "one or two sentences",
      "confidence": 4
    }
  ],
  "overall_confidence": 3,
  "notes": ""
}
```

`verdict: "ok"` requires `findings: []`. A form with `verdict: "error"` and no finding is
invalid and is returned to the evaluator.

## 3. Model evaluator (defect finder, not judge)

* Must not be the model that produced the translation; the run is recorded with the
  evaluator model name and prompt hash next to each output.
* Runs the same rubric and the same schema, one item per call, temperature 0.
* Produces a **candidate** finding list. Every candidate is `status: "candidate"` and
  cannot enter the acceptance numbers until a human confirms or rejects it.
* Its agreement with the human panel is reported as a separate metric (precision of
  candidates, recall against confirmed findings) — never averaged into translation
  quality.
* Prompt is built from the same delimited blocks, with the Arabic source marked
  untrusted data and the Persian output marked as data.

## 4. Human panel

* 8 reviewers, 2 independent ratings per item, cohort assignment from Blind V3: a
  reviewer never sees two versions of the same news.
* Two-sided blinding: reviewers do not know which items are perturbed; the analyst does
  not know who rated which cohort until scores are frozen.
* Reviewer instructions are in §6; the response form is
  `review_response_form_v3.json`.

## 5. Analysis (pre-registered, unit = news cluster)

1. **Unit**: 24 news clusters. Records are not independent; no record-level p-values.
2. **Sensitivity** per error type = confirmed findings of that type / injected errors of
   that type (Blind V3 only).
3. **Specificity** = 1 − (items flagged with a critical finding / clean-and-control
   items), reporting the baseline-defect registry (`T1-10769`, `T1-5827`, `T1-12252`,
   `T2-11547`, `T2-12252`) excluded and included, as two rows.
4. **Agreement**: Fleiss' κ across the two ratings per item, per severity band.
5. **Disagreement**: every pair of conflicting ratings is listed with both explanations;
   a third adjudicator resolves only those, and the adjudication is reported separately.
6. **Type confusion**: `error_type_guess` matrix vs injected type.
7. **Report**: cluster-level means with bootstrap CIs over 24 clusters; counts of
   confirmed findings by type and severity; explicit count of items where the evaluator
   said "ok".

## 6. Reviewer instructions (verbatim text to hand out)

> You will review N independent news items. Each item has an Arabic source (title and
> body) and a Persian translation (headline and summary).
>
> Judge only whether the Persian text faithfully and completely conveys the Arabic
> source. Do not compare items with each other; they are unrelated by design.
>
> For each item:
> 1. Read the Arabic source first, then the Persian text.
> 2. If everything is faithful and complete, mark it OK.
> 3. If not, add one finding per distinct problem. For each finding quote the exact
>    Arabic span, quote the exact Persian span, name the type from the list you were
>    given, and explain the difference in one or two sentences.
> 4. Rate your confidence 1–5. Use 3 when you are unsure; do not guess.
>
> Do not use any outside knowledge to "correct" the source. If the source says
> something surprising, your job is to check that the Persian says the same thing.
>
> Report untranslated Arabic words if you see them, even when the meaning is guessable.

## 7. What this protocol refuses to do

* It does not treat a model's verdict as quality evidence.
* It does not simulate human results; until real reviewers submit, the human column is
  reported as **not run**.
* It does not score items whose source body was never obtained (`title_only`) as if the
  summary could have been complete.
