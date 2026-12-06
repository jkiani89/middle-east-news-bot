# Arabic-to-Persian Translation Knowledge Base

**Version:** 1.0 · **Date:** 2026-12-06 · **Scope:** `middle-east-news-bot` Arabic→Persian translation quality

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

## Evidence Classification Policy

- **VERIFIED**: Code inspection + test pass + (where applicable) Production log confirmation.
- **PARTIALLY VERIFIED**: Code logic confirmed + CI test pass, but Production path not triggered OR real data unavailable.
- **UNKNOWN**: Insufficient evidence; full data unavailable; Production path not triggered.

No finding in this knowledge base should be presented at a higher classification than its evidence supports. Contradictory findings are preserved, not silently reconciled.

## Open Decisions

Five decisions require human approval before implementation. They are documented in [09-open-issues.md](09-open-issues.md):

1. **OD-1**: Promote `source_overlap` to repair trigger (Phase 6 design)
2. **OD-2**: Change `arabic_residue_mode` default from `"log"` to `"warn"` or `"block"`
3. **OD-3**: Resolve model chain discrepancy (config defaults vs. deployment config)
4. **OD-4**: Correct 12754 ROOT_CAUSE_MATRIX label
5. **OD-5**: Add 3–5 test cases for source-overlap-triggered repair verification

No implementation should proceed on any of these without explicit approval.
