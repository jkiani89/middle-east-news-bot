"""Read-only audit of one historical Telegraph slot.

This script never writes to the database, never claims a slot and never calls a
Telegraph write endpoint. It only reads the stored slot/report rows and, when
``--check-live`` is given, reads the published index page once. Use it to decide
whether the real production data is sufficient before any repair is attempted.

Exit code 0 always (the result is in the JSON output); non-zero only on bad input
or a connection failure.

The ``sufficient`` field only describes structural data completeness. It is NOT a
license to run a repair and does not prove content correctness. The separate
``repair_eligible`` field is true only when ``sufficient`` holds AND the stored
Telegraph status is ``telegraph_partial``. Failed, pending, in_progress and
content_mismatch states are never treated as repair permission.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dotenv import load_dotenv  # noqa: E402

env_file = ROOT_DIR / ".env"
if env_file.is_file():
    load_dotenv(env_file)

from typing import Any  # noqa: E402

from sqlalchemy import text  # noqa: E402

from app.config import settings  # noqa: E402
from app.database.connection import SessionLocal, engine  # noqa: E402
from app.reports.daily_report import report_slot_hours, slot_status  # noqa: E402
from app.reports.telegraph_content_hash import (  # noqa: E402
    MISSING_VERSION,
    ContentHash,
    ContentHashError,
)
from app.reports.telegraph_readback import (  # noqa: E402
    READBACK_STATUSES,
    UNKNOWN,
    UNSUPPORTED,
    VERIFIED_MATCH,
    VERIFIED_MISMATCH,
    verify_page_readback,
)
from app.reports.telegraph_report import (  # noqa: E402
    TELEGRAM_SENT,
    TELEGRAPH_COMPLETED,
    TELEGRAPH_CONTENT_MISMATCH,
    TELEGRAPH_DISABLED,
    TELEGRAPH_FAILED,
    TELEGRAPH_IN_PROGRESS,
    TELEGRAPH_PARTIAL,
    TELEGRAPH_PENDING,
    get_report_row,
    normalize_topic_entry,
)

_KNOWN_TELEGRAPH_STATUSES = frozenset(
    {
        TELEGRAPH_PENDING,
        TELEGRAPH_IN_PROGRESS,
        TELEGRAPH_COMPLETED,
        TELEGRAPH_PARTIAL,
        TELEGRAPH_FAILED,
        TELEGRAPH_CONTENT_MISMATCH,
        TELEGRAPH_DISABLED,
    }
)


def parse_report_date(raw: str) -> date:
    text_value = (raw or "").strip()
    try:
        parsed = datetime.strptime(text_value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"invalid report date {text_value!r}: expected YYYY-MM-DD") from exc
    if parsed.isoformat() != text_value:
        raise ValueError(f"invalid report date {text_value!r}: expected YYYY-MM-DD")
    return parsed


def topic_online_keys(pages: dict) -> list[str]:
    keys = []
    for key, raw in (pages or {}).items():
        entry = normalize_topic_entry(raw)
        if any(str(part.get("path") or "") and not part.get("retired") for part in entry["parts"]):
            keys.append(key)
    return keys


def _part_number(part: Any) -> int | None:
    """Accept only a real positive ``int`` (never ``bool``, ``float`` or ``str``)."""
    if not isinstance(part, dict):
        return None
    raw = part.get("part")
    # ``type(...) is int`` deliberately excludes ``bool`` (a subclass of int) and
    # rejects ``float``/``str`` even when they look numeric.
    if type(raw) is not int:
        return None
    if raw < 1:
        return None
    return raw


def _valid_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    text_value = value.strip()
    if not text_value or any(ch.isspace() for ch in text_value):
        return False
    return text_value.startswith("http://") or text_value.startswith("https://")


def _readback_summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    summary = dict.fromkeys(sorted(READBACK_STATUSES), 0)
    for row in rows:
        status = str(row.get("status") or "")
        if status in summary:
            summary[status] += 1
    return summary


def _initial_live_parts(pages: dict, online_keys: list[str]) -> dict[str, Any]:
    checked_at = datetime.now(UTC).isoformat()
    rows: list[dict[str, Any]] = []
    for key in online_keys:
        entry = normalize_topic_entry(pages.get(key))
        for part in entry.get("parts") or []:
            if not isinstance(part, dict) or part.get("retired"):
                continue
            rows.append(
                {
                    "topic_key": key,
                    "part": part.get("part"),
                    "path": str(part.get("path") or "").strip(),
                    "expected_hash": str(part.get("content_hash") or "").strip(),
                    "content_hash_version": part.get("content_hash_version", MISSING_VERSION),
                    "observed_hash": "",
                    "status": UNKNOWN,
                    "reason": "not_checked",
                    "checked_at": checked_at,
                }
            )
    return {
        "checked": True,
        "checked_at": checked_at,
        "listing_complete": False,
        "parts": rows,
        "summary": _readback_summary(rows),
        "all_verified": False,
    }


def _mark_live_parts_unavailable(live_parts: dict[str, Any], reason: str) -> None:
    checked_at = datetime.now(UTC).isoformat()
    for row in live_parts["parts"]:
        row["status"] = UNKNOWN
        row["reason"] = reason
        row["observed_hash"] = ""
        row["checked_at"] = checked_at
    live_parts["summary"] = _readback_summary(live_parts["parts"])
    live_parts["all_verified"] = False
    live_parts["error"] = reason


async def _verify_live_parts(client, pages: dict, online_keys: list[str]) -> dict[str, Any]:
    live_parts = _initial_live_parts(pages, online_keys)
    try:
        listed, listing_complete = await client.list_pages_until_end()
    except Exception as exc:  # noqa: BLE001 - audit must report, not crash
        _mark_live_parts_unavailable(live_parts, f"listing_failed: {exc}")
        return live_parts

    live_parts["listing_complete"] = bool(listing_complete)
    if not listing_complete:
        _mark_live_parts_unavailable(live_parts, "listing_incomplete")
        live_parts["listing_complete"] = False
        return live_parts

    path_counts: dict[str, int] = {}
    for page in listed if isinstance(listed, list) else []:
        if not isinstance(page, dict):
            continue
        path = str(page.get("path") or "").strip()
        if path:
            path_counts[path] = path_counts.get(path, 0) + 1

    for row in live_parts["parts"]:
        path = row["path"]
        if not path:
            row["status"] = UNKNOWN
            row["reason"] = "missing_path"
            continue
        count = path_counts.get(path, 0)
        if count == 0:
            row["status"] = UNKNOWN
            row["reason"] = "listing_path_missing"
            continue
        if count > 1:
            row["status"] = UNKNOWN
            row["reason"] = "listing_path_not_unique"
            continue
        try:
            response = await client.get_page(path, return_content=True)
        except Exception as exc:  # noqa: BLE001 - audit must report, not crash
            row["status"] = UNKNOWN
            row["reason"] = f"readback_failed: {exc}"
            continue
        try:
            expected_pair = ContentHash.from_stored(
                row["expected_hash"], row.get("content_hash_version", MISSING_VERSION)
            )
        except ContentHashError as exc:
            row["status"] = UNSUPPORTED if exc.reason == "missing_expected_hash" else UNKNOWN
            row["reason"] = exc.reason
            row["checked_at"] = datetime.now(UTC).isoformat()
            continue
        verification = verify_page_readback(
            response,
            expected_path=path,
            expected=expected_pair,
        )
        row["status"] = verification.status
        row["reason"] = verification.reason
        row["expected_hash"] = verification.expected_hash or row["expected_hash"]
        row["observed_hash"] = verification.observed_hash
        row["checked_at"] = verification.checked_at

    live_parts["summary"] = _readback_summary(live_parts["parts"])
    live_parts["all_verified"] = bool(live_parts["parts"]) and all(
        row["status"] == VERIFIED_MATCH for row in live_parts["parts"]
    )
    return live_parts


async def _enforce_read_only(session) -> bool:
    """Put the current transaction in read-only mode. Returns False on failure."""
    try:
        await session.execute(text("SET TRANSACTION READ ONLY"))
    except Exception:  # noqa: BLE001 - audit must report, not crash
        return False
    return True


async def audit(
    report_date: date, slot_hour: int, check_live: bool, verify_live_parts: bool = False
) -> dict:
    try:
        return await _audit(report_date, slot_hour, check_live, verify_live_parts)
    finally:
        await engine.dispose()


async def _audit(
    report_date: date, slot_hour: int, check_live: bool, verify_live_parts: bool = False
) -> dict:
    async with SessionLocal() as session:
        read_only_ok = await _enforce_read_only(session)
        if not read_only_ok:
            return {
                "report_date": report_date.isoformat(),
                "slot_hour": slot_hour,
                "telegraph_row_present": False,
                "sufficient": False,
                "sufficient_scope": "structural_data_only",
                "repair_eligible": False,
                "reasons": ["database_not_read_only"],
            }

        state = await slot_status(session, report_date, slot_hour)
        row = await get_report_row(session, report_date, slot_hour)

    result: dict = {
        "report_date": report_date.isoformat(),
        "slot_hour": slot_hour,
        "slot": state,
        "telegraph_row_present": row is not None,
    }

    reasons: list[str] = []

    if state is None:
        reasons.append("no_slot_row")
    else:
        if state.get("status") != "published":
            reasons.append(f"slot_status_{state.get('status')}")
        message_ids = state.get("message_ids") or []
        if not isinstance(message_ids, list) or not message_ids:
            reasons.append("no_message_ids")

    if row is None:
        reasons.append("no_telegraph_row")
        result["sufficient"] = False
        result["sufficient_scope"] = "structural_data_only"
        result["repair_eligible"] = False
        result["reasons"] = reasons
        return result

    raw_pages = row.topic_pages if isinstance(row.topic_pages, dict) else {}
    pages: dict[str, Any] = {}
    raw_invalid_structure: set[str] = set()
    raw_invalid_part_number: set[str] = set()

    for key, raw in raw_pages.items():
        topic_key = str(key)
        if not isinstance(raw, dict):
            raw_invalid_structure.add(topic_key)
            pages[topic_key] = {"name_fa": topic_key, "url": "", "parts": []}
            continue

        raw_parts = raw.get("parts", None)
        invalid = False
        if raw_parts is None:
            # Legacy flat record: valid only when it carries a path or URL to
            # upgrade into part 1.
            if not (
                str(raw.get("path") or "").strip()
                or str(raw.get("url") or "").strip()
            ):
                invalid = True
        elif not isinstance(raw_parts, list):
            invalid = True
        else:
            if len(raw_parts) == 0:
                invalid = True
            present_numbers: list[int] = []
            for member in raw_parts:
                if not isinstance(member, dict):
                    invalid = True
                    break
                retired = bool(member.get("retired"))
                if "part" in member:
                    raw_number = member.get("part")
                    # ``normalize_topic_entry`` sorts with ``int(part or 0)``; only a real
                    # int is safe. Missing numbers are allowed for retired (legacy) parts.
                    if type(raw_number) is not int or isinstance(raw_number, bool) or raw_number < 0:
                        invalid = True
                        raw_invalid_part_number.add(topic_key)
                        break
                    if not retired and raw_number < 1:
                        invalid = True
                        raw_invalid_part_number.add(topic_key)
                        break
                    present_numbers.append(raw_number)
            if not invalid and len(present_numbers) != len(set(present_numbers)):
                invalid = True
                raw_invalid_part_number.add(topic_key)

        if invalid:
            # Non-dict members, empty/non-list structures and legacy records with no
            # path/URL are structural problems, not part-number problems.
            if topic_key not in raw_invalid_part_number:
                raw_invalid_structure.add(topic_key)
            pages[topic_key] = {"name_fa": topic_key, "url": "", "parts": []}
        else:
            pages[topic_key] = normalize_topic_entry(raw)

    online_keys = topic_online_keys(pages)

    topics_with_missing_path: list[str] = []
    topics_with_invalid_part_url: list[str] = []
    topics_without_content_hash: list[str] = []
    topics_with_invalid_content_hash: list[str] = []
    topics_with_invalid_parts_structure: list[str] = sorted(raw_invalid_structure)
    topics_with_invalid_part_number: list[str] = sorted(raw_invalid_part_number)

    for key, entry in pages.items():
        parts = entry.get("parts")
        if not isinstance(parts, list) or not parts:
            if key not in topics_with_invalid_parts_structure:
                topics_with_invalid_parts_structure.append(key)
            parts = parts if isinstance(parts, list) else []

        active_parts = [part for part in parts if isinstance(part, dict) and not part.get("retired")]

        numbers: list[int] = []
        invalid_number = False
        for part in parts:
            if not isinstance(part, dict):
                invalid_number = True
                continue
            number = _part_number(part)
            if number is None:
                # Only non-retired parts require a valid number; retired parts are
                # historical and may lack one. Still, a retired part with a number
                # must not collide.
                if not part.get("retired"):
                    invalid_number = True
                continue
            numbers.append(number)
        if len(numbers) != len(set(numbers)):
            invalid_number = True
        if invalid_number and key not in topics_with_invalid_part_number:
            topics_with_invalid_part_number.append(key)

        if not active_parts or any(
            not str(part.get("path") or "").strip() for part in active_parts
        ):
            topics_with_missing_path.append(key)
        if any(not _valid_url(part.get("url")) for part in active_parts):
            topics_with_invalid_part_url.append(key)
        hash_values = [str(part.get("content_hash") or "").strip() for part in active_parts]
        if any(not value for value in hash_values):
            topics_without_content_hash.append(key)
        invalid_hash = False
        for part in active_parts:
            value = str(part.get("content_hash") or "").strip()
            if not value:
                continue
            try:
                ContentHash.from_stored(
                    value,
                    part.get("content_hash_version", MISSING_VERSION),
                )
            except ContentHashError:
                invalid_hash = True
        if invalid_hash:
            topics_with_invalid_content_hash.append(key)

    result["telegraph"] = {
        "status": str(row.status or ""),
        "telegram_status": str(row.telegram_status or ""),
        "index_url": str(row.index_url or ""),
        "index_path": str(row.index_path or ""),
        "topic_keys": list(pages.keys()),
        "online_topic_keys": online_keys,
        "topics_without_content_hash": topics_without_content_hash,
        "topics_with_invalid_content_hash": topics_with_invalid_content_hash,
        "topics_without_url": [
            key for key, entry in pages.items() if not _valid_url(entry.get("url"))
        ],
        "topics_without_path": topics_with_missing_path,
        "topics_with_invalid_part_number": topics_with_invalid_part_number,
        "topics_with_invalid_part_url": topics_with_invalid_part_url,
        "topics_with_invalid_parts_structure": topics_with_invalid_parts_structure,
    }

    if str(row.telegram_status or "") != TELEGRAM_SENT:
        reasons.append("telegram_status_not_sent")
    if str(row.status or "") not in _KNOWN_TELEGRAPH_STATUSES:
        reasons.append("unknown_telegraph_status")
    if str(row.status or "") == TELEGRAPH_COMPLETED:
        # Already complete: a repair has nothing to do.
        result["already_complete"] = True
    if not str(row.index_path or "").strip():
        reasons.append("missing_index_path")
    if not online_keys:
        reasons.append("no_online_topic_pages")
    if result["telegraph"]["topics_without_content_hash"]:
        reasons.append("topic_pages_without_content_hash")
    if topics_with_invalid_content_hash:
        reasons.append("topic_pages_with_invalid_content_hash")
    if result["telegraph"]["topics_without_url"]:
        reasons.append("topic_pages_without_url")
    if result["telegraph"]["topics_without_path"]:
        reasons.append("topic_pages_without_path")
    if topics_with_invalid_part_number:
        reasons.append("topic_pages_with_invalid_part_number")
    if topics_with_invalid_part_url:
        reasons.append("topic_pages_with_invalid_part_url")
    if topics_with_invalid_parts_structure:
        reasons.append("topic_pages_with_invalid_parts_structure")

    if verify_live_parts:
        live_parts = _initial_live_parts(pages, online_keys)
        token = str(getattr(settings, "telegraph_access_token", "") or "").strip()
        if not token:
            _mark_live_parts_unavailable(live_parts, "telegraph_token_missing")
            reasons.append("telegraph_token_missing")
        else:
            try:
                from app.reports.telegraph_client import build_client

                client = build_client()
                if client is None:
                    _mark_live_parts_unavailable(live_parts, "telegraph_client_unavailable")
                    reasons.append("live_client_unavailable")
                else:
                    live_parts = await _verify_live_parts(client, pages, online_keys)
            except Exception as exc:  # noqa: BLE001 - audit must report, not crash
                _mark_live_parts_unavailable(live_parts, f"live_part_check_failed: {exc}")
                reasons.append("live_topic_part_hash_verification_failed")
        result["live_parts"] = live_parts
        result["live_parts_verified"] = bool(live_parts["all_verified"])
        summary = live_parts["summary"]
        if not live_parts["listing_complete"] or not live_parts["parts"]:
            reasons.append("live_topic_part_hash_verification_incomplete")
        if summary.get(VERIFIED_MISMATCH):
            reasons.append("live_topic_part_hash_mismatch")
        if summary.get(UNKNOWN):
            reasons.append("live_topic_part_hash_unknown")
        if summary.get(UNSUPPORTED):
            reasons.append("live_topic_part_hash_unsupported")

    if check_live:
        live_info: dict = {
            "checked": True,
            "live_topic_parts_checked": False,
            "live_topic_part_hash_verification": "unsupported",
        }
        reasons.append("live_topic_part_hash_verification_unsupported")
        token = str(getattr(settings, "telegraph_access_token", "") or "").strip()
        if not token:
            live_info["error"] = "telegraph_token_missing"
            reasons.append("telegraph_token_missing")
            result["live_index"] = live_info
            result["sufficient"] = len(reasons) == 0
            result["sufficient_scope"] = (
                "structural_and_live_content"
                if verify_live_parts
                else "structural_data_only"
            )
            result["repair_eligible"] = False
            result["reasons"] = reasons
            return result

        try:
            from app.reports.telegraph_client import build_client

            client = build_client()
            if client is None:
                live_info["error"] = "telegraph_client_unavailable"
                reasons.append("live_client_unavailable")
            else:
                live_page = await client.get_page(str(row.index_path), return_content=True)
                raw_live = live_page.get("content") if isinstance(live_page, dict) else None
                live_nodes = raw_live
                # Reuse the same extraction logic as the repair path.
                from app.reports.telegraph_report import _canonical_page_content

                canonical = _canonical_page_content(live_nodes)
                url_to_key = {
                    str(normalize_topic_entry(pages[key]).get("url") or ""): key
                    for key in online_keys
                }
                stored_order: list[str] = []
                seen: set[str] = set()
                unknown_links: list[str] = []

                def collect(node):
                    if isinstance(node, dict):
                        attrs = node.get("attrs")
                        if isinstance(attrs, dict):
                            href = str(attrs.get("href") or "")
                            if href:
                                key = url_to_key.get(href)
                                if key is None:
                                    if href not in unknown_links:
                                        unknown_links.append(href)
                                elif key not in seen:
                                    seen.add(key)
                                    stored_order.append(key)
                        for value in node.values():
                            collect(value)
                    elif isinstance(node, list):
                        for item in node:
                            collect(item)

                if canonical:
                    collect(canonical)
                live_info["stored_order_from_live_index"] = stored_order
                live_info["online_keys"] = online_keys
                live_info["unknown_live_links"] = unknown_links
                if set(stored_order) != set(online_keys):
                    reasons.append("live_index_does_not_list_every_online_topic")
                elif stored_order != online_keys:
                    reasons.append("live_index_topic_order_mismatch")
                if unknown_links:
                    reasons.append("live_index_has_unknown_topic_link")
                if canonical is None:
                    reasons.append("live_index_unreadable")
        except Exception as exc:  # noqa: BLE001 - audit must report, not crash
            live_info["error"] = str(exc)
            reasons.append("live_index_check_failed")
        result["live_index"] = live_info

    result["sufficient"] = len(reasons) == 0
    # ``sufficient`` only describes structural data completeness. It is NOT a license
    # to run a repair: a repair also needs a trustworthy slot/Telegram record and
    # separate explicit authorization. Failed/pending/in_progress/content_mismatch
    # states must never be treated as repair permission.
    result["sufficient_scope"] = (
        "structural_and_live_content" if verify_live_parts else "structural_data_only"
    )
    result["repair_eligible"] = bool(result["sufficient"]) and str(row.status or "") == TELEGRAPH_PARTIAL
    result["reasons"] = reasons
    return result


def _json_default(value: Any) -> Any:
    """Explicit JSON serialization helper for non-native values.

    ``datetime`` is checked before ``date`` because ``datetime`` is a subclass of
    ``date``. Both are emitted as ISO 8601 strings. Any other unsupported value
    raises ``TypeError`` instead of being silently coerced.
    """
    if value is MISSING_VERSION:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(
        f"Object of type {type(value).__name__!r} is not JSON serializable"
    )



def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read-only audit of one historical Telegraph slot")
    parser.add_argument("--report-date", required=True)
    parser.add_argument("--slot-hour", required=True)
    parser.add_argument("--check-live", action="store_true", help="also read the published index page")
    parser.add_argument(
        "--verify-live-parts",
        action="store_true",
        help="read every online part and verify its stored content hash",
    )
    args = parser.parse_args(argv)

    try:
        report_date = parse_report_date(args.report_date)
        slot_hour = int(args.slot_hour)
    except ValueError as exc:
        parser.error(str(exc))
        return 2

    allowed = sorted(report_slot_hours())
    if slot_hour not in allowed:
        parser.error(f"slot_hour must be one of {allowed}, got {slot_hour}")
        return 2

    summary = asyncio.run(
        audit(report_date, slot_hour, args.check_live, args.verify_live_parts)
    )
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2, default=_json_default))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
