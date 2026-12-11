# 12b — Phase 20: Audit Tool and Production Run Attribution Baseline

**Status:** Documentation record · **Date written:** 2026-12-11 · **Scope:** `middle-east-news-bot` Production audit tooling only  
**Related commits:** `f713912` (original), `ccd3fa7` (rebased), merged as PR #35 into `main` at `ea61628694167bee61a372e96a63b66c69c51c51`  
**Production impact:** None. The merged change adds `scripts/phase20_run_audit.py` and `tests/test_phase20_run_audit.py` only. No `app/`, workflow, database, provider, prompt or setting changed.

> This document records the Phase 20 audit tool, its method, and the 2026-12-11 read-only Production baseline. It does not replace documents 10 or 11. Historical findings there remain authoritative for their own subjects. Numbers below are tied to the audit window and run IDs; they are not presented as permanent statistics.

---

## 1. Purpose

The audit tool answers one question: **which code version produced which Production articles, and did the F4/F5 change alter the outcome mix?**

Earlier audits counted articles by sequential windows. That method could move a retried article into the wrong run. The rewritten tool attributes each article by its real analysis time and keeps ambiguous rows visible instead of absorbing them into a total.

---

## 2. Files and traceability

| Item | Value |
|---|---|
| Audit tool | `scripts/phase20_run_audit.py` |
| Unit tests | `tests/test_phase20_run_audit.py` |
| Test count | 35 |
| Test result | 35 passed (recorded during rebase verification) |
| Ruff result | All checks passed |
| Original commit | `f713912e54797a9bff386f49ee8158b78a680a65` |
| Rebased commit | `ccd3fa721baa370d6ab8d09e34b2b490f028b7be` |
| PR | #35 |
| Merge commit on `main` | `ea61628694167bee61a372e96a63b66c69c51c51` |
| `origin/main` after merge | `ea61628694167bee61a372e96a63b66c69c51c51` |
| CI checks before merge | 5 checks, all success: Docs constants drift; pytest 3.12 and 3.15; ruff 3.12 and 3.15 |
| Deploy performed | No |

The tool is an audit utility. Merging it does not deploy or change the bot's runtime behaviour.

---

## 3. Read-only safety (VERIFIED)

The database access follows the project audit rules:

- Connection uses `avnadmin`.
- Session option `default_transaction_read_only=on` is set before the first transaction.
- `SHOW transaction_read_only` is checked and must return `on`; otherwise the tool exits.
- All SELECTs run inside `BEGIN TRANSACTION READ ONLY ... ROLLBACK`.
- The DSN and GitHub token stay in memory and are not printed, logged or written.
- The GitHub Actions token is read from git credentials or environment variables.

Evidence: `load_rows()` in `scripts/phase20_run_audit.py`.

---

## 4. Attribution method

### 4.1 Run intervals

GitHub Actions supplies each `cron.yml` run's ID, trigger, branch, checked-out SHA, start time and update time. The tool builds a real interval:

- `run_started_at` is used when present; otherwise `created_at`.
- A completed run owns time from its start until `updated_at`.
- An in-progress run owns time from its start onward.
- A queued run owns no time and is marked `not_started`.
- An unexpected status is marked `unknown_status` and owns no time.

### 4.2 Article attribution

An article is assigned to a run only when its analysis time falls inside that run's interval.

- `last_attempt_at` is the analysis time. It is the moment the attempt started (`app/processors/pipeline.py` around the attempt call).
- `collected_at` is only a queue time. It can be hours earlier, so it is a fallback for rows that were never attempted.
- If one timestamp falls inside two run intervals, the row is `ambiguous` and is kept out of every run's count.
- If it falls inside a run that is still going, it is `in_progress`.
- If it falls inside no run, it is `unattributed`.

This prevents the old sequential-window method from moving retried articles into the wrong run.

### 4.3 Legacy comparison

The tool still computes `legacy_*` counts using the old rule: the last run that started at or before the row's timestamp. These columns exist only for comparison. They are not the reported truth.

---

## 5. Metric definitions

| Metric | Definition |
|---|---|
| `rows_in_window` | Every article row whose analysis time is inside the run interval |
| `analysis_attempted` | Rows with `attempt_count >= 1` |
| `analysis_payload_created` | Rows with a stored `ai_payload` |
| `analysis_without_payload` | Attempted but no stored result |
| `summarized` / `rejected` / `failed` | Stored status of the row |
| `parked` | Status is `arabic_residue_blocked` or `flagged_for_review` |
| `with_persian_summary` | Non-empty `summary_fa`, regardless of status |
| `summary_rate` | `summarized / analysis_attempted` |
| `summary_rate_payload` | `summarized / analysis_payload_created` |

Each rate names its own denominator. No single combined rate is used to hide ambiguity.

---

## 6. Code-generation classification

The tool labels each run's code generation from its checked-out SHA:

- `P1_P2_P4` when the SHA contains the P4 merge (`49c8de041776d6711bcb1c130320710e1e03130d`).
- `P1_P2` when the SHA contains the P1/P2 merge (`c440a84`) but not P4.
- `pre_P1_P2` otherwise.
- `unknown` when git cannot verify the SHA. A missing commit must never read as "production ran the old code."

Evidence: `phase_of()` and `git_is_ancestor()` in `scripts/phase20_run_audit.py`.

---

## 7. Audit limitations

These limits are printed in every report:

- `updated_at` is an approximate run end time, not the exact moment processing finished.
- `attempt_count` counts attempts that were started, not successful ones.
- `last_attempt_at` records only the latest attempt; full attempt history is not available.
- Retry attribution uses the latest attempt time, so a retried article moves to the run where it was last attempted.

No number should be quoted without these limits.

---

