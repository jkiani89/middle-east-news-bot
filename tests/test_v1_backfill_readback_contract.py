"""Unit tests for the V1 readback hash contract used by the backfill."""

from __future__ import annotations

from app.reports.telegraph_readback import (
    UNKNOWN,
    UNSUPPORTED,
    canonical_hash_from_snapshot,
    normalize_readback_nodes,
    readback_page_snapshot,
    verify_page_readback,
)

PATH = "example-page"


def _page(content):
    return {"path": PATH, "content": content}


def test_h4_generated_id_normalizes():
    prepared = [{"tag": "h4", "children": ["عنوان"]}]
    live = [{"tag": "h4", "attrs": {"id": "عنوان"}, "children": ["عنوان"]}]
    expected = canonical_hash_from_snapshot(normalize_readback_nodes(prepared))
    result = verify_page_readback(_page(live), expected_path=PATH, expected_hash=expected)
    assert result.status == "VERIFIED_MATCH"


def test_strong_to_b_normalizes():
    prepared = [{"tag": "p", "children": [{"tag": "b", "children": ["متن"]}]}]
    live = [{"tag": "p", "children": [{"tag": "strong", "children": ["متن"]}]}]
    expected = canonical_hash_from_snapshot(normalize_readback_nodes(prepared))
    result = verify_page_readback(_page(live), expected_path=PATH, expected_hash=expected)
    assert result.status == "VERIFIED_MATCH"


def test_anchor_target_blank_normalizes():
    prepared = [{"tag": "a", "attrs": {"href": "https://example.com"}, "children": ["لینک"]}]
    live = [{"tag": "a", "attrs": {"href": "https://example.com", "target": "_blank"}, "children": ["لینک"]}]
    expected = canonical_hash_from_snapshot(normalize_readback_nodes(prepared))
    result = verify_page_readback(_page(live), expected_path=PATH, expected_hash=expected)
    assert result.status == "VERIFIED_MATCH"


def test_unchanged_content_matches():
    nodes = [{"tag": "p", "children": ["متن"]}]
    expected = canonical_hash_from_snapshot(normalize_readback_nodes(nodes))
    result = verify_page_readback(_page(nodes), expected_path=PATH, expected_hash=expected)
    assert result.status == "VERIFIED_MATCH"


def test_malformed_readback_is_not_verified():
    expected = canonical_hash_from_snapshot(normalize_readback_nodes([{"tag": "p", "children": ["متن"]}]))
    result = verify_page_readback(_page(None), expected_path=PATH, expected_hash=expected)
    assert result.status in {UNKNOWN, UNSUPPORTED}


def test_response_path_mismatch_is_not_verified():
    expected = canonical_hash_from_snapshot(normalize_readback_nodes([{"tag": "p", "children": ["متن"]}]))
    result = verify_page_readback({"path": "other-page", "content": [{"tag": "p", "children": ["متن"]}]}, expected_path=PATH, expected_hash=expected)
    assert result.status == UNKNOWN
    assert result.reason == "response_path_mismatch"


def test_official_readback_hash_matches_proposed_calculation():
    live = [{"tag": "h4", "attrs": {"id": "عنوان"}, "children": ["عنوان"]}]
    snapshot = readback_page_snapshot(_page(live), PATH)
    proposed = canonical_hash_from_snapshot(normalize_readback_nodes(snapshot))
    assert proposed == canonical_hash_from_snapshot(normalize_readback_nodes(live))
