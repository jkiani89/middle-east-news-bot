# 05 — Successful Solutions

## 1. Phrase-Level Repair Prompt (VERIFIED)

### 1.1 Design
Bounded retranslation prompt that includes both the Arabic source and the Persian draft. The model is instructed to retranslate from source, translating every remaining Arabic word.

### 1.2 Key Features
- **Source included**: Without source, model can only paraphrase its own draft.
- **Untrusted data wrapping**: Both source and draft wrapped in `<<<UNTRUSTED_...>>>` delimiters.
- **Flagged tokens as hint**: Arabic tokens detected by `detect_arabic_residue` embedded as hint (first 300 chars).
- **Bounded length**: `LANGUAGE_REPAIR_MAX_CHARS=4000` for draft and source.
- **Field-level decisions**: Each field (headline, summary) decided independently.

### 1.3 Prompt Template
```
The Persian draft below still contains untranslated Arabic text ({hint}).
Retranslate it from the Arabic source, translating every remaining Arabic word
into fluent Persian written with Persian letters (ی/ک, not ي/ك).
Keep every fact, number, name, role and attribution exactly as it is in the
source and add nothing that the source does not say.
Return only one valid JSON object with exactly the keys headline_fa and summary_fa.
```

**Source:** `app/ai/summarizer.py:_build_language_repair_prompt()`

## 2. Persian Lint (Log-Only Monitoring) (VERIFIED)

### 2.1 Design
`lint_persian_output(headline, summary)` checks for suspect Persian words and stale office titles. Log-only, never blocks.

### 2.2 Components
- **SUSPECT_WORDS**: Arabic-origin words observed in real reports (`«مسرح»`, `«مظله»`, `«تقویض»`, etc.) + Phase C words.
- **STALE_OFFICE_TITLES**: `«رئیس‌جمهور پیشین/منتخب»` only if text contains `«ترامپ»`.
- **Findings**: `{word, count, location: headline/quote/narrative}`.
- **Official titles**: List of stale title findings.

### 2.3 Purpose
Measures "how badly the model still writes" despite prompt rules. Post-hoc correction is risky (could corrupt historical news), so this is diagnostic only.

**Source:** `app/ai/persian_lint.py:lint_persian_output()`, `docs/EDITORIAL_PIPELINE.md` §8.3

## 3. Arabic Residue Detection (VERIFIED)

### 3.1 Design
Multi-signal detector that computes 6 signals and a composite score. Blocking predicate requires high-precision signals only.

### 3.2 Key Design Decisions
1. **Bare `ال` count never blocks**: `الجزیره`, `الاهلی` are correct Persian usage.
2. **Markers require ≥2**: Single Arabic function word could be a quoted phrase.
3. **Source overlap is diagnostic only**: RC-A contract forbids promotion to gate.
4. **Allowlists prevent false positives**: 7 clubs/outlets + Persian common words + glossary names.

### 3.3 Allowlist Strategy
- `ARABIC_ALLOWED_TOKENS`: 7 specific clubs/outlets (correct Persian usage).
- `PERSIAN_COMMON_WORDS`: Large set of Persian/loan words.
- `PERSIAN_AL_WORDS`: Persian words starting with `ال`.
- Glossary name entries: Person/place/organization/country names from `editorial/glossary.json`.

**Source:** `app/ai/persian_lint.py:detect_arabic_residue()`, `app/ai/persian_lint.py:136-148`

## 4. Field-Level Repair Decisions (VERIFIED)

### 4.1 Design
Each field (headline, summary) decided independently. 7 gates per field:

| Gate | Check | Rejection |
|------|-------|-----------|
| 1 | Empty candidate | `empty` |
| 2 | Flagged tokens still present | `still_arabic` |
| 3 | Detector blocking on candidate | `still_arabic` |
| 4 | Ungrounded numbers introduced | `ungrounded_number` |
| 5 | Truncated (< 50% of original) | `truncated` |
| 6 | Negation lost | `negation_lost` |
| 7 | Expanded (> 1.4× + 80 chars) | `expanded` |

### 4.2 Why Field Independence Matters
A good headline is not thrown away because the summary repair failed. A bad summary cannot overwrite a good headline. This prevents "all or nothing" repair failures.

**Source:** `app/ai/summarizer.py:_repair_field_decision()`

## 5. Two-Attempt Recovery (PARTIALLY VERIFIED)

