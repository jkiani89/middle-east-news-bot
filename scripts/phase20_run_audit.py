"""Phase 20: read-only audit that ties each `cron.yml` run to what it wrote.

The question this answers: which code version produced the articles in Production,
and did the F4/F5 change alter the outcome mix.

How each run is identified:

* GitHub Actions API gives the run id, trigger event, branch, checked-out SHA, start
  time and end time. The SHA is the version the job really ran, so it is evidence.
* An article belongs to a run when its analysis time falls inside that run's real
  interval: ``run_started_at`` to the run's completion. ``last_attempt_at`` is the
  moment the attempt started (``app/processors/pipeline.py:865-866``); ``collected_at``
  is only when the article entered the queue, which can be hours earlier, so it is a
  fallback for rows that were never attempted.
* No row is pushed into a run to make a total look complete. When a timestamp falls
  inside two runs, the row is reported as ``ambiguous`` and left out of every run's
  definite count. When it falls only inside a run that is still going, it is reported
  as ``in_progress``. When it falls inside no run, it is reported as ``unattributed``.

Metric definitions (each rate names its own denominator):

* ``analysis_attempted`` - rows with ``attempt_count >= 1``: an attempt was started.
* ``analysis_payload_created`` - rows with ``ai_payload IS NOT NULL``: an attempt
  produced a stored result. It is the same number as the legacy ``analysed`` column.
* ``analysis_without_payload`` - attempted but no stored result (for example ``failed``).
* ``summarized`` / ``rejected`` / ``failed`` / ``parked`` - the stored ``status``.
* ``with_persian_summary`` - the row holds a non-empty ``summary_fa``, whatever the status.
* ``summary_rate`` - ``summarized / analysis_attempted``.
* ``summary_rate_payload`` - ``summarized / analysis_payload_created``.

The ``legacy_*`` columns keep the old sequential window (each run ends where the next
one starts) so earlier reports stay comparable. They are not the reported truth.

Safety:

* The database session runs with ``default_transaction_read_only=on`` from the first
  moment and inside ``BEGIN TRANSACTION READ ONLY ... ROLLBACK``. Every statement is a
  SELECT.
* The DSN and the token stay in memory. Neither is printed, logged or written.

Usage:

    P4_BASELINE_DSN='postgresql://...' py -3 scripts/phase20_run_audit.py

Output: ``run_audit_<UTC stamp>.csv`` and ``.md`` in the system temp folder (override
with ``--out-dir`` or ``P4_BASELINE_OUT``).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg

REPO = "jkiani89/middle-east-news-bot"
WORKFLOW = "cron.yml"
API = "https://api.github.com"
P4_MERGE = "49c8de041776d6711bcb1c130320710e1e03130d"
P1P2_MERGE = "c440a84"
DEFAULT_WINDOW_DAYS = 8
MAX_RUN_PAGES = 50

# Stored statuses that mean "parked": kept, but never published.
PARKED_STATUSES = ("arabic_residue_blocked", "latin_leakage_blocked", "flagged_for_review")

COUNT_KEYS = (
    "rows_in_window",
    "analysis_attempted",
    "analysis_payload_created",
    "analysis_without_payload",
    "summarized",
    "rejected",
    "failed",
    "parked",
    "residue_blocked",
    "latin_leakage_blocked",
    "flagged",
    "expired",
    "collected",
    "rows_with_p4_key",
    "with_persian_summary",
    "rejected_with_summary",
    "rejected_without_summary",
    "rejected_editorial",
    "rejected_irrelevant",
    "text_suppressed",
)

# The columns the previous version wrote, in the same order, before the new ones.
LEGACY_COLUMNS = (
    "run_id",
    "started_utc",
    "trigger",
    "branch",
    "sha",
    "conclusion",
    "attempt",
    "url",
    "analysed",
    "summarized",
    "rejected",
    "residue_blocked",
    "flagged",
    "expired",
    "failed",
    "collected",
    "rows_with_p4_key",
    "with_persian_summary",
    "rejected_editorial",
    "rejected_irrelevant",
    "text_suppressed",
    "class",
    "phase",
)

# Counters that have no meaning until the run is complete.
NULL_WHEN_OPEN = ("analysed", "legacy_analysed", "legacy_summarized", "legacy_rejected") + COUNT_KEYS

NEW_COLUMNS = (
    "ended_utc",
    "state",
    "start_source",
    "phase_reason",
    "rows_in_window",
    "analysis_attempted",
    "analysis_payload_created",
    "analysis_without_payload",
    "parked",
    "latin_leakage_blocked",
    "rejected_with_summary",
    "rejected_without_summary",
    "summary_rate",
    "summary_rate_payload",
    "legacy_analysed",
    "legacy_summarized",
    "legacy_rejected",
)


@dataclass(frozen=True)
class RunWindow:
    """One ``cron.yml`` run and the interval its work can occupy.

    ``state`` is ``completed`` (closed interval), ``in_progress`` (open interval, no
    final count), ``not_started`` (queued, so it owns no time at all) or
    ``unknown_status`` (an unexpected value, also owns no time).
    """

    run_id: int
    started: datetime | None
    ended: datetime | None
    state: str

    @property
    def claims_time(self) -> bool:
        return self.state in ("completed", "in_progress") and self.started is not None

    def covers(self, moment: datetime) -> bool:
        if not self.claims_time:
            return False
        assert self.started is not None
        if moment < self.started:
            return False
        if self.state == "in_progress" or self.ended is None:
            return True
        return moment < self.ended


@dataclass(frozen=True)
class ArticleRow:
    """The few fields the audit needs from one article row."""

    id: int
    at: datetime
    status: str
    attempt_count: int
    has_payload: bool
    has_summary: bool
    suppressed: bool
    has_p4_key: bool
    reason: str


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def fmt(moment: datetime | None) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ") if moment else ""


def github_token() -> str:
    """Read the token git already stores, so it never appears on a command line."""
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token
    result = subprocess.run(
        ["git", "credential", "fill"],
        input="protocol=https\nhost=github.com\n\n",
        capture_output=True,
        text=True,
        check=True,
    )
    for line in result.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    raise SystemExit("No GitHub token: git credential fill returned no password.")


def api_get(url: str, token: str) -> dict:
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "phase20-run-audit",
        },
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_runs(token: str, since: datetime) -> tuple[list[dict], dict]:
    """Fetch every run that could own a row in the audit window.

    Stops on a short page, on an exhausted result set, or once a page reaches back past
    ``since``. If the page ceiling is hit first, ``complete`` stays False so the report
    says out loud that the list is short instead of silently dropping old runs.
    """
    runs: list[dict] = []
    info = {"pages": 0, "complete": False, "total_count": None, "stop_reason": ""}
    for page in range(1, MAX_RUN_PAGES + 1):
        url = (
            f"{API}/repos/{REPO}/actions/workflows/{WORKFLOW}/runs"
            f"?per_page=100&page={page}&created=%3E%3D{since:%Y-%m-%dT%H:%M:%SZ}"
        )
        payload = api_get(url, token)
        info["pages"] = page
        if info["total_count"] is None:
            info["total_count"] = payload.get("total_count")
        batch = payload.get("workflow_runs", [])
        runs.extend(batch)
        older = [
            created
            for created in (parse_time(run.get("created_at")) for run in batch)
            if created is not None and created < since
        ]
        if older:
            info["complete"] = True
            info["stop_reason"] = "reached_runs_older_than_window"
            break
        if len(batch) < 100:
            info["complete"] = True
            info["stop_reason"] = "last_page"
            break
    if not info["complete"]:
        info["stop_reason"] = "page_ceiling_reached"
    # The API reports how many runs match the query. If we received fewer than that,
    # the list is incomplete no matter how the loop ended.
    if info["total_count"] is not None and len(runs) < info["total_count"]:
        info["complete"] = False
        info["stop_reason"] = "total_count_mismatch"
    return runs, info


def build_windows(runs: list[dict]) -> list[RunWindow]:
    """Turn raw API runs into intervals, keeping the start-time source explicit."""
    windows: list[RunWindow] = []
    for run in runs:
        started = parse_time(run.get("run_started_at"))
        start_source = "run_started_at"
        if started is None:
            started = parse_time(run.get("created_at"))
            start_source = "created_at"
        status = run.get("status")
        ended = parse_time(run.get("updated_at")) if status == "completed" else None
        if status == "completed":
            state = "completed" if ended is not None else "unknown_status"
        elif status == "in_progress":
            state = "in_progress"
        elif status == "queued":
            state = "not_started"
        else:
            state = "unknown_status"
        run["_start_source"] = start_source
        windows.append(RunWindow(run_id=run["id"], started=started, ended=ended, state=state))
    windows.sort(key=lambda w: (w.started or datetime.min.replace(tzinfo=UTC), w.run_id))
    return windows


def attribute(moment: datetime, windows: list[RunWindow]) -> tuple[str, tuple[int, ...]]:
    """Decide who owns one timestamp.

    Returns ``(kind, run_ids)`` where kind is ``assigned``, ``ambiguous``,
    ``in_progress`` or ``unattributed``. Only a single closed interval yields an
    assignment; anything else stays visible as its own bucket.
    """
    candidates = [window for window in windows if window.covers(moment)]
    if not candidates:
        return "unattributed", ()
    closed = [window for window in candidates if window.state == "completed"]
    if len(candidates) > 1:
        return "ambiguous", tuple(window.run_id for window in candidates)
    only = candidates[0]
    if closed:
        return "assigned", (only.run_id,)
    return "in_progress", (only.run_id,)


def legacy_owner(moment: datetime, windows: list[RunWindow]) -> int | None:
    """The old rule: the last run that started at or before the row's timestamp."""
    started = [w for w in windows if w.started is not None and w.started <= moment]
    if not started:
        return None
    return max(started, key=lambda w: w.started).run_id


