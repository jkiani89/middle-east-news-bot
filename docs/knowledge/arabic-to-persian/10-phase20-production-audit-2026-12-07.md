# 10 — Phase 20 Production Audit (2026-12-07)

**Status:** Production audit record · **Audit window:** 2026-12-07 01:00–07:00 Tehran · **Source report:** `PHASE_20_PRODUCTION_AUDIT_2026-12-07.md` (repository root, not committed)
**Deployed commit:** `e96a9cc5dfe5ab8482315a697a86257bc90fd761`

This document records the first Production audit of Phase 20-A. It **does not replace** the earlier documents; where an earlier claim is contradicted, the original text stays in place and carries a correction note pointing here (§10).

---

## 1. Method and evidence sources

| Source | What it provided | Access |
|---|---|---|
| GitHub Actions API (`/actions/runs`, `/jobs`, check-run annotations) | run IDs, start/end, `head_sha`, conclusions, failing step | read-only, unauthenticated |
| GitHub `actions/runs/{id}/logs` | — | **unavailable** (`403 Must have admin rights to Repository`) |
| PostgreSQL `job_logs`, `articles`, `summaries`, `events`, `article_events`, `gemini_usage` | processed counts per run, per-article payloads, model calls | read-only (`BEGIN TRANSACTION READ ONLY`, `default_transaction_read_only=on`, user `avnadmin`) |
| Code at the deployed commit | mechanism and line-level causes | working tree == `origin/main` for all `app/` files |
| Editorial alerts in the operator chat | confirmation of what the bot reported | provided by the operator |

Window conversion: `2026-12-07 01:00:00+03:30` → `2026-12-06 21:30:00Z`; `07:00:00+03:30` → `2026-12-07 03:30:00Z`.

**Labels used** are the KB's own: **VERIFIED** (code + test + Production evidence), **PARTIALLY VERIFIED** (code/CI confirmed but Production path not exercised), **UNKNOWN** (insufficient evidence).

---

## 2. Production window

### 2.1 Runs (VERIFIED)

| Run ID | Start–End (UTC) | Tehran | SHA | Processed | Parked | Result |
|---|---|---|---|---|---|---|
| 47704313700 | 21:30:29–21:36:15 | 01:00–01:06 | `e96a9cc` | 35 | 2 | success |
| 47710504776 | 22:30:28–22:38:14 | 02:00–02:08 | `e96a9cc` | 34 | 0 | success |
| 47712544535 | 22:50:38–22:56:34 | 02:20–02:26 | `e96a9cc` | 35 | 1 | success (extra `schedule` trigger) |
| 47716606031 | 23:30:29–23:36:28 | 03:00–03:06 | `e96a9cc` | 33 | 1 | success |
| 47722852511 | 00:30:27–00:32:11 | 04:00–04:02 | `e96a9cc` | **0** | 0 | **FAILURE** (step "Execute single-run batch pipeline", exit 1) |
| 47729470444 | 01:30:28–01:35:59 | 05:00–05:06 | `e96a9cc` | 28 | 0 | success |
| 47736065005 | 02:30:27–02:35:56 | 06:00–06:06 | `e96a9cc` | 35 | 2 | success |

Totals: 200 processed, 6 parked in-window, 1 run lost. Run `47742852035` (03:30:28Z = 07:00:28 Tehran) processed the remaining 3 parked articles and falls just outside the window.

**Published count per run: UNKNOWN.** No briefing slot falls inside 01:00–07:00 Tehran (`REPORT_SLOTS = 8,20`), immediate Telegram posts are not recorded in any table, and `bulletin_slots`/`telegraph_reports` only hold 08:00/20:00 bulletins. The publishable pool was 106 `summarized` articles.

**Commit verification: VERIFIED.** All in-window runs used `e96a9cc`; CI run `47684125334` (push, main, `e96a9cc`) succeeded; every stored summary carries `prompt_version = v2-2e78040f`, the value pinned in `tests/test_ai_phase_y.py:45`; `gemini_usage` shows the three configured models only.

### 2.2 The 04:00 failure (UNKNOWN cause)

