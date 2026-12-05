# Phase 14 — RSS omission: root cause, evidence, and what was changed

The open defect was: *the `MIN_BODY_CHARS = 800` gate does not apply to RSS*. This audit
answers the six questions, then states exactly what was implemented and what was left as
a policy decision.

---

## 1. Why the gate does not apply to RSS

`app/ai/coverage_check.py`:

```python
body = (source_body or "")[:MODEL_BODY_CHAR_LIMIT]
...
if mode == "off" or len(body) < MIN_BODY_CHARS:
    return report          # status="skipped", categories={}
```

`MIN_BODY_CHARS` is a **global** threshold meant to stop a short source producing a
misleading coverage score. An RSS teaser is 100–400 characters, so every RSS item is
below it by construction and is skipped. The consequence is not just "no score": there
was **no measurement at all** of omission on the exact sources most likely to omit
something.

## 2. Is summarisation performed on incomplete text?

Yes, silently. `app/collectors/rss_collector.py`:

```python
summary = (entry.get("summary") or entry.get("description") or "").strip()
article_text = summary
text_source = "rss_summary"
...
if full_text and len(full_text) > len_summary:
    article_text = full_text
    text_source = "full_body"
```

Three different situations all end as `text_source == "rss_summary"`:

1. the feed simply has no body,
2. a Google News stub that must not be fetched,
3. **an extraction that was attempted and failed** (or returned less than the teaser).

In cases 1 and 2 the teaser is all that exists. In case 3 the article body exists but was
not obtained — and nothing recorded that difference.

## 3. Can omission in short text be detected?

Not before. It is now, as a **lower bound** over definite facts only (figures and dates):

```python
def _short_source_report(source_title, body, headline, summary):
    figures = _figures(source, output)
    dates = _dates(source, output)
    required = figures["required"] + dates["required"]
    missing = figures["missing"] + dates["missing"]
    return {"scored": True, "required": ..., "missing": ...,
            "omission_risk": len(missing)/len(required) if required else None}
```

Entities are deliberately excluded: a teaser rarely names every actor, and the glossary
match would produce false "missing" items, which is exactly the kind of invented evidence
this project forbids.

The pre-existing contract is untouched: `status` stays `"skipped"`, `categories` stays
`{}`, `blocking` stays `False`. The measurement is added under `short_source`, so no
caller and no existing test changed meaning.

## 4. Genuinely short vs incompletely extracted

Now distinguishable. The collector records an additive `extraction` object per item:

| `extraction.reason` | Meaning |
|---|---|
| `google_news_wrapper` | stub URL; a fetch is impossible by design |
| `not_attempted` | full-text extraction was not requested |
| `empty_extraction` | fetched, but Trafilatura returned nothing |
| `extraction_shorter_than_summary` | fetched, extracted text shorter than the teaser |
| `full_body` | extraction succeeded and replaced the teaser |

`text_source` keeps its two existing values (`rss_summary`, `full_body`), so no schema or
consumer changes. `extraction.attempted` and `extraction.extracted_chars` are also
recorded.

## 5. Are body-less items translated anyway?

Yes, and this is the sharpest remaining risk. With `text_source == "rss_summary"` and a
teaser of a few words, the prompt is built from `title + body` where the body is the
teaser; for a title-only item the model receives **the title alone** and is asked for a
two-to-three-paragraph summary. Nothing in the pipeline distinguishes that from a real
article. `source_completeness` is now recorded for every item
(`full_body` / `short_body` / `title_only`), so the case is at least visible in
`ai_payload["coverage_check"]`.

## 6. Is the title alone used for the summary?

If the feed item has no `description`/`summary`, yes: `summary = ""` and
`article_text = ""`, so `build_analysis_prompt(title, "")` sends only the title. That is
the `title_only` case above.

---

## What was implemented (tests in `tests/test_phase14_quality.py`)

1. `source_completeness` on every coverage report.
2. `short_source` with `required`, `missing`, `omission_risk` for short bodies, and
   `scored: False` + `reason: "title_only"` for empty bodies.
3. `extraction` diagnostics on every collected item, distinguishing the five cases above.

Tests: short source is still `skipped`/non-blocking but now reports a missing figure;
title-only is recorded as `title_only`; a full body reports `full_body` and no
`short_source` section; Google News and failed extraction produce different reasons.

## What was NOT changed (needs an explicit policy decision)

The publication behaviour for `title_only` and for `extraction_shorter_than_summary`
items. Two options, with their cost:

| Option | Effect | Cost |
|---|---|---|
| **A. Flag title-only items** (`flagged_for_review`, never publish) | no summary can be invented from a headline | fewer published items; Google News wrappers dominate some feeds |
| **B. Publish teaser-based summaries, labelled** | keeps throughput | reader sees a summary that may omit the article's substance |
| C. Leave as-is, measure only (current state) | visibility without behaviour change | omission keeps reaching readers |

Recommendation: **A for `title_only`**, **B for `short_body`** with `omission_risk`
retained in the payload. I did not apply A because it changes channel output and needs
your approval.

## Limits of this measurement

* A teaser that omits a fact also never *states* it: `_short_source_report` can only
  catch omissions of facts the teaser itself contains. Omission of the article's
  substance is invisible by construction when the body was never obtained.
* `omission_risk` is a lower bound, not a completeness score.
