"""Read-only audit of ``scripts/audit_historical_telegraph_slot.py``.

Nothing here touches a database, a network or a Telegraph endpoint: every
dependency is replaced with an in-memory fake, the same way the historical
repair path tests are written.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import scripts.audit_historical_telegraph_slot as audit_module

REPORT_DATE = date(2026, 12, 28)
SLOT_HOUR = 20


def _pages(*keys, missing_hash_for=(), missing_url_for=(), missing_path_for=()):
    pages = {}
    for key in keys:
        parts = [{"part": 1, "path": f"{key}-path", "url": f"https://telegra.ph/{key}", "content_hash": "sha1:abc"}]
        if key in missing_hash_for:
            parts[0].pop("content_hash")
        if key in missing_path_for:
            parts[0]["path"] = ""
        entry = {"name_fa": key, "url": f"https://telegra.ph/{key}", "parts": parts}
        if key in missing_url_for:
            entry["url"] = ""
            parts[0]["url"] = ""
        pages[key] = entry
    return pages


def _row(pages, status="telegraph_partial", telegram_status="sent", index_path="idx-path"):
    return SimpleNamespace(
        status=status,
        telegram_status=telegram_status,
        index_url="https://telegra.ph/idx",
        index_path=index_path,
        topic_pages=pages,
    )


def _slot(status="published", message_ids=(501, 502)):
    return {"status": status, "claimed_at": None, "message_ids": list(message_ids)}


@pytest.fixture
def patched(monkeypatch):
    mocks = SimpleNamespace()
    mocks.slot_status = AsyncMock(return_value=_slot())
    mocks.get_row = AsyncMock(return_value=_row(_pages("ir", "ye")))
    monkeypatch.setattr(audit_module, "slot_status", mocks.slot_status)
    monkeypatch.setattr(audit_module, "get_report_row", mocks.get_row)
    # SessionLocal must be callable and async-context-manageable.
    class _Ctx:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(audit_module, "SessionLocal", lambda: _Ctx())
    mocks.build_client = None
    return mocks


@pytest.mark.asyncio
async def test_missing_slot_is_fail_closed(patched, monkeypatch):
    patched.slot_status.return_value = None
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "no_slot_row" in summary["reasons"]


@pytest.mark.asyncio
async def test_incomplete_message_ids_is_fail_closed(patched):
    patched.slot_status.return_value = _slot(message_ids=[])
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "no_message_ids" in summary["reasons"]


@pytest.mark.asyncio
async def test_missing_telegraph_row_is_fail_closed(patched):
    patched.get_row.return_value = None
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "no_telegraph_row" in summary["reasons"]


@pytest.mark.asyncio
async def test_slot_not_published_is_fail_closed(patched):
    patched.slot_status.return_value = _slot(status="pending")
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "slot_status_pending" in summary["reasons"]


@pytest.mark.asyncio
async def test_telegram_status_not_sent_is_fail_closed(patched):
    patched.get_row.return_value = _row(_pages("ir"), telegram_status="pending")
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "telegram_status_not_sent" in summary["reasons"]


@pytest.mark.asyncio
async def test_missing_index_path_is_fail_closed(patched):
    patched.get_row.return_value = _row(_pages("ir"), index_path="")
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "missing_index_path" in summary["reasons"]


@pytest.mark.asyncio
async def test_topic_without_content_hash_is_fail_closed(patched):
    patched.get_row.return_value = _row(_pages("ir", missing_hash_for={"ir"}))
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_without_content_hash" in summary["reasons"]


@pytest.mark.asyncio
async def test_topic_without_url_is_fail_closed(patched):
    patched.get_row.return_value = _row(_pages("ir", missing_url_for={"ir"}))
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_without_url" in summary["reasons"]


@pytest.mark.asyncio
async def test_topic_without_path_is_fail_closed(patched):
    patched.get_row.return_value = _row(_pages("ir", missing_path_for={"ir"}))
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_without_path" in summary["reasons"]


@pytest.mark.asyncio
async def test_no_online_topics_is_fail_closed(patched):
    patched.get_row.return_value = _row(_pages("ir", missing_path_for={"ir"}))
    # Force the online set to be empty by also dropping url.
    patched.get_row.return_value = _row({"ir": {"name_fa": "ir", "url": "", "parts": [{"part": 1, "path": "", "content_hash": "sha1:x"}]}})
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "no_online_topic_pages" in summary["reasons"]


@pytest.mark.asyncio
async def test_clean_stored_state_is_sufficient_without_live(patched):
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is True
    assert summary["reasons"] == []


@pytest.mark.asyncio
async def test_check_live_reads_index_and_extracts_real_order(patched, monkeypatch):
    pages = _pages("ir", "ye")
    patched.get_row.return_value = _row(pages)

    # Live index lists topics in the order ye, ir (the reverse of insertion order).
    live_nodes = [
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ye"}, "children": ["ye"]}]},
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ir"}, "children": ["ir"]}]},
    ]

    client = SimpleNamespace()
    client.ensure_token = AsyncMock()
    client.get_page = AsyncMock(return_value={"content": live_nodes})
    monkeypatch.setattr(audit_module, "build_client", lambda: client, raising=False)

    # build_client is imported inside _audit; patch the source module attribute.
    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: client)

    # _canonical_page_content is imported inside _audit from telegraph_report.
    import app.reports.telegraph_report as tr

    monkeypatch.setattr(tr, "_canonical_page_content", lambda raw: raw)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is True
    assert summary["live_index"]["stored_order_from_live_index"] == ["ye", "ir"]
    client.get_page.assert_awaited_once()
    client.ensure_token.assert_awaited_once()


@pytest.mark.asyncio
async def test_check_live_incomplete_index_is_fail_closed(patched, monkeypatch):
    pages = _pages("ir", "ye")
    patched.get_row.return_value = _row(pages)

    # Only one of the two stored topics appears in the live index.
    live_nodes = [
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ir"}, "children": ["ir"]}]},
    ]

    client = SimpleNamespace()
    client.ensure_token = AsyncMock()
    client.get_page = AsyncMock(return_value={"content": live_nodes})
    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: client)
    import app.reports.telegraph_report as tr

    monkeypatch.setattr(tr, "_canonical_page_content", lambda raw: raw)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is False
    assert "live_index_does_not_list_every_online_topic" in summary["reasons"]


@pytest.mark.asyncio
async def test_check_live_unknown_link_is_fail_closed(patched, monkeypatch):
    pages = _pages("ir")
    patched.get_row.return_value = _row(pages)

    live_nodes = [
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ir"}, "children": ["ir"]}]},
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/unknown"}, "children": ["x"]}]},
    ]

    client = SimpleNamespace()
    client.ensure_token = AsyncMock()
    client.get_page = AsyncMock(return_value={"content": live_nodes})
    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: client)
    import app.reports.telegraph_report as tr

    monkeypatch.setattr(tr, "_canonical_page_content", lambda raw: raw)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is False
    assert "live_index_has_unknown_topic_link" in summary["reasons"]


@pytest.mark.asyncio
async def test_check_live_unreadable_index_is_fail_closed(patched, monkeypatch):
    pages = _pages("ir")
    patched.get_row.return_value = _row(pages)

    client = SimpleNamespace()
    client.ensure_token = AsyncMock()
    client.get_page = AsyncMock(return_value={"content": None})
    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: client)
    import app.reports.telegraph_report as tr

    monkeypatch.setattr(tr, "_canonical_page_content", lambda raw: None)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is False
    assert "live_index_unreadable" in summary["reasons"]


@pytest.mark.asyncio
async def test_check_live_client_failure_is_fail_closed(patched, monkeypatch):
    pages = _pages("ir")
    patched.get_row.return_value = _row(pages)

    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: None)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is False
    assert "live_client_unavailable" in summary["reasons"]


@pytest.mark.asyncio
async def test_check_live_exception_is_fail_closed(patched, monkeypatch):
    pages = _pages("ir")
    patched.get_row.return_value = _row(pages)

    client = SimpleNamespace()
    client.ensure_token = AsyncMock(side_effect=RuntimeError("boom"))
    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: client)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is False
    assert "live_index_check_failed" in summary["reasons"]


@pytest.mark.asyncio
async def test_already_complete_is_reported_but_still_sufficient(patched):
    patched.get_row.return_value = _row(_pages("ir"), status="telegraph_completed")
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    # Already complete means a repair has nothing to do; the data is still sufficient.
    assert summary.get("already_complete") is True
    assert summary["sufficient"] is True