def empty_counts() -> dict[str, int]:
    return dict.fromkeys(COUNT_KEYS, 0)


def count_rows(rows: list[ArticleRow]) -> dict[str, int]:
    """Count one run's rows with every metric defined once, in one place."""
    counts = empty_counts()
    for row in rows:
        counts["rows_in_window"] += 1
        attempted = row.attempt_count >= 1
        if attempted:
            counts["analysis_attempted"] += 1
        if row.has_payload:
            counts["analysis_payload_created"] += 1
        if attempted and not row.has_payload:
            counts["analysis_without_payload"] += 1
        if row.status == "summarized":
            counts["summarized"] += 1
        elif row.status == "rejected":
            counts["rejected"] += 1
            if row.has_summary:
                counts["rejected_with_summary"] += 1
            else:
                counts["rejected_without_summary"] += 1
        elif row.status == "failed":
            counts["failed"] += 1
        elif row.status == "expired":
            counts["expired"] += 1
        elif row.status == "collected":
            counts["collected"] += 1
        if row.status in PARKED_STATUSES:
            counts["parked"] += 1
        if row.status == "arabic_residue_blocked":
            counts["residue_blocked"] += 1
        if row.status == "latin_leakage_blocked":
            counts["latin_leakage_blocked"] += 1
        if row.status == "flagged_for_review":
            counts["flagged"] += 1
        if row.has_p4_key:
            counts["rows_with_p4_key"] += 1
        if row.has_summary:
            counts["with_persian_summary"] += 1
        if row.suppressed:
            counts["text_suppressed"] += 1
        if row.reason == "editorial_exclusion":
            counts["rejected_editorial"] += 1
        if row.reason == "irrelevant_verdict":
            counts["rejected_irrelevant"] += 1
    return counts


