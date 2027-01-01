"""Integration tests for read-only slot verification (V1 and V2 hash paths)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.reports import v1_readonly_verification as vrv
from app.reports.telegraph_content_hash import canonical_hash_from_snapshot
from app.reports.telegraph_readback import normalize_snapshot

REPORT_DATE = date(2027, 1, 1)
SLOT_HOUR = 20
SNAPSHOT = [{"tag": "p", "children": ["hello"]}, {"tag": "b", "children": ["bold"]}]


def _stored_hash(version: int) -> str:
    normalized = normalize_snapshot(SNAPSHOT, version)
    digest = canonical_hash_from_snapshot(normalized)
    if version == 2:
        return "sha256v2:" + digest[len("sha256:"):]
    return digest


def _row(content_hash, version):
    part = {
        "part": 1,
        "path": "ir-path",
        "content_hash": content_hash,
        "content_hash_version": version,
    }
    entry = {"name_fa": "ir", "parts": [part]}
    return SimpleNamespace(
        status="telegraph_completed",
        telegram_status="sent",
        topic_pages={"ir": entry},
    )


def _client(response=None, side_effect=None):
    client = SimpleNamespace()
    if side_effect is not None:
        client.get_page = AsyncMock(side_effect=side_effect)
    else:
        client.get_page = AsyncMock(return_value=response)
    return client


@pytest.mark.asyncio
async def test_verify_slot_v1_match(monkeypatch):
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=_row(_stored_hash(1), 1)))
    client = _client(response={"path": "ir-path", "content": SNAPSHOT})
    result = await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)
    assert result["counts"] == {"MATCH": 1, "MISMATCH": 0, "UNKNOWN": 0}
    assert result["parts"][0]["status"] == "MATCH"
    assert result["parts"][0]["observed_hash"] == _stored_hash(1)


@pytest.mark.asyncio
async def test_verify_slot_v1_mismatch(monkeypatch):
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=_row(_stored_hash(1), 1)))
    changed = [{"tag": "p", "children": ["changed"]}]
    client = _client(response={"path": "ir-path", "content": changed})
    result = await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)
    assert result["counts"] == {"MATCH": 0, "MISMATCH": 1, "UNKNOWN": 0}
    assert result["parts"][0]["status"] == "MISMATCH"
    assert result["parts"][0]["observed_hash"] != _stored_hash(1)


@pytest.mark.asyncio
async def test_verify_slot_v2_match(monkeypatch):
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=_row(_stored_hash(2), 2)))
    client = _client(response={"path": "ir-path", "content": SNAPSHOT})
    result = await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)
    assert result["counts"] == {"MATCH": 1, "MISMATCH": 0, "UNKNOWN": 0}
    assert result["parts"][0]["status"] == "MATCH"
    assert result["parts"][0]["observed_hash"] == _stored_hash(2)
    assert result["parts"][0]["observed_hash"].startswith("sha256v2:")


@pytest.mark.asyncio
async def test_verify_slot_v2_mismatch(monkeypatch):
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=_row(_stored_hash(2), 2)))
    changed = [{"tag": "p", "children": ["changed"]}]
    client = _client(response={"path": "ir-path", "content": changed})
    result = await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)
    assert result["counts"] == {"MATCH": 0, "MISMATCH": 1, "UNKNOWN": 0}
    assert result["parts"][0]["status"] == "MISMATCH"
    assert result["parts"][0]["observed_hash"].startswith("sha256v2:")


@pytest.mark.asyncio
async def test_verify_slot_fetch_failure_unknown(monkeypatch):
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=_row(_stored_hash(1), 1)))
    client = _client(side_effect=RuntimeError("network down"))
    result = await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)
    assert result["counts"] == {"MATCH": 0, "MISMATCH": 0, "UNKNOWN": 1}
    assert result["parts"][0]["status"] == "UNKNOWN"
    assert result["parts"][0]["reason"] == "telegraph_fetch_failed"
    assert result["parts"][0]["observed_hash"] == ""


@pytest.mark.asyncio
async def test_verify_slot_parse_failure_unknown(monkeypatch):
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=_row(_stored_hash(1), 1)))
    client = _client(response={"path": "wrong-path", "content": SNAPSHOT})
    result = await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)
    assert result["counts"] == {"MATCH": 0, "MISMATCH": 0, "UNKNOWN": 1}
    assert result["parts"][0]["status"] == "UNKNOWN"
    assert result["parts"][0]["observed_hash"] == ""


@pytest.mark.asyncio
async def test_verify_slot_missing_hash_unknown(monkeypatch):
    row = _row(None, 1)
    row.topic_pages["ir"]["parts"][0].pop("content_hash", None)
    row.topic_pages["ir"]["parts"][0]["content_hash"] = ""
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=row))
    client = _client(response={"path": "ir-path", "content": SNAPSHOT})
    result = await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)
    assert result["counts"] == {"MATCH": 0, "MISMATCH": 0, "UNKNOWN": 1}
    assert result["parts"][0]["reason"] == "missing_stored_hash"


@pytest.mark.asyncio
async def test_verify_slot_unsupported_version_unknown(monkeypatch):
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=_row(_stored_hash(1), 3)))
    client = _client(response={"path": "ir-path", "content": SNAPSHOT})
    result = await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)
    assert result["counts"] == {"MATCH": 0, "MISMATCH": 0, "UNKNOWN": 1}
    assert result["parts"][0]["reason"] == "unsupported_stored_version"


@pytest.mark.asyncio
async def test_verify_slot_missing_row_raises(monkeypatch):
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=None))
    client = _client(response={"path": "ir-path", "content": SNAPSHOT})
    with pytest.raises(ValueError):
        await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)


@pytest.mark.asyncio
async def test_verify_slot_retired_part_skipped(monkeypatch):
    part_active = {
        "part": 1,
        "path": "ir-path",
        "content_hash": _stored_hash(1),
        "content_hash_version": 1,
    }
    part_retired = {"part": 2, "path": "ir-path-2", "retired": True}
    entry = {"name_fa": "ir", "parts": [part_active, part_retired]}
    row = SimpleNamespace(
        status="telegraph_completed",
        telegram_status="sent",
        topic_pages={"ir": entry},
    )
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=row))
    client = _client(response={"path": "ir-path", "content": SNAPSHOT})
    result = await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)
    assert result["counts"] == {"MATCH": 1, "MISMATCH": 0, "UNKNOWN": 0}
    assert len(result["parts"]) == 1


@pytest.mark.asyncio
async def test_verify_slot_empty_path_unknown(monkeypatch):
    row = _row(_stored_hash(1), 1)
    row.topic_pages["ir"]["parts"][0]["path"] = ""
    monkeypatch.setattr(vrv, "get_report_row", AsyncMock(return_value=row))
    client = _client(response={"path": "ir-path", "content": SNAPSHOT})
    result = await vrv.verify_slot_readonly(None, client, REPORT_DATE, SLOT_HOUR)
    assert result["counts"] == {"MATCH": 0, "MISMATCH": 0, "UNKNOWN": 1}
    assert result["parts"][0]["reason"] == "missing_path"
    client.get_page.assert_not_awaited()
