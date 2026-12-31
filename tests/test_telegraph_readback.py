"""Strict, fail-closed Telegraph readback verification tests (no network)."""

from __future__ import annotations

import copy
import json
import unicodedata

import pytest

from app.reports.telegraph_content_hash import (
    canonical_content_hash,
    canonical_hash_from_snapshot,
)
from app.reports.telegraph_readback import (
    READBACK_NORMALIZATION_VERSION,
    READBACK_STATUSES,
    UNKNOWN,
    UNSUPPORTED,
    VERIFIED_MATCH,
    VERIFIED_MISMATCH,
    ReadbackFormatError,
    canonicalize_readback,
    normalize_readback_nodes,
    verify_page_readback,
    verify_readback,
)


def _nodes() -> list[dict]:
    return [
        {"tag": "p", "children": ["متن اصلی خبر"]},
        {
            "tag": "p",
            "children": [
                "بخش‌های این موضوع: ",
                {
                    "tag": "a",
                    "attrs": {"href": "https://example.test/a?x=1&y=2"},
                    "children": ["لینک"],
                },
            ],
        },
        {"tag": "p", "children": ["📑 فهرست کامل گزارش"]},
        {"tag": "p", "children": ["شناسه: 20261117T2000|ir|1|sha1:abc"]},
    ]


def _expected(nodes: list[dict] | None = None) -> str:
    return canonical_content_hash(nodes if nodes is not None else _nodes())


def _reverse_keys(value):
    if isinstance(value, dict):
        return {key: _reverse_keys(value[key]) for key in reversed(list(value))}
    if isinstance(value, list):
        return [_reverse_keys(item) for item in value]
    return value


def _single_node(text: str) -> list[dict]:
    return [{"tag": "p", "children": [text]}]


def test_readback_statuses_are_exactly_the_four_contract_states():
    assert READBACK_STATUSES == {
        VERIFIED_MATCH,
        VERIFIED_MISMATCH,
        UNKNOWN,
        UNSUPPORTED,
    }


def test_exact_nodes_match_and_use_the_existing_hash_contract():
    nodes = _nodes()
    result = verify_readback(nodes, expected_hash=_expected(nodes))

    assert result.status == VERIFIED_MATCH
    assert result.reason == "canonical_hash_equal"
    assert result.expected_hash == result.observed_hash == _expected(nodes)
    assert result.nodes == nodes
    assert result.checked_at


def test_key_order_and_unicode_escape_are_syntax_only():
    nodes = _nodes()
    raw = json.dumps(_reverse_keys(nodes), ensure_ascii=True)

    result = verify_readback(raw, expected_hash=_expected(nodes))

    assert result.status == VERIFIED_MATCH
    assert result.observed_hash == _expected(nodes)


def test_unicode_nfc_and_nfd_are_not_treated_as_equal():
    base = "\u00e9"
    composed = _single_node(unicodedata.normalize("NFC", base))
    decomposed = _single_node(unicodedata.normalize("NFD", base))
    assert composed != decomposed

    result = verify_readback(decomposed, expected_hash=_expected(composed))

    assert result.status == VERIFIED_MISMATCH


def test_real_text_change_is_a_verified_mismatch():
    expected_nodes = _nodes()
    changed = copy.deepcopy(expected_nodes)
    changed[0]["children"] = ["متن اصلی خبر تغییر کرد"]

    result = verify_readback(changed, expected_hash=_expected(expected_nodes))

    assert result.status == VERIFIED_MISMATCH
    assert result.reason == "canonical_hash_mismatch"
    assert result.observed_hash.startswith("sha256:")
    assert result.observed_hash != result.expected_hash
    assert result.nodes == changed


def test_navigation_change_is_a_verified_mismatch():
    expected_nodes = _nodes()
    changed = copy.deepcopy(expected_nodes)
    changed[1]["children"][1]["attrs"]["href"] = "https://example.test/other"

    result = verify_readback(changed, expected_hash=_expected(expected_nodes))

    assert result.status == VERIFIED_MISMATCH


def test_missing_or_changed_footer_is_a_verified_mismatch():
    expected_nodes = _nodes()
    missing_footer = copy.deepcopy(expected_nodes[:-1])
    changed_footer = copy.deepcopy(expected_nodes)
    changed_footer[-1]["children"] = ["فوتر تغییر کرد"]

    for changed in (missing_footer, changed_footer):
        result = verify_readback(changed, expected_hash=_expected(expected_nodes))
        assert result.status == VERIFIED_MISMATCH


def test_empty_nodes_are_not_dropped_before_hash_comparison():
    expected_nodes = _nodes()
    changed = copy.deepcopy(expected_nodes)
    changed.append({})

    result = verify_readback(changed, expected_hash=_expected(expected_nodes))

    assert result.status == VERIFIED_MISMATCH
    assert result.nodes == changed
    assert canonical_hash_from_snapshot(changed) != canonical_hash_from_snapshot(expected_nodes)


