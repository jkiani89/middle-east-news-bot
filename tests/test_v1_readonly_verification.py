"""Tests for read-only content-hash verification helpers."""

from app.reports.v1_readonly_verification import MATCH, MISMATCH, UNKNOWN, classify_part


def test_classify_v1_match():
    status, reason = classify_part(
        stored_hash="sha256:abc",
        stored_version=1,
        observed_hash="sha256:abc",
        fetch_ok=True,
        parse_ok=True,
    )
    assert status == MATCH
    assert reason == "canonical_hash_match"


def test_classify_v1_mismatch():
    status, reason = classify_part(
        stored_hash="sha256:abc",
        stored_version=1,
        observed_hash="sha256:def",
        fetch_ok=True,
        parse_ok=True,
    )
    assert status == MISMATCH
    assert reason == "canonical_hash_mismatch"


def test_classify_v2_match():
    status, reason = classify_part(
        stored_hash="sha256v2:abc",
        stored_version=2,
        observed_hash="sha256v2:abc",
        fetch_ok=True,
        parse_ok=True,
    )
    assert status == MATCH
    assert reason == "canonical_hash_match"


def test_classify_v2_mismatch():
    status, reason = classify_part(
        stored_hash="sha256v2:abc",
        stored_version=2,
        observed_hash="sha256v2:def",
        fetch_ok=True,
        parse_ok=True,
    )
    assert status == MISMATCH
    assert reason == "canonical_hash_mismatch"


def test_classify_unknown_missing_hash():
    status, reason = classify_part(
        stored_hash="",
        stored_version=1,
        observed_hash="sha256:def",
        fetch_ok=True,
        parse_ok=True,
    )
    assert status == UNKNOWN
    assert reason == "missing_stored_hash"


def test_classify_unknown_fetch_failure():
    status, reason = classify_part(
        stored_hash="sha256:abc",
        stored_version=1,
        observed_hash="sha256:def",
        fetch_ok=False,
        parse_ok=True,
    )
    assert status == UNKNOWN
    assert reason == "telegraph_fetch_failed"


def test_classify_unknown_parse_failure():
    status, reason = classify_part(
        stored_hash="sha256:abc",
        stored_version=1,
        observed_hash="sha256:def",
        fetch_ok=True,
        parse_ok=False,
    )
    assert status == UNKNOWN
    assert reason == "telegraph_readback_unavailable"


def test_classify_unknown_version_none():
    status, reason = classify_part(
        stored_hash="sha256:abc",
        stored_version=None,
        observed_hash="sha256:abc",
        fetch_ok=True,
        parse_ok=True,
    )
    assert status == UNKNOWN
    assert reason == "unsupported_stored_version"


def test_classify_unknown_version_bool():
    status, reason = classify_part(
        stored_hash="sha256:abc",
        stored_version=True,
        observed_hash="sha256:abc",
        fetch_ok=True,
        parse_ok=True,
    )
    assert status == UNKNOWN
    assert reason == "unsupported_stored_version"


def test_classify_unknown_version_three():
    status, reason = classify_part(
        stored_hash="sha256:abc",
        stored_version=3,
        observed_hash="sha256:abc",
        fetch_ok=True,
        parse_ok=True,
    )
    assert status == UNKNOWN
    assert reason == "unsupported_stored_version"

