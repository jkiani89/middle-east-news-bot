"""Tests for the queue-drain completion predicate."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock

from app.reports.queue_drain import (
    QueueDrainInputs,
    evaluate_queue_drain,
    evaluate_queue_drain_for_session,
    missed_run_impact,
    wait_for_queue_drain,
)


def test_complete_when_all_zero():
    result = evaluate_queue_drain(QueueDrainInputs())
    assert result.complete is True
    assert result.reasons == []
    assert result.eligible_omitted == 0


def test_pending_collected_blocks():
    result = evaluate_queue_drain(QueueDrainInputs(pending_collected=5))
    assert result.complete is False
    assert any("pending_collected=5" in r for r in result.reasons)


def test_retryable_failed_blocks():
    result = evaluate_queue_drain(QueueDrainInputs(pending_failed_retryable=3))
    assert result.complete is False
    assert any("pending_failed_retryable=3" in r for r in result.reasons)


def test_live_inflight_blocks():
    result = evaluate_queue_drain(QueueDrainInputs(in_flight_live=2))
    assert result.complete is False
    assert any("in_flight_live=2" in r for r in result.reasons)


def test_stale_inflight_blocks():
    result = evaluate_queue_drain(QueueDrainInputs(in_flight_stale=1))
    assert result.complete is False
    assert any("in_flight_stale=1" in r for r in result.reasons)


def test_eligible_omitted_blocks():
    result = evaluate_queue_drain(
        QueueDrainInputs(eligible_total=10, report_included=7, report_inclusion_verified=True)
    )
    assert result.complete is False
    assert result.eligible_omitted == 3
    assert any("eligible_omitted=3" in r for r in result.reasons)


def test_eligible_omitted_clamped_at_zero():
    result = evaluate_queue_drain(
        QueueDrainInputs(eligible_total=5, report_included=10, report_inclusion_verified=True)
    )
    assert result.eligible_omitted == 0


def test_parked_recoverable_does_not_block_but_visible():
    result = evaluate_queue_drain(QueueDrainInputs(parked_recoverable=4))
    assert result.complete is True
    assert result.counts["parked_recoverable"] == 4


def test_parked_terminal_does_not_block():
    result = evaluate_queue_drain(QueueDrainInputs(parked_terminal=100))
    assert result.complete is True


def test_oldest_pending_age_reported():
    result = evaluate_queue_drain(QueueDrainInputs(oldest_pending_age_hours=12.5))
    assert result.oldest_pending_age_hours == 12.5


def test_counts_dict_complete():
    result = evaluate_queue_drain(
        QueueDrainInputs(pending_collected=1, parked_recoverable=2, eligible_total=5, report_included=5)
    )
    assert result.counts["pending_collected"] == 1
    assert result.counts["parked_recoverable"] == 2
    assert result.counts["eligible_total"] == 5


def test_missed_run_impact_one_run():
    info = missed_run_impact(1)
    assert info["articles_delayed"] == 35
    assert info["hours_delayed"] == 1.0
    assert info["expiry_risk"] is False


def test_missed_run_impact_many_runs_expiry_risk():
    info = missed_run_impact(25)
    assert info["articles_delayed"] == 875
    assert info["expiry_risk"] is True


def test_multiple_blockers_combined():
    result = evaluate_queue_drain(
        QueueDrainInputs(pending_collected=2, in_flight_stale=1, eligible_total=5, report_included=4, report_inclusion_verified=True)
    )
    assert result.complete is False
    assert len(result.reasons) == 3



def _make_session(scalar_values=None, execute_rows=None, raise_on=None):
    session = MagicMock()
    if raise_on:
        async def _scalar(*a, **k):
            raise raise_on
        session.scalar = _scalar
        session.execute = AsyncMock(side_effect=raise_on)
        return session
    vals = list(scalar_values or [])
    idx = {"i": 0}

    async def _scalar(*a, **k):
        if idx["i"] < len(vals):
            v = vals[idx["i"]]
            idx["i"] += 1
            return v
        return 0

    session.scalar = _scalar
    result = MagicMock()
    result.scalars.return_value.all.return_value = execute_rows or []
    session.execute = AsyncMock(return_value=result)
    return session


def test_eval_fail_closed_on_db_error():
    session = _make_session(raise_on=RuntimeError("db down"))
    import datetime
    now = datetime.datetime.now(datetime.UTC)

    async def run():
        return await evaluate_queue_drain_for_session(session, now, now)

    drained, inputs, reason = asyncio.run(run())
    assert drained is False
    assert inputs is None
    assert "eval_error" in reason


def test_eval_success_empty_queue():
    session = _make_session(scalar_values=[0, 0, 0, 0, 0], execute_rows=[])
    import datetime
    now = datetime.datetime.now(datetime.UTC)

    async def run():
        return await evaluate_queue_drain_for_session(session, now, now)

    drained, inputs, reason = asyncio.run(run())
    assert drained is True
    assert reason == "ok"


def test_wait_returns_immediately_when_drained():
    session = _make_session(scalar_values=[0, 0, 0, 0, 0], execute_rows=[])
    import datetime
    now = datetime.datetime.now(datetime.UTC)

    async def run():
        return await wait_for_queue_drain(session, now, now, max_wait_seconds=0, poll_interval=0)

    drained, inputs, reason = asyncio.run(run())
    assert drained is True


def test_wait_bounded_on_persistent_pending():
    # Repeating scalar sequence: pending_collected=5 each eval
    seq = [5, 0, 0, 0, 5]
    counter = {"n": 0}

    async def _scalar(*a, **k):
        v = seq[counter["n"] % len(seq)]
        counter["n"] += 1
        return v

    session = MagicMock()
    session.scalar = _scalar
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)

    import datetime
    now = datetime.datetime.now(datetime.UTC)

    async def run():
        return await wait_for_queue_drain(session, now, now, max_wait_seconds=0, poll_interval=0)

    drained, inputs, reason = asyncio.run(run())
    assert drained is False
    assert "pending_collected" in reason


def test_wait_re_evaluates_and_drains_on_second_poll():
    # First eval: pending_collected=5; second eval: all zero.
    seq = [5, 0, 0, 0, 5, 0, 0, 0, 0, 0]
    counter = {"n": 0}

    async def _scalar(*a, **k):
        v = seq[counter["n"] % len(seq)]
        counter["n"] += 1
        return v

    session = MagicMock()
    session.scalar = _scalar
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    session.execute = AsyncMock(return_value=result)

    import datetime

    async def run():
        now = datetime.datetime.now(datetime.UTC)
        return await wait_for_queue_drain(session, now, now, max_wait_seconds=5, poll_interval=0)

    drained, inputs, reason = asyncio.run(run())
    assert drained is True
    assert reason == "ok"


def test_concurrent_evals_do_not_interfere():
    session = _make_session(scalar_values=[0, 0, 0, 0, 0], execute_rows=[])

    import datetime

    async def run():
        now = datetime.datetime.now(datetime.UTC)
        r1, r2 = await asyncio.gather(
            evaluate_queue_drain_for_session(session, now, now),
            evaluate_queue_drain_for_session(session, now, now),
        )
        return r1, r2

    r1, r2 = asyncio.run(run())
    assert r1[0] is True
    assert r2[0] is True


def test_format_admin_marks_incomplete_visible():
    from app.reports.telegraph_report import format_admin_report

    text = format_admin_report(
        __import__("datetime").date(2026, 11, 14),
        8,
        "https://telegra.ph/x",
        [],
        metadata={"queue_drain_complete": False, "queue_drain_reason": "pending_collected=3"},
    )
    assert "ناقص" in text
    assert "pending_collected=3" in text

    text_ok = format_admin_report(
        __import__("datetime").date(2026, 11, 14),
        8,
        "https://telegra.ph/x",
        [],
        metadata={"queue_drain_complete": True},
    )
    assert "ناقص" not in text_ok


def test_format_public_marks_incomplete_visible():
    from app.reports.telegraph_report import format_public_channel_report

    text = format_public_channel_report(
        __import__("datetime").date(2026, 11, 14),
        8,
        "https://telegra.ph/x",
        [],
        metadata={"queue_drain_complete": False},
    )
    assert "ناقص" in text