def test_canonical_hash_from_snapshot_keeps_empty_nodes_visible():
    assert canonical_hash_from_snapshot([{}]) != canonical_hash_from_snapshot([])


def test_html_readback_is_unsupported_without_an_adapter():
    result = verify_readback("<p>متن</p>", expected_hash=_expected())

    assert result.status == UNSUPPORTED
    assert result.reason == "html_readback_unsupported"
    assert result.observed_hash == ""
    assert result.nodes is None


def test_html_entities_are_not_decoded_for_hash_comparison():
    expected_nodes = _single_node("A & B")
    entity_nodes = _single_node("A &amp; B")

    changed = verify_readback(entity_nodes, expected_hash=_expected(expected_nodes))
    literal = verify_readback(
        entity_nodes,
        expected_hash=_expected(entity_nodes),
    )

    assert changed.status == VERIFIED_MISMATCH
    assert literal.status == VERIFIED_MATCH


def test_strict_json_parser_rejects_non_json_values_and_duplicate_keys():
    cases = [
        '[{"tag": "p", "children": [NaN]}]',
        '[{"tag": "p", "children": [Infinity]}]',
        '[{"tag": "p", "tag": "p"}]',
        '{"tag": "p"}',
        "[1]",
        '[{"tag": "p", "children": [1e999]}]',
    ]
    for raw in cases:
        result = verify_readback(raw, expected_hash=_expected())
        assert result.status == UNKNOWN, raw
        assert result.observed_hash == "", raw
        assert result.nodes is None, raw


def test_non_finite_python_values_and_missing_content_are_unknown():
    for raw in (None, [], [{"tag": "p", "children": [float("nan")]}]):
        result = verify_readback(raw, expected_hash=_expected())
        if raw == []:
            assert result.status == VERIFIED_MISMATCH
        else:
            assert result.status == UNKNOWN


def test_page_response_path_must_be_present_and_exact():
    nodes = _nodes()
    expected = _expected(nodes)
    cases = [
        {"content": nodes},
        {"path": "", "content": nodes},
        {"path": "other-path", "content": nodes},
        {"path": "ir-path"},
        {"path": "ir-path", "content": None},
        [],
    ]
    for response in cases:
        result = verify_page_readback(response, expected_path="ir-path", expected_hash=expected)
        assert result.status == UNKNOWN, response
        assert result.observed_hash == "", response


def test_missing_and_malformed_expected_hash_are_distinct():
    nodes = _nodes()

    missing = verify_readback(nodes, expected_hash="")
    malformed = verify_readback(nodes, expected_hash="sha1:abc")
    missing_page = verify_page_readback(
        {"path": "ir-path", "content": nodes},
        expected_path="ir-path",
        expected_hash="",
    )

    assert missing.status == UNSUPPORTED
    assert missing.reason == "missing_expected_hash"
    assert missing.observed_hash == ""
    assert missing_page.status == UNSUPPORTED
    assert malformed.status == UNKNOWN
    assert malformed.reason == "invalid_expected_hash"
    assert malformed.observed_hash == ""


def test_canonicalize_readback_accepts_only_json_node_lists():
    nodes = _nodes()
    assert canonicalize_readback(json.dumps(nodes, ensure_ascii=True)) == nodes
    with pytest.raises(ReadbackFormatError) as excinfo:
        canonicalize_readback("<p>html</p>")
    assert excinfo.value.status == UNSUPPORTED
    with pytest.raises(ReadbackFormatError) as excinfo:
        canonicalize_readback(b"<p>html</p>")
    assert excinfo.value.status == UNKNOWN


def test_index_content_helper_does_not_decode_entities_or_accept_html():
    from app.reports.telegraph_report import _canonical_page_content

    entity_nodes = _single_node("A &amp; B")
    assert _canonical_page_content(entity_nodes) == entity_nodes
    assert _canonical_page_content("<p>HTML</p>") is None


def test_hash_definition_is_unchanged_golden():
    assert (
        canonical_content_hash([{"tag": "b", "children": ["x"]}])
        == "sha256:8077ddc6a7b52ca57639780c8698ae7d4a6d494eb563f026b32d51df0fcbd4e7"
    )
    assert READBACK_NORMALIZATION_VERSION == 1


def test_normalize_h4_auto_id_matches_prepared():
    prepared = [{"tag": "h4", "children": ["عنوان فارسی"]}]
    readback = copy.deepcopy(prepared)
    readback[0]["attrs"] = {"id": "عنوان-فارسی"}

    assert normalize_readback_nodes(readback) == prepared
    assert verify_readback(readback, expected_hash=_expected(prepared)).status == VERIFIED_MATCH


