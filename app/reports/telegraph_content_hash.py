"""Immutable Telegraph payload snapshot and content hash helpers.

The wire payload and the content hash must describe the same logical node snapshot.
The helpers here build that snapshot once: empty nodes are dropped, the exact wire JSON
is stored, its UTF-8 size is checked, and the hash is computed from that stored form.

``PreparedContent`` is immutable through its public Python API. It is not a security
boundary against deliberate low-level techniques such as ``object.__setattr__`` or
``ctypes``.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

MAX_CONTENT_BYTES = 64 * 1024


class ContentTooLargeError(RuntimeError):
    """A page cannot fit its content inside the Telegraph size limit."""

    def __init__(self, size: int, limit: int, *, detail: str = "") -> None:
        self.size = size
        self.limit = limit
        self.detail = detail
        suffix = f" ({detail})" if detail else ""
        super().__init__(
            f"page content is {size} bytes, which exceeds the {limit}-byte Telegraph "
            f"limit{suffix}; split the topic into smaller parts instead of trimming it"
        )


class PreparedContent:
    """Immutable wire snapshot plus its canonical content hash.

    This object stores only immutable primitives: the normalized wire JSON string, its
    canonical hash, and its UTF-8 byte size. Like the factory, construction drops only
    ``None`` and empty-object empty nodes, rejects every other non-object node, rejects
    non-finite JSON numbers, serializes the final snapshot, and enforces the
    ``MAX_CONTENT_BYTES`` UTF-8 byte limit. ``max_bytes`` can lower that limit but cannot
    raise it. It is intentionally not a list or dict subclass. Use ``to_nodes()`` when a
    caller needs a mutable JSON-native node copy. Reinitialization and normal attribute
    changes are rejected.

    This is a public API contract. Deliberate low-level techniques such as
    ``object.__setattr__`` or ``ctypes`` can bypass normal Python attribute rules and
    are outside this guarantee.
    """

    __slots__ = ("_wire_json", "_content_hash", "_size")

    def __init__(self, *, wire_json: str, max_bytes: int = MAX_CONTENT_BYTES) -> None:
        if hasattr(self, "_wire_json"):
            raise TypeError("PreparedContent cannot be reinitialized")
        if not isinstance(wire_json, str):
            raise TypeError("wire_json must be a string")
        raw_snapshot = _parse_strict_json(wire_json)
        if not isinstance(raw_snapshot, list):
            raise ValueError("wire_json must encode a JSON list")
        snapshot = _normalized_nodes(raw_snapshot)
        wire_json = _dump_wire_json(snapshot)
        size = len(wire_json.encode("utf-8"))
        limit = min(max_bytes, MAX_CONTENT_BYTES)
        if size > limit:
            raise ContentTooLargeError(size, limit)
        content_hash = _canonical_hash_from_snapshot(snapshot)
        object.__setattr__(self, "_wire_json", wire_json)
        object.__setattr__(self, "_content_hash", content_hash)
        object.__setattr__(self, "_size", size)

    @property
    def wire_json(self) -> str:
        return self._wire_json

    @property
    def content_hash(self) -> str:
        return self._content_hash

    @property
    def size(self) -> int:
        return self._size

    def to_nodes(self) -> list[dict[str, Any]]:
        """Return a fresh JSON-native copy of the prepared node list."""
        return _parse_strict_json(self._wire_json)

    def __setattr__(self, name: str, value: Any) -> None:
        raise TypeError("PreparedContent is immutable")

    def __delattr__(self, name: str) -> None:
        raise TypeError("PreparedContent is immutable")


def kept_nodes(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply the existing empty-node filter exactly once."""
    return [node for node in nodes if node]


def _normalized_nodes(nodes: list[Any]) -> list[dict[str, Any]]:
    """Allow only None and empty objects as empty nodes; keep JSON objects."""
    non_empty: list[dict[str, Any]] = []
    for node in nodes:
        if node is None:
            continue
        if not isinstance(node, dict):
            raise TypeError("content nodes must be JSON objects")
        non_empty.append(node)
    return kept_nodes(non_empty)


def _reject_json_constant(value: str) -> Any:
    raise ValueError(f"wire_json must not contain non-finite JSON number: {value}")


def _parse_strict_json(wire_json: str) -> Any:
    return json.loads(wire_json, parse_constant=_reject_json_constant)


def _dump_wire_json(nodes: list[dict[str, Any]]) -> str:
    return json.dumps(nodes, ensure_ascii=False, allow_nan=False)


