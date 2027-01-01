"""Queue-drain completion predicate for the Middle East News Bot.

This module turns the documented completion rule into a concrete, testable
function.  It is intentionally pure: it takes already-collected counts and
returns a structured result.  It performs no database writes and no external
calls, so it can be unit-tested without PostgreSQL or network access.

A reporting window is considered *complete* only when every eligible item has
been processed and is either included in the report or explicitly accounted
for as terminal/rejected/parked.  Queue emptiness alone is not sufficient,
because work can still be in-flight, waiting for retry, not yet enqueued, or
parked in a recoverable state.

Note: this module proves queue state only.  Report membership is not
verified here; report_inclusion_verified stays False by default.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.database.models import Article, BulletinSlot


@dataclass(frozen=True)
class QueueDrainInputs:
    """Inputs to the completion predicate.

    All counts refer to the applicable reporting window unless stated.
    """

    pending_collected: int = 0
    """Collected articles still within the freshness window (eligible, unprocessed)."""

    pending_failed_retryable: int = 0
    """Failed articles with attempts left and inside the retry window."""

    in_flight_live: int = 0
    """In-flight slot/article claims still within their timeout (run may still finish)."""

    in_flight_stale: int = 0
    """In-flight claims past their timeout (abandoned; must be reconciled)."""

    parked_recoverable: int = 0
    """Parked items that can still be recovered (expired, flagged title-only, etc.)."""

    parked_terminal: int = 0
    """Permanently rejected/invalid/excluded items (accounted, not a blocker)."""

    eligible_total: int = 0
    """Total articles eligible for this reporting window."""

    report_included: int = 0
    """Eligible articles actually included in the generated report."""

    report_inclusion_verified: bool = False
    """Whether report_included was actually measured against a report snapshot.

    A zero that was never verified (unknown membership) must not be treated as a
    verified zero.
    """

    resolved_count: int = 0
    """Eligible articles that have left blocking queue states (pending/retryable/in-flight).

    This is derived from queue state, not from report membership. It must not be
    presented as proof that the items are in the report.
    """

    oldest_pending_age_hours: float | None = None
    """Age in hours of the oldest pending item (for reporting)."""


@dataclass
class QueueDrainResult:
    """Result of evaluating the completion predicate."""

    complete: bool
    reasons: list[str] = field(default_factory=list)
    eligible_omitted: int = 0
    oldest_pending_age_hours: float | None = None
    counts: dict[str, int] = field(default_factory=dict)


def evaluate_queue_drain(inputs: QueueDrainInputs) -> QueueDrainResult:
    """Evaluate whether a reporting window is fully drained.

    Returns a result with ``complete=True`` only when:
    - no eligible collected articles remain,
    - no retryable failed articles remain,
    - no stale in-flight claims remain,
    - no in-flight work is still live,
    - no eligible item was omitted from the report.
    Parked recoverable items are reported but do not by themselves block
    completion; they must be visible in the counts.
    """
    reasons: list[str] = []

    if inputs.pending_collected > 0:
        reasons.append(f"pending_collected={inputs.pending_collected}")
    if inputs.pending_failed_retryable > 0:
        reasons.append(f"pending_failed_retryable={inputs.pending_failed_retryable}")
    if inputs.in_flight_live > 0:
        reasons.append(f"in_flight_live={inputs.in_flight_live}")
    if inputs.in_flight_stale > 0:
        reasons.append(f"in_flight_stale={inputs.in_flight_stale}")

    # Report inclusion is informational only and does not block completion
    # unless it has been explicitly verified.
    if inputs.report_inclusion_verified:
        eligible_omitted = inputs.eligible_total - inputs.report_included
        if eligible_omitted < 0:
            eligible_omitted = 0
        if eligible_omitted > 0:
            reasons.append(f"eligible_omitted={eligible_omitted}")
    else:
        eligible_omitted = 0

    complete = len(reasons) == 0

    counts = {
        "pending_collected": inputs.pending_collected,
        "pending_failed_retryable": inputs.pending_failed_retryable,
        "in_flight_live": inputs.in_flight_live,
        "in_flight_stale": inputs.in_flight_stale,
        "parked_recoverable": inputs.parked_recoverable,
        "parked_terminal": inputs.parked_terminal,
        "eligible_total": inputs.eligible_total,
        "report_included": inputs.report_included,
        "report_inclusion_verified": int(bool(inputs.report_inclusion_verified)),
        "resolved_count": inputs.resolved_count,
    }

    return QueueDrainResult(
        complete=complete,
        reasons=reasons,
        eligible_omitted=eligible_omitted,
        oldest_pending_age_hours=inputs.oldest_pending_age_hours,
        counts=counts,
    )


def missed_run_impact(
    missed_runs: int,
    articles_per_run: int = 35,
    freshness_hours: int = 24,
) -> dict[str, Any]:
    """Quantify the effect of one or more missed hourly Worker runs.

    Returns a small dict describing delayed article count and the risk that
    articles expire before processing.
    """
    delayed = missed_runs * articles_per_run
    # Each missed run delays articles by ~60 minutes; if the delay pushes them
    # past the freshness cutoff they are parked as 'expired'.
    hours_delayed = missed_runs * 1.0
    expires_risk = hours_delayed >= freshness_hours
    return {
        "missed_runs": missed_runs,
        "articles_delayed": delayed,
        "hours_delayed": hours_delayed,
        "expiry_risk": expires_risk,
    }


SLOT_IN_FLIGHT_TIMEOUT_MINUTES = 15


async def collect_queue_drain_inputs(
    session: AsyncSession,
    window_start: datetime,
    window_end: datetime,
    report_date=None,
    slot_hour: int | None = None,
) -> QueueDrainInputs:
    """Collect queue-drain counts from the database for one report window.

    Fail-closed: any exception is propagated to the caller, which must treat the
    window as not drained.
    """
    # Eligibility uses collected_at (matches report_window membership).

    pending_collected = await session.scalar(
        select(func.count(Article.id)).where(
            Article.status == "collected",
            Article.collected_at >= window_start,
            Article.collected_at < window_end,
        )
    ) or 0

    retry_cutoff = datetime.now(UTC) - timedelta(
        hours=settings.failed_retry_window_hours
    )
    pending_failed_retryable = await session.scalar(
        select(func.count(Article.id)).where(
            Article.status == "failed",
            Article.attempt_count < settings.ai_max_attempts,
            Article.collected_at >= retry_cutoff,
            Article.collected_at >= window_start,
            Article.collected_at < window_end,
        )
    ) or 0

    parked_recoverable = await session.scalar(
        select(func.count(Article.id)).where(
            Article.status.in_(["expired", "flagged_for_review"]),
            Article.collected_at >= window_start,
            Article.collected_at < window_end,
        )
    ) or 0

    parked_terminal = await session.scalar(
        select(func.count(Article.id)).where(
            Article.status.in_(
                ["rejected", "arabic_residue_blocked", "latin_leakage_blocked"]
            ),
            Article.collected_at >= window_start,
            Article.collected_at < window_end,
        )
    ) or 0

    eligible_total = await session.scalar(
        select(func.count(Article.id)).where(
            Article.collected_at >= window_start,
            Article.collected_at < window_end,
        )
    ) or 0

    in_flight_live = 0
    in_flight_stale = 0
    if report_date is not None and slot_hour is not None:
        now = datetime.now(UTC)
        cutoff = now - timedelta(minutes=SLOT_IN_FLIGHT_TIMEOUT_MINUTES)
        rows = (
            await session.execute(
                select(BulletinSlot.claimed_at).where(
                    BulletinSlot.report_date == report_date,
                    BulletinSlot.slot_hour == slot_hour,
                    BulletinSlot.status == "in_flight",
                )
            )
        ).scalars().all()
        for claimed_at in rows:
            if claimed_at is None or claimed_at <= cutoff:
                in_flight_stale += 1
            else:
                in_flight_live += 1

    # resolved_count: items that have left blocking queue states.
    resolved_count = int(eligible_total) - int(pending_collected) - int(
        pending_failed_retryable
    ) - int(in_flight_live) - int(in_flight_stale)
    if resolved_count < 0:
        resolved_count = 0

    return QueueDrainInputs(
        pending_collected=int(pending_collected),
        pending_failed_retryable=int(pending_failed_retryable),
        in_flight_live=in_flight_live,
        in_flight_stale=in_flight_stale,
        parked_recoverable=int(parked_recoverable),
        parked_terminal=int(parked_terminal),
        eligible_total=int(eligible_total),
        report_included=0,
        resolved_count=resolved_count,
    )


async def evaluate_queue_drain_for_session(
    session: AsyncSession,
    window_start: datetime,
    window_end: datetime,
    report_date=None,
    slot_hour: int | None = None,
) -> tuple[bool, QueueDrainInputs | None, str]:
    """Evaluate queue drain for a session. Fail-closed on error."""
    try:
        inputs = await collect_queue_drain_inputs(
            session, window_start, window_end, report_date, slot_hour
        )
        result = evaluate_queue_drain(inputs)
        reason = "; ".join(result.reasons) if result.reasons else "ok"
        return result.complete, inputs, reason
    except Exception as exc:  # fail-closed
        return False, None, f"eval_error: {exc}"


async def wait_for_queue_drain(
    session: AsyncSession,
    window_start: datetime,
    window_end: datetime,
    report_date=None,
    slot_hour: int | None = None,
    max_wait_seconds: int = 300,
    poll_interval: int = 30,
) -> tuple[bool, QueueDrainInputs | None, str]:
    """Bounded wait for queue drain. Returns (drained, inputs, reason)."""
    deadline = asyncio.get_event_loop().time() + max_wait_seconds
    last_inputs = None
    last_reason = "not_evaluated"
    while True:
        drained, inputs, reason = await evaluate_queue_drain_for_session(
            session, window_start, window_end, report_date, slot_hour
        )
        last_inputs = inputs
        last_reason = reason
        if drained:
            return True, inputs, reason
        if asyncio.get_event_loop().time() >= deadline:
            return False, last_inputs, last_reason
        await asyncio.sleep(poll_interval)
