"""Read-only audit of ``scripts/audit_historical_telegraph_slot.py``.

Nothing here touches a database, a network or a Telegraph endpoint: every
dependency is replaced with an in-memory fake, the same way the historical
repair path tests are written.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import scripts.audit_historical_telegraph_slot as audit_module

REPORT_DATE = date(2026, 12, 28)
SLOT_HOUR = 20


def _pages(*keys, missing_hash_for=(), missing_url_for=(), missing_path_for=(), bad_part_for=()):
    pages = {}
    for key in keys:
        parts = [{"part": 1, "path": f"{key}-path", "url": f"https://telegra.ph/{key}", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}]
        if key in missing_hash_for:
            parts[0].pop("content_hash")
        if key in missing_path_for:
            parts[0]["path"] = ""
        entry = {"name_fa": key, "url": f"https://telegra.ph/{key}", "parts": parts}
        if key in missing_url_for:
            entry["url"] = ""
            parts[0]["url"] = ""
        if key in bad_part_for:
            parts[0]["part"] = 0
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

    class _Ctx:
        def __init__(self):
            self.execute = AsyncMock(return_value=None)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(audit_module, "SessionLocal", lambda: _Ctx())
    mocks.build_client = None
    # Default token present so check-live tests can run unless overridden.
    monkeypatch.setattr(audit_module.settings, "telegraph_access_token", "token-123")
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
async def test_unknown_telegraph_status_is_fail_closed(patched):
    patched.get_row.return_value = _row(_pages("ir"), status="mystery_status")
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "unknown_telegraph_status" in summary["reasons"]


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
async def test_topic_with_invalid_part_number_is_fail_closed(patched):
    patched.get_row.return_value = _row(_pages("ir", bad_part_for={"ir"}))
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_part_number" in summary["reasons"]


@pytest.mark.asyncio
async def test_no_online_topics_is_fail_closed(patched):
    patched.get_row.return_value = _row({"ir": {"name_fa": "ir", "url": "", "parts": [{"part": 1, "path": "", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}]}})
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "no_online_topic_pages" in summary["reasons"]


@pytest.mark.asyncio
async def test_clean_stored_state_is_sufficient_without_live(patched):
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is True
    assert summary["sufficient_scope"] == "structural_data_only"
    assert summary["repair_eligible"] is True
    assert summary["reasons"] == []


@pytest.mark.asyncio
async def test_already_complete_is_not_repair_eligible(patched):
    patched.get_row.return_value = _row(_pages("ir"), status="telegraph_completed")
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is True
    assert summary["repair_eligible"] is False


@pytest.mark.asyncio
async def test_strict_part_number_rejects_non_int(patched):
    for bad in (True, 1.0, "1", 0, -1):
        pages = {
            "ir": {
                "name_fa": "ir",
                "url": "https://telegra.ph/ir",
                "parts": [{"part": bad, "path": "ir-path", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}],
            }
        }
        patched.get_row.return_value = _row(pages)
        summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
        assert summary["sufficient"] is False, bad
        assert "topic_pages_with_invalid_part_number" in summary["reasons"], bad


@pytest.mark.asyncio
async def test_duplicate_part_number_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [
                {"part": 1, "path": "ir-path-1", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                {"part": 1, "path": "ir-path-2", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
            ],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_part_number" in summary["reasons"]


@pytest.mark.asyncio
async def test_one_healthy_part_does_not_hide_missing_path(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [
                {"part": 1, "path": "ir-path-1", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                {"part": 2, "path": "", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
            ],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_without_path" in summary["reasons"]


@pytest.mark.asyncio
async def test_invalid_part_url_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [{"part": 1, "path": "ir-path", "url": "not-a-url", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_part_url" in summary["reasons"]


@pytest.mark.asyncio
async def test_invalid_entry_url_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "ftp://bad",
            "parts": [{"part": 1, "path": "ir-path", "url": "ftp://bad", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_without_url" in summary["reasons"]


@pytest.mark.asyncio
async def test_empty_parts_structure_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "",
            "parts": [],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_parts_structure" in summary["reasons"]


@pytest.mark.asyncio
async def test_raw_parts_none_member_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [
                {"part": 1, "path": "ir-path", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                None,
            ],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_parts_structure" in summary["reasons"]


@pytest.mark.asyncio
async def test_raw_parts_string_member_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [
                {"part": 1, "path": "ir-path", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                "not-a-part",
            ],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_parts_structure" in summary["reasons"]


@pytest.mark.asyncio
async def test_raw_part_invalid_number_string_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [{"part": "invalid", "path": "ir-path", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_part_number" in summary["reasons"]


@pytest.mark.asyncio
async def test_raw_empty_parts_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "",
            "parts": [],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_parts_structure" in summary["reasons"]


@pytest.mark.asyncio
async def test_raw_invalid_structure_does_not_crash(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [None, 42, {"part": "invalid"}],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert summary["reasons"]


@pytest.mark.asyncio
async def test_retired_part_invalid_string_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [
                {"part": 1, "path": "ir-path", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                {"part": "invalid", "retired": True},
            ],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_part_number" in summary["reasons"]


@pytest.mark.asyncio
async def test_retired_part_invalid_float_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [
                {"part": 1, "path": "ir-path", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                {"part": 1.5, "retired": True},
            ],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_part_number" in summary["reasons"]


@pytest.mark.asyncio
async def test_retired_part_without_number_is_allowed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [
                {"part": 1, "path": "ir-path", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                {"retired": True},
            ],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is True
    assert summary["reasons"] == []


@pytest.mark.asyncio
async def test_active_valid_with_retired_invalid_is_fail_closed(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [
                {"part": 1, "path": "ir-path", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                {"part": "invalid", "retired": True},
            ],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_part_number" in summary["reasons"]


@pytest.mark.asyncio
async def test_retired_invalid_does_not_crash(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [
                {"part": 1, "path": "ir-path", "url": "https://telegra.ph/ir", "content_hash": "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
                {"part": "invalid", "retired": True},
                {"part": 1.5, "retired": True},
                {"retired": True},
            ],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert summary["reasons"]


@pytest.mark.asyncio
async def test_failed_status_is_not_repair_eligible(patched):
    patched.get_row.return_value = _row(_pages("ir"), status="failed")
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    # failed is a known status, so structurally sufficient, but not repair-eligible.
    assert summary["sufficient"] is True
    assert summary["repair_eligible"] is False


@pytest.mark.asyncio
async def test_read_only_statement_is_executed(patched, monkeypatch):
    class _Tracked:
        def __init__(self):
            self.execute = AsyncMock(return_value=None)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    tracked = _Tracked()

    monkeypatch.setattr(audit_module, "SessionLocal", lambda: tracked)
    monkeypatch.setattr(audit_module, "slot_status", patched.slot_status)
    monkeypatch.setattr(audit_module, "get_report_row", patched.get_row)

    await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert tracked.execute.await_count >= 1
    first_call = tracked.execute.await_args_list[0]
    assert "READ ONLY" in str(first_call.args[0]).upper()


@pytest.mark.asyncio
async def test_check_live_token_missing_fails_closed(patched, monkeypatch):
    monkeypatch.setattr(audit_module.settings, "telegraph_access_token", "")
    import app.reports.telegraph_client as tc

    build_mock = AsyncMock()
    monkeypatch.setattr(tc, "build_client", build_mock)
    patched.get_row.return_value = _row(_pages("ir"))

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is False
    assert "telegraph_token_missing" in summary["reasons"]
    build_mock.assert_not_called()


@pytest.mark.asyncio
async def test_check_live_reads_index_and_extracts_real_order(patched, monkeypatch):
    pages = _pages("ir", "ye")
    patched.get_row.return_value = _row(pages)

    live_nodes = [
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ye"}, "children": ["ye"]}]},
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ir"}, "children": ["ir"]}]},
    ]

    client = SimpleNamespace()
    client.get_page = AsyncMock(return_value={"content": live_nodes})
    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: client)

    import app.reports.telegraph_report as tr

    monkeypatch.setattr(tr, "_canonical_page_content", lambda raw: raw)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is False
    assert "live_index_topic_order_mismatch" in summary["reasons"]
    assert summary["live_index"]["stored_order_from_live_index"] == ["ye", "ir"]
    client.get_page.assert_awaited_once()
    # No write endpoints were touched.
    assert not hasattr(client, "create_page") or client.create_page.call_count == 0
    assert not hasattr(client, "edit_page") or client.edit_page.call_count == 0
    assert not hasattr(client, "create_account") or client.create_account.call_count == 0
    assert not hasattr(client, "ensure_token") or client.ensure_token.call_count == 0


@pytest.mark.asyncio
async def test_check_live_incomplete_index_is_fail_closed(patched, monkeypatch):
    pages = _pages("ir", "ye")
    patched.get_row.return_value = _row(pages)

    live_nodes = [
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ir"}, "children": ["ir"]}]},
    ]

    client = SimpleNamespace()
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
    client.get_page = AsyncMock(side_effect=RuntimeError("boom"))
    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: client)
    import app.reports.telegraph_report as tr

    monkeypatch.setattr(tr, "_canonical_page_content", lambda raw: raw)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is False
    assert "live_index_check_failed" in summary["reasons"]


@pytest.mark.asyncio
async def test_already_complete_is_reported_but_still_sufficient(patched):
    patched.get_row.return_value = _row(_pages("ir"), status="telegraph_completed")
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary.get("already_complete") is True
    assert summary["sufficient"] is True


# ---------------------------------------------------------------------------
# Additional automated coverage for the read-only audit script
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_only_failure_stops_audit_before_selects(patched, monkeypatch):
    class _FailCtx:
        def __init__(self):
            self.execute = AsyncMock(side_effect=RuntimeError("ro fail"))

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    fail_ctx = _FailCtx()
    monkeypatch.setattr(audit_module, "SessionLocal", lambda: fail_ctx)
    patched.slot_status.reset_mock()
    patched.get_row.reset_mock() if hasattr(patched.get_row, "reset_mock") else None

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "database_not_read_only" in summary["reasons"]
    assert summary["repair_eligible"] is False
    patched.slot_status.assert_not_awaited()
    patched.get_row.assert_not_awaited()


@pytest.mark.asyncio
async def test_no_check_live_does_not_touch_telegraph(patched, monkeypatch):
    import app.reports.telegraph_client as tc

    calls = []

    def _build():
        calls.append("build")
        return None

    monkeypatch.setattr(tc, "build_client", _build)
    await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert calls == []


@pytest.mark.asyncio
async def test_pending_status_is_not_repair_eligible(patched):
    patched.get_row.return_value = _row(_pages("ir"), status=audit_module.TELEGRAPH_PENDING)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is True
    assert summary["repair_eligible"] is False


@pytest.mark.asyncio
async def test_in_progress_status_is_not_repair_eligible(patched):
    patched.get_row.return_value = _row(_pages("ir"), status=audit_module.TELEGRAPH_IN_PROGRESS)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is True
    assert summary["repair_eligible"] is False


@pytest.mark.asyncio
async def test_content_mismatch_status_is_not_repair_eligible(patched):
    patched.get_row.return_value = _row(_pages("ir"), status=audit_module.TELEGRAPH_CONTENT_MISMATCH)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is True
    assert summary["repair_eligible"] is False


@pytest.mark.asyncio
async def test_no_write_or_commit_on_session(patched, monkeypatch):
    tracked = []

    class _TrackedCtx:
        def __init__(self):
            self.execute = AsyncMock(return_value=None)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def __getattr__(self, name):
            tracked.append(name)
            raise AttributeError(name)

    ctx = _TrackedCtx()
    monkeypatch.setattr(audit_module, "SessionLocal", lambda: ctx)
    monkeypatch.setattr(audit_module, "slot_status", patched.slot_status)
    monkeypatch.setattr(audit_module, "get_report_row", patched.get_row)

    await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    forbidden = {"add", "commit", "delete", "update", "insert", "merge", "refresh", "flush"}
    assert forbidden.isdisjoint(set(tracked)), tracked


def test_parse_report_date_rejects_invalid():
    with pytest.raises(ValueError):
        audit_module.parse_report_date("not-a-date")
    with pytest.raises(ValueError):
        audit_module.parse_report_date("2026-13-01")
    with pytest.raises(ValueError):
        audit_module.parse_report_date("2026-12-28x")


def test_parse_report_date_accepts_valid():
    assert audit_module.parse_report_date("2026-12-28") == date(2026, 12, 28)


def test_main_rejects_invalid_date():
    with pytest.raises(SystemExit) as exc:
        audit_module.main(["--report-date", "bad", "--slot-hour", "20"])
    assert exc.value.code == 2


def test_main_rejects_invalid_slot():
    with pytest.raises(SystemExit) as exc:
        audit_module.main(["--report-date", "2026-12-28", "--slot-hour", "99"])
    assert exc.value.code == 2


def test_main_success_with_mocked_audit(monkeypatch):
    monkeypatch.setattr(audit_module, "audit", AsyncMock(return_value={"ok": True}))
    rc = audit_module.main(["--report-date", "2026-12-28", "--slot-hour", "20"])
    assert rc == 0


@pytest.mark.asyncio
async def test_check_live_same_order_is_sufficient(patched, monkeypatch):
    pages = _pages("ir", "ye")
    patched.get_row.return_value = _row(pages)

    live_nodes = [
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ir"}, "children": ["ir"]}]},
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ye"}, "children": ["ye"]}]},
    ]

    client = SimpleNamespace()
    client.get_page = AsyncMock(return_value={"content": live_nodes})
    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: client)
    import app.reports.telegraph_report as tr

    monkeypatch.setattr(tr, "_canonical_page_content", lambda raw: raw)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is False
    assert "live_index_topic_order_mismatch" not in summary["reasons"]
    assert "live_topic_part_hash_verification_unsupported" in summary["reasons"]
    assert summary["live_index"]["live_topic_parts_checked"] is False
    assert summary["live_index"]["live_topic_part_hash_verification"] == "unsupported"
    assert summary["live_index"]["stored_order_from_live_index"] == ["ir", "ye"]


@pytest.mark.asyncio
async def test_check_live_different_order_is_fail_closed(patched, monkeypatch):
    pages = _pages("ir", "ye")
    patched.get_row.return_value = _row(pages)

    live_nodes = [
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ye"}, "children": ["ye"]}]},
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/ir"}, "children": ["ir"]}]},
    ]

    client = SimpleNamespace()
    client.get_page = AsyncMock(return_value={"content": live_nodes})
    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: client)
    import app.reports.telegraph_report as tr

    monkeypatch.setattr(tr, "_canonical_page_content", lambda raw: raw)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, True)
    assert summary["sufficient"] is False
    assert "live_index_topic_order_mismatch" in summary["reasons"]


# ---------------------------------------------------------------------------
# JSON serialization helper coverage
# ---------------------------------------------------------------------------


def test_json_default_datetime_with_timezone():
    value = datetime(2026, 12, 28, 18, 38, 59, tzinfo=UTC)
    assert audit_module._json_default(value) == value.isoformat()


def test_json_default_date():
    value = date(2026, 12, 28)
    assert audit_module._json_default(value) == "2026-12-28"


def test_json_default_rejects_unsupported():
    with pytest.raises(TypeError):
        audit_module._json_default(object())


def test_main_json_output_contains_claimed_at(monkeypatch, capsys):
    claimed = datetime(2026, 12, 28, 18, 38, 59, tzinfo=UTC)
    monkeypatch.setattr(audit_module, "audit", AsyncMock(return_value={"slot": {"claimed_at": claimed}}))
    rc = audit_module.main(["--report-date", "2026-12-28", "--slot-hour", "20"])
    assert rc == 0
    captured = capsys.readouterr().out
    data = json.loads(captured)
    assert data["slot"]["claimed_at"] == claimed.isoformat()


@pytest.mark.asyncio
async def test_topic_with_malformed_content_hash_is_fail_closed(patched):
    pages = _pages("ir")
    pages["ir"]["parts"][0]["content_hash"] = "sha1:abc"
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["sufficient"] is False
    assert "topic_pages_with_invalid_content_hash" in summary["reasons"]
    assert summary["telegraph"]["topics_with_invalid_content_hash"] == ["ir"]
    assert summary["telegraph"]["topics_without_content_hash"] == []


@pytest.mark.asyncio
async def test_missing_content_hash_is_distinct_from_malformed(patched):
    pages = _pages("ir", missing_hash_for={"ir"})
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["telegraph"]["topics_without_content_hash"] == ["ir"]
    assert summary["telegraph"]["topics_with_invalid_content_hash"] == []


@pytest.mark.asyncio
async def test_mixed_missing_and_malformed_hashes_report_both_categories(patched):
    pages = {
        "ir": {
            "name_fa": "ir",
            "url": "https://telegra.ph/ir",
            "parts": [
                {"part": 1, "path": "ir-1", "url": "https://telegra.ph/ir", "content_hash": "sha1:bad"},
                {"part": 2, "path": "ir-2", "url": "https://telegra.ph/ir"},
            ],
        }
    }
    patched.get_row.return_value = _row(pages)
    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False)
    assert summary["telegraph"]["topics_without_content_hash"] == ["ir"]
    assert summary["telegraph"]["topics_with_invalid_content_hash"] == ["ir"]
    assert "topic_pages_without_content_hash" in summary["reasons"]
    assert "topic_pages_with_invalid_content_hash" in summary["reasons"]
    assert summary["sufficient"] is False


# ---------------------------------------------------------------------------
# 2T.8A live part verification (all clients are in-memory mocks)
# ---------------------------------------------------------------------------


def _live_nodes(text="خبر نخست"):
    return [
        {"tag": "p", "children": [text]},
        {"tag": "h4", "children": ["تیتر خبر"]},
    ]


def _live_pages(path="ir-path", *, nodes=None, content_hash=""):
    from app.reports.telegraph_content_hash import canonical_content_hash

    if nodes is None:
        nodes = _live_nodes()
    part = {
        "part": 1,
        "path": path,
        "url": f"https://telegra.ph/{path}",
    }
    if content_hash is not None:
        part["content_hash"] = content_hash or canonical_content_hash(nodes)
    entry = {"name_fa": "ir", "url": f"https://telegra.ph/{path}", "parts": [part]}
    return {"ir": entry}, nodes


class _LivePartsClient:
    def __init__(
        self,
        *,
        listed=None,
        responses=None,
        listing_complete=True,
        listing_error=None,
        get_errors=None,
    ):
        self.listed = listed if listed is not None else [{"path": "ir-path"}]
        self.responses = responses or {}
        self.listing_complete = listing_complete
        self.listing_error = listing_error
        self.get_errors = get_errors or {}
        self.read_calls: list[tuple[str, bool]] = []

    async def list_pages_until_end(self):
        if self.listing_error is not None:
            raise self.listing_error
        return self.listed, self.listing_complete

    async def get_page(self, path: str, return_content: bool = False):
        self.read_calls.append((path, return_content))
        if path in self.get_errors:
            raise self.get_errors[path]
        return self.responses[path]


def _install_live_client(monkeypatch, client):
    import app.reports.telegraph_client as tc

    monkeypatch.setattr(tc, "build_client", lambda: client)


@pytest.mark.asyncio
async def test_verify_live_parts_all_match_is_sufficient_and_timestamped(
    patched, monkeypatch
):
    from app.reports.telegraph_readback import VERIFIED_MATCH

    pages, nodes = _live_pages()
    patched.get_row.return_value = _row(pages)
    client = _LivePartsClient(
        responses={"ir-path": {"path": "ir-path", "content": nodes}}
    )
    _install_live_client(monkeypatch, client)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False, True)

    assert summary["sufficient"] is True
    assert summary["sufficient_scope"] == "structural_and_live_content"
    assert summary["live_parts_verified"] is True
    live = summary["live_parts"]
    assert live["listing_complete"] is True
    assert live["all_verified"] is True
    assert live["checked_at"]
    part = live["parts"][0]
    assert part["status"] == VERIFIED_MATCH
    assert part["reason"] == "canonical_hash_equal"
    assert part["observed_hash"] == part["expected_hash"]
    assert part["checked_at"]
    assert client.read_calls == [("ir-path", True)]


@pytest.mark.asyncio
async def test_verify_live_parts_mismatch_is_not_unknown_or_success(
    patched, monkeypatch
):
    from app.reports.telegraph_readback import VERIFIED_MISMATCH

    pages, nodes = _live_pages()
    patched.get_row.return_value = _row(pages)
    changed = _live_nodes("متن تغییر کرده")
    client = _LivePartsClient(
        responses={"ir-path": {"path": "ir-path", "content": changed}}
    )
    _install_live_client(monkeypatch, client)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False, True)

    part = summary["live_parts"]["parts"][0]
    assert part["status"] == VERIFIED_MISMATCH
    assert part["observed_hash"].startswith("sha256:")
    assert part["observed_hash"] != part["expected_hash"]
    assert summary["live_parts_verified"] is False
    assert summary["sufficient"] is False
    assert summary["repair_eligible"] is False
    assert "live_topic_part_hash_mismatch" in summary["reasons"]
    assert "live_topic_part_hash_unknown" not in summary["reasons"]


@pytest.mark.asyncio
async def test_verify_live_parts_api_error_is_unknown_not_mismatch(
    patched, monkeypatch
):
    from app.reports.telegraph_readback import UNKNOWN

    pages, _nodes = _live_pages()
    patched.get_row.return_value = _row(pages)
    client = _LivePartsClient(get_errors={"ir-path": RuntimeError("api down")})
    _install_live_client(monkeypatch, client)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False, True)

    part = summary["live_parts"]["parts"][0]
    assert part["status"] == UNKNOWN
    assert part["reason"].startswith("readback_failed:")
    assert part["observed_hash"] == ""
    assert summary["live_parts_verified"] is False
    assert summary["sufficient"] is False
    assert "live_topic_part_hash_unknown" in summary["reasons"]
    assert "live_topic_part_hash_mismatch" not in summary["reasons"]


@pytest.mark.asyncio
async def test_verify_live_parts_incomplete_listing_is_unknown_and_not_read(
    patched, monkeypatch
):
    from app.reports.telegraph_readback import UNKNOWN

    pages, _nodes = _live_pages()
    patched.get_row.return_value = _row(pages)
    client = _LivePartsClient(listing_complete=False)
    _install_live_client(monkeypatch, client)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False, True)

    assert client.read_calls == []
    live = summary["live_parts"]
    assert live["listing_complete"] is False
    assert live["all_verified"] is False
    assert live["parts"][0]["status"] == UNKNOWN
    assert live["parts"][0]["reason"] == "listing_incomplete"
    assert summary["live_parts_verified"] is False
    assert summary["sufficient"] is False
    assert "live_topic_part_hash_verification_incomplete" in summary["reasons"]
    assert "live_topic_part_hash_mismatch" not in summary["reasons"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored_hash", "expected_status", "expected_reason"),
    [
        (None, "UNSUPPORTED", "missing_expected_hash"),
        ("sha1:bad", "UNKNOWN", "invalid_expected_hash"),
    ],
)
async def test_verify_live_parts_missing_or_malformed_hash_never_fakes_a_hash(
    patched, monkeypatch, stored_hash, expected_status, expected_reason
):
    from app.reports.telegraph_readback import UNKNOWN, UNSUPPORTED

    statuses = {"UNKNOWN": UNKNOWN, "UNSUPPORTED": UNSUPPORTED}
    pages, nodes = _live_pages(content_hash=stored_hash)
    patched.get_row.return_value = _row(pages)
    client = _LivePartsClient(
        responses={"ir-path": {"path": "ir-path", "content": nodes}}
    )
    _install_live_client(monkeypatch, client)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False, True)

    part = summary["live_parts"]["parts"][0]
    assert part["status"] == statuses[expected_status]
    assert part["reason"] == expected_reason
    assert part["observed_hash"] == ""
    assert summary["live_parts_verified"] is False
    assert summary["sufficient"] is False


@pytest.mark.asyncio
async def test_verify_live_parts_html_readback_is_unsupported(patched, monkeypatch):
    from app.reports.telegraph_readback import UNSUPPORTED

    pages, _nodes = _live_pages()
    patched.get_row.return_value = _row(pages)
    client = _LivePartsClient(
        responses={"ir-path": {"path": "ir-path", "content": "<p>HTML</p>"}}
    )
    _install_live_client(monkeypatch, client)

    summary = await audit_module._audit(REPORT_DATE, SLOT_HOUR, False, True)

    part = summary["live_parts"]["parts"][0]
    assert part["status"] == UNSUPPORTED
    assert part["reason"] == "html_readback_unsupported"
    assert summary["live_parts_verified"] is False
    assert "live_topic_part_hash_unsupported" in summary["reasons"]
    assert "live_topic_part_hash_mismatch" not in summary["reasons"]


def test_main_passes_verify_live_parts_flag(monkeypatch):
    mocked = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(audit_module, "audit", mocked)
    rc = audit_module.main(
        ["--report-date", "2026-12-28", "--slot-hour", "20", "--verify-live-parts"]
    )
    assert rc == 0
    assert mocked.await_args.args[3] is True