def _canonical_hash_from_snapshot(snapshot: Any) -> str:
    canonical = json.dumps(
        snapshot,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def _canonical_hash_from_wire(wire_json: str) -> str:
    return _canonical_hash_from_snapshot(_parse_strict_json(wire_json))


def canonical_content_hash(nodes: list[dict[str, Any]]) -> str:
    """Compute the canonical hash for a node list using the shared wire snapshot."""
    kept = _normalized_nodes(nodes)
    wire_json = _dump_wire_json(kept)
    return _canonical_hash_from_wire(wire_json)


def canonical_hash_from_snapshot(snapshot: list[dict[str, Any]]) -> str:
    """Hash an already validated snapshot without dropping or changing nodes.

    Readback verification uses this form so an empty or malformed node is visible as a
    content difference instead of being normalized away before comparison.
    """
    return _canonical_hash_from_snapshot(snapshot)


def prepare_telegraph_content(
    nodes: list[dict[str, Any]],
    *,
    max_bytes: int = MAX_CONTENT_BYTES,
) -> PreparedContent:
    """Build one immutable wire snapshot and its canonical content hash."""
    wire_json = _dump_wire_json(_normalized_nodes(nodes))
    return PreparedContent(wire_json=wire_json, max_bytes=max_bytes)


MISSING_VERSION = object()

_FULL_HASH_RE = re.compile(r"^(?:sha256|sha256v2):[0-9a-f]{64}$")
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


class ContentHashError(ValueError):
    """Typed error for invalid stored hash/version pairs."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class ContentHash:
    value: str
    version: int

    def __post_init__(self) -> None:
        if type(self.version) is not int or self.version not in (1, 2):
            raise ContentHashError("invalid_hash_version")
        if not isinstance(self.value, str) or not _FULL_HASH_RE.fullmatch(self.value):
            raise ContentHashError("invalid_expected_hash")
        expected_prefix = "sha256:" if self.version == 1 else "sha256v2:"
        if not self.value.startswith(expected_prefix):
            raise ContentHashError("hash_version_prefix_mismatch")

    @classmethod
    def from_stored(cls, hash_value: Any, version_value: Any) -> ContentHash:
        if (
            hash_value is None
            or not isinstance(hash_value, str)
            or not hash_value.strip()
        ):
            raise ContentHashError("missing_expected_hash")
        if not _FULL_HASH_RE.fullmatch(hash_value):
            raise ContentHashError("invalid_expected_hash")
        if version_value is MISSING_VERSION:
            if hash_value.startswith("sha256v2:"):
                raise ContentHashError("hash_version_prefix_mismatch")
            return cls(value=hash_value, version=1)
        if type(version_value) is not int or version_value not in (1, 2):
            raise ContentHashError("invalid_hash_version")
        expected_prefix = "sha256:" if version_value == 1 else "sha256v2:"
        if not hash_value.startswith(expected_prefix):
            raise ContentHashError("hash_version_prefix_mismatch")
        return cls(value=hash_value, version=version_value)


def normalize_nodes_v2(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def _normalize_list(items: list[Any]) -> list[Any]:
        normalized_items: list[Any] = []
        for item in items:
            if isinstance(item, dict):
                normalized_items.append(_normalize_node(item))
            elif isinstance(item, list):
                normalized_items.append(_normalize_list(item))
            else:
                normalized_items.append(item)
        merged: list[Any] = []
        for item in normalized_items:
            if isinstance(item, str) and merged and isinstance(merged[-1], str):
                merged[-1] = merged[-1] + item
            else:
                merged.append(item)
        return merged

    def _normalize_node(node: dict[str, Any]) -> dict[str, Any]:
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
                and bool(new_attrs.get("id"))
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
            out["children"] = _normalize_list(children)
        return out

    return [_normalize_node(node) for node in nodes]


def content_hash_for_version(
    nodes: list[dict[str, Any]], *, version: int = 2
) -> ContentHash:
    if version != 2:
        raise ContentHashError("unsupported_hash_version")
    kept = _normalized_nodes(nodes)
    normalized = normalize_nodes_v2(copy.deepcopy(kept))
    digest_value = _canonical_hash_from_snapshot(normalized)
    if not digest_value.startswith("sha256:"):
        raise ContentHashError("invalid_expected_hash")
    digest = digest_value[len("sha256:"):]
    if not _DIGEST_RE.fullmatch(digest):
        raise ContentHashError("invalid_expected_hash")
    return ContentHash(value=f"sha256v2:{digest}", version=2)


def ledger_expected_hash(pair: ContentHash) -> str:
    if not isinstance(pair, ContentHash):
        raise ContentHashError("invalid_expected_hash")
    # Re-validate through the constructor rules.
    ContentHash(value=pair.value, version=pair.version)
    if pair.version == 1:
        expected_prefix = "sha256:"
    else:
        expected_prefix = "sha256v2:"
    if not pair.value.startswith(expected_prefix):
        raise ContentHashError("hash_version_prefix_mismatch")
    digest = pair.value[len(expected_prefix):]
    if not _DIGEST_RE.fullmatch(digest):
        raise ContentHashError("invalid_expected_hash")
    return "sha256:" + digest
