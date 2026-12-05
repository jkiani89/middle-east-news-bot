# Phase 15 — Real-model repair experiment: tariff confirmed, execution blocked

Two of the three preconditions are now met. The third is environmental and cannot be
created by me.

---

## 1. Official tariff (confirmed, not assumed)

Source: `https://ai.google.dev/gemini-api/docs/pricing` (page dated 2026-10-22/2026-10-28),
read 2026-12-03. Paid tier, USD per 1M tokens, standard (not Batch/Flex):

| Model | Input | Output |
|---|---|---|
| `gemini-3.8-flash` (project primary in `app/config.py`) | $0.75 (through 2026-12-31; $1.50 from 2027-01-01) | $3.75 (through 2026-12-31; $7.50 from 2027-01-01) |
| `gemini-3.5-flash-lite` (project fallback) | $0.30 | $2.50 |
| `gemini-3.1-flash-lite` (documented tertiary tier in AGENTS.md) | $0.25 | $1.50 |

The three identifiers are documented model IDs, so the tariff is not a guess.

## 2. Cost ceiling for the approved 16-request experiment

Budget approved: ≤ 0.09M input tokens, ≤ 0.006M output tokens.

| Chain position | Input cost | Output cost | Total |
|---|---|---|---|
| All 16 on `gemini-3.8-flash` (worst case) | 0.090 × 0.75 = $0.0675 | 0.006 × 3.75 = $0.0225 | **$0.090** |
| All 16 on `gemini-3.5-flash-lite` | $0.0270 | $0.0150 | $0.042 |
| All 16 on `gemini-3.1-flash-lite` | $0.0225 | $0.0090 | $0.032 |

**Worst case = $0.09.** With a 30% buffer the hard cap is **$0.12**, and the runner must
abort at 16 requests / 0.09M input tokens / 0.006M output tokens, whichever comes first.

Note: the project's configured primary is `gemini-3.8-flash` (the most expensive of the
three). The experiment does not change that chain; it just pays the worst case.

## 3. Blocker: no API credential on this machine

Checked (no secret printed, only counts/flags):

```
settings.gemini_primary_model : gemini-3.8-flash
settings.gemini_fallback_model: gemini-3.5-flash-lite
settings.get_gemini_keys()    : 0 keys
environment GEMINI_*/GOOGLE_* : [] (none set)
.env file                     : absent
```

`app/config.py::get_gemini_keys()` reads only `GEMINI_KEY_<n>` environment variables and
`settings.gemini_api_key`. Neither exists here, so `GeminiProvider` cannot authenticate
and no request can be sent.

I will not ask for the key in chat, and I will not substitute another provider: the
approval explicitly restricts the experiment to the declared chain.

## 4. Exact unblock steps (one minute, no chat secret)

1. Create `.env` in the project root (already git-ignored) and add
   `GEMINI_API_KEY=<your key>`; keep it out of any file that gets committed.
2. Tell me "the key is in .env". I will:
   * load settings and assert `get_gemini_keys()` returns ≥1 (never printing the value),
   * run the 10-record experiment with a counting wrapper that refuses request 17,
   * record per-request `operation`, token counts, and cost,
   * store before/after diffs under `docs/audits/v2_final_readiness/phase15_run/`,
   * stop immediately on the first sign that a repair invents a fact or drops meaning.
3. If the key is provided through a secrets manager instead, set the same variable name
   in the process environment.

## 5. What will be measured (unchanged from the approved plan)

10 records: 3 residue triggers, 4 clean controls (`T1-1815-clean`, `T1-2061-clean`,
`T1-4495-clean`, `T2-1815`), 3 injected-residue controls. Per record: whether the repair
fired, per-field decisions, `blocking_before/after`, new numbers introduced (must be 0),
length, and a unified diff that I read in full (3 diffs for the triggers, not a sample).

Acceptance: controls byte-identical, triggers lose the Arabic **and** remain faithful
(numbers, names, attribution, negation, certainty). Anything less is reported as a
failure of the repair, not as a success of the pipeline.

## 6. What this experiment still will not prove

Ten records cannot establish translation quality. Even a perfect run only shows the
repair works on the cases it fires for; the 13-category quality claim remains with the
Blind V3 human panel.
