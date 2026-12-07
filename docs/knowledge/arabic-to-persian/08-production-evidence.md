# 08 — Production Evidence

> **⚠️ Superseded in part on 2026-12-07.** This document describes run `47685687806`, the first run on `e96a9cc`, in which no article was blocked. A later Production window (2026-12-07 01:00–07:00 Tehran, runs `47704313700`–`47736065005`) triggered the blocking gate 9 times and the second repair attempt 9 times. The "NOT TRIGGERED" rows below are therefore historical, not current status. See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md).

## 1. Production Run #47685687806

### 1.1 Run Summary

| Metric | Value |
|--------|-------|
| Run ID | `47685687806` |
| Status | SUCCESS |
| SHA deployed | `e96a9cc` |
| Date | 2026-12-06 |
| Duration | ~8.5 minutes |
| Articles processed | 35 |
| Articles blocked | 0 |
| Critical errors | 0 |

### 1.2 What Was Verified (VERIFIED)

| Capability | Evidence | Classification |
|------------|----------|----------------|
| New code running in Production | SHA `e96a9cc` deployed and executed | VERIFIED |
| Language repair attempt 1 fired | Log shows repair calls made | VERIFIED |
| Repair attempt 1 succeeded | 0 blocked articles (all repairs resolved blocking) | VERIFIED |
| Gemini fallback chain works | 429 → fallback to gemini-3.1-flash-lite succeeded | VERIFIED |
| No critical errors | 0 errors reported | VERIFIED |
| Pipeline completed | 35 articles processed in ~8.5 min | VERIFIED |

### 1.3 What Was NOT Verified (NOT TRIGGERED / PARTIALLY VERIFIED)

| Capability | Status | Reason |
|------------|--------|--------|
| Attempt 2 execution | NOT TRIGGERED | 0 blocked articles (attempt 2 only fires if attempt 1 fails) |
| Blocking gate (`arabic_residue_blocked`) | NOT TRIGGERED | 0 blocked articles (gate only fires when blocking persists after repair) |
| Admin alert for arabic_residue | NOT TRIGGERED | No blocked articles to alert about |
| Telegraph exclusion (COUNT_ONLY_STATUSES) | NOT TRIGGERED | No blocked articles in this run |
| Daily report exclusion | NOT TRIGGERED | No blocked articles in this run |
| Source overlap → repair trigger | IMPLEMENTED (since commit `075ec41`) | Triggers repair when overlap tokens/phrases exist; effectiveness in Production not yet measured |

### 1.4 Distinction: CI vs. Production

| Evidence Type | What It Proves | Limitation |
|---------------|----------------|------------|
| CI tests (pytest) | Code logic is correct for tested scenarios | Tests use mock providers, not real Gemini |
| Production run | Code executes in real environment with real models | Single run, 35 articles, no blocking path triggered |
| Production attempt 2 | NOT YET VERIFIED | Requires a real article where attempt 1 fails to resolve blocking |
| Production blocking gate | NOT YET VERIFIED | Requires a real article where blocking persists after both attempts |

**Rule:** CI success ≠ Production verification. They test different code paths.

### 1.5 Gemini 429 Observation

- One 429 error occurred during the run.
- Fallback to gemini-3.1-flash-lite succeeded (chain works).
- **Monitoring needed:** Track frequency of 429s and fallback dependency over multiple runs.

**Classification:** VERIFIED (single observation, not yet a pattern)

## 2. Model Chain in Production

### 2.1 Observed Behavior

Production log showed: "Gemini 429 → fallback to gemini-3.1-flash-lite succeeded."

This confirms the Production deployment uses:
- Primary: `gemini-3.5-flash-lite` (from cron.yml default)
- Fallback: `gemini-3.1-flash-lite` (from cron.yml default)
- Tertiary: `gemini-3.8-flash` (from cron.yml default)

### 2.2 Discrepancy with Code Defaults

Code defaults in `app/config.py` are:
- Primary: `gemini-3.8-flash`
- Fallback: `gemini-3.5-flash-lite`
- Tertiary: `gemini-3.8-flash`