def rate(numerator: int, denominator: int) -> float | None:
    if denominator <= 0:
        return None
    return round(100.0 * numerator / denominator, 1)


def p4_class(counts: dict[str, int]) -> str:
    attempted = counts["analysis_attempted"]
    keyed = counts["rows_with_p4_key"]
    if attempted == 0:
        return "no_analysis"
    if keyed == 0:
        return "pre_P4"
    if keyed >= attempted:
        return "with_P4"
    return "mixed"


def git_is_ancestor(sha: str, ref: str, repo_root: Path) -> bool | None:
    """True/False when git can answer, None when the SHA is not in the local repo."""
    known = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    if known.returncode != 0:
        return None
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", ref, sha],
        cwd=repo_root,
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def phase_of(sha: str, repo_root: Path) -> tuple[str, str]:
    """Label the code generation, and say why when it cannot be labelled.

    `c440a84` (PR #32) brought P1 and P2; `49c8de0` (PR #33) brought F4/F5 (P4). A SHA
    that git does not know stays `unknown`: a missing commit must never read as
    "production ran the old code".
    """
    if not sha:
        return "unknown", "no_sha"
    try:
        p4 = git_is_ancestor(sha, P4_MERGE, repo_root)
    except (OSError, subprocess.SubprocessError):
        return "unknown", "git_unavailable"
    if p4 is None:
        return "unknown", "sha_not_in_local_repo"
    if p4:
        return "P1_P2_P4", ""
    p1p2 = git_is_ancestor(sha, P1P2_MERGE, repo_root)
    if p1p2 is None:
        return "unknown", "sha_not_in_local_repo"
    if p1p2:
        return "P1_P2", ""
    return "pre_P1_P2", ""


