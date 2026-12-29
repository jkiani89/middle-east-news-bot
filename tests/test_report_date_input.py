"""Explicit historical report date: CLI/env parsing, validation and pipeline wiring.

A date plus a slot hour publishes exactly that historical slot. It never turns on force,
never runs recovery, never runs the daily card, and an empty input keeps today's behaviour.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

import scripts.run_once as run_once_module
from scripts.run_once import (
    parse_report_date,
    run_batch_pipeline,
    validate_report_date_request,
)


def test_a_valid_historical_date_is_parsed():
    assert parse_report_date("2026-12-28") == date(2026, 12, 28)
    assert parse_report_date(" 2026-12-28 ") == date(2026, 12, 28)


def test_an_invalid_date_is_rejected():
    for bad in ("2026-13-01", "20261228", "28-12-2026", "2026-12-28T20:00", "yesterday", "2026-2-3"):
        with pytest.raises(ValueError, match="invalid report date"):
            parse_report_date(bad)


def test_an_empty_date_keeps_the_current_behaviour():
    assert parse_report_date("") is None
    assert parse_report_date("   ") is None
    assert parse_report_date(None) is None
    assert validate_report_date_request(None, None) is None
    assert validate_report_date_request(None, 8) is None


def test_a_date_without_a_slot_is_rejected():
    with pytest.raises(ValueError, match="requires slot_hour"):
        validate_report_date_request(date(2026, 12, 28), None)


def test_a_date_with_an_unknown_slot_is_rejected():
    for hour in (0, 9, 12, 21, 24):
        with pytest.raises(ValueError, match="briefing slot hour"):
            validate_report_date_request(date(2026, 12, 28), hour)
    for hour in (8, 20):
        validate_report_date_request(date(2026, 12, 28), hour)


@contextmanager
def _pipeline():
    """Patch every step of the batch pipeline and expose the mocks by name."""
    from contextlib import ExitStack

    mocks: dict[str, object] = {}
    with ExitStack() as stack:
        for name, target in {
            "sync": "scripts.run_once.sync_sources",
            "recon": "scripts.run_once.reconcile_interrupted_jobs",
            "collect": "scripts.run_once.collect_and_process",
            "should": "scripts.run_once.should_run_daily_report",
            "card": "scripts.run_once.should_run_daily_card",
            "daily": "scripts.run_once.daily_report",
            "sched": "scripts.run_once.run_scheduled_briefings",
            "gemini": "scripts.run_once.cleanup_gemini_request_log",
            "heavy": "scripts.run_once.cleanup_heavy_columns",
        }.items():
            mocks[name] = stack.enter_context(patch(target, new_callable=AsyncMock))
        mocks["engine"] = stack.enter_context(patch("scripts.run_once.engine", new_callable=AsyncMock))
        mocks["should"].return_value = (False, "Skip")
        mocks["card"].return_value = (False, "Skip")
        job = AsyncMock()
        job.status = "success"
        job.processed_count = 0
        mocks["daily"].return_value = job
        yield mocks


@pytest.mark.asyncio
async def test_the_historical_date_reaches_daily_report_with_its_slot():
    with _pipeline() as m:
        exit_code = await run_batch_pipeline(
            slot_hour=20, report_date=date(2026, 12, 28), dry_run_daily_report=False
        )

    assert exit_code == 0
    m["daily"].assert_awaited_once_with(
        dry_run=False, slot_hour=20, report_date=date(2026, 12, 28)
    )
    # Force is never implied, and the scheduled paths are not touched.
    m["should"].assert_not_awaited()
    m["sched"].assert_not_awaited()
    m["card"].assert_not_awaited()


@pytest.mark.asyncio
async def test_a_historical_run_never_sends_the_daily_card():
    with _pipeline() as m:
        await run_batch_pipeline(
            slot_hour=20,
            report_date=date(2026, 12, 28),
            force_daily_card=True,
            scheduled_briefings=True,
        )

    m["card"].assert_not_awaited()
    m["sched"].assert_not_awaited()


@pytest.mark.asyncio
async def test_a_historical_dry_run_stays_a_dry_run():
    with _pipeline() as m:
        await run_batch_pipeline(
            slot_hour=8, report_date=date(2026, 12, 28), dry_run_daily_report=True
        )

    m["daily"].assert_awaited_once_with(
        dry_run=True, slot_hour=8, report_date=date(2026, 12, 28)
    )


@pytest.mark.asyncio
async def test_without_a_date_the_normal_scheduler_behaviour_is_unchanged():
    with _pipeline() as m:
        m["should"].return_value = (False, "outside window")
        m["card"].return_value = (False, "outside window")
        exit_code = await run_batch_pipeline(slot_hour=8, report_date=None)

    assert exit_code == 0
    m["should"].assert_awaited_once()
    m["card"].assert_awaited_once()
    m["daily"].assert_not_awaited()


@pytest.mark.asyncio
async def test_a_date_without_a_slot_is_rejected_before_any_work():
    with _pipeline() as m:
        with pytest.raises(ValueError, match="requires slot_hour"):
            await run_batch_pipeline(slot_hour=None, report_date=date(2026, 12, 28))

    m["sync"].assert_not_awaited()


def _run_main(monkeypatch, argv: list[str], env: dict[str, str] | None = None):
    """Invoke main() with a fake pipeline and capture the arguments it would receive."""
    captured: list[dict] = []

    async def _fake_pipeline(**kwargs):
        captured.append(kwargs)
        return 0

    monkeypatch.setattr(run_once_module, "run_batch_pipeline", _fake_pipeline)
    monkeypatch.setattr(run_once_module, "_lingering_non_daemon_threads", lambda: [])
    monkeypatch.setattr(run_once_module, "flush_gemini_audit", lambda *args, **kwargs: 0)
    monkeypatch.setattr(run_once_module.logging, "shutdown", lambda: None)
    monkeypatch.setattr(run_once_module.os, "_exit", lambda code=0: (_ for _ in ()).throw(SystemExit(code)))
    monkeypatch.setattr(run_once_module.faulthandler, "dump_traceback_later", lambda *a, **k: None)
    monkeypatch.setattr(run_once_module.sys, "argv", ["run_once.py", *argv])
    monkeypatch.setattr(
        run_once_module.settings,
        "immediate_publish_dry_run",
        run_once_module.settings.immediate_publish_dry_run,
    )
    for key in ("REPORT_SLOT_HOUR", "REPORT_REPORT_DATE", "SCHEDULED_BRIEFINGS"):
        monkeypatch.delenv(key, raising=False)
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, value)
    try:
        run_once_module.main()
    except SystemExit as exc:
        return exc.code, captured
    raise AssertionError("main() did not exit through sys.exit")


def test_the_cli_reads_the_date_flag(monkeypatch):
    code, captured = _run_main(monkeypatch, ["--slot-hour", "20", "--report-date", "2026-12-28"])
    assert code == 0
    assert captured[-1]["slot_hour"] == 20
    assert captured[-1]["report_date"] == date(2026, 12, 28)
    assert captured[-1]["force_daily_report"] is False
    assert captured[-1]["force_daily_card"] is False
    assert captured[-1]["scheduled_briefings"] is False


def test_the_environment_variable_supplies_the_date(monkeypatch):
    code, captured = _run_main(
        monkeypatch,
        [],
        env={"REPORT_SLOT_HOUR": "8", "REPORT_REPORT_DATE": "2026-12-28"},
    )
    assert code == 0
    assert captured[-1]["slot_hour"] == 8
    assert captured[-1]["report_date"] == date(2026, 12, 28)


def test_an_invalid_date_stops_main_before_the_pipeline(monkeypatch):
    code, captured = _run_main(
        monkeypatch, ["--slot-hour", "20", "--report-date", "2026-13-40"]
    )
    assert code == 2
    assert captured == []


def test_an_empty_date_keeps_the_scheduler_path(monkeypatch):
    code, captured = _run_main(
        monkeypatch,
        ["--slot-hour", "20", "--report-date", ""],
        env={"SCHEDULED_BRIEFINGS": "true"},
    )
    assert code == 0
    assert captured[-1]["report_date"] is None


def test_a_date_without_a_slot_stops_main(monkeypatch):
    code, captured = _run_main(monkeypatch, ["--report-date", "2026-12-28"])
    assert code == 2
    assert captured == []
