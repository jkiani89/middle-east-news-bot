"""Direct contract tests for Telegraph content-hash versioning (no network)."""

from __future__ import annotations

import copy

import pytest

from app.reports.telegraph_content_hash import (
    MISSING_VERSION,
    ContentHash,
    ContentHashError,
    canonical_content_hash,
    content_hash_for_version,
    ledger_expected_hash,
    normalize_nodes_v2,
    prepare_telegraph_content,
)
from app.reports.telegraph_readback import (
    READBACK_NORMALIZATION_VERSION,
    UNKNOWN,
    VERIFIED_MATCH,
    VERIFIED_MISMATCH,
    normalization_label,
    verify_readback,
)

DIGEST = "a" * 64
V1_VALUE = "sha256:" + DIGEST
V2_VALUE = "sha256v2:" + DIGEST


def _nodes() -> list[dict]:
    return [
        {"tag": "p", "children": ["متن"]},
        {
            "tag": "p",
            "children": [
                "بخش: ",
                {"tag": "a", "attrs": {"href": "https://example.test/x"}, "children": ["لینک"]},
            ],
        },
    ]


def test_contenthash_from_stored_validation_table():
    digest = "b" * 64
    v1 = "sha256:" + digest
    v2 = "sha256v2:" + digest

    assert ContentHash.from_stored(v1, MISSING_VERSION).version == 1
    assert ContentHash.from_stored(v1, 1).version == 1
    assert ContentHash.from_stored(v2, 2).version == 2

    with pytest.raises(ContentHashError) as exc:
        ContentHash.from_stored(v2, MISSING_VERSION)
    assert exc.value.reason == "hash_version_prefix_mismatch"

    with pytest.raises(ContentHashError) as exc:
        ContentHash.from_stored(v1, 2)
    assert exc.value.reason == "hash_version_prefix_mismatch"

    with pytest.raises(ContentHashError) as exc:
        ContentHash.from_stored(v2, 1)
    assert exc.value.reason == "hash_version_prefix_mismatch"

    for version in (None, True, False, "2", 0, 3, "x"):
        with pytest.raises(ContentHashError) as exc:
            ContentHash.from_stored(v1, version)
        assert exc.value.reason == "invalid_hash_version"


def test_contenthash_prefix_mismatch_all_paths():
    digest = "c" * 64
    v1 = "sha256:" + digest
    v2 = "sha256v2:" + digest

    cases = [
        (v2, MISSING_VERSION, "hash_version_prefix_mismatch"),
        (v1, 2, "hash_version_prefix_mismatch"),
        (v2, 1, "hash_version_prefix_mismatch"),
    ]
    for value, version, reason in cases:
        with pytest.raises(ContentHashError) as exc:
            ContentHash.from_stored(value, version)
        assert exc.value.reason == reason


def test_contenthash_rejects_bool_as_version():
    digest = "d" * 64
    v1 = "sha256:" + digest

    for version in (True, False):
        with pytest.raises(ContentHashError) as exc:
            ContentHash.from_stored(v1, version)
        assert exc.value.reason == "invalid_hash_version"

    with pytest.raises(ContentHashError) as exc:
        ContentHash(value=v1, version=True)
    assert exc.value.reason == "invalid_hash_version"

    with pytest.raises(ContentHashError) as exc:
        ContentHash(value=v1, version=False)
    assert exc.value.reason == "invalid_hash_version"


def test_contenthash_reason_precedence():
    digest = "e" * 64
    v1 = "sha256:" + digest
    v2 = "sha256v2:" + digest

    # Missing/empty/non-string hash wins over an invalid version.
    for bad_hash in (None, "", "   "):
        with pytest.raises(ContentHashError) as exc:
            ContentHash.from_stored(bad_hash, True)
        assert exc.value.reason == "missing_expected_hash"

    # Malformed string hash wins over an invalid version.
    with pytest.raises(ContentHashError) as exc:
        ContentHash.from_stored("sha256:ZZZ", 3)
    assert exc.value.reason == "invalid_expected_hash"

    # Invalid version before prefix mismatch.
    with pytest.raises(ContentHashError) as exc:
        ContentHash.from_stored(v2, 3)
    assert exc.value.reason == "invalid_hash_version"

    # Prefix mismatch after version is known to be valid.
    with pytest.raises(ContentHashError) as exc:
        ContentHash.from_stored(v1, 2)
    assert exc.value.reason == "hash_version_prefix_mismatch"


