# Phase 18 — Root-cause fixes for faithfulness and a trustworthy API guard (offline)

No API request was sent in this phase. No cost, no commit, no push, no deployment.
Datasets (V1/V2, Ground Truth, Answer Key, Mapping, Blind V3) are byte-identical.

## 1. Git

| | |
|---|---|
| branch | `freebuff/lxml-pip` |
| HEAD at start | `5db4f4aa1af0c08d4e3cae83affc039f567c7de6` |
| HEAD at end | `5db4f4aa1af0c08d4e3cae83affc039f567c7de6` (unchanged) |
| dirty entries at start / end | 34 / 36 |
| commit, push, deploy | none |

## 2. Changed files

| file | change |
|---|---|
| `app/ai/experiment_guard.py` | attempt vs logical counters, failed-attempt accounting, `rotator_config()` |
| `app/ai/summarizer.py` | repair may no longer drop a denial or grow into a new sentence |
| `app/ai/faithfulness.py` | **new**: negation, vague-quantity and meaning-change measures |
| `app/ai/persian_lint.py` | leaked Arabic phrase list + `leak_phrases` signal |
| `tests/test_experiment_guard.py` | rewritten for the two counters, +5 tests |
| `tests/test_language_repair.py` | +5 tests for the Phase 18 repair gates |
| `tests/test_phase18_faithfulness.py` | **new**, 14 tests |
| `docs/audits/.../phase17_execute.py` | uses `rotator_config()` instead of a hardcoded 0/1 |
| `docs/audits/.../phase18_evaluate.py`, `PHASE18_MEASURES.md` | evaluation over the 88 existing texts |

## 3. Root causes

**D5 (guard).** `before()` checked the cap but `after()` incremented it, so only *successful*
calls were counted. In Phase 17 the 503 on the primary model was a real HTTP request that
never reached the counter (14 counted, 15 sent). Root cause: the counter sat on the answer,
not on the request.

**D2 (repair).** The repair reply legitimately contained only the two text fields. Full
schema validation rejected it, so a correct repair was discarded and the Arabic stayed.

**D1 (residue).** `_al_shaped` needs 5+ characters, so `الجو` never counts, and blocking
needs two Arabic *function words* plus an `ال` token. A 2–3 word Arabic phrase therefore
passed as `warn`/`log`.

**D3 (precision).** `number_check` reports the missing figure, but nothing turns "a precise
source number is absent while the output says «هزاران/میلیون‌ها»" into a finding.

**D6 (meaning).** No check compared a source term with its rendering; `غارات` → «غارت»
was invisible to every gate.

## 4. Fixes

* **Guard**: `begin_call()` counts a served prompt against `max_requests`; `before()`
  counts every HTTP attempt against `max_http_attempts` *before* the request leaves and
  appends a row that `after()` fills or `failed()` marks. `rotate_config()` documents that
  `max_retries=1` is the only "no retry" setting that actually sends anything.
  `GuardedGeminiProvider.generate_json` counts the logical call; `_execute_model` counts
  the attempt and records the exception before re-raising it.
* **Repair gates**: `negation_lost` (the denial count may not fall) and `expanded` (a field
  may not grow past `max(1.4×, +80 chars)`). Both are deterministic and testable; the
  existing gates (empty, still-Arabic, ungrounded number, truncated) are unchanged.
* **Residue**: `ARABIC_LEAK_PHRASES` from the Phase 17 evidence, matched after letter
  normalisation, reported as `signals.leak_phrases` and `warn`. Deliberately **not**
  blocking: a phrase list is not a policy, and the user asked for measurement first.
* **New measures** (`faithfulness.py`): `detect_vague_number_loss`,
  `detect_known_mistranslations`, `negation_count`/`loses_negation`.

## 5. Tests

```
pytest tests/test_phase18_faithfulness.py tests/test_experiment_guard.py tests/test_language_repair.py
→ 37 passed

pytest -q (full)
→ 917 passed, 17 skipped, 69 failed
ruff check app tests → All checks passed!
```

The 69 failures are the pre-existing backup/restore/migration/plan-only set (same five
files, same count at `HEAD`); they are not hidden or skipped.

The guard tests prove the property the user asked for: 16 failing attempts (a 503 that
bills nothing) fill the counter, and the 17th request is refused **before** it is sent
(`len(sent) == 16`).

## 6. False positives / false negatives on the 88 texts

`PHASE18_MEASURES.md` (78 frozen V2 outputs + 10 Phase 17 outputs, read-only).

### Leaked Arabic phrases
* 7 texts flagged: `مکاتب امازون` (2), `مصلحة زندان` (3), `تصنیف جماعت` (2),
  `قوات التحالف`, `تجریم فعالیت`. **False positives: 0** (each was read in context; all
  are untranslated Arabic).
