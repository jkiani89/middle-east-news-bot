# Phase 14 — Deep audit of `language_repair`

Scope: the repair added in Phase 13, its guards, its cost path, and the storage path.
Every answer cites the code that decides it. Two defects were found and fixed here; the
rest of the behaviour is now pinned by tests.

---

## Q1. What exactly triggers the repair?

`app/ai/summarizer.py`, after validation and after `_normalize_structured_names`:

```python
residue = detect_arabic_residue(analysis.headline_fa, analysis.summary_fa)
language_meta = {"applied": False, "blocking_before": residue["blocking"], "signals": residue["signals"]}
if residue["blocking"] and MAX_LANGUAGE_REPAIR_ATTEMPTS:
```

`blocking` is computed in `app/ai/persian_lint.py::detect_arabic_residue`:

```python
blocking = bool(gloss) or (len(markers) >= 2 and len(al_tokens) >= 1)
```

So the repair fires only for a **parenthetical self-gloss** or for **≥2 Arabic function
words together with ≥1 Arabic-shaped token**. A bare «ال» count never triggers it, which
is what keeps «الجزیره»/«الاهلی» from spending a call.

Measured on the frozen set: **3 of 78 records** trigger a repair
(`T1-2896-clean`, `T1-2896-pert1`, `T1-10769-clean`), so this path is rare, not a
per-article cost.

## Q2. Does it run only once?

Yes. One `if`, one `MAX_LANGUAGE_REPAIR_ATTEMPTS = 1`, and `purpose="language_repair"`
appears exactly once in `analyze_article`. Test
`test_second_failure_is_bounded_and_keeps_the_original_output` asserts
`provider.purposes == ["analysis", "language_repair"]`.

## Q3. Is a retranslation loop possible?

No. The repaired output is assigned to `analysis` and nothing re-runs the detector to
start another repair:

```python
analysis = merged
# -> returns analysis; no second repair branch
```

A loop would require a `while`/recursion that does not exist. The second-failure test
also proves the call count stays at two even when the residue remains.

## Q4. Can the repair output invent new facts?

**It was possible, and is now partly gated.** The prompt promises "add nothing", but a
prompt is not an enforcement. Phase 14 added a deterministic gate per field:

```python
def _introduces_ungrounded_numbers(before, after, source) -> bool:
    known = {value for value, _, _ in extract_numbers(f"{before}\n{source}")}
    return any(value not in known for value, _, _ in extract_numbers(after))
```

Any number in the repaired field that is neither in the draft nor in the Arabic source
rejects that field (`ungrounded_number`). Also rejected: empty output (`empty`),
output still carrying the flagged Arabic tokens (`still_arabic`), and output shorter
than half the draft (`truncated`).

Residual gap, stated plainly: numbers, script and length are checked; **attribution and
meaning are not**. A paraphrase that changes who said what would pass these gates. That
is what the independent evaluation (mission 3) and the human panel exist for.

## Q5. Is the Arabic source actually given to the model?

**It was not, and that was a real defect.** The Phase 13 prompt sent only the Persian
draft while instructing "add nothing that is not in the Arabic source" — an instruction
the model had no way to verify. It could only paraphrase its own draft.

Fixed: `_build_language_repair_prompt(analysis, residue, title, body)` now embeds the
source in its own delimited block:

```
<<<UNTRUSTED_SOURCE_ARTICLE>>>
{title}\n{body[:MODEL_BODY_CHAR_LIMIT]}
<<<END_UNTRUSTED_SOURCE_ARTICLE>>>
```

Both the source and the draft are sanitised (`<<<`/`>>>` neutralised) and labelled as
data. Test: `test_repair_prompt_carries_the_arabic_source_it_must_be_checked_against`
asserts a distinctive Arabic phrase from the body is in the prompt.

## Q6. Is an invalid or partial repair really discarded?

Yes, at two levels.

* Whole-payload: `NewsAnalysis.model_validate` failure sets
  `language_meta["repair_rejected"]` and keeps the original analysis
  (`test_invalid_repair_output_is_discarded_without_failing_the_article`).
* Per-field: `_repair_field_decision` returns `(False, reason)` for
  `empty`/`still_arabic`/`ungrounded_number`/`truncated`, and that field keeps its
  original value.

## Q7. Can a provider error publish defective text?

No. A repair `AIProviderError` propagates out of `analyze_article`; the pipeline's
attempt path handles it:

```python
article.status = "failed"          # transient -> stays queued for a later run
article.status = "failed"          # permanent -> not published
```

`app/processors/pipeline.py` sets `failed` in both branches and never reaches the
Summary/Event writing code. So the trade-off is: the article is **not published**, and a
transient failure is retried later. Nothing defective is published.

## Q8. Are repair cost and token usage recorded?

Yes. `GeminiProvider.generate_json(purpose="language_repair")` passes
`operation=purpose` into `_execute_model` / `_execute_model_with_timeout_retry`, and the
audit row carries it:

```python
{"article_id":…, "model_name":…, "prompt_token_count":…, "candidates_token_count":…,
 "total_token_count":…, "operation": operation, "status":…, "latency_ms":…}
```

`"language_repair"` is part of the `purpose` `Literal` in `BaseAIProvider`,
`GeminiProvider` and `MockAIProvider`, so it is attributable in `gemini_usage` and the
quota counters.

## Q9. Are headline and summary validated independently?

Yes at validation time: `@field_validator("headline_fa", "summary_fa")` runs per field
and raises on the field that fails. `_normalize_model_payload` decides per field too.

Yes at acceptance time now: each field is decided by `_repair_field_decision` and merged
individually.

## Q10. Can fixing one field damage the other?

**It could.** Phase 13 replaced the whole `NewsAnalysis` with the repaired one, so a good
headline was lost when the summary repair failed, and a broken summary could ride along
with a good headline.

Fixed with a field-level merge:

```python
changed = {field: value for field, value in updates.items() if value != getattr(analysis, field)}
merged = analysis.model_copy(update=changed) if changed else analysis
```

Test `test_fields_are_accepted_independently` proves the headline is kept while the
summary is rejected (`fields == {"headline_fa": "accepted", "summary_fa": "still_arabic"}`).

## Semantics change worth recording

`applied` used to mean "the repair passed validation". It now means "the stored text
changed", with `attempted` recording that the call happened. The Phase 13 test that
asserted `applied is True` for an identical echo was updated to the new, sharper meaning
(`attempted is True`, `applied is False`) — the behaviour was made stricter, not weaker.

## What is still unproven

* No real model has run the repair yet; every result here is a controlled double.
* Meaning and attribution preservation are unchecked by the deterministic gates.
* The repair prompt costs ~9.6k–11.3k input characters per call (measured over the 3
  triggering records); that is a design cost of including the source, and it is the
  reason the path must stay rare.
