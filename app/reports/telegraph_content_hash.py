"""Immutable Telegraph payload snapshot and content hash helpers.

The wire payload and the content hash must describe the same logical node snapshot.
The helpers here build that snapshot once: empty nodes are dropped, the exact wire JSON
is stored, its UTF-8 size is checked, and the hash is computed from that stored form.

``PreparedContent`` is immutable through its public Python API. It is not a security
boundary against deliberate low-level techniques such as ``object.__setattr__`` or
``ctypes``.
"""

from __future__ import annotations

import hashlib
import json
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
