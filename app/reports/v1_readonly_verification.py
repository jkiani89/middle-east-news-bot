"""Read-only verification of stored content hashes against Telegraph pages.

This module never writes to the database.  It compares each stored hash with the
hash calculated from the current Telegraph readback.  Both V1 (sha256:) and V2
(sha256v2:) content-hash versions are supported; each version uses its own
official normalization and hash algorithm.  Hashes are never converted or
rewritten.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from app.reports.telegraph_client import TelegraphClient
from app.reports.telegraph_content_hash import canonical_hash_from_snapshot
from app.reports.telegraph_readback import (
    ReadbackFormatError,
    normalize_snapshot,
    readback_page_snapshot,
)
from app.reports.telegraph_report import get_report_row, normalize_topic_entry

MATCH = "MATCH"
MISMATCH = "MISMATCH"
UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class PartVerification:
    topic_key: str
    part: int
    path: str
    stored_hash: str
    stored_version: Any
    observed_hash: str
    status: str
    reason: str


def classify_part(
    *,
    stored_hash: Any,
    stored_version: Any,
    observed_hash: str,
    fetch_ok: bool,
    parse_ok: bool,
) -> tuple[str, str]:
    """Classify one part without changing any state."""
    if not fetch_ok:
        return UNKNOWN, "telegraph_fetch_failed"
    if not parse_ok:
        return UNKNOWN, "telegraph_readback_unavailable"
    stored = str(stored_hash or "").strip()
    if not stored:
        return UNKNOWN, "missing_stored_hash"
    if type(stored_version) is not int or stored_version not in (1, 2):
        return UNKNOWN, "unsupported_stored_version"
    if observed_hash == stored:
        return MATCH, "canonical_hash_match"
    return MISMATCH, "canonical_hash_mismatch"


async def verify_slot_readonly(
    session: Any,
    client: TelegraphClient,
    report_date: date,
    slot_hour: int,
) -> dict[str, Any]:
    """Read one slot and compare every active part with Telegraph."""
    row = await get_report_row(session, report_date, slot_hour)
    if row is None:
        raise ValueError("target report row is missing")
    topic_pages = row.topic_pages if isinstance(row.topic_pages, dict) else {}
    results: list[PartVerification] = []

    for topic_key, raw in topic_pages.items():
        entry = normalize_topic_entry(raw)
        for part in entry.get("parts") or []:
            if not isinstance(part, dict) or part.get("retired"):
                continue
            path = str(part.get("path") or "").strip()
            stored_hash = part.get("content_hash")
            stored_version = part.get("content_hash_version")
            observed_hash = ""
            fetch_ok = False
            parse_ok = False
            reason = ""

            if not path:
                status, reason = UNKNOWN, "missing_path"
            else:
                try:
                    response = await client.get_page(path, return_content=True)
                    fetch_ok = True
                except Exception:  # noqa: BLE001 - read-only diagnostic, no retry
                    status, reason = UNKNOWN, "telegraph_fetch_failed"
                    response = None

                if fetch_ok:
                    try:
                        snapshot = readback_page_snapshot(response, path)
                        parse_ok = True
                    except ReadbackFormatError as exc:
                        status, reason = UNKNOWN, exc.reason
                    except Exception:  # noqa: BLE001 - diagnostic, no retry
                        status, reason = UNKNOWN, "telegraph_parse_failed"

                if path and fetch_ok and parse_ok:
                    # Compute observed hash using the version-appropriate
                    # normalization.  Each version keeps its own independent
                    # algorithm; hashes are never converted.
                    version = (
                        stored_version
                        if type(stored_version) is int and stored_version in (1, 2)
                        else None
                    )
                    if version is not None:
                        try:
                            normalized = normalize_snapshot(snapshot, version)
                            digest_value = canonical_hash_from_snapshot(normalized)
                            if version == 2:
                                observed_hash = "sha256v2:" + digest_value[len("sha256:"):]
                            else:
                                observed_hash = digest_value
                        except Exception:  # noqa: BLE001 - diagnostic, no retry
                            observed_hash = ""
                            parse_ok = False
                            status, reason = UNKNOWN, "telegraph_normalization_failed"

                    if parse_ok:
                        status, reason = classify_part(
                            stored_hash=stored_hash,
                            stored_version=stored_version,
                            observed_hash=observed_hash,
                            fetch_ok=True,
                            parse_ok=True,
                        )

            results.append(
                PartVerification(
                    topic_key=str(topic_key),
                    part=int(part.get("part")) if isinstance(part.get("part"), int) else -1,
                    path=path,
                    stored_hash=str(stored_hash or "").strip(),
                    stored_version=stored_version,
                    observed_hash=observed_hash,
                    status=status,
                    reason=reason,
                )
            )

    counts = {MATCH: 0, MISMATCH: 0, UNKNOWN: 0}
    for result in results:
        counts[result.status] = counts.get(result.status, 0) + 1

    return {
        "report_date": report_date.isoformat(),
        "slot_hour": slot_hour,
        "status": getattr(row, "status", None),
        "telegram_status": getattr(row, "telegram_status", None),
        "counts": counts,
        "parts": [
            {
                "topic_key": item.topic_key,
                "part": item.part,
                "path": item.path,
                "stored_hash": item.stored_hash,
                "stored_version": item.stored_version,
                "observed_hash": item.observed_hash,
                "status": item.status,
                "reason": item.reason,
            }
            for item in results
        ],
    }
