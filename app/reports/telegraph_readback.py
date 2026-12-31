"""Strict, fail-closed verification of Telegraph page content readbacks.

The verifier only compares JSON node snapshots. It never decodes HTML entities, never
normalizes Unicode text, never strips nodes, and never treats an HTML body as an
equivalent node list. A match therefore proves only that the returned content nodes
have the expected canonical hash; it does not prove anything about the page title or
other metadata.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.reports.telegraph_content_hash import canonical_hash_from_snapshot

VERIFIED_MATCH = "VERIFIED_MATCH"
VERIFIED_MISMATCH = "VERIFIED_MISMATCH"
UNKNOWN = "UNKNOWN"
UNSUPPORTED = "UNSUPPORTED"

READBACK_STATUSES = frozenset(
    {VERIFIED_MATCH, VERIFIED_MISMATCH, UNKNOWN, UNSUPPORTED}
)
_CONTENT_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_MAX_JSON_DEPTH = 64
# Version of the evidence-confirmed readback normalisation contract.
READBACK_NORMALIZATION_VERSION = 1


class ReadbackFormatError(ValueError):
    """The readback cannot be compared to a stored content hash."""

    def __init__(self, status: str, reason: str) -> None:
        if status not in {UNKNOWN, UNSUPPORTED}:
            raise ValueError(f"invalid readback failure status: {status!r}")
        self.status = status
        self.reason = reason
        super().__init__(f"{status}: {reason}")


class _StrictJsonError(ValueError):
    pass


@dataclass(frozen=True)
class ReadbackVerification:
    """Result of comparing one readback against an expected content hash."""

    status: str
    reason: str
    expected_hash: str = ""
    observed_hash: str = ""
    nodes: list[dict[str, Any]] | None = None
    checked_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _reject_json_constant(value: str) -> Any:
    raise _StrictJsonError(f"non_finite_json_number:{value}")


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _StrictJsonError("duplicate_json_object_key")
        result[key] = value
    return result


def _parse_strict_json(raw: str) -> Any:
    try:
        return json.loads(
            raw,
            parse_constant=_reject_json_constant,
            object_pairs_hook=_reject_duplicate_keys,
        )
    except _StrictJsonError as exc:
        raise ReadbackFormatError(UNKNOWN, str(exc)) from exc
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise ReadbackFormatError(UNKNOWN, "invalid_json") from exc


def _validate_json_value(value: Any, *, depth: int = 0) -> None:
    if depth > _MAX_JSON_DEPTH:
        raise ReadbackFormatError(UNKNOWN, "json_too_deep")
    if value is None or isinstance(value, (str, bool, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ReadbackFormatError(UNKNOWN, "non_finite_json_number")
        return
    if isinstance(value, list):
        for item in value:
            _validate_json_value(item, depth=depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ReadbackFormatError(UNKNOWN, "non_string_json_object_key")
            _validate_json_value(item, depth=depth + 1)
        return
    raise ReadbackFormatError(UNKNOWN, "non_json_value")


def _validated_nodes(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise ReadbackFormatError(UNKNOWN, "content_not_node_list")
    for node in raw:
        if not isinstance(node, dict):
            raise ReadbackFormatError(UNKNOWN, "node_not_object")
        _validate_json_value(node)
    return raw


def normalize_readback_nodes(
    nodes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Apply only evidence-confirmed Telegraph readback normalisations.

    Confirmed differences (R-06 / R-07 probes):
    - ``strong`` is returned as ``b``.
    - ``h4`` gains ``attrs.id``; drop only when ``attrs`` has exactly ``{"id"}``
      and the id is a non-empty string.
    - ``a`` gains ``attrs.target = "_blank"``; drop only that key and only for
      the exact value ``"_blank"``.

    Adjacent string children are NOT merged here.  Telegraph merges them on
    readback, but merging is not hash-preserving for a prepared snapshot that
    already contains adjacent strings; it needs a hash-versioning decision.

    Nothing else is changed.  Unknown attrs, changed text, href, children, tag,
    order or count stay different.  The input is never modified.
    """

    def _clean_children(children: list[Any]) -> list[Any]:
        result: list[Any] = []
        for child in children:
            if isinstance(child, dict):
                result.append(_normalise_node(child))
            elif isinstance(child, list):
                result.append(_clean_children(child))
            else:
                result.append(child)
        return result

    def _normalise_node(node: dict[str, Any]) -> dict[str, Any]:
        out = dict(node)
        tag = out.get("tag")
        if tag == "strong":
            out["tag"] = "b"
            tag = "b"
        attrs = out.get("attrs")
        if isinstance(attrs, dict):
            new_attrs = dict(attrs)
            changed = False
            if (
                tag == "h4"
                and set(new_attrs.keys()) == {"id"}
                and isinstance(new_attrs.get("id"), str)
                and new_attrs.get("id")
            ):
                new_attrs.pop("id")
                changed = True
            if tag == "a" and new_attrs.get("target") == "_blank":
                new_attrs.pop("target")
                changed = True
            if changed:
                if new_attrs:
                    out["attrs"] = new_attrs
                else:
                    out.pop("attrs", None)
        children = out.get("children")
        if isinstance(children, list):
            out["children"] = _clean_children(children)
        return out

    return [_normalise_node(node) for node in nodes]