These differ from Production. The code correctly reads from environment variables (cron.yml sets them). The defaults are fallback values used when env vars are not set (e.g., local development).

**Classification:** VERIFIED (Production log + config inspection)

**Open Decision:** OD-3 (resolve model chain discrepancy documentation)

## 3. Pre-Production Evidence

### 3.1 PR #30 (Phase 20-A Merge)

| Metric | Value |
|--------|-------|
| PR | #30 |
| Files changed | 12 |
| Lines added | +476 |
| Lines removed | -245 |
| Commits | 4 |
| CI checks | 5/5 passed (Docs, Ruff×2, Pytest×2) |
| Merge commit | `e96a9cc` |

### 3.2 Pre-Existing Test Failures

37 pre-existing test failures (environment/PostgreSQL related) — not caused by Phase 20 changes. These are environment-dependent and not relevant to the Arabic-to-Persian quality work.

## 4. What Production Evidence Does NOT Prove

> **⚠️ Corrected 2026-12-07:** items 1–4 below are now answered by the later window. Item 1: attempt 2 **does not work** — it fails at provider creation 9/9 (`provider_creation_failed`). Items 2–4: the gate, the admin alert and the Telegraph/daily-report exclusion all fired and behaved as designed. Item 5 remains unmeasured (`repair_triggered_by` was `"blocking"` for all 9; no source-overlap-triggered case occurred). See [10-phase20-production-audit-2026-12-07.md](10-phase20-production-audit-2026-12-07.md) §3–§6.

1. **Attempt 2 works in Production** — requires a real article where attempt 1 fails.
2. **Blocking gate works in Production** — requires a real article where blocking persists.
3. **Admin alert works in Production** — requires a blocked article.
4. **Telegraph exclusion works in Production** — requires a blocked article.
5. **Source overlap trigger effectiveness in Production** — trigger is implemented (since commit `075ec41`), but no Production run has specifically measured whether source-overlap-triggered repairs reduce residual overlap.
6. **Long-term quality improvement** — requires multiple runs over time.
7. **Gemini 429 frequency** — single observation, not a pattern.

## 5. Monitoring Recommendations

### 5.1 Metrics to Track (Over Next 3 Runs)

| Metric | How to Measure | Target |
|--------|----------------|--------|
| Articles processed | Pipeline log | ~35 per run |
| Repair attempt 1 count | `ai_payload["language_repair"]["attempts"]` | Measure |
| Repair attempt 2 count | Same (attempts >= 2) | Measure (expect 0 initially) |
| Blocked articles | `status = "arabic_residue_blocked"` | Measure (expect 0 initially) |
| Gemini 429 frequency | Gemini usage log | Track trend |
| Fallback dependency | `models_used` containing fallback | Track trend |
| Arabic residue level distribution | `ai_payload["arabic_residue"]["level"]` | Track trend |
| Source overlap frequency | `ai_payload["arabic_residue"]["signals"]["source_overlap_tokens"]` | Track trend |

### 5.2 SQL Queries for Monitoring

```sql
-- Blocked articles in last 7 days
SELECT count(*) FROM articles
WHERE status = 'arabic_residue_blocked'
  AND collected_at >= now() - interval '7 days';

-- Repair attempt distribution
SELECT
  ai_payload->'language_repair'->>'attempts' AS attempts,
  count(*) AS articles
FROM articles
WHERE collected_at >= now() - interval '7 days'
  AND ai_payload->'language_repair' IS NOT NULL
GROUP BY 1;

-- Gemini 429 frequency
SELECT model_name, count(*) AS calls, count(*) FILTER (WHERE status='error') AS errors
FROM gemini_usage
WHERE created_at >= now() - interval '7 days'
GROUP BY model_name;

-- Arabic residue level distribution
SELECT
  ai_payload->'arabic_residue'->>'level' AS level,
  count(*) AS articles
FROM articles
WHERE collected_at >= now() - interval '7 days'
GROUP BY 1;
```