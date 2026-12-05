# Phase 15 — Title-only policy (option A), implemented behind a reversible switch

Decision: a news item whose source has **no body at all** must not be summarised and
published as a full story. Implemented, tested, and **off by default** so nothing changes
in production until the rollout steps at the end of this file are done.

---

## 1. What "title-only" means here, precisely

`should_flag_title_only(mode, original_text)` in `app/processors/pipeline.py`:

```python
if (mode or "publish").strip().lower() != "flag":
    return False
return not (original_text or "").strip()
```

It fires only when the stored source text is empty/whitespace. A teaser is text, so an
RSS teaser item is **not** title-only; the earlier `source_completeness == "short_body"`
measurement still applies to it. This distinction matters: the policy targeted items
where the model would have to invent the entire substance, not items with a short but
real source.

## 2. Where it acts

Inside `_ConcurrentAnalysis._attempt`, **after** `_hydrate_article_body` and **before**
`prefilter_analysis`/`analyze_article`:

```python
await _hydrate_article_body(article)
if should_flag_title_only(settings.title_only_mode, article.original_text):
    attempt.skipped_title_only = True
    return attempt
```

Hydration runs first on purpose: an item whose body is fetched successfully in this run
is analysed normally. Only an item that is still body-less after the fetch is parked.

The consumer then does:

```python
article.status = "flagged_for_review"
article.ai_payload = {
    "flag_reason": "title_only",
    "source_completeness": "title_only",
    "policy": "title_only_flag",
    "note": "no source body; re-queue after the full text is available",
}
```

and commits before any Event/Summary is written.

## 3. What this buys

| Effect | Evidence |
|---|---|
| No invented summary from a headline | the model is never called for such an item (`test_title_only_item_is_parked_without_spending_a_model_call`) |
| No cost spent | same test asserts `analyze_article` is never invoked |
| No publication | no `Event`/`Summary` row is created on this path, so nothing can be reported or published |
| Reason is auditable | `ai_payload.flag_reason == "title_only"` |
| Item is not deleted | only the status changes; the row and its `ai_payload` remain |

## 4. Consumer impact (checked, not assumed)

* `build_processing_query` excludes `flagged_for_review` (documented in
  `process_articles`' docstring: "summarized, rejected, flagged_for_review … STRICTLY
  EXCLUDED, preventing redundant LLM calls"), so a parked item cannot loop.
* Because no `Event` is created, `daily_report`/Telegraph have nothing to publish for it.
* `coverage_check` is recorded for analysed items only; for parked items the
  `source_completeness` value is written directly into `ai_payload`.

**Limitation to accept:** automatic re-processing does not exist. Once full text is
available, the operator must reset `articles.status` (or add a dedicated job) before the
item is reconsidered. The policy deliberately does not invent a retry mechanism.

## 5. Reversibility

`title_only_mode: str = "publish"` in `app/config.py`:

* `"publish"` (default) → current behaviour, no code revert needed;
* `"flag"` → policy A;
* unknown values fall back to `"publish"`, and `"FLAG"`/`" flag "` are accepted.

## 6. Tests (raw)

```
python -m pytest tests/test_title_only_policy.py -q
6 passed, 2 warnings in 4.75s
```

Cases: default is `publish`; flag matches only body-less items; `publish`/`None`/`""`
keep old behaviour; `FLAG`/`" flag "` accepted; wiring parks without a model call;
a body recovered during hydration is analysed normally; `publish` mode still analyses a
body-less item.

## 7. Rollout checklist (before enabling in production)

1. Confirm the share of title-only items in the real queue (measure over `articles`
   where `original_text` is empty and status is `collected`).
2. Estimate the resulting drop in published items per slot; if it is large, the feed
   list needs a source-level fix (prefer feeds that ship a body) before enabling.
3. Set `TITLE_ONLY_MODE=flag` in the local `.env`, run one batch, and inspect
   `ai_payload.flag_reason` counts plus the admin alert list.
4. Only then set it in the production environment.