def canonicalize_readback(raw: Any) -> list[dict[str, Any]]:
    """Return a strict JSON node snapshot, or raise ``ReadbackFormatError``.

    JSON syntax differences are normalized by parsing and by the canonical hash
    serializer (key order and whitespace). Content itself is never normalized.
    """

    if raw is None:
        raise ReadbackFormatError(UNKNOWN, "content_missing")
    if isinstance(raw, str):
        stripped = raw.lstrip(" \t\r\n\ufeff")
        if not stripped:
            raise ReadbackFormatError(UNKNOWN, "empty_content")
        if stripped.startswith("<"):
            raise ReadbackFormatError(UNSUPPORTED, "html_readback_unsupported")
        parsed = _parse_strict_json(raw)
        if isinstance(parsed, str) and parsed.lstrip().startswith("<"):
            raise ReadbackFormatError(UNSUPPORTED, "html_readback_unsupported")
        return normalize_readback_nodes(_validated_nodes(parsed))
    if isinstance(raw, list):
        return normalize_readback_nodes(_validated_nodes(raw))
    raise ReadbackFormatError(UNKNOWN, "content_not_node_list")


def canonicalize_page_readback(
    response: Any, *, expected_path: str
) -> list[dict[str, Any]]:
    """Validate the page envelope and return its strict content node snapshot."""

    if not isinstance(expected_path, str) or not expected_path.strip():
        raise ReadbackFormatError(UNKNOWN, "invalid_expected_path")
    if not isinstance(response, dict):
        raise ReadbackFormatError(UNKNOWN, "invalid_get_page_response")
    actual_path = response.get("path")
    if not isinstance(actual_path, str) or not actual_path:
        raise ReadbackFormatError(UNKNOWN, "response_path_missing")
    if actual_path != expected_path:
        raise ReadbackFormatError(UNKNOWN, "response_path_mismatch")
    if "content" not in response or response.get("content") is None:
        raise ReadbackFormatError(UNKNOWN, "content_missing")
    return canonicalize_readback(response.get("content"))


def _expected_hash_problem(expected_hash: Any) -> ReadbackVerification | None:
    if not isinstance(expected_hash, str) or not expected_hash.strip():
        return ReadbackVerification(
            status=UNSUPPORTED,
            reason="missing_expected_hash",
            checked_at=_now(),
        )
    if not _CONTENT_HASH_RE.fullmatch(expected_hash):
        return ReadbackVerification(
            status=UNKNOWN,
            reason="invalid_expected_hash",
            expected_hash=str(expected_hash),
            checked_at=_now(),
        )
    return None


def verify_canonical_snapshot(
    nodes: list[dict[str, Any]], *, expected_hash: Any
) -> ReadbackVerification:
    """Compare an already strict node snapshot with the expected content hash."""

    problem = _expected_hash_problem(expected_hash)
    if problem is not None:
        return problem
    try:
        observed_hash = canonical_hash_from_snapshot(nodes)
    except (TypeError, ValueError):
        return ReadbackVerification(
            status=UNKNOWN,
            reason="invalid_content_snapshot",
            expected_hash=str(expected_hash),
            checked_at=_now(),
        )
    if observed_hash == expected_hash:
        return ReadbackVerification(
            status=VERIFIED_MATCH,
            reason="canonical_hash_equal",
            expected_hash=str(expected_hash),
            observed_hash=observed_hash,
            nodes=nodes,
            checked_at=_now(),
        )
    return ReadbackVerification(
        status=VERIFIED_MISMATCH,
        reason="canonical_hash_mismatch",
        expected_hash=str(expected_hash),
        observed_hash=observed_hash,
        nodes=nodes,
        checked_at=_now(),
    )


def verify_readback(raw: Any, *, expected_hash: Any) -> ReadbackVerification:
    """Canonicalize raw readback content and compare it to ``expected_hash``."""

    problem = _expected_hash_problem(expected_hash)
    if problem is not None:
        return problem
    try:
        nodes = canonicalize_readback(raw)
    except ReadbackFormatError as exc:
        return ReadbackVerification(
            status=exc.status,
            reason=exc.reason,
            expected_hash=str(expected_hash),
            checked_at=_now(),
        )
    return verify_canonical_snapshot(nodes, expected_hash=expected_hash)


def verify_page_readback(
    response: Any, *, expected_path: str, expected_hash: Any
) -> ReadbackVerification:
    """Verify a full ``getPage`` response against path and content hash."""

    problem = _expected_hash_problem(expected_hash)
    if problem is not None:
        return problem
    try:
        nodes = canonicalize_page_readback(response, expected_path=expected_path)
    except ReadbackFormatError as exc:
        return ReadbackVerification(
            status=exc.status,
            reason=exc.reason,
            expected_hash=str(expected_hash),
            checked_at=_now(),
        )
    return verify_canonical_snapshot(nodes, expected_hash=expected_hash)