- GitHub annotation: `.github/workflows/cron.yml:210`, "Process completed with exit code 1", 94 s after start.
- `job_logs` contains **no** `hourly_collection` row for that hour — only `admin_alert` row 839 (`status=queue_backlog`, `processed_count=155`, `error_message='duration=235s'`).
- `gemini_usage` has **0** rows in 00:30:00Z–00:33:00Z → the process died before the first model call.
- **Root cause: UNKNOWN.** Logs are admin-only and the application persisted no error. This is an observability gap, not evidence of a Phase 20 defect.

---

## 3. Article-level results (VERIFIED)

All nine articles the operator saw were parked as `arabic_residue_blocked`, all nine events are `flagged` with the `[FLAGGED: AR]` prefix, all nine rows are preserved with `ai_payload` (`db_status=preserved` in the alert is accurate).

| ID | Source lang | Blocking signal | Attempt 1 decisions | Attempt 2 | Classification |
|---|---|---|---|---|---|
| 21108 | ar | gloss `الفدرالی` + 2 al-tokens | headline `accepted`, summary `still_arabic` | `provider_creation_failed` | Correct block; article was `is_relevant=false` |
| 21107 | ar | gloss `الأهلی/الزمالک` + 5 al-tokens | both `still_arabic` | `provider_creation_failed` | Correct block (real Arabic text incl. `النادی`) |
| 21060 | ar | gloss `التنسیقی` | both `still_arabic` | `provider_creation_failed` | Correct per rule; quoted official name + gloss |
| **20993** | **en** | gloss + al-token `کالجی` **only** | headline `accepted`, summary `expanded` | `provider_creation_failed` | **False positive** (§5) |
| 20974 | ar | gloss `العالمیه` | headline `accepted`, summary `still_arabic` | `provider_creation_failed` | Correct per rule; quoted slogan |
| 20972 | ar | gloss `والعلوم`, density 0.118 | both `still_arabic` | `provider_creation_failed` | Correct block (official ALECSO name) |
| 21257 | en | `foreign_script ['میروشник']` | headline `accepted`, summary `still_arabic` | `provider_creation_failed` | Correct block (Cyrillic-corrupted token persisted in the stored summary) |
| 21253 | ar | gloss `السلام` | both `still_arabic` | `provider_creation_failed` | Correct per rule; `is_relevant=false` |
| 20917 | ar | gloss `الممتاز` | both `still_arabic` | `provider_creation_failed` | Correct per rule; `is_relevant=false` |

Behaviour confirmed by Production data, matching `06-current-architecture.md` §3.2 (mechanism is correct): field-level independence, one field replaced while the other keeps the original text (20974: new headline + original summary; 21108/21257: same shape), no contaminated text published, blocked rows preserved.

---

## 4. CRITICAL — Attempt 2 never executes (VERIFIED)

Phase 20-A's second attempt is dead in Production. It fails 9 times out of 9, before any API call, deterministically.

**Chain:**

1. `app/ai/summarizer.py:900` — attempt 2 fires only if `after1["blocking"]` (correct).
2. `summarizer.py:913-916` — it builds `GeminiProvider(primary_model=_settings.gemini_fallback_model, enable_fallback=True)`.
3. `app/ai/provider.py:235` — the constructor sets `self._fallback_model = fallback_model or settings.gemini_fallback_model` → the **same** value as `primary_model`.
4. `provider.py:242-246` — `if self._enable_fallback and self._primary_model == self._fallback_model: raise ValueError(...)`.
5. `summarizer.py:921` — `except Exception` swallows it; `fallback_provider = None`.
6. `summarizer.py:972-981` — the `else` branch records `provider_creation_failed`, `models_used = [..., "none"]`.

**Production evidence**

- All nine blocked rows: `attempts=2`, `outcomes=[<attempt-1 result>, "provider_creation_failed"]`, `models_used=["gemini-3.5-flash-lite", "none"]`, `recovery_path="fallback_repair"`.
- `gemini_usage` in the window holds 85 `language_repair` rows (80 success: 57 on `3.5`, 23 on `3.1`; 4 error; 1 timeout) — every one of them belongs to attempt 1 or to the provider's own primary→fallback→tertiary chain. **No repair call from a recovery provider exists.**
- The `"none"` model entry is the constructor never producing an object.

**Why CI is green (VERIFIED):** `tests/test_language_repair.py:336-372` replaces `app.ai.summarizer.GeminiProvider` with `_MockGeminiBase`, whose `__new__` returns a prebuilt mock whenever `primary_model`/`enable_fallback`/`fallback_model` is passed. The real constructor — the only place the guard exists — is never executed. `test_both_attempts_fail_bounded` uses a non-Gemini provider and takes the `fallback_provider = ai_provider` shortcut (`summarizer.py:917-919`), so it cannot reach the branch either.