def test_normalize_strong_to_b_matches_prepared():
    prepared = [{"tag": "p", "children": ["متن ", {"tag": "b", "children": ["پررنگ"]}]}]
    readback = copy.deepcopy(prepared)
    readback[0]["children"][1]["tag"] = "strong"

    assert verify_readback(readback, expected_hash=_expected(prepared)).status == VERIFIED_MATCH


def test_normalize_a_target_blank_matches_prepared():
    prepared = [
        {
            "tag": "p",
            "children": [
                {
                    "tag": "a",
                    "attrs": {"href": "https://example.test/x"},
                    "children": ["لینک"],
                }
            ],
        }
    ]
    readback = copy.deepcopy(prepared)
    readback[0]["children"][0]["attrs"]["target"] = "_blank"

    assert verify_readback(readback, expected_hash=_expected(prepared)).status == VERIFIED_MATCH


def test_adjacent_string_children_are_not_merged_by_readback_normalisation():
    # Telegraph merges adjacent strings, but a readback-only merge is not
    # hash-preserving for prepared snapshots that contain adjacent strings.
    prepared_split = [{"tag": "p", "children": ["🕒 زمان انتشار: ", "2026-12-31"]}]
    readback_merged = [{"tag": "p", "children": ["🕒 زمان انتشار: 2026-12-31"]}]

    assert verify_readback(readback_merged, expected_hash=_expected(prepared_split)).status == VERIFIED_MISMATCH
    # An identical snapshot still matches: normalisation must be a no-op on it.
    assert verify_readback(prepared_split, expected_hash=_expected(prepared_split)).status == VERIFIED_MATCH


def test_normalize_rejects_changed_h4_text():
    prepared = [{"tag": "h4", "children": ["عنوان اصلی"]}]
    readback = [{"tag": "h4", "attrs": {"id": "عنوان-دیگر"}, "children": ["عنوان دیگر"]}]

    assert verify_readback(readback, expected_hash=_expected(prepared)).status == VERIFIED_MISMATCH


def test_normalize_rejects_h4_with_unknown_attr():
    prepared = [{"tag": "h4", "children": ["عنوان"]}]
    readback = [{"tag": "h4", "attrs": {"id": "عنوان", "class": "x"}, "children": ["عنوان"]}]

    assert verify_readback(readback, expected_hash=_expected(prepared)).status == VERIFIED_MISMATCH


def test_normalize_rejects_non_string_or_empty_h4_id():
    prepared = [{"tag": "h4", "children": ["عنوان"]}]
    for bad_id in (1, ""):
        readback = [{"tag": "h4", "attrs": {"id": bad_id}, "children": ["عنوان"]}]
        assert verify_readback(readback, expected_hash=_expected(prepared)).status == VERIFIED_MISMATCH


def test_normalize_does_not_strip_attrs_from_other_tags():
    prepared = [{"tag": "p", "children": ["متن"]}]
    readback = [{"tag": "p", "attrs": {"id": "متن"}, "children": ["متن"]}]

    assert verify_readback(readback, expected_hash=_expected(prepared)).status == VERIFIED_MISMATCH


def test_normalize_rejects_changed_href():
    prepared = [
        {
            "tag": "p",
            "children": [
                {
                    "tag": "a",
                    "attrs": {"href": "https://example.test/a"},
                    "children": ["لینک"],
                }
            ],
        }
    ]
    readback = copy.deepcopy(prepared)
    readback[0]["children"][0]["attrs"]["href"] = "https://example.test/b"
    readback[0]["children"][0]["attrs"]["target"] = "_blank"

    assert verify_readback(readback, expected_hash=_expected(prepared)).status == VERIFIED_MISMATCH


def test_normalize_rejects_non_blank_target():
    prepared = [
        {
            "tag": "p",
            "children": [
                {
                    "tag": "a",
                    "attrs": {"href": "https://example.test/a"},
                    "children": ["لینک"],
                }
            ],
        }
    ]
    readback = copy.deepcopy(prepared)
    readback[0]["children"][0]["attrs"]["target"] = "_self"

    assert verify_readback(readback, expected_hash=_expected(prepared)).status == VERIFIED_MISMATCH


def test_normalize_rejects_removed_or_added_nodes_and_order_change():
    prepared = [
        {"tag": "p", "children": ["یک"]},
        {"tag": "p", "children": ["دو"]},
    ]
    reordered = list(reversed(copy.deepcopy(prepared)))
    removed = copy.deepcopy(prepared[:1])
    added = copy.deepcopy(prepared) + [{"tag": "p", "children": ["سه"]}]
    for variant in (reordered, removed, added):
        assert verify_readback(variant, expected_hash=_expected(prepared)).status == VERIFIED_MISMATCH


def test_normalize_does_not_change_input_snapshot():
    readback = [{"tag": "h4", "attrs": {"id": "x"}, "children": ["عنوان"]}]
    original = copy.deepcopy(readback)
    normalize_readback_nodes(readback)
    assert readback == original
