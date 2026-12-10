# 11 — Phase 20 Corrective Engineering Plan

**Status:** P1 and P2 implemented in `main` (P1 in `497144c` via PR #31; P2 in `d724d99` via PR #32); both are merged and neither is deployed — see §10. **P4's F4 and F5 implemented, committed on branch `phase20-a-repair-gate` (commit `225dd03`) and pushed as PR #33 — open, not merged, not deployed** (§P4); P4's F6 and F8 remain plans. P3, P5 and P6 remain plans. · **Date:** 2026-12-07 (P2 record added 2026-12-09; F4/F5 record added 2026-12-10, commit status corrected 2026-12-10)
**Repository state:** branch `phase20-a-repair-gate`, HEAD `225dd03297ceb75aec8cab1ceb4d5ce014b649b8` (`225dd03`), pushed; PR #33 is open against `main` and not merged. `app/` differs from deployed `e96a9cc` by the merged P1 and P2 work and the unmerged F4/F5 work in PR #33.
**Basis:** [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) — the first Production audit of Phase 20-A.
**Goal:** restore real Arabic→Persian translation quality control. Documentation supports that goal; it is not the goal.

> **Scope lock for this mission (user instruction, 2026-12-07):** only this file was created.
> No code, tests, config, prompts, workflows or database records were read-modified or written.
> No test was run, no experiment executed, no commit or push made. No credential or DSN value appears here.
> **Every unit below (P1–P5) needs its own R-02 approval before a single line of code changes.**

---

## 0. How to read this plan

| Label | Meaning |
|---|---|
| **VERIFIED** | Confirmed against code at HEAD and/or Production records in document 10 |
| **PARTIALLY VERIFIED** | Confirmed in one environment only (usually CI), or from incomplete evidence |
| **PROPOSED** | Recommended design in this plan; not approved, not implemented |
| **OPEN** | Cannot be decided from available evidence; listed in §8 |

The order of work is fixed by the user: **P1 → P2 → P3 → P4 → P5**. P1 and P2 are defects with a known cause; P3 changes publication policy and therefore waits until the repair path and the detector are trustworthy; P5 measures translation quality, which is only meaningful after P1–P3.

---

## 1. Records review and reconciliation

### 1.1 Documents checked against code at HEAD

`README.md`, `04-experiments-and-results.md`, `05-successful-solutions.md`, `06-current-architecture.md`, `07-lessons-learned.md`, `08-production-evidence.md`, `09-open-issues.md`, `10-phase20-production-audit-2026-12-07.md`, plus `PHASE_20A1_ROOT_CAUSE_REPORT.md`, `PHASE_20A2_AUDIT.md`, `PHASE_20A2_FINAL_VERIFICATION.md`, `PHASE_20A_QUALITY_PILOT_20.md`, `PHASE_20A_TARGETED_AUDIT_170.md`.

### 1.2 Stale, contradictory or unproven claims found

Document 10 already annotated `05`, `06`, `08`, `09`. The following are **additional** inconsistencies not covered there, or still load-bearing in the KB:

| # | Location | Claim as written | Reality at HEAD | Action |
|---|---|---|---|---|
| R1 | `04` §6.2, §6.3, §9 | "Two-attempt recovery logic — VERIFIED (attempt counts, fallback)"; "Attempt 1 fail → Attempt 2: fallback model used"; "Production attempt 2 verification — NOT TRIGGERED" | CI only, with the constructor mocked; Production attempt 2 fired 9/9 and failed before any API call (document 10 §4) | Needs a correction note pointing to doc 10 §4 — **not written now** (doc-only change outside this mission's scope) |
| R2 | `07` §1.5 | Repair metadata fix "b3cc34e" introduced `fields_attempt_2` | No such key exists in code; attempt 2 overwrites `repair_outcome` / `blocking_after` / `signals_after` | Correction note needed; do **not** reintroduce `fields_attempt_2` |
| R3 | `07` §2.4 | "`arabic_residue_mode` defaults to `log` (record only)" | The gate never reads the setting (`pipeline.py:1127`) | Already contradicted by doc 10 §6; the design principle is void under the new policy |
| R4 | `07` §2.3 | "Single repair attempt per provider (`MAX_LANGUAGE_REPAIR_ATTEMPTS=1`). Second attempt is separate recovery" | The constant is only a truthiness switch; two attempts are hard-coded and logs say "attempt 1/2" | Superseded by P1/F9 |
| R5 | `README` "Open Decisions" OD-1 | "Promote `source_overlap` to repair trigger" | Already implemented (`summarizer.py:860`) | Doc 10 §10 records this; README bullet is still stale |
| R6 | `README` "Open Decisions" OD-2 | "Change `arabic_residue_mode` default from `log` to `warn`/`block`" | The setting has no effect; the *policy* question is now answered by §3 below | OD-2 must be **closed and replaced** by the approved severity policy (doc-only edit, later) |
| R7 | `README` §1.1 | "Five decisions require human approval" | OD-2 is now decided in principle; OD-1 is implemented | Count will change once docs are updated |
| R8 | `README` Git references | Repo-root audit report listed as "untracked" | Still untracked (`git status`), so accurate — but it is now duplicated by committed doc 10 | No action |

Verified-accurate claims worth keeping: field independence and preservation (document 10 §3), prompt version `v2-2e78040f`, model chain invariant, source-overlap "never changes `blocking`", and the three-model chain design itself (`provider.py:315-327` dedupes correctly).

### 1.3 Evidence quality of the corrective input

- F1 (attempt 2 dead) — **VERIFIED**: constructor logic + 9/9 Production rows + 0 recovery model calls in `gemini_usage`.
- F2 (detector false positive) — **VERIFIED** for `کالجی` on article 20993 and by local detector reproduction; the same prefix rule also matches Persian `کالبدی`, `کالایی`.
- F3 (mode ignored) — **VERIFIED**: no `arabic_residue_mode` reference outside `app/config.py`; nine articles parked while the default was `log`.
- F4–F9 — **VERIFIED** by code + Production row inspection (document 10 §5, §7).
- Translation quality at scale — **PARTIALLY VERIFIED** (20-article pilot, avg 4.37/5, 0 critical; 71 of 170 manually reviewed). This is the baseline P5 must extend, not replace.

---

## 2. Confirmed findings (corrective input)

### F1 — Attempt 2 cannot run (CRITICAL)

`summarizer.py` builds the recovery provider as `GeminiProvider(primary_model=settings.gemini_fallback_model, enable_fallback=True)` (≈:913-916). `provider.py:235` then sets `_fallback_model = fallback_model or settings.gemini_fallback_model` — the same string — and `provider.py:242-246` raises `ValueError`. The `except Exception` at `summarizer.py:921` swallows it, so `provider_creation_failed` is stored, `models_used=[...,"none"]`, and the effective retry policy is **one** attempt.

CI is green because `tests/test_language_repair.py:336-372` replaces `app.ai.summarizer.GeminiProvider` with `_MockGeminiBase`, whose `__new__` returns a mock whenever `primary_model` / `enable_fallback` / `fallback_model` is passed. The real constructor — the only place the guard exists — never runs. `test_both_attempts_fail_bounded` takes the non-Gemini shortcut (`fallback_provider = ai_provider`), so it cannot reach the branch either.

### F2 — Detector false positive on Persian words (HIGH)

`_AL_PREFIXES` (`persian_lint.py:208`) = `("ال","بال","وال","لل","فال","کال")`. `_al_shaped()` (:250-256) accepts any token of length ≥5 starting with a listed prefix that is not allowlisted. `_parenthetical_gloss_hits()` (:259-276) then treats any such token directly before `(` as a self-gloss, which adds **3** to the score and sets `blocking = True` (:620-624). Article 20993 (`original_language="en"`) was parked with exactly one signal, `کالجی`.

Same defect class, same prefix list: `بال` matches Persian `بالاست`, `بالاتر`, `بالینی`. `PERSIAN_AL_WORDS` (`:150-152`) currently holds only `البته/التماس/التزام/الزام/الگو/الگوی/الحاق`.

Note: `کال` is not an Arabic prefix and does not even match the Arabic kaf spelling (`كالمعتاد` → `_al_shaped=False`), so it contributes no true-positive detection at all.

### F3 — The gate ignores `arabic_residue_mode` (HIGH, policy)

`pipeline.py:1127` is `elif arabic_residue["blocking"]:`; the status set at `:1141` is `arabic_residue_blocked`. `grep` for `arabic_residue_mode` finds only `app/config.py:170`. The documented contract `off|log|warn|block` is decorative. Under the approved policy (§3) this must be replaced by an explicit, code-visible rule.

### F4 — Parked-but-irrelevant articles lose their Persian text (MEDIUM)

`_suppress_irrelevant_summary()` (`pipeline.py:89-113`, called at `:1034`) clears `summary_fa` for `is_relevant=false` **before** the residue gate. Four of the nine blocked articles (20993, 21108, 21253, 20917) were `is_relevant=false`, so their summaries were erased (115/472/708/494 chars) and the reviewer's alert had nothing to read. The source text itself survives in `articles.original_text` (`app/database/models.py:60`), so only the translation is lost.

Re-confirmed 2026-12-10 on the 24h window: three `arabic_residue_blocked` rows also carry the `irrelevant_summary` key and an empty Summary row (`24305`, `24419`, `24482`). Same F4 + F5 combination, one month later (document 12 §5, §7).

### F5 — Status precedence hides the editorial reason (MEDIUM)

The park branch (`pipeline.py:1127`) precedes `editorial_exclusion` (`:1189`), the Middle-East-nexus/irrelevance rejection (`:1199`), the passing-mention rejection (`:1210`) and the `is_relevant` rejection (`:1220`). An article that would have been `rejected` becomes `arabic_residue_blocked`, inflating the leak metric and discarding the real reason.

F5 is a defect of **precedence**, not of the suppression call: even without F4 the item would still get the wrong status, and even with F5 fixed the parks would still lose the text while F4 is open.

### F6 — Alerts cannot name the reason (MEDIUM)

`FLAG_REASON_LABELS` (`publisher.py:838-842`) has only `injection_detected`, `number_mismatch`, `other`, so every residue alert reads «دلیل دیگر (بازبینی دستی)» at `:904`. No severity is displayed.

### F7 — The 04:00 run died without a record (MEDIUM gap / UNKNOWN cause)

Detail in document 10 §2.2. Separate observability task; **not** part of P1–P5.

### F8 — Repair metadata does not match what happened (LOW)

- `_attempt_repair` reads `provider.model_name` **before** `generate_json` (≈`summarizer.py:672`), so the recorded model is the configured primary, not the model that answered. `provider.py` updates `_last_used_model` only after the call returns (`:673-678`).
- `attempts` counts an attempt whose provider never existed.
- Attempt 2 overwrites `repair_outcome`, `blocking_after`, `signals_after`, hiding attempt 1's real result (only `outcomes` preserves it).

### F9 — `MAX_LANGUAGE_REPAIR_ATTEMPTS` is misleading (LOW)

`summarizer.py:37` = 1, but the code hard-codes two attempts and prints "attempt 1/2".

---

## 3. Approved publication policy — FINAL USER DECISION (2026-12-07)

**Severity-Based Publication.** This is the authoritative rule for what may publish. It replaces the `off|log|warn|block` contract as the *policy* source of truth; the technical mapping is §5 (PROPOSED, needs approval).

| Severity | Criterion | Decision |
|---|---|---|
| **بحرانی / critical** | Distortion of meaning, error in negation, important numbers, identity of persons, or misattribution of statements | **Stop publication; human review** |
| **زیاد / high** | Effective Arabic text in the headline, the main claim, or an important part whose understanding changes | **Stop publication; human review** |
| **متوسط / medium** | Limited remaining Arabic text without corruption of overall meaning or the main claim | **Publish conditionally, with an internal warning** |
| **کم / low** | Official name, title or harmless quotation that does not change the meaning | **Publish normally; log the finding** |

Supplementary rules, all binding:

1. The mere presence of Arabic text does **not** mean stop publication.
2. The absence of Arabic text does **not** guarantee a correct translation.
3. A semantic or factual error can be **critical even with zero Arabic residue**.
4. At medium severity, correctness of the main claims, numbers, negation and attribution must be confirmed before publishing.
5. If severity is unclear or evidence is insufficient → **stop publication and hold for human review** (default deny).
6. The original text **and** the Persian translation of every stopped item must remain available to the reviewer.
7. The editorial alert must show the **real severity and reason**.
8. Decision, severity, reason and repair outcome must be **persisted and traceable**.

Consequence for planning: severity is a *property of the item*, not of the detector. It must be computed from detector signals **plus** the semantic checks (numbers, negation, attribution) and stored. Today the code has: number grounding (`number_check`, `log`/`flag`), a negation gate inside repair decisions, and the residue detector. It has **no** attribution/statement-assignment check, and no severity field anywhere. That gap is D-1.

---

## 4. Work units (execution order)

### P1 — Make Attempt 2 real, and prove it with the real constructor (fixes F1, F9)

**Objective:** a second attempt that calls a genuinely different model, with honest metadata, and a regression test that would have caught the Production failure.

**PROPOSED change (files):** `app/ai/summarizer.py` (recovery branch), `app/ai/provider.py` (no behavioural change expected), `tests/test_language_repair.py`.

1. Build the recovery chain from configured models instead of one name:
   - candidates = distinct, non-empty `[settings.gemini_fallback_model, settings.gemini_tertiary_model]` minus the model that attempt 1 actually used;
   - `primary_model = candidates[0]`, `fallback_model = candidates[1] if len(candidates) > 1 else None`, `enable_fallback = len(candidates) > 1`.
2. If no distinct candidate exists: do **not** construct a doomed provider and do **not** record `provider_creation_failed`. Record a skip reason `no_distinct_fallback_model` and leave `attempts` at the number of calls actually made.
3. Keep the constructor failure handler, but log `type(exc).__name__` + message and store a sanitized `provider_creation_error` (never a key or DSN).
4. F9: set `MAX_LANGUAGE_REPAIR_ATTEMPTS = 2` as the real policy bound, drive the branch and the log text from it, and assert it in the test.

**PROPOSED metadata contract** (also serves F8; see P4 for the writer):

```
language_repair.attempts: int                 # model calls actually executed
language_repair.outcomes: list[str]           # len == attempts
language_repair.models_used: list[str]        # len == attempts, actual model after the call
language_repair.attempts_detail: list[dict]   # per-attempt: index, configured_model,
                                              # actual_model, outcome, blocking_after,
                                              # signals_after, supplied_fields, error
language_repair.skipped: list[dict]           # e.g. {reason: "no_distinct_fallback_model"}
```

**Tests (must pass before merge):**

| Test | What it proves |
|---|---|
| `test_phase20_attempt2_uses_real_gemini_constructor` | Construct a **real** `GeminiProvider` as the article provider (test env: `MemoryAdapter`, mock key). Monkeypatch **only** `GeminiProvider.generate_json` at class level. Assert `attempts == 2`, `models_used == [<primary>, <fallback>]`, no `provider_creation_failed`, and that `models_used[0] != models_used[1]`. |
| `test_phase20_attempt2_skips_when_no_distinct_model` | primary == fallback == tertiary → `attempts == 1`, `skipped[0].reason == "no_distinct_fallback_model"`, no exception, no `"none"` in `models_used`. |
| `test_phase20_attempt2_metadata_lengths` | `len(outcomes) == attempts == len(models_used)` for success, error and skip paths. |
| Existing `test_fallback_verification_*` | Kept, but the constructor-mocking trick must no longer be the only coverage; add a comment pointing to this plan. |

**Acceptance criteria**

- A Production-shaped run with a persistent block performs **two** model calls and `gemini_usage` gains a `language_repair` row on the second model.
- `provider_creation_failed` can no longer be produced by a repeated model name.
- No `"none"` entry in `models_used`.
- Attempt-2 prompt, gates and `MAX_LANGUAGE_REPAIR_ATTEMPTS` semantics unchanged otherwise (no prompt-version bump in this unit).

**Risk:** the recovery provider's own chain may duplicate attempt 1's model if config is misaligned (OD-3). The skip rule is the guard; do not "fix" config values inside this unit.

---

### P2 — Remove the Persian false positive without lowering detection power (fixes F2)

**Objective:** Persian words that merely look Arabic-shaped are never blocked; real Arabic fragments are still detected.

**PROPOSED change (files):** `app/ai/persian_lint.py`, `tests/test_arabic_residue.py` (+ fixtures), optionally `tests/fixtures/arabic_contamination/samples.json`.

> **Note (2026-12-09):** this section keeps the original plan text as written on 2026-12-07. The files actually implemented are listed in §10.1.

1. Remove `"کال"` from `_AL_PREFIXES` (`:208`). No other threshold changes.
2. Same-class finding, **separate approval**: `"بال"` matches `بالاست`, `بالاتر`, `بالینی`. Proposed remedy is the existing allowlist mechanism (`PERSIAN_AL_WORDS`, `:150-152`) — add the observed Persian words rather than deleting a prefix that also catches real `بال...` Arabic. This is P2-b; it needs its own test evidence (D-3).
3. Do **not** require an Arabic-only letter (`ي/ك/ة/ى`) inside an `al`-shaped token. That would drop true positives such as `العالمیه`, `الفدرالی`, which carry no Arabic-only letter after letter normalisation.

**Tests (required):**

| Test | Input | Expected |
|---|---|---|
| Persian negatives | `این مسابقات در سطح کالجی (دانشگاهی) برگزار می‌شود.` and sentences with `کالبدی`, `کالایی` | `blocking is False`, `level != "block"`, `parenthetical_gloss == []` |
| Production Arabic positives (regression fixtures, from the nine audited rows) | `الفدرالی`, `الأهلی/الزمالک`, `التنسیقی`, `العالمیه`, `والعلوم`, `السلام`, `الممتاز` | still `blocking is True` |
| Foreign script | `میروشник` | still `blocking is True` via `foreign_script` |
| English-source end-to-end | title/summary of 20993 + `source_text` | not parked (no `arabic_residue` alert entry) |
| Allowlist non-regression | existing allowlist tests | unchanged |

**Acceptance criteria**

- `کالجی`, `کالبدی`, `کالایی` are not blocking anywhere in the pipeline.
- Every Arabic positive listed above still blocks.
- Score/blocking formula otherwise untouched — no threshold lowered.
- A test names the Production article (20993) so the false positive cannot silently return.

**Risk:** removing `کال` also removes coverage for genuinely Arabic tokens starting with `كال` written in Persian letters — none exist in the audited corpus, and the Arabic-kaf spelling was never matched by this entry anyway.

---

### P3 — Replace the decorative mode with the approved severity policy (fixes F3; depends on P1 + P2)

**Objective:** publication behaviour is a named, testable function of severity, not an unconditional boolean.

**PROPOSED change (files):** new pure module `app/ai/residue_policy.py` (classification only, no I/O), `app/processors/pipeline.py`, `app/config.py`, `tests/test_residue_policy.py`, `tests/test_pipeline.py`.

1. `classify_severity(residue, decisions_after, repair_meta, number_check) -> "critical"|"high"|"medium"|"low"|"unknown"` — deterministic, table-driven, unit-tested.
2. Pipeline gate becomes:
   - `critical` / `high` / `unknown` → park (`arabic_residue_blocked`), alert with severity;
   - `medium` → publish, persist `publication: "conditional"` + `internal_warning`, no immediate `flag` alert;
   - `low` → publish, log finding only.
3. Config contract (D-2, needs approval). Recommended: replace `arabic_residue_mode: off|log|warn|block` with `arabic_residue_policy: off|enforce`, default `enforce`. `enforce` preserves the *current intended* behaviour (residue is enforced) and makes code and contract agree; `off` is the explicit escape hatch for an emergency. Setting a default literally named `enforce` is not a silent behaviour change — the unconditional gate already enforces — but it **is** a config change and therefore needs R-02 approval and a row in the KB.
4. Never hard-code the decision in two places: the alert, the status and the persisted `publication_decision` all read the same computed severity.

**Tests (required):** one test per matrix row (critical/high/medium/low) asserting status, publication flag, alert entry and persisted fields; a test that `unknown` → park; a test that `off` disables enforcement only (detector still records); a table test that severity labels shown to the operator match §3 wording.

**Acceptance criteria**

- The four rows of §3 are each produced by a named test with the exact expected status and publication decision.
- No branch in `pipeline.py` parks an article without a persisted `severity` + `reason`.
- `arabic_residue_mode` has either one honest reader or no reader at all — no third state.
- Medium/low publication requires the pre-publish confirmations in §3 rule 4 (see D-1); until D-1 is resolved, either medium is treated as high (safe) or P3 is not deployed.

**Risk:** this unit *changes what publishes*. Until the mapping in §5 is approved, `medium`/`low` must not go live.

---

### P4 — Reviewability, precedence, alerts, metadata (F4 + F5 implemented; F6 + F8 planned)

**Status (2026-12-10):** **F4 and F5 are implemented and committed** on branch `phase20-a-repair-gate`, commit `225dd03297ceb75aec8cab1ceb4d5ce014b649b8` (`225dd03`), and pushed as PR #33. The PR is **open and not merged**, and nothing is deployed. The changed files are `app/processors/pipeline.py`, `tests/test_pipeline.py` and this document. **F6 and F8 are not implemented**; `app/telegram/publisher.py`, `app/ai/summarizer.py` and `tests/test_flag_alert.py` are unchanged. Severity classification (§5) is unchanged. Parity with the deployed build is still **not** confirmed.

**Implementation record (2026-12-10):**

| Item | Result |
|---|---|
| Decision point | one pure `decide_final_status()` (`pipeline.py:138`), called once at `:1103`, before `article.ai_payload` is assigned (`:1122`) |
| Status order | the §P4.2 table, ranks 1–5; no status is decided anywhere else in the chain |
| Suppression | only when the decision is `rejected`; the function's own `is_relevant` / injection guard is unchanged |
| Persisted keys | `final_status`, `final_status_reason` on every decided path; `publication_decision="rejected_before_publication"` for `rejected` only |
| Default-deny | only `final_status="publish"` publishes; an unrecognised status is logged at CRITICAL and parked as `flagged_for_review` |
| Tests | 9 added at the end of `tests/test_pipeline.py` (1 precedence test + 7 paths + 1 default-deny guard); none deleted or weakened |
| Out of scope | F6, F8, severity (§5), `arabic_residue_mode`, Language Repair cost |

A decision label is **not** the stored status: on the publish path `final_status` is `"publish"` while `articles.status` becomes `"summarized"`. Reports must compare `articles.status`, or map the label, and must not assume the two strings are equal.

**Order at the start HEAD `d724d99`, before this change (READ-ONLY):** `:943` detect residue → `:1016` topic rescue → `:1034` `_suppress_irrelevant_summary` → `:1040` injection park → `:1078` number park → `:1127` residue park → `:1189` editorial exclusion → `:1199` nexus/irrelevance reject → `:1210` passing-mention reject → `:1220` `is_relevant` reject → else publish. This is the order F5 describes; it no longer exists.

**Objective:** a human can review any stopped item, understand why, and the stored record matches what happened.

**Files:** implemented in `app/processors/pipeline.py` and `tests/test_pipeline.py`. Still planned for F6/F8: `app/telegram/publisher.py`, `app/ai/summarizer.py`, `tests/test_flag_alert.py`.

#### P4.1 — F4 and F5 are separate defects with one shared fix point

| Finding | Defect | Symptom | Fix |
|---|---|---|---|
| F4 | the summary is cleared before the final status is known | a parked item has no Persian text for the reviewer | suppress only when the final status is `rejected` |
| F5 | the park gate runs before the editorial decision | an irrelevant item is parked as `arabic_residue_blocked` | decide the final status first, then act |

Neither fix is sufficient alone. Fixing only the order leaves every park without text. Fixing only the text leaves the wrong status and the inflated leak metric. One decision point must produce both.

#### P4.2 — Status precedence (explicit product decision)

Precedence is set here. It is no longer read from the accidental order of the `elif` chain.

| Rank | Final status | Condition | Persian summary | Alert |
|---|---|---|---|---|
| 1 | `flagged_for_review` | `is_injection_attempt` (security; holds even when irrelevant) | kept | injection |
| 2 | `rejected` | `editorial_exclusion`, no Middle-East nexus, passing mention, or `is_relevant=false` | suppressed only when `is_relevant=false`; `irrelevant_summary.chars` kept | none |
| 3 | `flagged_for_review` | `number_check` blocking under `number_check_mode=flag` | kept | number |
| 4 | `arabic_residue_blocked` | residue stays `blocking` after recovery | kept | residue + severity |
| 5 | publish path | otherwise | kept | none |

The behaviour changes that follow from this table are intentional:

- An irrelevant item with ungrounded numbers becomes `rejected`, not `flagged_for_review`. Reviewer time stays on items we may publish.
- An irrelevant item with blocking residue becomes `rejected`, not `arabic_residue_blocked`. The `arabic_residue_blocked` count will drop and the leak/precision counters will move. That is the purpose of F5, but the metric owner must know before deployment.
- An editorial exclusion now outranks the number and residue parks. Such a story is `rejected` with no number or residue alert. Its text stays in `ai_payload.summary_fa` when `is_relevant=true`.

Rank 1 keeps the current exception. An injection summary is quarantined evidence, not a publishable summary, so it stays readable.

**Metric baseline.** The counts of `arabic_residue_blocked`, `flagged_for_review` and `rejected` before and after this change are **not** comparable. The next evaluation window must therefore (a) start at the deploy timestamp, (b) report the status distribution over the same window length before and after, and (c) state that rejected items now absorb part of the old blocked count. Without this note, a drop in `arabic_residue_blocked` looks like better translation when it is only better precedence.

#### P4.3 — Implementation shape (implemented for F4/F5)

The order is fixed: **all signals → one decision → apply the decision**. The decision point has no fixed line number. Its position follows from the last signal it reads.

**Step 1 — every signal is computed first.** No status and no text change happens before this step.

| Signal | Computed at (worktree) | Feeds |
|---|---|---|
| `number_check` | `:963` | rank 3 |
| `arabic_residue` (final, after repair) | `:1009` | rank 4 |
| `editorial_exclusion` | `:1049` | rank 2 |
| `matched_topics` + regional rescue | `:1061`–`:1091` | rank 2, rank 5 |
| `is_injection_attempt` | model output | rank 1 |

All five exist before the decision call at `:1103`, which sits immediately before `article.ai_payload` is assigned (`:1122`). The line numbers are from the worktree, not the deployed build. If a later unit adds a signal, the decision point moves **after** that signal. It never moves earlier than the last signal it reads.

**Step 2 — one decision point** sets `final_status` from the §P4.2 table and returns the reason. Nothing else decides a status.

1. The decision reads `settings.number_check_mode`: rank 3 applies only when the mode is `flag`. A number finding never parks an item in another mode.
2. Every gate consumes `final_status`. The implicit precedence of the `elif` chain is removed.
- Only `final_status="publish"` publishes. Any value the chain does not handle is parked, never published (default-deny).

**Step 3 — apply the decision.**

3. Call `_suppress_irrelevant_summary()` only when `final_status == "rejected"` and `result.is_relevant is False`. An editorial exclusion with `is_relevant=true` keeps today's behaviour: the text stays in `ai_payload.summary_fa` and no Summary row is created.
4. Every park path (`flagged_for_review`, `arabic_residue_blocked`) writes `summary_fa=result.summary_fa` unchanged. `articles.original_text` is already preserved.
5. Persist the residue finding for rejected items too: `ai_payload.arabic_residue` plus `publication_decision="rejected_before_publication"`.
6. No schema change. No new dependency.

#### P4.4 — Alert reason and repair metadata (F6, F8)

1. **F6:** add `"arabic_residue": "باقی‌ماندن متن عربی پس از تلاش بازیابی"` to `FLAG_REASON_LABELS`, and one line per item: severity (Persian label from §3), detector score, the flagged tokens, and the repair outcome. The pipeline must pass `severity` in the alert entry.
2. **F8:** move model capture to **after** `generate_json` returns (`provider.model_name` then reflects `_last_used_model`); persist per-attempt detail (P1 contract) instead of overwriting attempt 1's result; keep the top-level keys as the *final* state.

**Tests (required):**

| Test | Assertion |
|---|---|
| `test_relevant_blocking_residue_keeps_summary` | `is_relevant=true` + blocking → `arabic_residue_blocked`; Summary `summary_fa` equals the model output; no `irrelevant_summary` key |
| `test_irrelevant_blocking_residue_is_rejected` | `is_relevant=false` + blocking → `rejected`; no Summary row; `ai_payload.arabic_residue` present; `irrelevant_summary.chars > 0` |
| `test_irrelevant_number_mismatch_is_rejected` | `is_relevant=false` + number blocking → `rejected`; no number alert |
| `test_injection_irrelevant_keeps_text` | `is_injection_attempt` + `is_relevant=false` → `flagged_for_review`; Summary `summary_fa` kept; injection alert sent |
| `test_editorial_exclusion_with_residue_is_rejected` | `editorial_exclusion` set + blocking → `rejected` |
| `test_clean_article_publishes_unchanged` | no gate fires → publish path; Summary written; `arabic_residue` recorded |
| `test_flag_alert_shows_arabic_residue_reason_and_severity` | alert contains «باقی‌ماندن متن عربی…» and the severity label, not «دلیل دیگر» |
| `test_repair_models_recorded_after_call` | `models_used[0]` equals the model the provider reports after the call |
| `test_attempt1_result_not_overwritten` | `attempts_detail[0].signals_after` survives attempt 2 |

**Acceptance criteria**

- For every parked item, the reviewer can see: original text, Persian translation, severity, reason, detector signals, repair attempts/models/outcomes.
- No alert contains the `other` label for a known reason code.
- `models_used` never contains a model that did not answer, and `attempts` equals executed calls.
- Each of the six paths above has its own test, and no reject path leaves a Summary row or a non-empty `summary_fa`.
- `arabic_residue_blocked` holds no item rejected for an editorial reason, and the drop is explained in the release note.

#### P4.5 — Out of scope (recorded, not fixed here)

- `arabic_residue_mode` is dead: declared at `app/config.py:170` and read nowhere. It goes with OD-2 / F3 / R3, in its own unit.
- Language Repair runs inside `summarize_article()` before any editorial verdict and does not read `is_relevant`, so repair budget is spent on items that will be rejected. A cost issue, filed as a new finding, in its own unit.
- Severity classification (§5) and the alert text (F6) keep their own scope. P4 only consumes `severity` when it exists.
- D-1 (no attribution check) is unchanged.
- Production parity is unproven. Confirm the deployed commit before implementation.

---

### P5 — Limited real translation-quality evaluation (no new model experiment)

**Objective:** measure actual translation quality separately from gate performance, using the existing rubric and fresh Production output.

**Method (PROPOSED, reuse only):**

- Rubric from `PHASE_20A_QUALITY_PILOT_20.md` §2: M1 fluency, M2 semantic fidelity, M3 numbers/dates/units, M4 headline, M5 topic, 0–5 scale; error classes Critical/Major/Minor as in that pilot.
- Sample: 20–30 articles produced **after** P1–P3, stratified to include (a) items that published at medium severity, (b) items parked at high, (c) clean controls; all source languages present; include every item whose translation changed after repair.
- Review full source + full Persian output; record per-article scores and any critical error with article id.
- Report: mean per dimension, critical-error count, and a direct comparison against the 4.37 pilot baseline, with sample sizes and limitations stated.
- Do **not** run a new model-vs-model comparison. `NVIDIA_GEMINI_COMPARISON` is `EXPERIMENT_INCOMPLETE` (human blind evaluation never performed) and must not be repeated without new evidence.

**Acceptance criteria**

- A written evaluation with raw per-article scores, produced from real output, classified honestly.
- Any critical error found is traced to a detector/gate gap and filed as a new finding (not silently fixed inside P5).
- Explicit statement of what the sample cannot prove.

---

### P6 — Deferred, separate approval: run-failure observability (F7)

Persist a run-level exception (type, message, stage) to `job_logs`/admin alert so a failed run leaves evidence without GitHub admin logs. Independent of Phase 20; **not** scheduled here.

---

## 5. Severity mapping — PROPOSED, requires approval (D-2)

Deterministic draft. Today's detector emits `blocking`, `score`, `signals{markers, al_tokens, parenthetical_gloss, leak_phrases, foreign_script, source_overlap_*, marker_density}` and per-field decisions; the pipeline also has `number_check`.

| Severity | PROPOSED machine trigger |
|---|---|
| critical | `number_check` mismatch on a load-bearing number, or a repair decision that loses negation (`loses_negation`), or a detected attribution/entity swap (D-1 — not implemented) |
| high | `blocking` AND (residue present in `headline_fa` OR `signals.leak_phrases` non-empty OR `marker_density >= 0.15` OR any field's post-repair outcome is `still_arabic` / `expanded`) |
| medium | `blocking` persists, headline clean, no `leak_phrases`, `marker_density < 0.15`, repair attempted and bounded |
| low | not `blocking` (level `log`/`warn`), or every flagged token is an allowlisted/glossary proper noun or a quotation |
| unknown | any signal the classifier cannot place → treated as high (park) |

**Known gaps in this mapping (do not decide unilaterally):**

- **D-1 (blocking):** "critical … misattribution of statements" has no detector. Either (a) add a deterministic attribution check, (b) require human review of any item whose repair changed an attribution-bearing sentence (very noisy), or (c) accept that critical is only number/negation for now and state that limitation in the alert. Recommended: (c) at first, with a follow-up finding.
- **D-2:** `low` needs a deterministic definition of "official name / harmless quotation". Candidate: token ∈ glossary canonical names, or the token appears inside «…» in the source. Not implemented; without it `low` cannot be assigned safely.
- Medium rule 4 ("main claims, numbers, negation and attribution confirmed") has no single existing check to call. Candidate: medium publishes only when `number_check` is clean and no negation-loss flag exists; otherwise escalate to high.
- `marker_density >= 0.15` is used as a high-severity hint; the value was calibrated for a different purpose (score) and is **not** validated for severity.

---

## 6. Acceptance criteria (mission level)

| # | Criterion (user requirement) | Evidence required |
|---|---|---|
| A1 | Attempt 2 really calls a second, different model | P1 test with the real constructor + a Production `gemini_usage` row showing the second model |
| A2 | No `provider_creation_failed` caused by a repeated model name | P1 skip-path test + absence of the outcome in the next audit window |
| A3 | Persian words such as `کالجی`, `کالبدی` are not blocked | P2 negative tests, one of them naming article 20993 |
| A4 | Real Arabic samples are still detected | P2 positive fixtures (the seven audited Arabic cases + foreign-script case) |
| A5 | Publication behaviour matches the severity matrix | P3 table tests, one per row, asserting status + publish + alert + persisted fields |
| A6 | Stopped articles keep source and Persian text for the reviewer | P4 test: parked + `is_relevant=false` → Summary text retained, `original_text` present |
| A7 | Metadata and alerts match what actually happened | P4 tests for `models_used` after call, per-attempt detail, severity/reason label |
| A8 | Translation quality is assessed separately from gate correctness | P5 report with per-article rubric scores and stated limitations |
| A9 | No hidden policy change | Diff review: prompt version, model config, thresholds and defaults unchanged except where this plan names them |

A unit is "done" only when its tests pass **and** the corresponding Production evidence exists; CI-only completion is recorded as PARTIALLY VERIFIED, per the KB's own rule.

---

## 7. Rejected approaches — do not re-propose without new evidence

| Rejected | Reason |
|---|---|
| Lower `blocking` to `al_tokens >= 2` | False positives on legitimate Arabic proper nouns (`07` §1.1) |
| Global allowlisting of tokens (`البرهان`, `الدعم`, `السریع`, …) | Suppresses real contamination; per-context evidence only (`07` §1.2) |
| Promote `source_overlap` to a blocking condition | RC-A contract: measurement ≠ gating (`07` §1.3) |
| Merged all-fields repair decision | Pre-Phase 18 corruption (`07` §1.4) |
| Overwrite metadata across attempts / reintroduce `fields_attempt_2` | That key never existed; caused the F8 class of errors |
| Mock the provider constructor in the regression test | Hides the only place the guard exists; the root cause of F1 reaching Production |
| Breed a new Gemini-vs-NVIDIA model comparison | `EXPERIMENT_INCOMPLETE`, no human blind eval; needs new evidence first |
| Change the repair prompt or prompt version inside a corrective patch | Separates defect repair from quality experiments; would invalidate A9 |
| Require an Arabic-only letter inside an `al`-shaped token | Would drop true positives (`العالمیه`, `الفدرالی`) |
| Lower the detector threshold to "reduce false positives" quickly | Precision over recall was the calibration decision (`07` §2.1) |
| Auto-correct critical semantic errors with a script | §3 requires human review for critical; automation would defeat the policy |
| Fold the DSN remediation into this plan | Separate security task with its own approval (doc 10 §11) |

---

## 8. Unknowns and pending decisions

| ID | Question | Blocking? | Recommended default until answered |
|---|---|---|---|
| D-1 | How is "misattribution of statements" detected for critical severity? | Blocks full P3 | Treat critical as number/negation only; state the limitation; park `unknown` |
| D-2 | Exact deterministic definition of `low` (official name / harmless quotation) | Blocks P3 `low` | Assign `unknown` → park |
| D-3 | Should `بال`-prefixed Persian words be allowlisted (P2-b), and with which list? | No (P2-a ships alone) | Add only words with reproduced evidence; no threshold change |
| D-4 | Should rejected-with-residue articles still raise an editorial alert? | No | No alert; count in quality metrics |
| D-5 | Keep `arabic_residue_mode` (redefined) or replace with `arabic_residue_policy: off\|enforce`? | Blocks P3 config edit | Replace; default `enforce`; document the mapping |
| D-6 | OD-3 model-chain alignment (code defaults vs `cron.yml`) | No | Leave config alone; P1's skip rule prevents a duplicate chain |
| D-7 | How should a blocked item be re-queued after human review? | No | Out of scope; manual DB status change today |
| D-8 | F7 run-failure persistence: which table/field? | No | Separate task (P6) |
| D-9 | Should attempt 2 reuse attempt 1's rotated key/breaker state? | No | Keep the independent provider (documented design) |

---

## 9. Traceability and statement of no change

| Item | Reference |
|---|---|
| Production audit (basis) | `10-phase20-production-audit-2026-12-07.md` |
| Code inspected at HEAD | `app/ai/summarizer.py` (:37, :672, :860, ≈:900-925), `app/ai/provider.py` (:235, :242-246, :296-298, :315-327, :673-678), `app/ai/persian_lint.py` (:150-152, :208, :250-276, :600-624), `app/processors/pipeline.py` (:89-113, :1034, :1127, :1141, :1187-1220), `app/telegram/publisher.py` (:838-842, :904), `app/config.py` (:170), `app/database/models.py` (:60) |
| Tests inspected | `tests/test_language_repair.py:285-402` (constructor mock), `tests/test_pipeline.py:545` (`arabic_residue_mode="block"`) |
| Prior plans/reports | `PHASE_20A1_ROOT_CAUSE_REPORT.md`, `PHASE_20A2_AUDIT.md`, `PHASE_20A2_FINAL_VERIFICATION.md`, `PHASE_20A_QUALITY_PILOT_20.md`, `PHASE_20A_TARGETED_AUDIT_170.md` |
| KB | `README.md`, `04`–`10` |
| Branch / HEAD at writing | `phase20-a-repair-gate` / `c5c6a9c` |

**Explicit statement (2026-12-07):** creating this document is the only write performed. No application code, test, configuration, prompt, workflow or database record was modified; no test, script or experiment was executed; no commit or push was made; no credential or connection string appears in this file.

---

## 10. P2 implementation record (2026-12-09) — committed in `d724d99`, merged via PR #32

Authority: R-02 approval “P2 implementation and local testing only” (2026-12-09). The P2 code and this record were then committed together in `d724d99` (2026-12-09) and merged to `main` in `c440a84` (PR #32). Nothing is deployed: the deployed SHA is still `e96a9cc`.

### 10.1 Files changed

| File | Change |
|---|---|
| `app/ai/persian_al_lexicon.py` | **New.** Evidence-based `PERSIAN_AL_WORDS`, `AL_COMPOUND_PAIRS`, `AL_COMPOUND_HEADS` (validator only), `ALWAYS_BLOCK = ()`, import-time assertions |
| `app/ai/persian_lint.py` | `کال` removed from `_AL_PREFIXES`; gloss scan uses an HTML/NBSP/ZWNJ copy; compound pair exempts only the second token; `always_block` path added (inert because the tuple is empty); `PERSIAN_AL_WORDS` re-exported from the lexicon |
| `tests/test_persian_al_lexicon.py` | **New.** 33 tests, including 20 regressions on real stored Production text |
| `docs/knowledge/arabic-to-persian/README.md` | Index row for document 11 |
| this document | This record |

`tests/test_arabic_residue.py` is unchanged. `pipeline.py`, `summarizer.py`, prompts, config, `.env`, database, migrations and the P1 repair gate were not touched.

### 10.2 Corpus correction (new evidence)

The “15,477 articles with stored Persian text” figure is the count of rows with a non-empty `articles.ai_payload->>'headline_fa'` (query: `SELECT count(*) ... WHERE coalesce(ai_payload->>'headline_fa','') <> ''` → 15,477). It is **not** a count of `summaries` rows. At the scan the table had 5,849 rows; today it has 5,864 rows and 8,446 distinct linked articles (`article_events` → `summaries.event_id`).

On 2026-12-09, after the scan, the database grew from 23,388 to 23,440 articles. The same query then returned **15,512** records. Both numbers are correct for their own time. Every count in §10.3–§10.5 states which set it uses.

Text coverage: 14,272 records have both `headline_fa` and `summary_fa`; no record has `summary_fa` without `headline_fa`. Zero articles have an empty `ai_payload.summary_fa` together with a non-empty `summaries.summary_fa`, so the `summaries` table holds no Persian summary that the payload lacks. The comparison therefore used `headline_fa` + `ai_payload.summary_fa` and needed nothing else.

### 10.3 Detector comparison (raw)

On the 15,477-record scan snapshot:

```
blocking->not 20 [4741, 5129, 5594, 11466, 11862, 12642, 12875, 12966, 13034,
                  14357, 16378, 16973, 18031, 19010, 19086, 19190, 20580, 22199,
                  23049, 23188]
not->blocking 0 []
both blocking 121
both open 15336
```

Re-run on today's 15,512-record set: the same 20 IDs, the same 0 and 121, and `both open 15371` (= 15,512 − 141). Input was `headline_fa` + `ai_payload.summary_fa`; on the headline alone the old detector blocks only 4 records (`8872`, `11483`, `17642`, `23049`), so the comparison could not have been headline-only.

Current detector blocked 141 (121 + 20). P2 detector blocks 121. The three records that stay blocked (`8872`, `11483`, `17642`) contain Cyrillic text (`кошер`, `шан`, `Юнис`) and block on `foreign_script`; they are true positives. No record gained a block, so the “zero not-blocking → blocking” requirement holds. The false-positive causes were: `کال` prefix (8 records: کالجی، کالیفرنیا، کالتک، فالکسون), compound pair `بیت المقدس` (3), and «ال»-initial Persian loan/place words used as a self-gloss (الجزایر، المپیک، الکترونیک، فالکلند).

### 10.4 Lexicon and its evidence (occurrences / records in the scan)

Every number is **occurrences / records**, counted over the 15,512-record set.

Persian loan and place words, correct Persian usage, added under the approved “documented Persian lexicon” clause: `الجزایر` 216/90, `المپیک` 66/35, `الکترونیک` 99/76, `فالکلند` 18/10.

Persian `کال`-words, records only: `کالاها` 51, `کالاهای` 40, `کالایی` 4, `کالجی` 2, `کالبدی` 0.

Compound pairs, records only: `(عبد,القادر)` 7 (all in the joined form «عبدالقادر»); `(عبد,الله)` 4 as two tokens, plus 66 records of the joined form «عبدالله»; `(نور,الدین)` 1; `(بیت,المقدس)` 32 records / 51 occurrences.

An earlier version of this table mixed the second token with the pair: «الدین» alone occurs 88 times in 67 records, and «المقدس» alone in 33 records. Those are word counts, not pair counts. It also printed article IDs `23188`, `4487` and `20580` as if they were mention counts; they are IDs of records in the 20-item list and in this document.

`ALWAYS_BLOCK` is empty, so «قوات التحالف» stays at `warn` in phrase-only text.

### 10.5 Data limits

- `20993`, `22638` and `23049` have an **empty** stored summary (finding F4 erased it before the gate). Only their stored `arabic_residue` record survives. `20993` and `22638` are represented in the test file as explicitly `reconstructed` signal records; `23049` keeps its real stored headline, which alone reproduces the old block.
- All 20 “blocking → not blocking” rows are re-run in the test file: 19 on stored headline+summary and `23049` on its stored headline only (its summary is empty). `20993`/`22638` are named as reconstructed signal records, not text regressions, and are not part of the 20.
- `بال`-class words (`بالای` 136 occurrences / 131 records, `بالاترین` 88/70, `بالینی`) remain out of scope: P2-b needs its own approval.
- `المللی` (1,704 occurrences / 1,207 records) is deliberately **not** in the lexicon.

### 10.6 Evidence run locally

- `pytest tests/test_persian_al_lexicon.py tests/test_arabic_residue.py -v` → 46 passed (13 unchanged existing + 33 new).
- `pytest -q` (whole suite) → 1,166 passed, 69 failed. The 69 failures are identical on a clean `HEAD` worktree and all come from shell-script tests that call `bash`; in this Windows environment `bash` fails with `WSL ... execvpe(/bin/bash) failed`. They are not caused by P2.
- `pytest --cov=app --cov-report=term-missing` → `persian_lint.py` 97%, `persian_al_lexicon.py` 95%, total 86%.
- `ruff check app tests` → All checks passed.