**Consequence:** the effective retry policy in Production is **one bounded attempt**, not two. Documented capabilities, `recovery_path="fallback_repair"` and the alert line "تلاش‌های بازیابی: 2", overstate what happened: the second attempt consumed no model call and could never improve a translation.

**Related, LOW:** `MAX_LANGUAGE_REPAIR_ATTEMPTS = 1` (`summarizer.py:37`) is only a truthiness switch while the code hard-codes two attempts and logs "attempt 1/2". Not the cause, but the constant no longer describes the policy.

---

## 5. HIGH — Detector false positive on a Persian word (VERIFIED)

Article **20993** (Fox News, `original_language = "en"`) was parked with exactly one signal: `al_tokens = ["کالجی"]`, `parenthetical_gloss = ["کالجی"]`, `marker_density = 0.025`, score 3, everything else empty. An English-language source cannot contain untranslated Arabic, so the block is wrong by construction.

**Cause:** `_AL_PREFIXES` at `app/ai/persian_lint.py:208` is `("ال", "بال", "وال", "لل", "فال", "کال")`. Any token beginning with `کال` — `کالجی` ("college-level"), and by the same rule `کالبدی`, `کالایی` — satisfies `_al_shaped()` (`:250-256`). Combined with `_parenthetical_gloss_hits()` (`:259-276`), which flags **any** token immediately before an opening parenthesis, a Persian phrase such as «در سطح کالجی (دانشگاهی)» becomes a blocking self-gloss.

**Reproduction (local, detector only):** feed `detect_arabic_residue("واکنش‌ها به مسابقات پلی‌آف فوتبال دانشگاهی", "این مسابقات در سطح کالجی (دانشگاهی) برگزار می‌شود.")` → `level=block, blocking=True, score=3, parenthetical_gloss=['کالجی'], al_tokens=['کالجی']` — identical to the stored payload.

**Classification of the other eight:** seven carry genuine Arabic-script fragments (official Arabic names, a quoted slogan, one Cyrillic-corrupted token). Four of them are *legitimate editorial content* — a quoted Arabic name or slogan with a Persian gloss — so whether they should be blocked is a **policy question (open)**, not a code defect.

**Aggravating detail (VERIFIED):** four of the nine (20993, 21108, 21253, 20917) were `is_relevant=false`, and `_suppress_irrelevant_summary()` (`pipeline.py:89-113`, called at `:1034`) erased their summaries **after** detection (115/472/708/494 characters suppressed, `summary_fa=""`). A reviewer receiving the alert has no text to inspect, and the evidence that caused the block no longer exists in any table.

---

## 6. HIGH — The gate ignores `arabic_residue_mode` (VERIFIED)

`app/processors/pipeline.py:1127` is `elif arabic_residue["blocking"]:` — there is **no** `settings.arabic_residue_mode` condition, and the status is `arabic_residue_blocked` (`:1141`), not `flagged_for_review`.

Production proof: `cron.yml` sets no `ARABIC_RESIDUE_MODE`, so the code default `"log"` (`app/config.py:170`) applied, yet nine articles were parked and nine alerts were sent. The policy lever documented as "log = no status change, no alert, no parking" is no longer connected to anything.

This is deliberate in the Phase 20-A2 design (`PHASE_20A2_AUDIT.md:162,231` propose "apply the gate regardless of mode when recovery failed"), but it was never reconciled with the KB, with OD-2, or with the operator-facing meaning of `arabic_residue_mode`. **The policy decision is being made by code, not by the approved setting.**

---

## 7. Other confirmed findings

