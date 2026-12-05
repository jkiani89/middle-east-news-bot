# Phase 14 — Continuous quality assurance: what was proven, what was fixed

Entry point for Phase 14. Detailed reasoning lives in the four companion files:

* `PHASE14_LANGUAGE_REPAIR_AUDIT.md` — the ten questions, answered from code
* `PHASE14_RSS_OMISSION_AUDIT.md` — root cause of the RSS omission gap
* `PHASE14_EVALUATION_PROTOCOL.md` — model-finder + human-decider protocol
* `PHASE14_REPAIR_EXPERIMENT_PLAN.md` — the real-model test, with a hard cost cap

Status of the three separate questions, kept apart on purpose:

| Question | Status after Phase 14 |
|---|---|
| Blind experiment validity | **proven** (V3, 10/10 gates, unchanged) |
| Arabic-residue architecture | **improved and partly proven**; real-model behaviour still unproven |
| Full translation correctness | **not proven**; needs the human panel |

---

## 1. Two real defects found in the Phase 13 repair, and fixed

**D1 — the repair never saw the Arabic source.** It was told "add nothing that is not in
the Arabic source" while the prompt contained only the Persian draft. The model could
only paraphrases its own output. Fixed: the source is now embedded in
`<<<UNTRUSTED_SOURCE_ARTICLE>>>` (sanitised, truncated to `MODEL_BODY_CHAR_LIMIT`).

**D2 — headline and summary were accepted or rejected together.** A failed summary
repair overwrote a good headline, and a good headline could be lost with a bad summary.
Fixed: per-field decisions (`still_arabic`, `ungrounded_number`, `truncated`, `empty`)
merged field by field.

Plus one enforcement gap: the "no new facts" promise was unenforced. Now any number in a
repaired field that is in neither the draft nor the source rejects that field.

## 2. RSS omission: root cause identified and measured

* `MIN_BODY_CHARS` is a global threshold, so every RSS item was skipped — omission on
  the sources most prone to it was **never measured**.
* `text_source == "rss_summary"` conflated three different situations: no body in the
  feed, a Google News stub, and a **failed extraction**.
* A title-only item is translated with the title alone, with nothing to stop it.

Implemented (diagnostic, non-blocking): `source_completeness`
(`full_body`/`short_body`/`title_only`), a `short_source` lower-bound omission measure
over figures and dates, and an `extraction` block distinguishing the five collection
cases. The existing contract (`status == "skipped"`, `categories == {}`, `blocking ==
False`) is unchanged, so no caller or test changed meaning.

The publication policy for `title_only` (recommended: flag, never publish) is **left
unapplied** because it changes channel output and needs your approval.

## 3. Evidence (raw)

```
python -m pytest tests/test_phase14_quality.py tests/test_language_repair.py \
  tests/test_coverage_check.py tests/test_collectors.py -q
46 passed, 2 warnings in 7.04s

python -m ruff check app tests
All checks passed!

python -m pytest -q
69 failed, 879 passed, 17 skipped, 13 warnings in 107.29s
```

The 69 failures are the same five backup/restore/migration/plan-only files that fail at
`HEAD` in a clean worktree (established in Phase 13 by running that worktree); they do
not touch the translation pipeline. New tests: 8 in `tests/test_phase14_quality.py`.

One Phase 13 test was updated deliberately: `applied` now means "the stored text
changed", and `attempted` records that the call happened. An echoing repair therefore
reports `attempted: True, applied: False`. This tightened the behaviour; no assertion was
weakened (the test now checks both facts).

## 4. Measured facts that constrain the next steps

```
records that would trigger a repair: 3 / 78
repair prompt chars (incl. system): min 9597 / avg 10214 / max 11266
output per repair: <= ~770 chars
estimated tokens per repair: ~2.4k-5.6k in, ~250-350 out
```

So the repair is rare (3/78) but expensive per call; that is the direct cost of including
the source, and the reason the path must stay gated rather than routine.

## 5. What is proven / probable / unchecked / remaining

**Proven (code + tests + frozen data):**
1. The repair fires only on the detector's blocking signal (2/78 sample shape measured).
2. Exactly one repair attempt; no loop is reachable.
3. Invalid or worse output is discarded, per field.
4. A provider error fails the article; nothing defective is published.
5. Repair calls are attributable in usage records (`operation="language_repair"`).
6. RSS short sources now carry a measurable omission lower bound and a collection reason.
7. Blind V3 is still intact and still passes all 10 gates.

**Probable, not proven:**
1. The repair, given the source, produces faithful Persian. Only a real model run can
   show this.
2. Short-body omission is materially reduced by the new visibility. Visibility is not a
   fix.

**Unchecked:**
1. Meaning and attribution preservation by the repair (gates check numbers, script and
   length only).
2. Any human evaluation — no reviewer has rated anything.
3. Whether `title_only` items currently publish summaries that mislead readers (needs a
   measurement over real payloads).

**Remaining defects:**
1. `title_only` publication policy (needs approval).
2. Baseline defects (`هجбри`, Arabic headlines) still registered, still unfixed by design.
3. Number checker cannot ground Arabic dual forms (`arabic_dual_possible`), so 6
   non-blocking flags remain in the frozen set.

## 6. Next possible work (no approval needed)

1. A read-only measurement of `title_only` and `extraction_shorter_than_summary` frequency
   over stored `ai_payload` rows, to size the policy decision.
2. A coverage-report aggregation script: how many items carry `short_source` and what the
   mean `omission_risk` is.
3. Implementation of the recommended policy *behind a config flag*, defaulting to current
   behaviour, so the change is reversible and testable offline.

Blocked on your approval: the real-model experiment (budget cap in
`PHASE14_REPAIR_EXPERIMENT_PLAN.md`) and the human panel (needs reviewers).