ARTICLE_SQL = """
SELECT
    id,
    coalesce(last_attempt_at, collected_at)                                 AS at,
    status,
    attempt_count,
    (ai_payload IS NOT NULL)                                                AS has_payload,
    (coalesce(ai_payload ->> 'summary_fa', '') <> '')                        AS has_summary,
    (ai_payload ? 'irrelevant_summary')                                     AS suppressed,
    (ai_payload ? 'final_status')                                           AS has_p4_key,
    coalesce(ai_payload ->> 'final_status_reason', '-')                     AS reason
FROM articles
WHERE coalesce(last_attempt_at, collected_at) >= %s
  AND coalesce(last_attempt_at, collected_at) <  %s
ORDER BY id
"""


def load_rows(dsn: str, start: datetime, end: datetime) -> list[ArticleRow]:
    """Read article rows in one read-only transaction."""
    # `options` sets the session default before the first transaction opens. A plain
    # `SET default_transaction_read_only` would only affect later transactions and the
    # guard below would read the old value.
    with psycopg.connect(
        dsn,
        connect_timeout=30,
        options="-c default_transaction_read_only=on -c statement_timeout=300000",
    ) as conn:
        read_only = conn.execute("SHOW transaction_read_only").fetchone()[0]
        if read_only != "on":
            raise SystemExit(f"Refusing to run: transaction_read_only={read_only}")
        conn.execute("BEGIN TRANSACTION READ ONLY")
        try:
            with conn.cursor() as cur:
                cur.execute(ARTICLE_SQL, (start, end))
                return [
                    ArticleRow(
                        id=record[0],
                        at=record[1],
                        status=record[2],
                        attempt_count=record[3] or 0,
                        has_payload=bool(record[4]),
                        has_summary=bool(record[5]),
                        suppressed=bool(record[6]),
                        has_p4_key=bool(record[7]),
                        reason=record[8],
                    )
                    for record in cur.fetchall()
                ]
        finally:
            conn.execute("ROLLBACK")


def ambiguous_records(rows: list[ArticleRow], windows: list[RunWindow]) -> list[dict]:
    """One traceable record per row that falls inside two run intervals.

    The row is never added to a run's definite count; it is listed here so the
    ambiguity stays visible instead of being absorbed into a total.
    """
    records: list[dict] = []
    for row in rows:
        kind, owners = attribute(row.at, windows)
        if kind != "ambiguous":
            continue
        records.append(
            {
                "article_id": row.id,
                "attribution_timestamp": fmt(row.at),
                "attribution": "ambiguous",
                "candidate_run_ids": ";".join(str(owner) for owner in owners),
            }
        )
    return records