| ID | Finding | Severity | Label |
|---|---|---|---|
| F4 | Parked-but-irrelevant articles lose their summary after detection (see §5), so the alert is unactionable and the evidence unreproducible | MEDIUM | VERIFIED |
| F5 | Status precedence: those same articles become `arabic_residue_blocked` instead of `rejected`, inflating the leak metric and hiding the editorial reason | MEDIUM | VERIFIED |
| F6 | `arabic_residue` has no entry in `FLAG_REASON_LABELS` (`app/telegram/publisher.py:838-842`, used at `:904`), so every alert reads "دلیل دیگر (بازبینی دستی)" and the operator cannot tell why an article was parked | MEDIUM | VERIFIED |
| F7 | The 04:00 run failed without leaving any error record (§2.2) | MEDIUM | VERIFIED (gap) / UNKNOWN (cause) |
| F8 | Metadata accuracy: `models_used[0]` is read before the call (`summarizer.py:672`), so 20993 records `gemini-3.5-flash-lite` while the answer came from `gemini-3.1-flash-lite` (`gemini_usage` row 14298); `attempts=2` counts an attempt that executed nothing; attempt 2 overwrites `repair_outcome`/`blocking_after`/`signals_after`, hiding attempt 1's real result (only `outcomes` keeps it) | LOW | VERIFIED |
| F9 | `MAX_LANGUAGE_REPAIR_ATTEMPTS = 1` vs. two hard-coded attempts | LOW | VERIFIED |

### 7.1 Queue backlog

`"Collected queue: N"` is `count(*) WHERE articles.status='collected'` (`alerts.py:180-193`), threshold 80 (`alerts.py:31`); `Run duration` is the last hourly job's duration.

| Time (Tehran) | Queued | Source |
|---|---|---|
| 04:01 | 155 | `job_logs` 839 |
| 07:07 | 116 | `job_logs` 844 |
| audit time | 97 (all older than 6 h) | DB |

Intake in the window was ≈40–81 articles/hour against `MAX_ARTICLES_PER_BATCH = 35` per run; the failed 04:00 run removed a full hour of capacity, which is what pushed the queue over threshold. **Phase 20 is not a cause**: 9 parked articles out of 21 147 rows, each costing one extra repair call (~1.4 s observed). The backlog is bounded only by 24-hour expiry (5 930 rows already `expired`). Correlation ≠ causation — **VERIFIED as "not a Phase 20 defect"**, the capacity question itself is **UNKNOWN/open**.

---

## 8. Acceptance checklist result

| # | Criterion | Result |
|---|---|---|
| 1 | Invalid fields repaired independently | PASS |
| 2 | Valid fields unchanged | PASS |
| 3 | Only invalid fields reverted/replaced | PASS |
| 4 | Failed recovery never publishes contaminated content | PASS |
| 5 | Parked articles preserved in DB | PASS |
| 6 | Telegram publication gate enforced | PASS (code + status) |
| 7 | Proper nouns / legitimate Persian not blocked | **FAIL** (§5) |
| 8 | Recovery metadata persisted accurately | PARTIAL (§7 F8) |
| 9 | `arabic_residue_blocked` counted and excluded | PASS |
| 10 | No unintended prompt/model/retry/publication change | **PARTIAL** — prompt and models unchanged, retry policy silently reduced to one attempt (§4) |

**Verdict: PARTIAL PASS.** Production execution, the publication gate, preservation and field independence are real and verified. The recovery design does not run, the detector blocks a legitimate Persian word, and the mode policy is overridden by code.

---

## 9. Baseline comparison (only where evidence exists)

| Metric | Before `e96a9cc` | This window |
|---|---|---|
| `arabic_residue_blocked` rows (all time) | 0 | 9 |
| Repair metadata in `ai_payload` | absent | present for all 9 |
| Gate behaviour | documented as `mode == "block"` only | fires unconditionally |
| Second attempt | never triggered (documented "NOT TRIGGERED, 0 blocked") | triggered, failed 9/9 |

No publish-rate, latency or false-positive baseline exists; pre-deploy runs never entered the parking path.

---

## 10. Superseded claims (mapping)

Original text is preserved in every source document; each carries a correction note. Nothing was deleted or rewritten.