* **False negatives are the problem**: a verbatim-overlap probe (a token present in the
  Arabic source and in the Persian output) flags 66 texts, most of them noise (names such
  as «لبنان»، «بغداد» and shared vocabulary such as «تبادل»، «انتقادات»). After removing
  those, genuine untranslated terms the list still misses remain: `خوادم` (servers),
  `السجون`, `مكاتب`, `مصلحة` (single word), `تهريب`, `سلالة`, `السينمائي`, `القدامى`,
  `المحاربين` — roughly 6–8 records. **Recall is low; the phrase list covers about two of
  the eight term types.** It is a start, not a solution.

### Precise figure → vague quantity
19 figure hits in 7 texts:

| text | verdict |
|---|---|
| T1-10769-clean / -pert1 (V2) | `100,000 reservists → «هزاران نفر»` **true**; the same «هزاران» also absorbs `73,000` troops (ambiguous) |
| T2-2061 (V2), T1-2061-clean / -pert2 (Phase 17) | `3.5 million → «میلیون‌ها»` **true** (3 texts) |
| T2-10485 (V2) | **false positive**: the source figures are money (£20M, £22M, …), the vague word is «میلیون‌ها خانوار» — a different referent |
| T2-12697 (V2) | **false positive**: the summary keeps `۱.۴ میلیون` and `۲۰۰ هزار` precisely; other figures are simply not selected |

Figure-level precision ≈ 4/19 (21%, 2 ambiguous); text-level 5/7 (71%). The measure is
usable as a review queue, **not** as a gate: it cannot yet tie a vague word to the same
referent as the lost figure.

### Meaning change (`غارات`)
5 texts have `غارات/غارة` in the source; 1 is flagged (the Phase 17 `T1-2946` «غارت»),
4 are correctly rendered. The first version of the rule suppressed the real error because
«حملات» appeared elsewhere in the text; that escape was removed after the measurement
showed the false negative.

## 7. Protected files (SHA-256, start = end)

```
11497cd359bd28928dcd74a815ad019f1eef631029433be9a84bf1d4461bec86  TRACK1_DATASET.jsonl
2adc3fe1c3fd2ca91505d2a6229f90be1a81c74a61cc8ba06f88798415fb93c9  TRACK2_DATASET.jsonl
a8a59c5e235aae3a9b0c43fc7ed11c41ec60340cde0af977c124c978bf0c832f  BLIND_REVIEW_PACKAGE_v2.json
9f67890808a15ad1738930b4328856161277a7bbd685f52dd164143dbed1b6af  BUILD_REPORT.json
93952cc90bc376a6d75f96def143222c5b3b1548ba3147e89cc0cf9e69da5fe3  BLIND_REVIEW_PACKAGE_v3.json
a46bef3ecfe8651183f948a7673d26201fc5634b2775edba148b6be1b1a4d2de  BUILD_REPORT_v3.json
```

## 8. D4 — `TEC`, investigated but not changed

The analysis prompt already names the ten codes and says «فقط از این ۱۰ کد استفاده کن»
(`summarizer.py:429`), and the schema-repair prompt repeats the list. So `TEC` is not a
prompt gap: it is the model's own taxonomy (technology/cyber news), for which the project
has no code (`SEC` is security, `ECO` is economy, `ENE` is energy). Two occurrences in the
Phase 17 run cost two self-correction calls; both recovered, but a second invalid value in
the retry would fail the article.

**Recommendation (decision is yours):** do not add `TEC` to the enum now. First measure how
often unknown codes appear (the validator's message is already logged). If it recurs, the
choice is between adding a technology category (touches taxonomy, stored data and reports)
and an explicit mapping `TEC → SEC` (surveillance/cyber) or `TEC → ECO` (tech business) —
both are product decisions, and a mapping is only safe with a written rule.

## 9. Still open

1. **Residue recall**: expand the phrase/term list from the false-negative probe, with an
   allowlist for proper nouns, then re-measure FP/FN before any blocking decision.
2. **Vague numbers**: needs referent alignment (same sentence/entity) before it can gate.
3. **Entity/attribution inside a repair**: no deterministic gate exists; a repair can still
   rename an actor. Only the number, denial, Arabic and length gates apply.
4. **D5 is fixed in code, not field-tested**: the next (approved) run is the first with
   attempt counting.
5. **`TEC`** and the taxonomy decision above.
6. **Primary model**: still 503 in Phase 17; the next run measures the fallback.

## 10. Confirmation

This phase sent **no** API request, spent **$0.00**, made **no** commit, **no** push and
**no** production deployment. The key in the main project's `.env` was not read, changed or
copied in this phase. The evaluation read the frozen V2 files and the Phase 17 outputs
read-only.
