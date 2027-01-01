"""Real publication requires a durable preconfigured Telegraph token in every env."""

from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock

import pytest

import app.reports.telegraph_report as telegraph_report
from app.config import settings
from app.reports.telegraph_client import TelegraphPage
from app.reports.telegraph_report import (
    TELEGRAPH_DISABLED,
    publish_telegraph_report,
)
from tests.telegraph_ledger_stub import InMemoryPublicationLedger


class _Session:
    def __init__(self) -> None:
        self.row = None
        self.publication_ledger = InMemoryPublicationLedger()

    async def scalar(self, stmt):  # noqa: ARG002 - only the slot lookup is used here
        return self.row

    def add(self, obj):
        self.row = obj

    async def commit(self):
        return None

    async def rollback(self):
        return None


@pytest.mark.asyncio
async def test_missing_token_refuses_real_publication_in_production(monkeypatch):
    built: list[bool] = []

    def _build_client():
        built.append(True)
        return AsyncMock()

    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "telegraph_enabled", True)
    monkeypatch.setattr(settings, "telegraph_access_token", "")
    monkeypatch.setattr(telegraph_report, "build_client", _build_client)

    result = await publish_telegraph_report(
        _Session(),
        report_date=date(2026, 11, 14),
        slot_hour=8,
        items=[],
    )

    assert result["status"] == TELEGRAPH_DISABLED
    assert result["failures"] == [
        {"scope": "config", "error": "TELEGRAPH_ACCESS_TOKEN missing"}
    ]
    assert built == []  # no client, therefore no createAccount call


@pytest.mark.asyncio
async def test_missing_token_refuses_real_publication_in_development(monkeypatch):
    """A throwaway account cannot edit earlier pages, so every env needs a token."""
    built: list[bool] = []

    def _build_client():
        built.append(True)
        return AsyncMock()

    monkeypatch.setattr(settings, "app_env", "development")
    monkeypatch.setattr(settings, "telegraph_enabled", True)
    monkeypatch.setattr(settings, "telegraph_access_token", "")
    monkeypatch.setattr(telegraph_report, "build_client", _build_client)

    result = await publish_telegraph_report(
        _Session(),
        report_date=date(2026, 11, 14),
        slot_hour=8,
        items=[],
    )

    assert result["status"] == TELEGRAPH_DISABLED
    assert result["failures"] == [
        {"scope": "config", "error": "TELEGRAPH_ACCESS_TOKEN missing"}
    ]
    assert built == []


@pytest.mark.asyncio
async def test_durable_token_publishes_and_disables_account_creation(monkeypatch):
    monkeypatch.setattr(settings, "app_env", "production")
    monkeypatch.setattr(settings, "telegraph_enabled", True)
    monkeypatch.setattr(settings, "telegraph_access_token", "stored-token")
    client = AsyncMock()
    client.ensure_token.return_value = "stored-token"
    client.create_page.return_value = TelegraphPage(
        path="p1", url="https://telegra.ph/p1", title="t"
    )
    client.edit_page.return_value = TelegraphPage(
        path="p1", url="https://telegra.ph/p1", title="t"
    )
    session = _Session()

    result = await publish_telegraph_report(
        session,
        report_date=date(2026, 11, 14),
        slot_hour=8,
        client=client,
        items=[],
    )

    assert result["failures"] == []
    client.ensure_token.assert_awaited_once()
    assert client.allow_account_creation is False
    assert session.publication_ledger.runs


@pytest.mark.asyncio
async def test_persist_false_without_dry_run_is_rejected_before_any_side_effect(monkeypatch):
    built: list[bool] = []

    def _build_client():
        built.append(True)
        return AsyncMock()

    monkeypatch.setattr(settings, "telegraph_enabled", True)
    monkeypatch.setattr(settings, "telegraph_access_token", "stored-token")
    monkeypatch.setattr(telegraph_report, "build_client", _build_client)

    with pytest.raises(ValueError, match="persist=False"):
        await publish_telegraph_report(
            _Session(),
            report_date=date(2026, 11, 14),
            slot_hour=8,
            items=[],
            persist=False,
            dry_run=False,
            force=True,
        )
    assert built == []


@pytest.mark.asyncio
async def test_dry_run_makes_no_ledger_writes_or_external_calls(monkeypatch):
    built: list[bool] = []

    def _build_client():
        built.append(True)
        return AsyncMock()

    monkeypatch.setattr(settings, "telegraph_enabled", True)
    monkeypatch.setattr(settings, "telegraph_access_token", "")
    monkeypatch.setattr(telegraph_report, "build_client", _build_client)
    session = _Session()

    await publish_telegraph_report(
        session,
        report_date=date(2026, 11, 14),
        slot_hour=8,
        items=[],
        persist=False,
        dry_run=True,
    )

    assert built == []
    assert session.publication_ledger.calls == []
