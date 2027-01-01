"""Mocked readback tests for _verify_live_parts (no network, no credentials)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from audit_historical_telegraph_slot import _verify_live_parts  # noqa: E402

from app.reports.telegraph_content_hash import content_hash_for_version  # noqa: E402

NODES = [{"tag": "p", "children": ["hello"]}]


def _pages_with_hash(hash_value: str, version: int) -> dict:
    return {
        "k": {
            "parts": [
                {
                    "part": 1,
                    "path": "page-path",
                    "content_hash": hash_value,
                    "content_hash_version": version,
                    "retired": False,
                }
            ]
        }
    }


class FakeClient:
    def __init__(self, *, page_content, list_exc=None, get_exc=None, complete=True, pages=None):
        self._page_content = page_content
        self._list_exc = list_exc
        self._get_exc = get_exc
        self._complete = complete
        self._pages = pages if pages is not None else [{"path": "page-path", "title": "t"}]

    async def list_pages_until_end(self):
        if self._list_exc is not None:
            raise self._list_exc
        return (self._pages, self._complete)

    async def get_page(self, path, return_content=False):
        if self._get_exc is not None:
            raise self._get_exc
        return {"path": path, "content": self._page_content}


@pytest.mark.asyncio
async def test_verified_match():
    pair = content_hash_for_version(NODES, version=2)
    client = FakeClient(page_content=NODES)
    pages = _pages_with_hash(pair.value, 2)
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["listing_complete"] is True
    assert result["all_verified"] is True
    assert result["parts"][0]["status"] == "VERIFIED_MATCH"


@pytest.mark.asyncio
async def test_verified_mismatch():
    pair = content_hash_for_version(NODES, version=2)
    other = [{"tag": "p", "children": ["different"]}]
    client = FakeClient(page_content=other)
    pages = _pages_with_hash(pair.value, 2)
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "VERIFIED_MISMATCH"


@pytest.mark.asyncio
async def test_unsupported_missing_hash():
    client = FakeClient(page_content=NODES)
    pages = {
        "k": {"parts": [{"part": 1, "path": "page-path", "content_hash": "", "content_hash_version": None, "retired": False}]}
    }
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "UNSUPPORTED"


@pytest.mark.asyncio
async def test_unknown_on_get_page_error():
    pair = content_hash_for_version(NODES, version=2)
    client = FakeClient(page_content=NODES, get_exc=RuntimeError("boom"))
    pages = _pages_with_hash(pair.value, 2)
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "UNKNOWN"
    assert "readback_failed" in result["parts"][0]["reason"]


@pytest.mark.asyncio
async def test_listing_incomplete_marks_unknown():
    pair = content_hash_for_version(NODES, version=2)
    client = FakeClient(page_content=NODES, complete=False)
    pages = _pages_with_hash(pair.value, 2)
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["listing_complete"] is False
    assert result["parts"][0]["status"] == "UNKNOWN"


@pytest.mark.asyncio
async def test_listing_exception_marks_unknown():
    pair = content_hash_for_version(NODES, version=2)
    client = FakeClient(page_content=NODES, list_exc=RuntimeError("list boom"))
    pages = _pages_with_hash(pair.value, 2)
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "UNKNOWN"


@pytest.mark.asyncio
async def test_malformed_response_unknown():
    pair = content_hash_for_version(NODES, version=2)
    client = FakeClient(page_content=None)
    pages = _pages_with_hash(pair.value, 2)
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "UNKNOWN"


@pytest.mark.asyncio
async def test_missing_path_unknown():
    pair = content_hash_for_version(NODES, version=2)
    client = FakeClient(page_content=NODES)
    pages = {
        "k": {"parts": [{"part": 1, "path": "", "content_hash": pair.value, "content_hash_version": 2, "retired": False}]}
    }
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "UNKNOWN"
    assert result["parts"][0]["reason"] == "missing_path"


@pytest.mark.asyncio
async def test_listing_path_missing_unknown():
    pair = content_hash_for_version(NODES, version=2)
    client = FakeClient(page_content=NODES, pages=[])  # listed pages empty
    pages = _pages_with_hash(pair.value, 2)
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "UNKNOWN"
    assert result["parts"][0]["reason"] == "listing_path_missing"


@pytest.mark.asyncio
async def test_listing_path_not_unique_unknown():
    pair = content_hash_for_version(NODES, version=2)
    client = FakeClient(page_content=NODES, pages=[{"path": "page-path"}, {"path": "page-path"}])
    pages = _pages_with_hash(pair.value, 2)
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "UNKNOWN"
    assert result["parts"][0]["reason"] == "listing_path_not_unique"


@pytest.mark.asyncio
async def test_invalid_hash_version_unknown():
    # A well-formed hash with an invalid version should be UNKNOWN, not UNSUPPORTED.
    client = FakeClient(page_content=NODES)
    pages = {
        "k": {"parts": [{"part": 1, "path": "page-path", "content_hash": "sha256:" + "a" * 64, "content_hash_version": 9, "retired": False}]}
    }
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "UNKNOWN"


@pytest.mark.asyncio
async def test_invalid_expected_hash_unknown():
    client = FakeClient(page_content=NODES)
    pages = {
        "k": {"parts": [{"part": 1, "path": "page-path", "content_hash": "not-a-hash", "content_hash_version": 2, "retired": False}]}
    }
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "UNKNOWN"


@pytest.mark.asyncio
async def test_v1_verified_match():
    from app.reports.telegraph_content_hash import canonical_hash_from_snapshot
    from app.reports.telegraph_readback import normalize_readback_nodes
    normalized = normalize_readback_nodes(NODES)
    observed = canonical_hash_from_snapshot(normalized)
    # observed is "sha256:<digest>"
    client = FakeClient(page_content=NODES)
    pages = {
        "k": {"parts": [{"part": 1, "path": "page-path", "content_hash": observed, "content_hash_version": 1, "retired": False}]}
    }
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "VERIFIED_MATCH"


@pytest.mark.asyncio
async def test_v1_verified_mismatch():
    from app.reports.telegraph_content_hash import canonical_hash_from_snapshot
    from app.reports.telegraph_readback import normalize_readback_nodes
    normalized = normalize_readback_nodes(NODES)
    observed = canonical_hash_from_snapshot(normalized)
    other = [{"tag": "p", "children": ["different"]}]
    client = FakeClient(page_content=other)
    pages = {
        "k": {"parts": [{"part": 1, "path": "page-path", "content_hash": observed, "content_hash_version": 1, "retired": False}]}
    }
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "VERIFIED_MISMATCH"


@pytest.mark.asyncio
async def test_empty_listed_marks_unknown():
    pair = content_hash_for_version(NODES, version=2)
    client = FakeClient(page_content=NODES, pages=[])
    pages = _pages_with_hash(pair.value, 2)
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["listing_complete"] is True
    assert result["parts"][0]["status"] == "UNKNOWN"
    assert result["parts"][0]["reason"] == "listing_path_missing"


@pytest.mark.asyncio
async def test_get_page_response_path_mismatch_unknown():
    pair = content_hash_for_version(NODES, version=2)
    # client returns a page with a different path
    class PathMismatchClient(FakeClient):
        async def get_page(self, path, return_content=False):
            return {"path": "other-path", "content": NODES}
    client = PathMismatchClient(page_content=NODES)
    pages = _pages_with_hash(pair.value, 2)
    result = await _verify_live_parts(client, pages, ["k"])
    assert result["parts"][0]["status"] == "UNKNOWN"
    assert "path_mismatch" in result["parts"][0]["reason"] or "response_path" in result["parts"][0]["reason"]


@pytest.mark.asyncio
async def test_retired_part_skipped():
    pair = content_hash_for_version(NODES, version=2)
    client = FakeClient(page_content=NODES)
    pages = {
        "k": {"parts": [
            {"part": 1, "path": "page-path", "content_hash": pair.value, "content_hash_version": 2, "retired": True},
        ]}
    }
    result = await _verify_live_parts(client, pages, ["k"])
    # retired parts are skipped in _initial_live_parts (part.get retired) -> no rows
    assert result["parts"] == []
