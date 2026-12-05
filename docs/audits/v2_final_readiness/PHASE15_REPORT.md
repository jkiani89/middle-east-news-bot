# Phase 15 — Approved API experiment and title-only policy: status

Two approvals were executed. One is complete and tested; one is fully prepared, priced,
and stopped by a missing credential on this machine. No API request was sent, no cost was
incurred, and no dataset, Ground Truth or Blind V3 file was touched.

| Item | Status |
|---|---|
| Official tariff confirmed | **done** |
| Cost ceiling computed | **done — worst case $0.09, hard cap $0.12** |
| Real-model experiment executed | **blocked — 0 API keys on this machine** |
| Title-only policy A implemented behind a switch | **done, default OFF** |
| Regression tests for the policy | **done — 6 pass** |
| V1/V2/Ground Truth/Blind V3 protected | **verified byte-identical** |

---

## 1. Real-model experiment

### Tariff (official, `ai.google.dev/gemini-api/docs/pricing`, read 2026-12-03)

| Model | Input /1M | Output /1M |
|---|---|---|
| `gemini-3.8-flash` (configured primary) | $0.75 (→ $1.50 on 2027-01-01) | $3.75 (→ $7.50) |
| `gemini-3.5-flash-lite` (configured fallback) | $0.30 | $2.50 |
| `gemini-3.1-flash-lite` (documented tertiary tier) | $0.25 | $1.50 |

Worst case for the approved 16 requests / 0.09M input / 0.006M output, all on the most
expensive model: `0.090×0.75 + 0.006×3.75 = $0.090`. Hard cap set to **$0.12**.

### Blocker

```
settings.get_gemini_keys()     : 0 keys
environment GEMINI_*/GOOGLE_*  : [] (none)
.env                           : absent
```

`get_gemini_keys()` reads only `GEMINI_KEY_<n>` env vars and `settings.gemini_api_key`;
neither exists, so `GeminiProvider` cannot authenticate. The approval restricts the run
to this chain, so no substitute provider was used and no request was attempted. Details
and the one-minute unblock steps: `PHASE15_API_EXPERIMENT_STATUS.md`.

## 2. Title-only policy A

Implemented in code, behind `title_only_mode` (`"publish"` default, `"flag"` enables):

* The decision is `should_flag_title_only(mode, original_text)` — true only when the
  source text is empty/whitespace, **after** `_hydrate_article_body` has had its chance.
* In `flag` mode the item is parked **before** `prefilter_analysis` and
  `analyze_article`: no model call, no cost, no invented story.
* Consumer writes `status="flagged_for_review"` and
  `ai_payload = {flag_reason: "title_only", source_completeness: "title_only",
  policy: "title_only_flag", note: …}`, then commits. No `Event`/`Summary` is created, so
  nothing can be published or merged.
* Existing queue selection already excludes `flagged_for_review`, so no loop; the row
  survives for a later manual re-queue once a body exists.

Consumer impact was checked, not assumed: no `Event` ⇒ nothing for the daily
report/Telegraph to publish; the item is not deleted.

**Accepted limitation:** there is no automatic retry when a body later becomes
available. That is a deliberate omission, documented in
`PHASE15_TITLE_ONLY_POLICY.md` §4.

### Measured relevance of the policy (frozen V2 set, 78 records)

```
title_only (empty body): 0 / 78
short_body (< 800 chars): 9 / 78
median source body: 2850 chars
```

So on this experiment set the policy would park **nothing**; its production effect cannot
be estimated from the dataset and must be measured against the live `articles` table
(rollout step 1 in the policy document).

## 3. Evidence (raw)

```
pytest tests/test_title_only_policy.py -q
6 passed, 2 warnings in 4.75s

ruff check app tests
All checks passed!

pytest -q  (full)
69 failed, 885 passed, 17 skipped, 13 warnings in 111.12s

pytest -q --cov=app.ai.summarizer --cov=app.processors.pipeline \
       --cov=app.ai.coverage_check --cov=app.collectors.rss_collector <6 test files>
TOTAL 1119 567 49%
66 passed in 8.83s

sha256 TRACK1  11497cd359bd28928dcd74a815ad019f1eef631029433be9a84bf1d4461bec86
sha256 TRACK2  2adc3fe1c3fd2ca91505d2a6229f90be1a81c74a61cc8ba06f88798415fb93c9
sha256 BLIND_v2 a8a59c5e235aae3a9b0c43fc7ed11c41ec60340cde0af977c124c978bf0c832f
sha256 BUILD_REPORT 9f67890808a15ad1738930b4328856161277a7bbd685f52dd164143dbed1b6af

validate_blind_v3.py -> VERDICT: PASS (all 10 gates)
```

The 69 failures are the same backup/restore/migration/plan-only files that also fail at
`HEAD` in a clean worktree (established in Phase 13). Coverage is reported for the four
changed modules only, over their own test files; the full-suite coverage figure was not
produced in this phase.

## 4. Proven / probable / unchecked

**Proven (code + tests):**
1. Policy A is implemented, reversible through configuration, and never spends a model
   call or creates a publishable event for a body-less item.
2. A body recovered during the same run is still analysed (hydration runs first).
3. Default behaviour is unchanged (`title_only_mode = "publish"`).
4. Tariff and worst-case cost are known: ≤ $0.09 per the approved run.
5. V2, Ground Truth and Blind V3 are byte-identical; V3 still passes 10/10.

**Probable, not proven:** the repair, given the Arabic source, produces faithful Persian
on the three triggering records. It still needs one real run; Mock tests cannot show it.

**Unchecked:** the production share of title-only items; how many readers-visible items
would disappear when the flag is enabled; the human evaluation (no reviewers yet).

**Remaining:** `language_repair` real behaviour (blocked), title-only rollout measurement
(needs DB), baseline defects (registered, deliberately unfixed), Arabic dual-form number
flags (checker limitation).

## 5. Next actions

1. **To unblock the experiment:** put `GEMINI_API_KEY` in `.env`, then say "the key is in
   .env". The runner will assert a key exists (without printing it), cap at 16 requests,
   and write before/after diffs plus per-request cost.
2. **Offline, no approval needed:** aggregate `omission_risk` over stored
   `ai_payload["coverage_check"]` once a database is reachable, and produce the
   title-only frequency that rollout step 1 requires.
3. **Only after the experiment:** if the repair is faithful on the 3 triggers and inert
   on the 4 controls, re-run it on a fresh, unselected set of real articles before calling
   it reliable. A 3-case success is not a general result.
