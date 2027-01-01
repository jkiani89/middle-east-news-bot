"""One-slot V1 content-hash backfill for the historical Telegraph report.

This module is intentionally limited to ``report_date=2026-12-20`` and
``slot_hour=20``.  It never calls Telegraph, never sends Telegram messages and never
touches any other slot.  It only writes ``content_hash`` and
``content_hash_version`` for the ten already-published parts of that slot.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import TelegraphReport

TARGET_REPORT_DATE = date(2026, 12, 20)
TARGET_SLOT_HOUR = 20
TARGET_PART_COUNT = 10
V1_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

TELEGRAPH_COMPLETED = "telegraph_completed"
TELEGRAM_SENT = "sent"


class BackfillError(RuntimeError):
    """Raised when a safety check prevents the backfill."""


class SlotNotAllowedError(BackfillError):
    """The requested slot is outside the authorized scope."""


@dataclass(frozen=True)
class PartMapping:
    topic_key: str
    part: int
    path: str
    proposed_hash: str


def _as_date(value: Any) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        return date.fromisoformat(value.strip())
    raise BackfillError(f"invalid report date: {value!r}")


def is_target_slot(report_date: Any, slot_hour: Any) -> bool:
    try:
        return _as_date(report_date) == TARGET_REPORT_DATE and int(slot_hour) == TARGET_SLOT_HOUR
    except (TypeError, ValueError):
        return False


def require_target_slot(report_date: Any, slot_hour: Any) -> None:
    if not is_target_slot(report_date, slot_hour):
        raise SlotNotAllowedError(
            "backfill is authorized only for 2026-12-20 20:00"
        )


def _normalize_part_number(value: Any) -> int | None:
    if type(value) is not int or isinstance(value, bool) or value < 1:
        return None
    return value


def _clean_path(value: Any) -> str:
    return str(value or "").strip()


def _normalize_proposed_entry(entry: Any) -> PartMapping:
    if isinstance(entry, PartMapping):
        return entry
    if not isinstance(entry, dict):
        raise BackfillError(f"invalid proposed hash entry: {entry!r}")

    topic_key = str(
        entry.get("topic_key")
        or entry.get("topic")
        or entry.get("topicKey")
        or ""
    ).strip()
    part = _normalize_part_number(entry.get("part"))
    path = _clean_path(
        entry.get("path")
        or entry.get("telegraph_path")
        or entry.get("page_path")
    )
    proposed_hash = str(
        entry.get("proposed_v1_hash")
        or entry.get("proposed_hash")
        or entry.get("content_hash")
        or entry.get("hash")
        or ""
    ).strip()

    if not topic_key:
        raise BackfillError("proposed hash entry is missing topic_key")
    if part is None:
        raise BackfillError(f"proposed hash entry has invalid part: {entry.get('part')!r}")
    if not path:
        raise BackfillError(f"proposed hash entry is missing path for {topic_key} part {part}")
    if not V1_HASH_RE.fullmatch(proposed_hash):
        raise BackfillError(
            f"proposed hash is not a valid V1 sha256 hash for {topic_key} part {part}: {proposed_hash!r}"
        )
    return PartMapping(topic_key=topic_key, part=part, path=path, proposed_hash=proposed_hash)


def normalize_proposed_hashes(entries: Any) -> list[PartMapping]:
    if isinstance(entries, dict):
        # Allow {topic: {part: hash}} or {topic: [{...}]} style inputs.
        collected: list[Any] = []
        for topic_key, value in entries.items():
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        item = dict(item)
                        item.setdefault("topic_key", topic_key)
                    collected.append(item)
            elif isinstance(value, dict):
                if "proposed_v1_hash" in value or "proposed_hash" in value or "content_hash" in value or "hash" in value:
                    item = dict(value)
                    item.setdefault("topic_key", topic_key)
                    collected.append(item)
                else:
                    for part_number, hash_value in value.items():
                        collected.append(
                            {
                                "topic_key": topic_key,
                                "part": int(part_number),
                                "proposed_v1_hash": hash_value,
                            }
                        )
            else:
                raise BackfillError(f"invalid proposed hash entry for {topic_key!r}")
        entries = collected

    if not isinstance(entries, Iterable) or isinstance(entries, (str, bytes)):
        raise BackfillError("proposed hashes must be a list or mapping")

    mappings = [_normalize_proposed_entry(item) for item in entries]
    if len(mappings) != TARGET_PART_COUNT:
        raise BackfillError(
            f"expected exactly {TARGET_PART_COUNT} proposed parts, got {len(mappings)}"
        )

    keys = [(item.topic_key, item.part, item.path) for item in mappings]
    if len(set(keys)) != len(keys):
        raise BackfillError("proposed hash mappings contain a duplicate topic/part/path")

    hashes = [item.proposed_hash for item in mappings]
    if len(set(hashes)) != len(hashes):
        raise BackfillError("proposed V1 hashes are not unique")

    return mappings


def _normalize_live_hashes(live_hashes: Any) -> dict[tuple[str, int, str], str]:
    if live_hashes is None:
        return {}
    if isinstance(live_hashes, dict):
        result: dict[tuple[str, int, str], str] = {}
        for key, value in live_hashes.items():
            if isinstance(key, tuple) and len(key) == 3:
                topic_key, part, path = key
            elif isinstance(key, str):
                # "topic:part:path"
                topic_key, part_text, path = key.split(":", 2)
                part = int(part_text)
            else:
                raise BackfillError(f"invalid live hash key: {key!r}")
            hash_value = str(value or "").strip()
            result[(str(topic_key).strip(), int(part), str(path).strip())] = hash_value
        return result

    result = {}
    for entry in live_hashes:
        if not isinstance(entry, dict):
            raise BackfillError(f"invalid live hash entry: {entry!r}")
        mapping = _normalize_proposed_entry(entry)
        # Live entries may reuse the same schema; their hash field is the live hash.
        live_hash = str(
            entry.get("live_hash")
            or entry.get("observed_hash")
            or entry.get("calculated_hash")
            or entry.get("content_hash")
            or entry.get("stored_content_hash")
            or mapping.proposed_hash
        ).strip()
        result[(mapping.topic_key, mapping.part, mapping.path)] = live_hash
    return result


def _active_parts(topic_pages: Any) -> list[tuple[str, dict]]:
    if not isinstance(topic_pages, dict):
        return []
    result: list[tuple[str, dict]] = []
    for topic_key, raw in topic_pages.items():
        entry = raw if isinstance(raw, dict) else {}
        parts = entry.get("parts")
        if not isinstance(parts, list):
            continue
        for part in parts:
            if isinstance(part, dict) and not part.get("retired"):
                result.append((str(topic_key), part))
    return result


def sanitized_before_state(row: Any, topic_pages: Any) -> dict[str, Any]:
    """Return a sanitized before-state snapshot for the target row."""
    from datetime import UTC, datetime

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "slot": "2026-12-20 20:00",
        "report_date": "2026-12-20",
        "slot_hour": 20,
        "status": str(getattr(row, "status", "") or ""),
        "telegram_status": str(getattr(row, "telegram_status", "") or ""),
        "index_path": str(getattr(row, "index_path", "") or ""),
        "telegram_message_id": getattr(row, "telegram_message_id", None),
        "active_part_count": len(_active_parts(topic_pages)),
        "parts": [
            {
                "topic_key": topic,
                "part": part.get("part"),
                "path": _clean_path(part.get("path")),
                "stored_content_hash": part.get("content_hash"),
                "stored_content_hash_version": part.get("content_hash_version"),
            }
            for topic, part in _active_parts(topic_pages)
        ],
    }


def _index_db_parts(
    topic_pages: Any,
) -> list[tuple[tuple[str, int, str], dict]]:
    """Collect active parts as a list so duplicate keys stay visible."""
    entries: list[tuple[tuple[str, int, str], dict]] = []
    for topic_key, part in _active_parts(topic_pages):
        part_number = _normalize_part_number(part.get("part"))
        path = _clean_path(part.get("path"))
        if part_number is None or not path:
            # Keep malformed parts visible under a sentinel key so counts still work.
            part_number = part_number if part_number is not None else -1
            path = path or ""
        entries.append(((topic_key, part_number, path), part))
    return entries


def _stored_hash_is_present(part: dict) -> bool:
    value = part.get("content_hash")
    if value is None:
        return False
    if not isinstance(value, str):
        return True
    return bool(value.strip())


def _validate_mapping(
    topic_pages: Any,
    proposed: list[PartMapping],
    live_hashes: dict[tuple[str, int, str], str],
    *,
    allow_overwrite: bool = False,
    expected_previous_hashes: dict[tuple[str, int, str], str] | None = None,
) -> tuple[list[tuple[str, int, str]], dict[tuple[str, int, str], dict]]:
    db_entries = _index_db_parts(topic_pages)
    db_keys = [key for key, _part in db_entries]

    # Malformed active parts (missing number/path) are represented with -1/"" keys.
    # They still count as unexpected parts and must fail the count check.
    proposed_keys = {(item.topic_key, item.part, item.path) for item in proposed}

    if len(db_keys) != TARGET_PART_COUNT:
        raise BackfillError(
            f"expected exactly {TARGET_PART_COUNT} active DB parts, found {len(db_keys)}"
        )
    if len(set(db_keys)) != len(db_keys):
        duplicates = sorted({key for key in db_keys if db_keys.count(key) > 1})
        raise BackfillError(f"duplicate active DB parts: {duplicates}")

    db_index = dict(db_entries)
    db_key_set = set(db_keys)
    if db_key_set != proposed_keys:
        missing = sorted(proposed_keys - db_key_set)
        extra = sorted(db_key_set - proposed_keys)
        details: list[str] = []
        if missing:
            details.append(f"missing DB parts: {missing}")
        if extra:
            details.append(f"unexpected DB parts: {extra}")
        raise BackfillError("; ".join(details) or "DB part mapping does not match proposal")

    # Refuse any existing hash unless this is an explicitly authorized corrective write.
    if not allow_overwrite:
        for key in proposed_keys:
            part = db_index[key]
            if _stored_hash_is_present(part):
                raise BackfillError(
                    f"refusing to overwrite existing content hash for {key[0]} part {key[1]}: "
                    f"{part.get('content_hash')!r}"
                )
    else:
        if not expected_previous_hashes:
            raise BackfillError("allow_overwrite requires expected_previous_hashes")
        for key in proposed_keys:
            part = db_index[key]
            expected_hash = str(expected_previous_hashes.get(key, "")).strip()
            stored_hash = str(part.get("content_hash") or "").strip()
            if expected_hash != stored_hash:
                raise BackfillError(
                    f"previous hash mismatch for {key[0]} part {key[1]}: "
                    f"expected={expected_hash!r}, actual={stored_hash!r}"
                )

    # Optional live-hash comparison.
    for item in proposed:
        key = (item.topic_key, item.part, item.path)
        if not live_hashes:
            continue
        if key not in live_hashes:
            raise BackfillError(f"missing live hash for {key}")
        live_hash = live_hashes[key]
        if not V1_HASH_RE.fullmatch(live_hash):
            raise BackfillError(f"invalid live hash for {key}: {live_hash!r}")
        if live_hash != item.proposed_hash:
            raise BackfillError(
                f"live hash mismatch for {key}: live={live_hash!r}, proposed={item.proposed_hash!r}"
            )

    return sorted(proposed_keys), db_index


def _apply_hashes(topic_pages: Any, proposed: list[PartMapping]) -> Any:
    """Return a deep copy with only the ten target hash/version fields changed."""
    new_pages = copy.deepcopy(topic_pages if isinstance(topic_pages, dict) else {})
    proposed_by_key = {(item.topic_key, item.part, item.path): item for item in proposed}

    for topic_key, raw in list(new_pages.items()):
        if not isinstance(raw, dict):
            continue
        parts = raw.get("parts")
        if not isinstance(parts, list):
            continue
        for part in parts:
            if not isinstance(part, dict) or part.get("retired"):
                continue
            key = (str(topic_key), _normalize_part_number(part.get("part")), _clean_path(part.get("path")))
            item = proposed_by_key.get(key)
            if item is None:
                continue
            part["content_hash"] = item.proposed_hash
            part["content_hash_version"] = 1

    return new_pages


def _verify_readback(topic_pages: Any, proposed: list[PartMapping]) -> None:
    proposed_by_key = {(item.topic_key, item.part, item.path): item for item in proposed}
    found = 0
    for topic_key, part in _active_parts(topic_pages):
        key = (topic_key, _normalize_part_number(part.get("part")), _clean_path(part.get("path")))
        item = proposed_by_key.get(key)
        if item is None:
            continue
        found += 1
        if part.get("content_hash") != item.proposed_hash:
            raise BackfillError(
                f"read-back hash mismatch for {key}: {part.get('content_hash')!r}"
            )
        if type(part.get("content_hash_version")) is not int or part.get("content_hash_version") != 1:
            raise BackfillError(
                f"read-back version mismatch for {key}: {part.get('content_hash_version')!r}"
            )
    if found != TARGET_PART_COUNT:
        raise BackfillError(f"read-back found {found} updated parts, expected {TARGET_PART_COUNT}")


async def backfill_v1_content_hashes(
    session: AsyncSession,
    *,
    report_date: Any,
    slot_hour: Any,
    proposed_hashes: Any,
    live_hashes: Any = None,
    dry_run: bool = True,
    allow_overwrite: bool = False,
    expected_previous_hashes: Any = None,
    before_write: Callable[[], None] | None = None,
) -> dict[str, Any]:
    """Run the authorized one-slot backfill inside one transaction.

    ``dry_run=True`` performs every check and rolls the transaction back.
    ``dry_run=False`` writes and commits only after read-back verification.
    """

    require_target_slot(report_date, slot_hour)
    report_date_value = _as_date(report_date)
    slot_hour_value = int(slot_hour)

    proposed = normalize_proposed_hashes(proposed_hashes)
    live_index = _normalize_live_hashes(live_hashes)

    # Lock the target row. Any concurrent writer must wait here.
    stmt = (
        select(TelegraphReport)
        .where(
            TelegraphReport.report_date == report_date_value,
            TelegraphReport.slot_hour == slot_hour_value,
        )
        .with_for_update()
    )
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        raise BackfillError("target Telegraph report row is missing")

    if str(row.status or "") != TELEGRAPH_COMPLETED:
        raise BackfillError(f"unexpected report status: {row.status!r}")
    if str(row.telegram_status or "") != TELEGRAM_SENT:
        raise BackfillError(f"unexpected telegram status: {row.telegram_status!r}")

    topic_pages = row.topic_pages if isinstance(row.topic_pages, dict) else {}
    baseline_topic_pages = copy.deepcopy(topic_pages)

    _validate_mapping(
        topic_pages,
        proposed,
        live_index,
        allow_overwrite=allow_overwrite,
        expected_previous_hashes=_normalize_live_hashes(expected_previous_hashes),
    )

    # Optimistic guard: if the JSONB changed between review and write, stop.
    if copy.deepcopy(row.topic_pages if isinstance(row.topic_pages, dict) else {}) != baseline_topic_pages:
        raise BackfillError("topic_pages changed during validation; aborting")

    new_topic_pages = _apply_hashes(topic_pages, proposed)

    before_count = sum(
        1
        for _topic, part in _active_parts(topic_pages)
        if _stored_hash_is_present(part)
    )

    if before_write is not None:
        before_write()

    # Apply, read back, and commit inside one guarded block so any failure rolls
    # back the session before it propagates.
    try:
        # Apply.
        row.topic_pages = new_topic_pages
        await session.flush()

        # Read back from the database in the same transaction.
        readback_result = await session.execute(
            select(TelegraphReport.topic_pages).where(
                TelegraphReport.report_date == report_date_value,
                TelegraphReport.slot_hour == slot_hour_value,
            )
        )
        readback_pages = readback_result.scalar_one_or_none()
        if not isinstance(readback_pages, dict):
            raise BackfillError("read-back did not return topic_pages")

        # Optimistic guard after flush.
        if readback_pages != new_topic_pages:
            raise BackfillError("read-back topic_pages differs from intended update")

        _verify_readback(readback_pages, proposed)

        after_count = sum(
            1
            for _topic, part in _active_parts(readback_pages)
            if _stored_hash_is_present(part)
        )

        if dry_run:
            await session.rollback()
            return {
                "report_date": report_date_value.isoformat(),
                "slot_hour": slot_hour_value,
                "dry_run": True,
                "executed": False,
                "transaction": "rolled_back",
                "updated_count": 0,
                "before_hash_count": before_count,
                "after_hash_count": before_count,
                "target_part_count": TARGET_PART_COUNT,
                "parts": [
                    {
                        "topic_key": item.topic_key,
                        "part": item.part,
                        "path": item.path,
                        "proposed_hash": item.proposed_hash,
                        "version": 1,
                    }
                    for item in proposed
                ],
            }

        await session.commit()
        return {
            "report_date": report_date_value.isoformat(),
            "slot_hour": slot_hour_value,
            "dry_run": False,
            "executed": True,
            "transaction": "committed",
            "updated_count": TARGET_PART_COUNT,
            "before_hash_count": before_count,
            "after_hash_count": after_count,
            "target_part_count": TARGET_PART_COUNT,
            "parts": [
                {
                    "topic_key": item.topic_key,
                    "part": item.part,
                    "path": item.path,
                    "proposed_hash": item.proposed_hash,
                    "version": 1,
                }
                for item in proposed
            ],
        }
    except Exception:  # noqa: BLE001 - rollback before re-raising
        await session.rollback()
        raise