def audit(
    runs: list[dict], windows: list[RunWindow], rows: list[ArticleRow], now: datetime
) -> tuple[list[dict], dict, list[dict]]:
    """Attribute every row once, then build one record per run plus the buckets."""
    per_run: dict[int, list[ArticleRow]] = {window.run_id: [] for window in windows}
    buckets: dict[str, list[ArticleRow]] = {"ambiguous": [], "in_progress": [], "unattributed": []}
    bucket_owners: dict[str, Counter] = {"ambiguous": Counter(), "in_progress": Counter()}

    for row in rows:
        kind, owners = attribute(row.at, windows)
        if kind == "assigned":
            per_run[owners[0]].append(row)
        else:
            buckets[kind].append(row)
            if kind in bucket_owners:
                bucket_owners[kind][",".join(str(owner) for owner in owners)] += 1

    legacy: dict[int, list[ArticleRow]] = {window.run_id: [] for window in windows}
    for row in rows:
        if row.at >= now:
            continue
        owner = legacy_owner(row.at, windows)
        if owner is not None:
            legacy[owner].append(row)

    run_by_id = {run["id"]: run for run in runs}
    records: list[dict] = []
    for window in windows:
        run = run_by_id.get(window.run_id, {})
        counts = count_rows(per_run.get(window.run_id, []))
        legacy_counts = count_rows(legacy.get(window.run_id, []))
        phase, phase_reason = phase_of(run.get("head_sha") or "", REPO_ROOT)
        record: dict[str, object] = {
            "run_id": window.run_id,
            "started_utc": fmt(window.started),
            "trigger": run.get("event", "?"),
            "branch": run.get("head_branch") or "-",
            "sha": (run.get("head_sha") or "")[:8],
            "conclusion": run.get("conclusion") or run.get("status") or "?",
            "attempt": run.get("run_attempt", 1),
            "url": run.get("html_url", ""),
            "analysed": counts["analysis_payload_created"],
            "summarized": counts["summarized"],
            "rejected": counts["rejected"],
            "residue_blocked": counts["residue_blocked"],
            "latin_leakage_blocked": counts["latin_leakage_blocked"],
            "flagged": counts["flagged"],
            "expired": counts["expired"],
            "failed": counts["failed"],
            "collected": counts["collected"],
            "rows_with_p4_key": counts["rows_with_p4_key"],
            "with_persian_summary": counts["with_persian_summary"],
            "rejected_editorial": counts["rejected_editorial"],
            "rejected_irrelevant": counts["rejected_irrelevant"],
            "text_suppressed": counts["text_suppressed"],
            "class": p4_class(counts),
            "phase": phase,
            "ended_utc": fmt(window.ended),
            "state": window.state,
            "start_source": run.get("_start_source", ""),
            "phase_reason": phase_reason,
            "rows_in_window": counts["rows_in_window"],
            "analysis_attempted": counts["analysis_attempted"],
            "analysis_payload_created": counts["analysis_payload_created"],
            "analysis_without_payload": counts["analysis_without_payload"],
            "parked": counts["parked"],
            "rejected_with_summary": counts["rejected_with_summary"],
            "rejected_without_summary": counts["rejected_without_summary"],
            "summary_rate": (
                None
                if window.state != "completed"
                else rate(counts["summarized"], counts["analysis_attempted"])
            ),
            "summary_rate_payload": (
                None
                if window.state != "completed"
                else rate(counts["summarized"], counts["analysis_payload_created"])
            ),
            "legacy_analysed": legacy_counts["analysis_payload_created"],
            "legacy_summarized": legacy_counts["summarized"],
            "legacy_rejected": legacy_counts["rejected"],
        }
        if window.state != "completed":
            # An open or not-started run has no final count. Every counter becomes empty
            # rather than a number that would look like a result.
            for key in NULL_WHEN_OPEN:
                record[key] = None
        records.append(record)

    summary = {
        "ambiguous_rows": len(buckets["ambiguous"]),
        "in_progress_rows": len(buckets["in_progress"]),
        "unattributed_rows": len(buckets["unattributed"]),
        "ambiguous_owner_mix": bucket_owners["ambiguous"].most_common(5),
        "in_progress_owner_mix": bucket_owners["in_progress"].most_common(5),
    }
    return records, summary, ambiguous_records(rows, windows)


