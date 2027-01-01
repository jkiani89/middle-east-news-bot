"""Read-only evidence generator for the authorized one-slot V1 content-hash backfill.

This script never writes to the database, never calls a Telegraph write endpoint and
never sends Telegram messages. It only reads the stored report row, fetches each
published page, and calculates the repository's V1 canonical content hash.

It is intentionally limited to report_date=2026-12-20 and slot_hour=20.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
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

from app.database.connection import SessionLocal, engine  # noqa: E402
from app.reports.telegraph_client import TelegraphClient  # noqa: E402
from app.reports.telegraph_content_hash import canonical_content_hash  # noqa: E402
from app.reports.telegraph_report import (  # noqa: E402
    TELEGRAM_SENT,
    TELEGRAPH_COMPLETED,
    get_report_row,
    normalize_topic_entry,
)

ALLOWED_SLOT = (date(2026, 12, 20), 20)
_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def parse_report_date(raw: str) -> date:
    value = (raw or "").strip()
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"invalid report date {value!r}: expected YYYY-MM-DD") from exc
    if parsed.isoformat() != value:
        raise ValueError(f"invalid report date {value!r}: expected YYYY-MM-DD")
    return parsed


async def read_target_row(report_date: date, slot_hour: int):
    async with SessionLocal() as session:
        row = await get_report_row(session, report_date, slot_hour)
    await engine.dispose()
    return row


async def generate(report_date: date, slot_hour: int, output: Path) -> dict:
    if (report_date, slot_hour) != ALLOWED_SLOT:
        raise ValueError("this evidence generator is limited to 2026-12-20 20:00")

    row = await read_target_row(report_date, slot_hour)
    if row is None:
        raise RuntimeError("target Telegraph report row is missing")

    raw_pages = row.topic_pages if isinstance(row.topic_pages, dict) else {}
    pages = {
        str(key): normalize_topic_entry(value)
        for key, value in raw_pages.items()
        if isinstance(value, dict)
    }

    client = TelegraphClient(allow_account_creation=False)
    evidence_parts = []
    seen_paths: set[str] = set()
    duplicate_paths: list[str] = []
    read_errors: list[str] = []

    for topic_key in sorted(pages):
        entry = pages[topic_key]
        for part in entry.get("parts") or []:
            if not isinstance(part, dict) or part.get("retired"):
                continue
            path = str(part.get("path") or "").strip()
            part_number = part.get("part")
            if not path:
                read_errors.append(f"{topic_key} part {part_number}: missing path")
                continue
            if path in seen_paths:
                duplicate_paths.append(path)
            seen_paths.add(path)

            read_at = datetime.now(UTC).isoformat()
            try:
                response = await client.get_page(path, return_content=True)
                content = response.get("content") if isinstance(response, dict) else None
                if not isinstance(content, list):
                    raise ValueError("Telegraph page content is not a node list")
                proposed_hash = canonical_content_hash(content)
                node_count = len(content)
                error = None
            except Exception as exc:  # noqa: BLE001 - evidence must report, not crash
                proposed_hash = ""
                node_count = 0
                error = str(exc)
                read_errors.append(f"{topic_key} part {part_number}: {error}")

            evidence_parts.append(
                {
                    "topic_key": topic_key,
                    "part": part_number,
                    "path": path,
                    "url": str(part.get("url") or "").strip(),
                    "item_count": part.get("item_count"),
                    "stored_content_hash": str(part.get("content_hash") or "").strip() or None,
                    "stored_content_hash_version": part.get(
                        "content_hash_version", None
                    ),
                    "proposed_v1_hash": proposed_hash,
                    "node_count": node_count,
                    "read_at": read_at,
                    "error": error,
                }
            )
            # Keep external reads polite.
            await asyncio.sleep(0.5)

    proposed_hashes = [item["proposed_v1_hash"] for item in evidence_parts if item["proposed_v1_hash"]]
    validation = {
        "expected_part_count": 10,
        "actual_part_count": len(evidence_parts),
        "part_count_ok": len(evidence_parts) == 10,
        "all_reads_succeeded": all(item["error"] is None for item in evidence_parts),
        "all_hashes_valid": all(_HASH_RE.fullmatch(value) for value in proposed_hashes),
        "hash_count": len(proposed_hashes),
        "unique_hash_count": len(set(proposed_hashes)),
        "no_duplicate_hashes": len(proposed_hashes) == len(set(proposed_hashes)),
        "no_duplicate_paths": not duplicate_paths,
        "duplicate_paths": duplicate_paths,
        "read_errors": read_errors,
        "status_ok": str(row.status or "") == TELEGRAPH_COMPLETED,
        "telegram_status_ok": str(row.telegram_status or "") == TELEGRAM_SENT,
    }
    validation["valid"] = all(
        [
            validation["part_count_ok"],
            validation["all_reads_succeeded"],
            validation["all_hashes_valid"],
            validation["no_duplicate_hashes"],
            validation["no_duplicate_paths"],
            validation["status_ok"],
            validation["telegram_status_ok"],
        ]
    )

    artifact = {
        "generated_at": datetime.now(UTC).isoformat(),
        "slot": f"{report_date.isoformat()} {slot_hour:02d}:00",
        "report_date": report_date.isoformat(),
        "slot_hour": slot_hour,
        "database": {
            "status": str(row.status or ""),
            "telegram_status": str(row.telegram_status or ""),
            "index_path": str(row.index_path or ""),
            "index_url": str(row.index_url or ""),
            "telegram_message_id": getattr(row, "telegram_message_id", None),
        },
        "parts": evidence_parts,
        "validation": validation,
    }

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return artifact


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-date", default="2026-12-20")
    parser.add_argument("--slot-hour", type=int, default=20)
    parser.add_argument(
        "--output",
        default="audit/v1_backfill_evidence_2026-12-20_20.json",
    )
    args = parser.parse_args()

    report_date = parse_report_date(args.report_date)
    slot_hour = int(args.slot_hour)
    if (report_date, slot_hour) != ALLOWED_SLOT:
        parser.error("only 2026-12-20 20:00 is supported")
        return 2

    artifact = asyncio.run(
        generate(report_date, slot_hour, Path(args.output))
    )
    print(json.dumps(artifact["validation"], ensure_ascii=False, sort_keys=True, indent=2))
    return 0 if artifact["validation"]["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
