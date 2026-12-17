# Arabic-to-Persian Translation Knowledge Base

**Version:** 1.3.2 · **Date:** 2026-12-15 · **Scope:** `middle-east-news-bot` Arabic→Persian translation quality

> **v1.3.2 (2026-12-15):** the separated-script host gap is closed. A URL whose host mixes Persian and Latin letters now blocks even when `-`, `.` or `_` sits between the scripts (`https://ند-mam.com`, `https://ند.mam.com`, `https://ند_mam.com`). Single-script hosts and real IDN names like `example.ایران` stay valid. Document 05 §8.4 carries the new table. Local only; nothing is committed or deployed.
>
> **v1.3.1 (2026-12-15):** document 05 gains §8.4, which records the URL and bare-domain allowlist: the four-Persian-letter threshold, the mixed-script host rule (`منبعhttps://ندmam.com` and `منبعhttps://exامple.com` stay blocked), and the known limits of both rules. Local only; nothing is committed or deployed. The same note corrects an earlier wrong limitation: a URL that starts the token (`https://ندmam.com`) **is** detected; the real tokenizer limit is script mixing separated by `-`, `.` or `_`.
>
> **v1.3 (2026-12-15):** documents 05 and 07 record a local, uncommitted change to the Arabic-residue gate (PR #38): the `off`/`log`/`warn`/`block` contract is now implemented, the default is `block`, and the reports read `ai_payload.arabic_residue.policy` instead of the raw `blocking` flag. Earlier text is kept with dated correction notes.
>
> **v1.2 (2026-12-09):** added document 11 to the index. Its §10 records the local P2 implementation (lexicon module, detector change, 46 targeted tests, 20/0/121/15,336 detector comparison). Nothing was committed or deployed.
>
> **v1.1 (2026-12-07):** added document 10, the first Production audit of Phase 20-A. Several claims in documents 05, 06, 08 and 09 are contradicted by that audit. Their original text is preserved unchanged and each superseded passage carries an inline correction note pointing to document 10.

## Purpose

This knowledge base consolidates all technical knowledge, experiments, decisions, failures, and verified improvements from the Arabic-to-Persian translation quality work (Phases Y-3 through Phase 20-A). It is designed so that any future developer or AI agent can understand:

- What the original translation problem was
- What approaches were tried and why some failed
- What the current architecture is and why it was chosen
- Which results are verified vs. experimental vs. unknown
- What decisions remain open for human approval

## Evidence Classification

Every important finding in this knowledge base is classified using one of three levels:

| Level | Meaning | Criteria |
|-------|---------|----------|
| **VERIFIED** | Supported by code, tests, or actual Production evidence | Code inspection confirms behavior; test passes; Production log confirms execution |
| **PARTIALLY VERIFIED** | Supported by some evidence but with gaps or limitations | CI test passes but Production path not triggered; experiment ran but sample size small; code logic confirmed but real data unavailable |
| **UNKNOWN** | Not yet established; insufficient evidence | Full data unavailable; Production path not triggered; experiment not run |

**Rule:** Never present PARTIALLY VERIFIED or UNKNOWN results as VERIFIED.

## Document Index

| # | File | Content |
|---|------|---------|
| 1 | [01-problem-history.md](01-problem-history.md) | Problem origin, historical investigation, root causes |
| 2 | [02-model-evaluation.md](02-model-evaluation.md) | Gemini model comparisons, injection defense, FP benchmark |
| 3 | [03-translation-failure-patterns.md](03-translation-failure-patterns.md) | Arabic contamination, semantic drift, number issues |
| 4 | [04-experiments-and-results.md](04-experiments-and-results.md) | R-13, RC-A, RC-C, human evaluation, frozen eval sets |
| 5 | [05-successful-solutions.md](05-successful-solutions.md) | Phrase-level prompt, Persian lint, repair, canonicalization |
| 6 | [06-current-architecture.md](06-current-architecture.md) | Two-attempt repair, detection, gate, publication |
| 7 | [07-lessons-learned.md](07-lessons-learned.md) | Failed approaches, why they failed, what not to repeat |
| 8 | [08-production-evidence.md](08-production-evidence.md) | Run #47685687806, verified vs. unverified capabilities |
| 9 | [09-open-issues.md](09-open-issues.md) | Open decisions, unresolved problems, future recommendations |
| 10 | [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) | First Production audit of Phase 20-A: run table, article-by-article result, `provider_creation_failed` root cause, superseded claims, security note |
| 11 | [11-phase20-corrective-engineering-plan.md](11-phase20-corrective-engineering-plan.md) | Phase 20 corrective plan P1–P6; P1 and P2 implementation records, detector comparison on 15,477 stored records, data limits |

**Documents 05, 06, 08 and 09 contain claims superseded by document 10** (gate condition, `arabic_residue_mode`, `fields_attempt_2`, attempt-2 verification status). See document 10 §10 for the full mapping. The history was not rewritten.

## Key Source References

| Source | Path | Description |
|--------|------|-------------|
| Summarizer | `app/ai/summarizer.py` | Analysis, repair, two-attempt recovery |
| Persian Lint | `app/ai/persian_lint.py` | Arabic residue detection, overlap, allowlists |
| Pipeline | `app/processors/pipeline.py` | Editorial gate, publication, flag alerts |
| Config | `app/config.py` | Model defaults, arabic_residue_mode |
| Glossary | `app/editorial/glossary.py` | Canonical name replacements |
| Editorial Pipeline Doc | `docs/EDITORIAL_PIPELINE.md` | Reference document (v1.0) |
| Audit: Arabic Residue | `docs/audits/minimal_correction_design/11_PHASE_ARABIC_RESIDUE_READ_ONLY.md` | Record 12754 investigation |
| Audit: Calibration | `docs/audits/minimal_correction_design/12_PHASE5_ARABIC_RESIDUE_DETECTION_CALIBRATION.md` | Detection calibration |
| Audit: Source Overlap | `docs/audits/minimal_correction_design/13_PHASE6_SOURCE_OVERLAP_REPAIR_TRIGGER_DESIGN.md` | Repair trigger design |
| Tests: Language Repair | `tests/test_language_repair.py` | Two-attempt behavior |
| Tests: Arabic Residue | `tests/test_arabic_residue.py` | Detector unit tests |
| Tests: Phase 20 Gate | `tests/test_phase20_repair_gate.py` | Gate tests |
| Tests: Pipeline | `tests/test_pipeline.py` | Status assertions |
| Tests: Flag Alert | `tests/test_flag_alert.py` | Admin alert tests |

## Git References

| Reference | Value |
|-----------|-------|
| Phase 20-A merge commit | `e96a9cc5dfe5ab8482315a697a86257bc90fd761` |
| Phase 20-A2 commit | `d35854d` |
| Phase 20-A2.1 commit | `075df1b` |
| Prompt version sync commit | `4a708e8` |
| Repair metadata fix commit | `b3cc34e` |
| Phase 20-A repair gate commit | `b325be9` |
| Phase 20-A field validation fix | `3f25694` |
| Initial Arabic repair commit | `3f00cf8` |
| Editorial pipeline commit | `075ec41` |
| Arabic gate + terminology commit | `d54046a` |
| Production run ID | `47685687806` |
| Production SHA | `e96a9cc` |
| Phase 20 Production audit (window) | 2026-12-07 01:00–07:00 Tehran (`47704313700` … `47736065005`) |
| Phase 20 audit report | `PHASE_20_PRODUCTION_AUDIT_2026-12-07.md` (repo root, untracked) |

## Evidence Classification Policy

- **VERIFIED**: Code inspection + test pass + (where applicable) Production log confirmation.
- **PARTIALLY VERIFIED**: Code logic confirmed + CI test pass, but Production path not triggered OR real data unavailable.
- **UNKNOWN**: Insufficient evidence; full data unavailable; Production path not triggered.

No finding in this knowledge base should be presented at a higher classification than its evidence supports. Contradictory findings are preserved, not silently reconciled.

## Pipeline Detector Exception — DB-Backed Verification

**Date:** 2026-12-16 · **Scope:** `tests/test_pipeline_detector_exception_pg.py`

- Both DB-backed tests passed against temporary isolated PostgreSQL 16.2 (`newsbot_test`, `127.0.0.1:5432`).
- Test A: detector exception propagated, uncommitted changes rolled back on Session close, current Article stayed `collected`, and no publication occurred.
- Test B: explicit rollback completed, `JobLog` recorded as `failed`, current Article stayed `collected`, and no publication occurred.
- Tagged test data was cleaned; temporary PostgreSQL was stopped and removed.
- Result applies only to these two tested paths, not the full Pipeline.
- Risk: `CLOSED — TESTED PATHS`.

## Open Decisions

Five decisions require human approval before implementation. They are documented in [09-open-issues.md](09-open-issues.md):

1. **OD-1**: Promote `source_overlap` to repair trigger (Phase 6 design)
2. **OD-2**: Change `arabic_residue_mode` default from `"log"` to `"warn"` or `"block"`
3. **OD-3**: Resolve model chain discrepancy (config defaults vs. deployment config)
4. **OD-4**: Correct 12754 ROOT_CAUSE_MATRIX label
5. **OD-5**: Add 3–5 test cases for source-overlap-triggered repair verification

No implementation should proceed on any of these without explicit approval.
