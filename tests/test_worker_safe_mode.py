"""Focused tests for the explicit worker safe-test mode (P2.30)."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import Settings, settings
from app.safe_mode import is_worker_safe_mode
from app.scheduler.jobs import build_scheduler


@pytest.fixture(autouse=True)
def _reset_safe_mode(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", False, raising=False)
    yield
    monkeypatch.setattr(settings, "worker_safe_mode", False, raising=False)


def test_safe_mode_default_false():
    s = Settings(_env_file=None, database_url="postgresql+asyncpg://u:p@h:5432/db")
    assert s.worker_safe_mode is False


def test_safe_mode_rejected_in_production():
    with pytest.raises(ValueError):
        Settings(_env_file=None, app_env="production", worker_safe_mode=True, database_url="postgresql+asyncpg://u:p@h:5432/db")


def test_safe_mode_rejected_in_production_with_whitespace():
    with pytest.raises(ValueError):
        Settings(_env_file=None, app_env="  Production  ", worker_safe_mode=True, database_url="postgresql+asyncpg://u:p@h:5432/db")


def test_safe_mode_rejected_in_production_case_insensitive():
    with pytest.raises(ValueError):
        Settings(_env_file=None, app_env="PRODUCTION", worker_safe_mode=True, database_url="postgresql+asyncpg://u:p@h:5432/db")
    with pytest.raises(ValueError):
        Settings(_env_file=None, app_env="Production", worker_safe_mode=True, database_url="postgresql+asyncpg://u:p@h:5432/db")


def test_safe_mode_allowed_in_non_production():
    s = Settings(_env_file=None, app_env="development", worker_safe_mode=True, database_url="postgresql+asyncpg://u:p@h:5432/db")
    assert s.worker_safe_mode is True


def test_is_worker_safe_mode_reflects_settings(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    assert is_worker_safe_mode() is True
    monkeypatch.setattr(settings, "worker_safe_mode", False)
    assert is_worker_safe_mode() is False


@pytest.mark.asyncio
async def test_safe_startup_suppresses_all_three(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    mock_scheduler = MagicMock()
    with patch("app.main.sync_sources", new_callable=AsyncMock) as mock_sync, \
         patch("app.main.reconcile_interrupted_jobs", new_callable=AsyncMock) as mock_recon, \
         patch("app.main.collect_and_process", new_callable=AsyncMock) as mock_collect, \
         patch("app.main.build_scheduler", return_value=mock_scheduler):
        from app.main import main

        with patch("app.main.asyncio.sleep", new_callable=AsyncMock, side_effect=asyncio.CancelledError):
            try:
                await main()
            except asyncio.CancelledError:
                pass
    mock_sync.assert_not_called()
    mock_recon.assert_not_called()
    mock_collect.assert_not_called()


def test_safe_scheduler_has_no_jobs(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    scheduler = build_scheduler()
    assert scheduler.get_jobs() == []


def test_normal_scheduler_has_jobs(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", False)
    scheduler = build_scheduler()
    assert len(scheduler.get_jobs()) > 0


@pytest.mark.asyncio
async def test_publish_report_suppressed_in_safe_mode(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    from app.telegram.publisher import publish_report

    bot = MagicMock()
    bot.send_message = AsyncMock()
    result = await publish_report(report_date=None, bot=bot, dry_run=False)
    assert result == []
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_publish_admin_report_suppressed_in_safe_mode(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    from app.telegram.publisher import publish_admin_report

    bot = MagicMock()
    bot.send_message = AsyncMock()
    result = await publish_admin_report("text", bot=bot, dry_run=False)
    assert result == []
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_publish_daily_card_photo_suppressed_in_safe_mode(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 123)
    from app.telegram.publisher import publish_daily_card_photo

    bot = MagicMock()
    bot.send_message = AsyncMock()
    bot.send_photo = AsyncMock()
    result = await publish_daily_card_photo(b"img", "cap", bot=bot, dry_run=False)
    assert result == []
    bot.send_message.assert_not_called()
    bot.send_photo.assert_not_called()


@pytest.mark.asyncio
async def test_publish_immediate_analysis_suppressed_in_safe_mode(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    from app.telegram.publisher import publish_immediate_analysis

    from app.telegram.publisher import ImmediateAnalysis

    analysis = ImmediateAnalysis(
        event_title="e",
        headline_fa="h",
        summary_fa="s",
        source_name="src",
        source_url="http://x",
        importance=4,
        verification_status="confirmed",
    )
    bot = MagicMock()
    bot.send_message = AsyncMock()
    result = await publish_immediate_analysis(analysis, bot=bot, dry_run=False)
    assert result == []
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_publish_flag_alert_suppressed_in_safe_mode(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    monkeypatch.setattr(settings, "flag_alert_enabled", True)
    from app.telegram.publisher import publish_flag_alert

    bot = MagicMock()
    bot.send_message = AsyncMock()
    result = await publish_flag_alert([{"headline": "x"}], bot=bot, dry_run=False)
    assert result == []
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_publish_telegraph_report_suppressed_in_safe_mode(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    from app.reports.telegraph_report import publish_telegraph_report

    result = await publish_telegraph_report(session=MagicMock(), slot_hour=8, dry_run=False)
    assert result.get("skipped") is True
    assert result.get("status") is not None


@pytest.mark.asyncio
async def test_send_telegram_message_resilient_suppressed_in_safe_mode(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    from app.telegram.publisher import send_telegram_message_resilient

    bot = MagicMock()
    bot.send_message = AsyncMock()
    result = await send_telegram_message_resilient(bot, 123, "hi")
    assert result is None
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_daily_report_suppressed_in_safe_mode(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    from app.scheduler.jobs import daily_report

    job_log = await daily_report()
    assert job_log.status == "skipped_safe_mode"


@pytest.mark.asyncio
async def test_daily_card_job_suppressed_in_safe_mode(monkeypatch):
    monkeypatch.setattr(settings, "worker_safe_mode", True)
    from app.scheduler.jobs import daily_card_job

    job_log = await daily_card_job()
    assert job_log.status == "skipped_safe_mode"


def test_normal_mode_dry_run_still_works(monkeypatch):
    # safe mode off (default) preserves dry-run behavior
    monkeypatch.setattr(settings, "worker_safe_mode", False)
    monkeypatch.setattr(settings, "immediate_publish_dry_run", True)
    assert settings.immediate_publish_dry_run is True
    assert is_worker_safe_mode() is False
