"""Direct serialization tests for the historical audit JSON helper (no network)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from audit_historical_telegraph_slot import MISSING_VERSION, _json_default  # noqa: E402


def test_json_default_missing_version_is_none():
    assert _json_default(MISSING_VERSION) is None


def test_json_default_missing_version_serializes_in_payload():
    payload = {"content_hash_version": MISSING_VERSION}
    rendered = json.dumps(payload, default=_json_default)
    assert json.loads(rendered)["content_hash_version"] is None


def test_json_default_still_rejects_other_unknown_objects():
    with pytest.raises(TypeError):
        _json_default(object())