def test_normalization_labels():
    assert normalization_label(1) == READBACK_NORMALIZATION_VERSION == 1
    assert normalization_label(2) == 2

    with pytest.raises(ContentHashError) as exc:
        normalization_label(3)
    assert exc.value.reason == "invalid_hash_version"


def test_normalize_nodes_v2_merge_rules():
    nodes = [
        {
            "tag": "p",
            "children": [
                "a",
                "b",
                {"tag": "span", "children": ["x", "y"]},
                ["m", "n"],
                "z",
                "",
            ],
        }
    ]
    result = normalize_nodes_v2(nodes)
    assert result == [
        {
            "tag": "p",
            "children": [
                "ab",
                {"tag": "span", "children": ["xy"]},
                ["mn"],
                "z",
            ],
        }
    ]

    # A single string stays unchanged.
    assert normalize_nodes_v2([{"tag": "p", "children": ["s"]}]) == [
        {"tag": "p", "children": ["s"]}
    ]

    # Merge does not cross a non-string item.
    assert normalize_nodes_v2([{"tag": "p", "children": ["a", {"tag": "b", "children": ["x"]}, "b"]}]) == [
        {"tag": "p", "children": ["a", {"tag": "b", "children": ["x"]}, "b"]}
    ]

    # Empty strings take part in the merge.
    assert normalize_nodes_v2([{"tag": "p", "children": ["", "b"]}]) == [
        {"tag": "p", "children": ["b"]}
    ]
    assert normalize_nodes_v2([{"tag": "p", "children": ["a", ""]}]) == [
        {"tag": "p", "children": ["a"]}
    ]
    assert normalize_nodes_v2([{"tag": "p", "children": [""]}]) == [
        {"tag": "p", "children": [""]}
    ]

    # Nested lists merge only inside their own list.
    assert normalize_nodes_v2([{"tag": "p", "children": [["a", "b"], "c"]}]) == [
        {"tag": "p", "children": [["ab"], "c"]}
    ]


def test_prepared_v2_and_readback_v2():
    nodes = [
        {"tag": "h4", "children": ["عنوان"]},
        {"tag": "p", "children": [{"tag": "strong", "children": ["متن"]}, " ادامه"]},
        {
            "tag": "p",
            "children": [
                {
                    "tag": "a",
                    "attrs": {"href": "https://example.com", "target": "_blank"},
                    "children": ["لینک"],
                }
            ],
        },
    ]
    prepared = prepare_telegraph_content(nodes)
    prepared_nodes = prepared.to_nodes()
    pair = content_hash_for_version(prepared_nodes, version=2)
    assert pair.value.startswith("sha256v2:")
    assert pair.version == 2

    # Readback form carries the Telegraph-side differences that v2 normalizes.
    readback_nodes = copy.deepcopy(nodes)
    readback_nodes[0]["attrs"] = {"id": "عنوان"}
    verification = verify_readback(readback_nodes, expected=pair)
    assert verification.status == VERIFIED_MATCH
    assert verification.content_hash_version == 2
    assert verification.normalization_version == 2

    # A raw None content is reported as missing before normalization.
    result = verify_readback(None, expected=pair)
    assert result.status == UNKNOWN
    assert result.reason == "content_missing"

    # A non-dict list item fails strict validation.
    result = verify_readback([None], expected=pair)
    assert result.status == UNKNOWN
    assert result.reason == "node_not_object"

    # An empty object is kept and therefore changes the v2 digest.
    result = verify_readback([{"tag": "p", "children": ["متن"]}, {}], expected=pair)
    assert result.status == VERIFIED_MISMATCH