| Document | Claim as written | Production finding |
|---|---|---|
| `05-successful-solutions.md` §5.2 | "Attempt 2's decisions stored in `fields_attempt_2` (new key)" | No such key exists (`grep` → 0 hits). Attempt 2 updates `repair_fields_supplied` and overwrites `repair_outcome`/`blocking_after`/`signals_after` |
| `05` §5.3 | "Attempt 2 logic — VERIFIED (CI tests)" | CI mocks the constructor; attempt 2 has **never executed** in Production and cannot (§4) |
| `05` §8.1–8.2 | gate requires `arabic_residue_mode="block"`; `"log"` means no parking | Gate is unconditional; `"log"` was the active mode while 9 articles were parked (§6) |
| `05` §8.3 | "Production gate trigger — NOT TRIGGERED" | Triggered 9× (§3) |
| `06` §3.1 | "gate only fires when `blocking` is True AND `arabic_residue_mode == "block"`" | No mode condition in code (§6) |
| `06` §4.2 | fallback provider creation as designed | That exact call raises `ValueError` on every invocation (§4) |
| `06` §4.3 | `fields_attempt_2` key; `fields` preserved | Key does not exist; several keys are overwritten by attempt 2 |
| `06` §5.1, §7 | status branch `if mode == "block" and blocking` → `flagged_for_review` | `elif arabic_residue["blocking"]` → `arabic_residue_blocked` |
| `08` §1.3, §4 | blocking gate, admin alert, Telegraph exclusion "NOT TRIGGERED" | All three triggered (§3) |
| `09` OD-2 | `"block"` parks as `flagged_for_review` | Parks as `arabic_residue_blocked` |
| `09` §4 (contradiction 3) | attempt 2 lives in `fields_attempt_2` | same as `05` §5.2 |
| `09` §2.2–2.3 | "Production attempt 2 / blocking gate not yet verified" | Both now observed: attempt 2 fails, gate works (§3, §4) |
| `README` OD-1 | "Promote `source_overlap` to repair trigger (Phase 6 design)" | Already implemented (`summarizer.py:860`); `09` OD-1 wording is the correct one |

Deliberately **not** changed: the source-overlap "never changes `blocking`" rule, the score/blocking formula, prompt version, model-chain invariant, and every historical decision record.

---

## 11. Security note (recorded separately, no values)

A **working production DSN is hard-coded in plain text** in two experiment scripts:

- `data/experiments/ar_fa_translation_2026-12/NVIDIA_GEMINI_COMPARISON/fetch_samples.py:3`
- `data/experiments/ar_fa_translation_2026-12/NVIDIA_GEMINI_COMPARISON/run_experiment.py:10`

Both contain the `avnadmin` user and its password for the production database. This is independent of the Repair Gate defects and is **not** a Phase 20 regression.

- No credential value is reproduced in this document, the audit report, or any log.
- This audit's read-only session used that account with `default_transaction_read_only=on` and `BEGIN TRANSACTION READ ONLY`; no write was issued.
- Remediation (rotate the password, move the scripts to an environment variable) is a separate task requiring its own approval; it must not be folded into a Phase 20 code fix.

---

## 12. Open questions (no implementation proposed)

1. **Repair retry policy**: with attempt 2 dead, is one bounded attempt the intended policy, or should the fallback provider actually run? (Requires an approved fix that also adds a test that exercises the real constructor.)
2. **Detector precision**: should `کال` remain in `_AL_PREFIXES`, and should the parenthetical-gloss rule require the parenthesised text to look like a Persian gloss rather than any token before `(`?
3. **Gate vs. policy**: should the unconditional gate stay, and should `arabic_residue_mode` be retired/renamed, or should the gate honour it again? (OD-2 remains open.)
4. **Quoted official names**: should an Arabic proper name + Persian gloss block publication? (Affects 21060, 20972, 20974, 20917.)
5. **Reviewability**: how should a blocked article's summary stay readable to the human reviewer when `is_relevant=false`?
6. **Observability**: how should a crashed run record its error so the next audit does not need GitHub admin logs?

None of these are scheduled, and none may be implemented without explicit approval (R-02, R-03).

---

## 13. Traceability

| Item | Reference |
|---|---|
| Audit report | `PHASE_20_PRODUCTION_AUDIT_2026-12-07.md` (repo root, untracked) |
| Deployed commit | `e96a9cc5dfe5ab8482315a697a86257bc90fd761` (PR #30) |
| Runs audited | 47704313700, 47710504776, 47712544535, 47716606031, 47722852511, 47729470444, 47736065005 (+47742852035) |
| Blocked articles | 21108, 21107, 21060, 20993, 20974, 20972, 21257, 21253, 20917 |
| DB evidence rows | `job_logs` 834-844, `gemini_usage` 14131-14458, `articles.ai_payload` for the nine IDs |
| Prior phase docs | `PHASE_20A1_ROOT_CAUSE_REPORT.md`, `PHASE_20A2_AUDIT.md`, `PHASE_20A2_FINAL_VERIFICATION.md`, `PHASE_20A_STATUS_REPORT.md` |