## 8. 2026-12-11 Production baseline (READ-ONLY)

### 8.1 Fetch and scope

| Item | Value |
|---|---|
| Audit generated | 2026-12-11T09:48:04Z |
| Window | 2026-12-03T09:48:04Z to 2026-12-11T09:48:04Z (8 days) |
| Runs fetched | 222 of 222 (`total_count`) |
| Pages | 3 |
| List complete | True (`last_page`) |
| Article rows read | 8612 |
| Rows attributed to one run | 8527 (8612 − 85 ambiguous) |
| Ambiguous rows | 85 |
| In-progress rows | 0 |
| Unattributed rows | 0 |

### 8.2 Transition run

Run `48754716685` (started 2026-12-11T09:30:29Z) is mixed: 20 attempted, 10 with payload, 10 without payload. This is mixed payload coverage, not a hard failure.

### 8.3 Ambiguous rows

85 rows fell inside two run intervals. They are excluded from every run count and listed in the companion CSV `run_audit_20261211T094804Z_ambiguous.csv`.

Examples of candidate pairs:

- `47519867227, 47520017136`: 36 rows
- `47479009249, 47479060038`: 35 rows
- `47525363974, 47525829449`: 14 rows

The companion CSV contains one row per ambiguous article, with its timestamp and candidate run IDs.

### 8.4 Totals by code generation

| Group | Runs | Attempted | Payload | Summarised | Rejected | Parked | Preserved summaries |
|---|---:|---:|---:|---:|---:|---:|---:|
| `pre_P1_P2` | 166 | 4382 | 4362 | 2052 | 2289 | 19+2 | 3097 |
| `P1_P2` | 43 | 1095 | 1094 | 450 | 631 | 7+6 | 521 |
| `P1_P2_P4` | 13 | 422 | 412 | 193 | 219 | 0+0 | 222 |

The three groups sum to 222 runs. The transition run (`48754716685`, mixed payload) is counted under `P1_P2_P4` here; its mixed-payload detail is in section 8.2 and table 8.5. The 8 runs with no analysis are included in the run counts above and contribute 0 attempted rows.

### 8.5 Totals by P4 payload keys

| Group | Runs | Attempted | Payload | Summarised | Rejected | Parked | Preserved summaries |
|---|---:|---:|---:|---:|---:|---:|---:|
| `pre_P4` | 201 | 5477 | 5456 | 2502 | 2920 | 26+8 | 3618 |
| `with_P4` | 12 | 402 | 402 | 189 | 213 | 0+0 | 218 |
| `mixed` | 1 | 20 | 10 | 4 | 6 | 0+0 | 4 |
| `no_analysis` | 8 | 0 | 0 | 0 | 0 | 0+0 | 0 |

### 8.6 Selected runs called out during the audit

| Run ID | Time (UTC) | Result | Notes |
|---|---|---|---|
| `48728842816` | 2026-12-11T06:30:29Z | failure | 0 attempted; no `hourly_collection` row; cause unknown outside this audit |
| `48736880108` | 2026-12-11T07:30:27Z | success | 35 attempted, 8 summarised (22.9% by `summary_rate`) |
| `48742148083` | 2026-12-11T08:08:12Z | success | 29 attempted, 7 summarised (24.1%) |

The 06:30 failure left no application error record. Its cause is unknown and is outside the scope of this audit tool.

### 8.7 Additional findings recorded during the audit

- 448 rows had `attempt_count >= 2` over the 8-day window.
- 173 older payload rows have `last_attempt_at = NULL` and therefore use `collected_at` as fallback.
- Five run IDs overlapped in time: `47273807750`, `47479009249`, `47519867227`, `47525363974`, `47649199610`.
- ClashReport/TASS headlines were recorded as `irrelevant_verdict` rejection reasons.
- Run `48754716685` is the transition/mixed run above.

### 8.8 Evidence files

The real audit output is stored outside the repository in the system temp folder:

- `run_audit_20261211T094804Z.md`
- `run_audit_20261211T094804Z.csv` (222 runs, 39 columns)
- `run_audit_20261211T094804Z_ambiguous.csv` (85 rows, unique IDs, candidate run IDs)

These files were not committed and were not moved or deleted.

---

## 9. Test and CI evidence

- Unit tests: `tests/test_phase20_run_audit.py`, 35 tests, result 35 passed.
- Lint: `ruff check scripts/phase20_run_audit.py tests/test_phase20_run_audit.py` → All checks passed.
- PR #35 CI: 5 checks, all success.
- The tests were rerun after rebase: 35 passed again.

Raw output is stored in `/tmp/p4_baseline/rebase_tests.log` and `/tmp/p4_baseline/audit_tests.log`.

---

## 10. What this does not prove

- It does not prove the cause of the 06:30 failure (`48728842816`).
- It does not prove why Summary rates are low; it only attributes rows to runs.
- It does not recover full attempt history; `last_attempt_at` is the latest attempt only.
- It does not resolve the 85 ambiguous rows; they remain visible.
- It does not change or deploy any Production behaviour.

---

## 11. Unverified items

| Item | Status |
|---|---|
| Aiven-side logs for the 06:30 timeout | Unknown / outside scope |
| Whether ambiguous rows can be resolved with a finer time source | Unknown |
| Whether `collected_at` fallback hides retry timing | Partially verified |
| Long-term trend of `summary_rate` | Unknown; needs repeated audits |

---

## 12. Next steps

1. Keep the audit tool as a read-only utility.
2. Re-run it periodically with the same window and compare rates by code generation.
3. Investigate the 06:30 failure separately, with Aiven logs.
4. Consider a finer timestamp source if ambiguous rows remain high.
5. Do not treat any single audit number as a permanent baseline.