def test_digest_equality_rules():
    plain_nodes = [
        {"tag": "h4", "children": ["عنوان"]},
        {"tag": "p", "children": ["متن"]},
    ]
    v1_digest = canonical_content_hash(plain_nodes).split(":", 1)[1]
    v2_digest = content_hash_for_version(plain_nodes, version=2).value.split(":", 1)[1]
    assert v1_digest == v2_digest

    # strong changes the v2 projection.
    strong_nodes = [{"tag": "p", "children": [{"tag": "strong", "children": ["x"]}]}]
    assert (
        canonical_content_hash(strong_nodes).split(":", 1)[1]
        != content_hash_for_version(strong_nodes, version=2).value.split(":", 1)[1]
    )

    # An h4 with a non-empty id changes the v2 projection.
    h4_nodes = [{"tag": "h4", "attrs": {"id": "عنوان"}, "children": ["عنوان"]}]
    assert (
        canonical_content_hash(h4_nodes).split(":", 1)[1]
        != content_hash_for_version(h4_nodes, version=2).value.split(":", 1)[1]
    )

    # An h4 with an empty id does not change the projection.
    h4_empty_nodes = [{"tag": "h4", "attrs": {"id": ""}, "children": ["عنوان"]}]
    assert (
        canonical_content_hash(h4_empty_nodes).split(":", 1)[1]
        == content_hash_for_version(h4_empty_nodes, version=2).value.split(":", 1)[1]
    )

    # a.target="_blank" changes the v2 projection.
    a_nodes = [
        {
            "tag": "p",
            "children": [
                {"tag": "a", "attrs": {"href": "https://example.com", "target": "_blank"}, "children": ["لینک"]}
            ],
        }
    ]
    assert (
        canonical_content_hash(a_nodes).split(":", 1)[1]
        != content_hash_for_version(a_nodes, version=2).value.split(":", 1)[1]
    )

    # Nested strong changes the projection at a deeper level.
    nested_nodes = [{"tag": "div", "children": [{"tag": "p", "children": [{"tag": "strong", "children": ["x"]}]}]}]
    assert (
        canonical_content_hash(nested_nodes).split(":", 1)[1]
        != content_hash_for_version(nested_nodes, version=2).value.split(":", 1)[1]
    )


def test_negative_cases_are_mismatches():
    nodes = [{"tag": "p", "children": ["متن"]}]
    pair = content_hash_for_version(nodes, version=2)

    variants = [
        [{"tag": "p", "children": ["متن دیگر"]}],
        [{"tag": "p", "attrs": {"class": "x"}, "children": ["متن"]}],
        [{"tag": "span", "children": ["متن"]}],
        [{"tag": "p", "children": ["متن", "اضافه"]}],
    ]
    for variant in variants:
        assert verify_readback(variant, expected=pair).status == VERIFIED_MISMATCH

    href_nodes = [
        {
            "tag": "p",
            "children": [{"tag": "a", "attrs": {"href": "https://example.com/a"}, "children": ["لینک"]}],
        }
    ]
    href_pair = content_hash_for_version(href_nodes, version=2)
    wrong_href = copy.deepcopy(href_nodes)
    wrong_href[0]["children"][0]["attrs"]["href"] = "https://example.com/b"
    assert verify_readback(wrong_href, expected=href_pair).status == VERIFIED_MISMATCH

    target_nodes = [
        {
            "tag": "p",
            "children": [{"tag": "a", "attrs": {"href": "https://example.com/a", "target": "_self"}, "children": ["لینک"]}],
        }
    ]
    assert verify_readback(target_nodes, expected=href_pair).status == VERIFIED_MISMATCH


def test_ledger_hash_conversion():
    nodes = _nodes()
    pair_v2 = content_hash_for_version(nodes, version=2)
    digest = pair_v2.value.split(":", 1)[1]
    assert ledger_expected_hash(pair_v2) == "sha256:" + digest

    pair_v1 = ContentHash(value=canonical_content_hash(nodes), version=1)
    assert ledger_expected_hash(pair_v1) == canonical_content_hash(nodes)

    # Non-ContentHash input is rejected.
    with pytest.raises(ContentHashError):
        ledger_expected_hash("sha256:" + digest)

    # Invalid raw values are rejected before any Ledger value is built.
    with pytest.raises(ContentHashError) as exc:
        ContentHash.from_stored("sha256v2:" + "G" * 64, 2)
    assert exc.value.reason == "invalid_expected_hash"

    with pytest.raises(ContentHashError) as exc:
        ContentHash.from_stored("sha256:" + "A" * 63, 1)
    assert exc.value.reason == "invalid_expected_hash"

    with pytest.raises(ContentHashError) as exc:
        ContentHash.from_stored("sha256v2:" + "A" * 64, 1)
    assert exc.value.reason == "invalid_expected_hash"