### 5.1 Design
- **Attempt 1**: Current provider (existing model chain).
- **Attempt 2**: Dedicated fallback-model provider (independent circuit breaker).
- Only fires if Attempt 1's `after["blocking"]` is still True.
- `MAX_LANGUAGE_REPAIR_ATTEMPTS=1` unchanged (second attempt is separate recovery).

### 5.2 Metadata Preservation (b3cc34e)
- Attempt 1's `fields` (decisions) preserved when Attempt 2 runs.
- Attempt 2's decisions stored in `fields_attempt_2` (new key).
- `applied` is OR of both attempts.
- `repair_validated` reflects Attempt 2's result (last attempt).

> **⚠️ Corrected 2026-12-07 (Phase 20 Production audit)** — `fields_attempt_2` does not exist in the code (`grep` finds no writer or reader). Attempt 2 updates `repair_fields_supplied` and overwrites `repair_outcome`, `blocking_after` and `signals_after`; attempt 1's real outcome survives only in the `outcomes` list. See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §7 (F8) and §10.

### 5.3 Verification Status
| Component | Classification |
|-----------|---------------|
| Attempt 1 logic | VERIFIED (CI tests) |
| Attempt 2 logic | VERIFIED (CI tests) |
| Metadata preservation | VERIFIED (CI tests) |
| Production attempt 1 execution | VERIFIED (Run #47685687806) |
| Production attempt 2 execution | NOT TRIGGERED (0 blocked in Production) |
| Production blocking gate | NOT TRIGGERED (0 blocked in Production) |

> **⚠️ Corrected 2026-12-07 (Phase 20 Production audit)** — all three "NOT TRIGGERED" rows are superseded. Both attempt 2 and the gate were exercised in Production on 2026-12-07 01:00–07:00 Tehran (9 articles). Attempt 2 **never executed a model call**: the fallback provider constructor raises `ValueError` because it receives the same model for primary and fallback, so the branch records `provider_creation_failed` every time. "VERIFIED (CI tests)" for attempt 2 is therefore **PARTIALLY VERIFIED at best**: CI mocks the constructor that fails. See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §3, §4.

**Source:** `app/ai/summarizer.py:analyze_article()` (two-attempt section), `tests/test_language_repair.py`

## 6. Canonical Name Replacements (VERIFIED)

### 6.1 Design
23 regex entries applied deterministically before storage. Idempotent. Only on narrative text, never URLs or source names.

### 6.2 Rules (in order)
1. Vladimir Putin (فلادیمیر/ولادیمیر → ولادیمیر, بوتین/بوتن → پوتین)
2. Donald Trump (ترمب/ترامب → ترامپ)
3. Xi Jinping (شی جین پینگ)
4. Shenzhen (شنجن/شنزن → شنژن)
5. APEC (مجمع همکاری اقتصادی آسیا-پاسیفیک)
6. Tehran (طهران → تهران)
7. Washington (واشنطن → واشنگتن)
8. Massacre (مجزره → کشتار)
9. Intensification (تصدید → تشدید)
10. Naval Force (بحریه → نیروی دریایی)
11. Colonialism (استعوا/استعوای → استعمار/استعماری)
12. Path (مسسیر → مسیر)
13. Discoveries (اکشافات → اکتشافات)
14. Guards (حراس → نگهبانان, with word boundaries)
15. Phase 1 fixes (سپس‌ایکس → اسپیس‌ایکس, واشنتن → واشنگتن, کوماندو → کماندو, محالمه → محاکمه)

### 6.3 Boundary Handling
- `حراس` uses word boundaries (`(?<![\\u0600-\\u06FF])…(?![\\u0600-\\u06FF])`) to avoid rewriting `حراست`.
- Other rules are substring-safe.

**Source:** `app/editorial/glossary.py:_CANONICAL_REPLACEMENTS`, `app/editorial/glossary.py:canonicalize_approved_names()`

## 7. Glossary System (VERIFIED)

### 7.1 Design
`editorial/glossary.json` provides spelling guidance. Entries with `review_required=true` are never injected.

### 7.2 Phase P1 Enhancement
Names and terminology injected as separate blocks with separate budgets:
- Names: `MAX_ENTRIES_PER_PROMPT=12`, `MAX_BLOCK_CHARS=1200`
- Terms: `MAX_TERMS_PER_PROMPT=8`, `MAX_TERMS_BLOCK_CHARS=600`

### 7.3 Context-Dependent Terms
Entries flagged `context_required=true` are guidance only, never auto-replaced. The model must read the sentence to decide.

**Source:** `app/editorial/glossary.py` (full module), `docs/EDITORIAL_PIPELINE.md` §8.2

## 8. Publication Gate (PARTIALLY VERIFIED)

### 8.1 Design
When `arabic_residue_mode="block"` AND `arabic_residue["blocking"]=True`:
- Article status → `flagged_for_review`
- Admin alert sent with `reason="arabic_residue"`
- Parked Event tagged `[FLAGGED: AR]`
- Article excluded from Telegraph report (`COUNT_ONLY_STATUSES`)

### 8.2 Default Mode
`arabic_residue_mode="log"` (default): No status change, no alert, no parking. Only recorded in `ai_payload`.

> **⚠️ Corrected 2026-12-07 (Phase 20 Production audit)** — this is no longer true. The gate is `elif arabic_residue["blocking"]:` (`app/processors/pipeline.py:1127`); `arabic_residue_mode` is not consulted, and the status is `arabic_residue_blocked`, not `flagged_for_review`. Production ran with the default `"log"` and still parked 9 articles and sent 9 alerts. See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §6.

> **Updated 2026-12-15 (PR #38, local only — not committed, not merged):** the setting is now read, and the contract matches the Latin gate exactly.
>
> | Mode | Detector | `ai_payload` | Warning | Repair | Publishing |
> |---|---|---|---|---|---|
> | `off` | off | no key | no | no | allowed |
> | `log` | on | recorded | no | yes | allowed |
> | `warn` | on | recorded | `logger.warning` | yes | allowed |
> | `block` | on | recorded | no | yes | parked as `arabic_residue_blocked` if residue survives repair |
>
> The default is now **`block`**, not `log`. Reason: production already behaved as `block` (the setting was ignored), so this value changes nothing that is live today and no parked article starts publishing. `log` and `warn` are now real, opt-in modes.
>
> The payload also records the policy that ran, as `ai_payload.arabic_residue.policy`. Daily Report and Telegraph remove a story only when that policy is `block`; an older row without the `policy` field keeps the previous conservative reading. A row published under `log`/`warn` keeps `blocking=true` but stays in both reports.

### 8.3 Verification Status
| Component | Classification |
|-----------|---------------|
| Gate logic (code) | VERIFIED (CI tests) |
| `COUNT_ONLY_STATUSES` inclusion | VERIFIED (CI tests) |
| Telegraph exclusion | VERIFIED (CI tests) |
| Admin alert format | VERIFIED (CI tests) |
| Production gate trigger | NOT TRIGGERED (0 blocked in Production) |

> **⚠️ Corrected 2026-12-07:** the gate triggered 9 times on 2026-12-07 (articles 21108, 21107, 21060, 20993, 20974, 20972, 21257, 21253, 20917), each with a `[FLAGGED: AR]` event and one admin alert entry. Production gate behaviour is now **VERIFIED**, with one **false positive** (20993). See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §3, §5.

**Source:** `app/processors/pipeline.py:1126-1141`, `app/reports/telegraph_report.py:197`, `tests/test_pipeline.py`, `tests/test_flag_alert.py`

### 8.4 Latin-Adjacency Allowlist: URL and Domain Rules

A Persian word glued to a Latin name (`فناوری‌هایAI`) or to a URL (`منبعhttps://x.com`) is normal style, not corruption. The detector therefore approves some mixed tokens. Two rules decide this, and both are deliberately narrow.

| Input | Result | Why |
|---|---|---|
| `منبعhttps://example.com` | approved | the part before the URL has no Latin letter |
| `منبعHTTPS://EXAMPLE.COM?x=1#y` | approved | scheme is case-insensitive; query and fragment are ignored |
| `ندmamhttps://example.com` | blocked | the prefix itself is corrupt |
| `منبعhttps://ندmam.com` | blocked | the host label mixes Persian and Latin letters |
| `منبعhttps://exامple.com` | blocked | same reason: one label carries both scripts |
| `منبعhttps://example.ایران` | approved | each label is single-script (a real IDN) |
| `منبعexample.com` | approved | bare domain, Persian prefix has ≥4 letters |
| `ندexample.com` | blocked | Persian prefix has only 2 letters |

Every row above was measured with its **exact** input via `detect_latin_leakage(<input>, "", mode="block")`, including the combined case `منبعHTTPS://EXAMPLE.COM?x=1#y`, which returned `blocking=false` and listed the whole token under `approved_tokens`.

**The four-letter threshold.** A bare domain (no scheme, no `www.`) glued to a Persian word has two readings: `منبعexample.com` is a citation, `ندmam.org` is a truncated fragment plus a domain. No rule separates them with certainty, so the threshold uses the one signal available: the Persian word must be long enough to stand on its own. Four letters is the smallest length that covers the common citation words (`منبع`, `منابع`, `موشک`) while rejecting the two-letter fragments seen in real corruption (`ند`, `به`). ZWNJ is not counted as a letter and does not break the prefix.

**Rationale for the host rule.** A real hostname never mixes Persian and Latin letters inside one label. Checking per label (not per host) keeps `example.ایران` valid.

**Limitations (known, not fixed):**

1. The threshold is a heuristic, not proof. A real Persian word of four or more letters glued to a corrupt domain would be approved, and a two-letter real word would be blocked.
2. **Script mixing separated by punctuation is not detected.** The token collector needs a Persian letter directly next to a Latin letter. A separator breaks that adjacency, so the token never reaches the host rule. Measured with `detect_latin_leakage(<token>, "", mode="block")`:

   | Token | Collected as a mixed token | Blocking |
   |---|---|---|
   | `https://ندmam.com` | yes | **true** |
   | `https://ند-mam.com` | no | false |
   | `https://ند.mam.com` | no | false |
   | `https://ند_mam.com` | no | false |

   A URL that starts the token is **covered**: `https://ندmam.com` is collected, because the host itself glues a Persian letter to a Latin one. The open case is only the separated form. This is a **limitation of the current tokenizer, not a regression**: the collector has always required letter-to-letter adjacency, and these three shapes behaved the same before the host rule existed. Real corruption glues the letters, so the exposed surface is small. A tokenizer that split a URL into its labels would close it.

   > **Closed 2026-12-15 (local, after PR #38):** the tokenizer now also collects a URL token when the host looks corrupt, so the separated forms no longer escape. `_host_looks_corrupt()` reads the whole host and finds two shapes: one label carrying both scripts (`ندmam.com`, `ند-mam.com`, `ند_mam.com`), and a Persian label shorter than four letters (`ند.mam.com`). The length test reuses the bare-domain threshold, so a real IDN name such as `example.ایران` or `ایران.ir` stays valid. Measured with the same call:
   >
   > | Token | Collected | Blocking |
   > |---|---|---|
   > | `https://ندmam.com` | yes | **true** |
   > | `https://ند-mam.com` | yes | **true** |
   > | `https://ند.mam.com` | yes | **true** |
   > | `https://ند_mam.com` | yes | **true** |
   > | `https://example.com/a?b=1` | no | false |
   > | `https://my-source.example.com/a_b?c=d` | no | false |
   > | `https://example.ایران/a-b` | no | false |
   > | `https://ایران.ir/خبر` | no | false |
   > | `https://fa.wikipedia.org/wiki/ایران` | no | false |
   >
   > Known limitation: a real IDN whose Persian label is shorter than four letters, such as `ند.ir`, is also treated as corrupt and is blocked. This is the same threshold as a bare-domain prefix and is a known residual false positive; it is not a bug-free guarantee.
3. `https://` alone, `www.` alone and one-letter TLDs are not treated as URLs.
4. Only ASCII letters count as Latin; other scripts are out of scope for this gate.

**Verified by:** `tests/test_latin_leakage.py` (`test_bare_domain_threshold_is_exactly_four_persian_letters`, `test_url_with_a_mixed_script_host_is_blocked`, `test_separator_inside_a_host_is_detected_without_letter_adjacency`, `test_separator_rule_keeps_single_script_hosts_valid`, `test_real_news_urls_stay_valid`, `test_valid_urls_are_not_blocked_by_adjacent_persian_text`, `test_genuine_leakage_next_to_a_valid_url_is_still_blocked`). Classification: VERIFIED for the tested cases; PARTIALLY VERIFIED for unseen URL shapes.

**Source:** `app/ai/persian_lint.py` (`latin_leakage_tokens`, `approved_latin_token`, `_url_host`, `_host_looks_corrupt`, `_has_adjacent_letters`, `MIN_PERSIAN_WORD_LENGTH`), `tests/test_latin_leakage.py`