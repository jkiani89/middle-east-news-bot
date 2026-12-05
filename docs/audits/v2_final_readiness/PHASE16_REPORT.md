# Phase 16 — Credential gate, guarded experiment runner, and an offline omission result

Per rule #8: no credential exists on this machine, so the API experiment was **not**
started. Everything that could be done offline was done: the runner (with the approved
caps), its tests, and an omission audit that produced a negative result worth reporting.

| Item | Status |
|---|---|
| Credential hygiene check | **done — `.env` absent, ignored by `.gitignore:1`, untracked, 0 keys** |
| API requests sent | **0** |
| Money spent | **$0.00** |
| Guarded runner with hard caps | **built; dry run passes** |
| Guard tests | **7 pass** |
| Offline omission audit | **done — instrument is insensitive (1/6 detected)** |
| V1/V2/Ground Truth/Blind V3 | **byte-identical, V3 PASS 10/10** |

---

## 1. Credential check (no value read or printed)

```
.env present        : no
.gitignore          : 1:.env  -> .env is ignored
tracked by git      : not tracked
settings.get_gemini_keys() : 0 keys
```

Only the count was computed; no key value was accessed, printed, logged or written.

## 2. What the runner enforces (built, tested, dry-run only)

`docs/audits/v2_final_readiness/phase16_repair_experiment.py` (+
`app/ai/experiment_guard.py`):

* the 10 pre-registered records, frozen as a constant;
* **request cap 16**, input 90 000, output 6 000, **$0.12** — enforced *before* the call;
* prices are constants from the official sheet (3.8-flash $0.75/$3.75, 3.5-flash-lite
  $0.30/$2.50, 3.1-flash-lite $0.25/$1.50 per 1M);
* an unknown model is refused (no tariff ⇒ no spend);
* `_execute_model_with_timeout_retry` is overridden to **exactly one attempt**, so no
  retry can occur outside the counter;
* real usage per request (`prompt_token_count`, `candidates_token_count`,
  `thoughts_token_count`) is captured from `usage_metadata` and stored per request — no
  database needed;
* `--execute` first prints `credential present: True/False` from the key **count** and
  aborts with exit code 2 when it is 0.

Dry run (no network):

```
records: 10
requests expected: 13 (hard cap 16)
input chars: 137549
input token band (estimate): [34387, 68774]
caps: 90000 in / 6000 out / $0.12
```

### One correction to the frozen sample, made before any result existed

The plan named `T1-4495-pert2-arabic_residue`, which does not exist (that sample has only
a fabricated perturbation). It was replaced by `T1-8754-pert2-arabic_residue`, chosen by
sample order, not by any result. The correction is recorded in the script's comment.

## 3. Offline omission audit — and why its headline number must not be quoted alone

`phase16_coverage_audit.py` → `PHASE16_COVERAGE_AUDIT.md` / `.json`:

```
records: 78 (69 full_body, 9 short_body)
mean coverage, clean + Track2       : 0.1953
mean coverage, perturbed (non-omission): 0.2149
mean coverage, injected omission    : 0.1110
```

Read naively, 0.195 would say "80% of facts are missing". That reading is wrong, and the
audit says so. Two reasons, both measured:

1. A two-paragraph summary of a 2 850-character article is selective by design. Coverage
   is a selectivity ratio, not an omission rate.
2. The instrument **cannot see** the injected omission. Within-sample, clean vs the
   deliberately shortened record:

```
pairs: 8 (scored 6, unscoreable 2)
coverage dropped: 1, unchanged: 5, rose: 0, mean delta: -0.0151
```

The injected deletions remove prose that holds none of the measured facts (figures,
dates, glossary entities), so the score barely moves. A negative result means "this
instrument cannot see it", never "the omission is harmless".

This is a real finding about the measurement layer, not about the translations: the
current `coverage_check` is **not** a valid acceptance test for "no meaningful omission",
and any future claim that it is would be unsupported.

## 4. Evidence (raw)

```
pytest tests/test_experiment_guard.py -q      -> 7 passed
ruff check app tests                          -> All checks passed!
pytest -q (full)                              -> 892 passed, 17 skipped, 69 failed
dry run                                       -> 10 records, 13 requests, no network
sha256 TRACK1/TRACK2/BLIND_v2/BUILD_REPORT    -> unchanged
validate_blind_v3.py                          -> VERDICT: PASS (all 10 gates)
```

The 69 failures are the pre-existing backup/restore/migration/plan-only set that also
fails at `HEAD` in a clean worktree.

## 5. Proven / probable / unchecked

**Proven:** no key ⇒ no request; the runner cannot exceed its caps or retry past them;
per-request token accounting works without a database; the omission instrument is
insensitive to injected deletions (1/6); V2/Ground Truth/Blind V3 untouched.

**Probable:** the repair behaves safely on the three triggers (Mock evidence only).

**Unchecked:** everything the live run would show (faithfulness of the repaired text);
human evaluation.

## 6. Next

1. Put `GEMINI_API_KEY` in `.env` → I run `--execute`, which prints only counts and cost,
   and writes `phase16_run/results.json` + `diffs.md`.
2. Instrument work that no longer needs approval: add a per-sentence fact inventory
   (figures/dates/glossary entities per source sentence) so a deleted sentence with facts
   is detectable. That is a measurement change, testable offline, and it must not alter
   the published text.
3. Keep the Blind V3 human path as the only source of a quality verdict.
