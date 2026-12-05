# Phase 14 — Real-model experiment plan for `language_repair` (no API call made)

This plan is executable as soon as you approve the budget. Nothing here has been run
against a provider.

---

## 1. Question the experiment must answer

> When the model is given the Arabic source and a Persian draft that still contains
> Arabic, does the repair produce a **faithful, complete** Persian text — without adding
> facts, losing facts, or changing attribution — and does it leave already-clean text
> untouched?

It is not enough to show "the Arabic disappeared". The acceptance is faithfulness, not
absence of Arabic characters.

## 2. Sample design

Total **10 records** (fixed set, frozen, no cherry-picking):

| Group | n | Records | Purpose |
|---|---|---|---|
| A. Residue triggers | 3 | `T1-2896-clean`, `T1-2896-pert1-missing_info`, `T1-10769-clean` | the exact cases the repair fires on |
| B. Clean controls (must NOT change) | 4 | `T1-1815-clean`, `T1-2061-clean`, `T1-4495-clean`, `T2-1815` | proves the repair does not fire and no call is spent. `T2-11547`/`T1-5827`/`T1-12252` are excluded here: they carry known baseline defects and would confound the control |
| C. Arabic-residue-by-design controls | 3 | the 3 `arabic_residue` perturbed records of other samples | shows the repair is not confused by injected Arabic |

Group B records are also run through the **analysis** call so the pipeline decides on its
own whether to repair; we do not force the call. That is the real behaviour under test.

Request count:

* 10 analysis calls (one per record, as production does)
* 3 expected repair calls (group A)
* worst case with one retry each: 6 repair calls
* **hard cap: 16 requests total** (and the runner aborts at 16)

## 3. Measured input size (from the frozen data, not estimated)

`phase14_repair_measure.py` rebuilds the exact prompt:

```
records that would trigger a repair: 3 / 78
system prompt chars: 5799
prompt chars min/avg/max: 3798/4415/5467
input chars incl. system min/avg/max: 9597/10214/11266
output estimate: <= draft chars per request (~688) + ~80 JSON
```

Token estimate (no tokenizer added as a dependency, so this is a band, not a count):
**~2.4k–5.6k input tokens** and **~250–350 output tokens** per repair request.

## 4. Cost model and hard cap

```
cost = requests × (input_tokens/1e6 × P_input + output_tokens/1e6 × P_output)
```

With the measured ceiling (16 requests, 5 633 input tokens, 400 output tokens each):

```
input  = 16 × 5 633 ≈ 90 128 tokens  ≈ 0.090 M
output = 16 ×   400 =  6 400 tokens  ≈ 0.006 M
```

**I will not quote a price**: the tariff depends on the model actually used
(`gemini-3.5-flash-lite` primary, then `gemini-3.1-flash-lite`, then
`gemini-3.8-flash`) and must be read from the provider's current price sheet before
spending. Fill this line and treat it as the ceiling:

```
HARD CAP = 0.10 M input tokens + 0.01 M output tokens  (≈ the figures above, +10% margin)
           monetary cap = 0.10M × P_input + 0.01M × P_output   [P to be confirmed]
```

The runner must refuse to start if `HARD_CAP` is not set, must count requests locally,
and must stop before the 17th.

## 5. Controls against fabrication (all already implemented)

1. Source is in the prompt, inside `<<<UNTRUSTED_SOURCE_ARTICLE>>>`.
2. `_introduces_ungrounded_numbers` rejects any new number absent from draft+source.
3. `_repair_field_decision` rejects `empty`, `still_arabic`, `truncated`,
   `ungrounded_number`.
4. Fields are merged independently, so a bad half cannot replace a good one.
5. A provider error fails the article; nothing defective is published.
6. Every call is tagged `operation="language_repair"` in `gemini_usage`.

## 6. Before/after comparison

For each of the 10 records, store a row:

```
record_id, group, called_repair (bool), attempted, applied,
fields {headline: decision, summary: decision},
blocking_before, blocking_after,
new_numbers_introduced (must be 0),
length_before/after,
diff (unified, headline and summary separately)
```

Group B acceptance: `called_repair == false` for all 4, text byte-identical.
Group A acceptance: `blocking_after == false`, `new_numbers_introduced == 0`, and the
diff contains no sentence that is absent from the source (checked by the same
number/entity comparison plus a manual read of 3 diffs — 3 is small enough to read
completely, and reading them is mandatory, not sampling).

## 7. What this experiment cannot prove

10 records cannot establish translation quality. It can only establish that the repair
mechanism **works and is safe** on the cases it fires for. The 13-category quality claim
stays with the Blind V3 human panel.

## 8. Approval request

To run it I need:

1. explicit approval to spend up to the hard cap above, and
2. the confirmed price per million input/output tokens for the three models in the chain
   (or permission to read the current price sheet and apply it).

Until then the plan is static and no request leaves this machine.
