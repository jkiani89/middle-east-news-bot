"""The separate historical Telegraph repair path: input rules, safety stops, no Telegram.

Every dependency is mocked. Nothing reaches a database, Telegraph or Telegram.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import scripts.repair_historical_telegraph as repair_module
from scripts.repair_historical_telegraph import (
    EXIT_AMBIGUOUS_TELEGRAM,
    EXIT_CLAIM_REFUSED,
    EXIT_CONTENT_MISMATCH,
    EXIT_INCOMPLETE,
    EXIT_NO_SLOT_RECORD,
    EXIT_OK,
    EXIT_TELEGRAPH_NOT_CONFIGURED,
    validate_target,
)

REPORT_DATE = date(2026, 12, 28)
SLOT_HOUR = 20
VALID_MSG_IDS = [501, 502]


class _Session:
    def __init__(self):
        self.commits = 0

    async def commit(self):
        self.commits += 1


class _SessionCtx:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *exc_info):
        return False


def _row(**overrides):
    values = {
        "status": "telegraph_partial",
        "telegram_status": "sent",
        "telegram_message_id": 501,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _slot_state(**overrides):
    values = {"status": "published", "message_ids": VALID_MSG_IDS}
    values.update(overrides)
    return values


@pytest.fixture(autouse=True)
def _telegraph_configured(monkeypatch):
    """Every test starts with Telegraph switched on and a (fake) token present."""
    monkeypatch.setattr(repair_module.settings, "telegraph_enabled", True)
    monkeypatch.setattr(repair_module.settings, "telegraph_access_token", "test-token")


@pytest.fixture
def path(monkeypatch):
    """Patch every side of the repair path and return the mocks."""
    mocks = SimpleNamespace()
    mocks.session = _Session()
    monkeypatch.setattr(repair_module, "SessionLocal", lambda: _SessionCtx(mocks.session))
    mocks.slot_status = AsyncMock(return_value=_slot_state())
    mocks.get_row = AsyncMock(return_value=_row())
    mocks.claim = AsyncMock(return_value="claimed")
    mocks.mark_published = AsyncMock()
    mocks.mark_telegraph = AsyncMock()
    mocks.publish = AsyncMock(return_value={"status": "telegraph_completed", "failures": []})
    monkeypatch.setattr(repair_module, "slot_status", mocks.slot_status)
    monkeypatch.setattr(repair_module, "get_report_row", mocks.get_row)
    monkeypatch.setattr(repair_module, "claim_slot", mocks.claim)
    monkeypatch.setattr(repair_module, "mark_slot_published", mocks.mark_published)
    monkeypatch.setattr(repair_module, "mark_slot_telegraph", mocks.mark_telegraph)
    monkeypatch.setattr(repair_module, "build_client", lambda: object())
    monkeypatch.setattr(repair_module, "publish_telegraph_report", mocks.publish)
    return mocks


# --- input validation (runs before any connection) -----------------------------------


def test_an_invalid_date_is_rejected():
    for bad in ("2026-13-01", "20261228", "2026-12-28T20:00", "", "  "):
        with pytest.raises(ValueError, match="invalid report date"):
            validate_target(bad, 20)


def test_a_date_without_a_slot_is_rejected():
    for empty in (None, "", "  "):
        with pytest.raises(ValueError, match="slot_hour is required"):
            validate_target("2026-12-28", empty)


def test_an_unknown_slot_is_rejected():
    for hour in ("0", "9", "21", "x", "24"):
        with pytest.raises(ValueError, match="slot_hour"):
            validate_target("2026-12-28", hour)
    assert validate_target("2026-12-28", "8") == (REPORT_DATE, 8)
    assert validate_target("2026-12-28", 20) == (REPORT_DATE, 20)


def test_the_cli_rejects_a_bad_date_before_any_work(monkeypatch):
    touched = []
    monkeypatch.setattr(repair_module, "SessionLocal", lambda: touched.append("db"))
    with pytest.raises(SystemExit) as excinfo:
        repair_module.main(["--report-date", "2026-13-40", "--slot-hour", "20"])
    assert excinfo.value.code == 2
    assert touched == []


def test_the_cli_rejects_a_date_without_a_slot(monkeypatch):
    touched = []
    monkeypatch.setattr(repair_module, "SessionLocal", lambda: touched.append("db"))
    with pytest.raises(SystemExit) as excinfo:
        repair_module.main(["--report-date", "2026-12-28"])
    assert excinfo.value.code == 2
    assert touched == []


# --- safety stops --------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_missing_slot_record_stops_without_any_call(path):
    path.slot_status.return_value = None
    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)
    assert code == EXIT_NO_SLOT_RECORD
    assert summary["status"] == "no_slot_record"
    path.claim.assert_not_awaited()
    path.publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_slot_that_was_never_delivered_is_not_touched(path):
    path.slot_status.return_value = _slot_state(status="pending")
    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)
    assert code == EXIT_NO_SLOT_RECORD
    assert summary["status"] == "slot_not_delivered"
    path.publish.assert_not_awaited()
    path.mark_published.assert_not_awaited()


@pytest.mark.asyncio
async def test_missing_message_ids_stop_the_repair(path):
    """Without recorded message ids the script cannot prove no resend would happen."""
    path.slot_status.return_value = _slot_state(message_ids=[])
    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)
    assert code == EXIT_AMBIGUOUS_TELEGRAM
    assert summary["status"] == "telegram_record_ambiguous"
    path.publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_unknown_telegram_status_stops_the_repair(path):
    for status in ("pending", "failed", "", "unknown"):
        path.get_row.return_value = _row(telegram_status=status)
        code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)
        assert code == EXIT_AMBIGUOUS_TELEGRAM
        assert summary["status"] == "telegram_status_ambiguous"
        path.publish.assert_not_awaited()
        path.mark_published.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_completed_slot_needs_no_repair(path):
    path.get_row.return_value = _row(status="telegraph_completed")
    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)
    assert code == EXIT_OK
    assert summary["status"] == "already_complete"
    path.claim.assert_not_awaited()
    path.publish.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_refused_claim_stops_the_repair(path):
    path.claim.return_value = "in_flight"
    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)
    assert code == EXIT_CLAIM_REFUSED
    assert summary["claim"] == "in_flight"
    path.claim.assert_awaited_once()
    assert path.claim.await_args.kwargs["allow_published"] is True
    path.publish.assert_not_awaited()


# --- Telegraph configuration is checked before the claim -------------------------------


@pytest.mark.asyncio
async def test_telegraph_disabled_stops_before_any_claim(path, monkeypatch):
    sessions: list[str] = []
    monkeypatch.setattr(repair_module.settings, "telegraph_enabled", False)
    monkeypatch.setattr(repair_module, "SessionLocal", lambda: sessions.append("session"))

    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)

    assert code == EXIT_TELEGRAPH_NOT_CONFIGURED
    assert summary["status"] == "telegraph_disabled"
    assert sessions == []
    path.slot_status.assert_not_awaited()
    path.get_row.assert_not_awaited()
    path.claim.assert_not_awaited()
    path.publish.assert_not_awaited()
    path.mark_published.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_missing_token_stops_before_any_claim(path, monkeypatch):
    for token in ("", "   ", None):
        sessions: list[str] = []
        monkeypatch.setattr(repair_module.settings, "telegraph_access_token", token)
        monkeypatch.setattr(
            repair_module, "SessionLocal", lambda box=sessions: box.append("session")
        )

        code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)

        assert code == EXIT_TELEGRAPH_NOT_CONFIGURED
        assert summary["status"] == "telegraph_token_missing"
        assert sessions == []
        path.claim.assert_not_awaited()
        path.publish.assert_not_awaited()
        path.mark_published.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_missing_token_also_stops_a_dry_run(path, monkeypatch):
    sessions: list[str] = []
    monkeypatch.setattr(repair_module.settings, "telegraph_access_token", "")
    monkeypatch.setattr(repair_module, "SessionLocal", lambda: sessions.append("session"))

    code, _summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=True)

    assert code == EXIT_TELEGRAPH_NOT_CONFIGURED
    assert sessions == []
    path.publish.assert_not_awaited()


# --- dry run and live run --------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_dry_run_writes_nothing(path):
    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=True)
    assert code == EXIT_OK
    assert summary["status"] == "dry_run"
    assert path.publish.await_args.kwargs["dry_run"] is True
    assert path.publish.await_args.kwargs["persist"] is False
    path.claim.assert_not_awaited()
    path.mark_published.assert_not_awaited()
    path.mark_telegraph.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_dry_run_reports_a_content_mismatch_without_writing(path):
    path.publish.return_value = {
        "status": "content_mismatch",
        "failures": [{"scope": "content_mismatch", "topic": "ir", "reason": "differs"}],
    }
    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=True)
    assert code == EXIT_CONTENT_MISMATCH
    assert summary["status"] == "dry_run"
    assert summary["failure_count"] == 1
    path.mark_published.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_live_repair_publishes_with_the_guard_and_never_forces(path):
    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)
    assert code == EXIT_OK
    assert summary["status"] == "repaired"
    kwargs = path.publish.await_args.kwargs
    assert kwargs["protect_published_content"] is True
    assert kwargs["force"] is False
    assert kwargs["dry_run"] is False
    assert kwargs["persist"] is True
    assert kwargs["report_date"] == REPORT_DATE
    assert kwargs["slot_hour"] == SLOT_HOUR
    path.mark_published.assert_awaited_once()
    # The full original message ids are written back, never a single id.
    assert path.mark_published.await_args.args[3] == VALID_MSG_IDS


@pytest.mark.asyncio
async def test_a_content_mismatch_restores_the_slot_and_writes_no_page(path):
    path.publish.return_value = {
        "status": "content_mismatch",
        "failures": [{"scope": "content_mismatch", "topic": "ir", "reason": "differs"}],
    }
    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)
    assert code == EXIT_CONTENT_MISMATCH
    assert summary["status"] == "content_mismatch"
    path.mark_published.assert_awaited_once()
    path.mark_telegraph.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_incomplete_publication_restores_the_published_slot(path):
    path.publish.return_value = {
        "status": "telegraph_partial",
        "failures": [{"scope": "topic", "topic": "ir", "error": "x"}],
    }
    code, summary = await repair_module.repair(REPORT_DATE, SLOT_HOUR, dry_run=False)
    assert code == EXIT_INCOMPLETE
    assert summary["status"] == "incomplete"
    path.mark_published.assert_awaited_once()
    path.mark_telegraph.assert_awaited_once()


# --- separation from the batch workflow ---------------------------------------------


def test_the_repair_script_cannot_send_telegram_collect_or_process():
    source = open("scripts/repair_historical_telegraph.py", encoding="utf-8").read()
    for forbidden in (
        "publish_report",
        "publish_admin_report",
        "collect_and_process",
        "run_once",
        "migrate_with_backup",
        "daily_card",
        "publish_daily_card_photo",
        "run_scheduled_briefings",
    ):
        assert forbidden not in source


def test_the_repair_workflow_is_manual_only_and_runs_no_migration_or_backup():
    text = open(".github/workflows/telegraph-historical-repair.yml", encoding="utf-8").read()
    body = text.split("\njobs:", 1)[1]

    assert "\non:\n  workflow_dispatch:" in text.replace("\r\n", "\n")
    for forbidden_trigger in ("schedule:", "push:", "pull_request:"):
        assert forbidden_trigger not in text

    for forbidden in (
        "migrate_with_backup",
        "resolve_backup_storage",
        "rclone",
        "run_once.py",
        "send_daily_card",
        "alembic",
        "B2_",
        "R2_",
        "GEMINI",
        "TELEGRAM",
        "BACKUP",
        "ingest",
    ):
        assert forbidden not in body
    # The workflow reads only the database and the Telegraph authorisation.
    assert "TELEGRAPH_ACCESS_TOKEN" in body

    for required in (
        "report_date:",
        "slot_hour:",
        "dry_run:",
        "'8'",
        "'20'",
    ):
        assert required in text
    assert "scripts/repair_historical_telegraph.py" in body