def totals(records: list[dict], field: str) -> dict[str, dict[str, int]]:
    """Sum the count columns per class or per phase, ignoring open runs."""
    groups: dict[str, Counter[str]] = {}
    sums = (
        "summarized",
        "rejected",
        "residue_blocked",
        "latin_leakage_blocked",
        "flagged",
        "with_persian_summary",
    )
    for record in records:
        if record["state"] != "completed":
            continue
        group = groups.setdefault(str(record[field]), Counter())
        if record["analysis_attempted"] is None:
            continue
        group["runs"] += 1
        for key in sums:
            group[key] += record.get(key, 0) or 0
        group["analysis_attempted"] += record["analysis_attempted"] or 0
        group["analysis_payload_created"] += record["analysis_payload_created"] or 0
    return {name: dict(counter) for name, counter in groups.items()}


REPO_ROOT = Path(__file__).resolve().parent.parent


def render_markdown(records: list[dict], summary: dict, meta: dict) -> list[str]:
    lines = [
        "# Phase 20 run audit (read only)",
        "",
        f"- Source: `{REPO}`, workflow `{WORKFLOW}`",
        f"- Generated: {meta['generated_utc']}",
        f"- Window: {meta['window_start_utc']} to {meta['window_end_utc']}",
        f"- Runs fetched: {meta['runs_fetched']} of {meta.get('total_count', '?')} "
        f"(GitHub total_count) in {meta['pages']} page(s); "
        f"list complete: {meta['complete']} ({meta['stop_reason']})",
        f"- Article rows read: {meta['rows_read']}",
        "",
        "## Metric definitions",
        "",
        "| metric | definition |",
        "|---|---|",
        "| rows_in_window | every article row whose analysis time is inside the run interval |",
        "| analysis_attempted | rows with `attempt_count >= 1` (an attempt was started) |",
        "| analysis_payload_created | rows with a stored `ai_payload` (same number as `analysed`) |",
        "| analysis_without_payload | attempted but no stored result |",
        "| summarized / rejected / failed | the stored `status` of the row |",
        "| parked | `status` is `arabic_residue_blocked`, `latin_leakage_blocked` or `flagged_for_review` |",
        "| with_persian_summary | non-empty `summary_fa`, independent of status |",
        "| summary_rate | `summarized / analysis_attempted` |",
        "| summary_rate_payload | `summarized / analysis_payload_created` |",
        "| legacy_* | the old sequential window, kept only for comparison |",
        "",
        "## Audit limitations",
        "",
        "- `updated_at` is an approximate run end time, not the exact moment processing finished.",
        "- `attempt_count` counts attempts that were started, not successful ones.",
        "- `last_attempt_at` records only the latest attempt; the full attempt history is not available.",
        "- Retry attribution uses the latest attempt time, so a retried article moves to the run where it was last attempted.",
        "",
        "## Transition run",
        "",
    ]
    mixed = [record for record in records if record.get("class") == "mixed"]
    if mixed:
        for record in mixed:
            lines.append(
                f"- Run {record['run_id']} (started {record['started_utc']}) is mixed: "
                f"{record['analysis_attempted']} attempted, {record['analysis_payload_created']} with payload, "
                f"{record['analysis_without_payload']} without payload. This is mixed payload coverage, not a hard failure."
            )
    else:
        lines.append("- none")
    lines += [
        "",
        "## Per run",
        "",
        "| started (UTC) | ended (UTC) | trigger | sha | phase | state | attempted | payload | summarised | rejected | parked | failed | summary_rate | summary_rate_payload |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for record in records:
        lines.append(
            f"| {record['started_utc']} | {record['ended_utc']} | {record['trigger']} | "
            f"{record['sha']} | {record['phase']} | {record['state']} | "
            f"{record['analysis_attempted']} | {record['analysis_payload_created']} | "
            f"{record['summarized']} | {record['rejected']} | {record['parked']} | "
            f"{record['failed']} | {record['summary_rate']} | {record['summary_rate_payload']} |"
        )

    lines += [
        "",
        "## Rows that are not assigned to a single run",
        "",
        "| bucket | rows | note |",
        "|---|---|---|",
        f"| ambiguous (inside two runs) | {summary.get('ambiguous_rows', 0)} | kept out of every run count |",
        f"| in_progress (run still going) | {summary.get('in_progress_rows', 0)} | no final count for that run |",
        f"| unattributed (no run interval) | {summary.get('unattributed_rows', 0)} | time outside every run |",
        "",
    ]
    if summary.get("ambiguous_owner_mix"):
        pairs = ", ".join(f"{owners}: {count}" for owners, count in summary["ambiguous_owner_mix"])
        lines.append(f"- ambiguous candidate pairs: {pairs}")
    if summary.get("in_progress_owner_mix"):
        pairs = ", ".join(
            f"{owners}: {count}" for owners, count in summary["in_progress_owner_mix"]
        )
        lines.append(f"- in_progress runs holding rows: {pairs}")
    lines.append("")

    for field, title in (("class", "P4 payload keys"), ("phase", "Code generation")):
        groups = totals(records, field)
        if not groups:
            continue
        lines += ["", f"## Totals by {title}", ""]
        lines.append(
            "| group | runs | attempted | payload | summarised | rejected | parked | preserved summaries |"
        )
        lines.append("|---|---|---|---|---|---|---|---|")
        for name in sorted(groups):
            group = groups[name]
            lines.append(
                f"| {name} | {group.get('runs', 0)} | {group.get('analysis_attempted', 0)} | "
                f"{group.get('analysis_payload_created', 0)} | {group.get('summarized', 0)} | "
                f"{group.get('rejected', 0)} | {group.get('residue_blocked', 0)}"
                f"+{group.get('flagged', 0)} | {group.get('with_persian_summary', 0)} |"
            )
    return lines


def default_out_dir() -> Path:
    return Path(
        os.environ.get("P4_BASELINE_OUT") or (Path(tempfile.gettempdir()) / "p4_baseline")
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only audit of cron.yml runs")
    parser.add_argument("--days", type=int, default=DEFAULT_WINDOW_DAYS)
    parser.add_argument("--out-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    dsn = os.environ.get("P4_BASELINE_DSN", "")
    if not dsn:
        print("ERROR: P4_BASELINE_DSN is not set.", file=sys.stderr)
        return 2

    now = datetime.now(UTC)
    since = now - timedelta(days=args.days)
    runs, fetch_info = fetch_runs(github_token(), since)
    if not runs:
        print("No cron.yml runs found in the window.", file=sys.stderr)
        return 1

    windows = build_windows(runs)
    rows = load_rows(dsn, since, now)
    records, summary, ambiguous = audit(runs, windows, rows, now)

    out_dir = args.out_dir or default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    csv_path = out_dir / f"run_audit_{stamp}.csv"
    md_path = out_dir / f"run_audit_{stamp}.md"
    ambiguous_path = out_dir / f"run_audit_{stamp}_ambiguous.csv"

    columns = list(LEGACY_COLUMNS) + list(NEW_COLUMNS)
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)

    ambiguous_columns = ["article_id", "attribution_timestamp", "attribution", "candidate_run_ids"]
    with ambiguous_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=ambiguous_columns)
        writer.writeheader()
        writer.writerows(ambiguous)

    meta = {
        "generated_utc": fmt(now),
        "window_start_utc": fmt(since),
        "window_end_utc": fmt(now),
        "runs_fetched": len(runs),
        "total_count": fetch_info.get("total_count"),
        "pages": fetch_info["pages"],
        "complete": fetch_info["complete"],
        "stop_reason": fetch_info["stop_reason"],
        "rows_read": len(rows),
    }
    lines = render_markdown(records, summary, meta)
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print("\n".join(lines[-24:]))
    print()
    print(f"Wrote {md_path}")
    print(f"Wrote {csv_path}")
    print(f"Wrote {ambiguous_path}")
    print(
        f"runs={len(runs)} complete={fetch_info['complete']} rows={len(rows)} "
        f"ambiguous={summary['ambiguous_rows']} in_progress={summary['in_progress_rows']} "
        f"unattributed={summary['unattributed_rows']} ambiguous_csv={len(ambiguous)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
