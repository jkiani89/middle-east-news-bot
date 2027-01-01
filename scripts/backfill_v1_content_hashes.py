"""Command-line entry point for the authorized one-slot V1 content-hash backfill.

Default mode is read-only preflight.  Pass ``--execute`` to perform the database
write after every safety check succeeds.  The script never calls Telegraph write
endpoints or sends Telegram messages.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dotenv import load_dotenv  # noqa: E402

env_file = ROOT_DIR / ".env"
if env_file.is_file():
    load_dotenv(env_file)


from app.config import settings  # noqa: E402
from app.database.connection import SessionLocal  # noqa: E402
from app.reports.telegraph_client import TelegraphClient  # noqa: E402
from app.reports.telegraph_readback import (  # noqa: E402
    ReadbackFormatError,
    canonical_hash_from_snapshot,
    normalize_readback_nodes,
    readback_page_snapshot,
)
from app.reports.telegraph_report import get_report_row, normalize_topic_entry  # noqa: E402
from app.reports.v1_content_hash_backfill import (  # noqa: E402
    backfill_v1_content_hashes,
    normalize_proposed_hashes,
)

TARGET_DATE = date(2026, 12, 20)
TARGET_HOUR = 20
DEFAULT_EVIDENCE = ROOT_DIR / "audit" / "v1_backfill_evidence_2026-12-20_20.json"
DEFAULT_BEFORE = ROOT_DIR / "audit" / "v1_backfill_before_state_2026-12-20_20.json"
DEFAULT_AFTER = ROOT_DIR / "audit" / "v1_backfill_after_state_2026-12-20_20.json"


def _refuse_readonly_dsn() -> None:
    parsed = urlparse(settings.database_url)
    username = (parsed.username or "").lower()
    if username == "audit_ro" or "audit" in username:
        raise SystemExit("refusing to use the read-only audit DSN for a write operation")


def _load_proposed(evidence_path: Path) -> list[dict[str, Any]]:
    if not evidence_path.is_file():
        raise SystemExit(f"missing evidence artifact: {evidence_path}")
    payload = json.loads(evidence_path.read_text(encoding="utf-8"))
    parts = payload.get("parts")
    if not isinstance(parts, list):
        raise SystemExit("evidence artifact has no parts list")
    proposed = []
    for part in parts:
        if not isinstance(part, dict):
            raise SystemExit("invalid evidence part")
        proposed.append(
            {
                "topic_key": part["topic_key"],
                "part": part["part"],
                "path": part["path"],
                "proposed_v1_hash": part["proposed_v1_hash"],
            }
        )
    normalize_proposed_hashes(proposed)
    return proposed


def _sanitized_before(row: Any, topic_pages: dict[str, Any]) -> dict[str, Any]:
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "slot": "2026-12-20 20:00",
        "report_date": TARGET_DATE.isoformat(),
        "slot_hour": TARGET_HOUR,
        "status": str(row.status or ""),
        "telegram_status": str(row.telegram_status or ""),
        "index_path": str(row.index_path or ""),
        "telegram_message_id": getattr(row, "telegram_message_id", None),
        "active_part_count": sum(
            1 for _topic, part in _active_parts(topic_pages)
        ),
        "parts": [
            {
                "topic_key": topic,
                "part": part.get("part"),
                "path": str(part.get("path") or "").strip(),
                "stored_content_hash": part.get("content_hash"),
                "stored_content_hash_version": part.get("content_hash_version"),
            }
            for topic, part in _active_parts(topic_pages)
        ],
    }


def _active_parts(topic_pages: Any):
    if not isinstance(topic_pages, dict):
        return []
    out = []
    for topic_key, raw in topic_pages.items():
        entry = raw if isinstance(raw, dict) else {}
        parts = entry.get("parts")
        if not isinstance(parts, list):
            continue
        for part in parts:
            if isinstance(part, dict) and not part.get("retired"):
                out.append((str(topic_key), part))
    return out


async def _run(execute: bool, evidence_path: Path, before_path: Path, after_path: Path) -> int:
    _refuse_readonly_dsn()
    proposed = _load_proposed(evidence_path)

    # Preflight uses a read-only-ish session; keep it separate from the write session.
    async with SessionLocal() as preflight_session:
        row = await get_report_row(preflight_session, TARGET_DATE, TARGET_HOUR)
        if row is None:
            raise SystemExit("target report row is missing")
        topic_pages = row.topic_pages if isinstance(row.topic_pages, dict) else {}
        normalized_pages = {
            str(key): normalize_topic_entry(value)
            for key, value in topic_pages.items()
            if isinstance(value, dict)
        }

        client = TelegraphClient(allow_account_creation=False)
        live_hashes = {}
        for topic_key, entry in normalized_pages.items():
            for part in entry.get("parts") or []:
                if not isinstance(part, dict) or part.get("retired"):
                    continue
                path = str(part.get("path") or "").strip()
                if not path:
                    raise SystemExit(f"missing path for {topic_key}")
                response = await client.get_page(path, return_content=True)
                try:
                    snapshot = readback_page_snapshot(response, path)
                except ReadbackFormatError as exc:
                    raise SystemExit(f"invalid live content for {path}: {exc}") from exc
                live_hashes[(topic_key, part.get("part"), path)] = canonical_hash_from_snapshot(
                    normalize_readback_nodes(snapshot)
                )
                await asyncio.sleep(0.5)

        before_state = _sanitized_before(row, topic_pages)
        before_path.parent.mkdir(parents=True, exist_ok=True)
        before_path.write_text(json.dumps(before_state, ensure_ascii=False, indent=2), encoding="utf-8")

    if not execute:
        print(json.dumps({"mode": "preflight", "before_state": str(before_path), "live_parts": len(live_hashes)}, ensure_ascii=False, indent=2))
        return 0

    async with SessionLocal() as session:
        result = await backfill_v1_content_hashes(
            session,
            report_date=TARGET_DATE,
            slot_hour=TARGET_HOUR,
            proposed_hashes=proposed,
            live_hashes=live_hashes,
            dry_run=False,
        )

    # Fresh read-only verification in a separate session after commit.
    async with SessionLocal() as verify_session:
        verify_row = await get_report_row(verify_session, TARGET_DATE, TARGET_HOUR)
        if verify_row is None:
            raise SystemExit("post-commit verification: target report row is missing")
        verify_pages = verify_row.topic_pages if isinstance(verify_row.topic_pages, dict) else {}
        verify_parts = _active_parts(verify_pages)
        if len(verify_parts) != len(proposed):
            raise SystemExit(
                f"post-commit verification: expected {len(proposed)} active parts, found {len(verify_parts)}"
            )
        expected_by_key = {
            (str(item["topic_key"]), item["part"], str(item["path"]).strip()): item["proposed_v1_hash"]
            for item in proposed
        }
        for topic_key, part in verify_parts:
            path = str(part.get("path") or "").strip()
            key = (str(topic_key), part.get("part"), path)
            if key not in expected_by_key:
                raise SystemExit(f"post-commit verification: unexpected part {key}")
            if str(part.get("content_hash") or "").strip() != expected_by_key[key]:
                raise SystemExit(f"post-commit verification: hash mismatch for {key}")
            if type(part.get("content_hash_version")) is not int or part.get("content_hash_version") != 1:
                raise SystemExit(f"post-commit verification: bad version for {key}")
        if str(verify_row.status or "") != "telegraph_completed" or str(verify_row.telegram_status or "") != "sent":
            raise SystemExit("post-commit verification: slot status changed")

    after_state = {
        "generated_at": datetime.now(UTC).isoformat(),
        "slot": "2026-12-20 20:00",
        "result": result,
        "post_commit_verification": "passed",
    }
    after_path.parent.mkdir(parents=True, exist_ok=True)
    after_path.write_text(json.dumps(after_state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="perform the database write")
    parser.add_argument("--evidence", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--before-output", type=Path, default=DEFAULT_BEFORE)
    parser.add_argument("--after-output", type=Path, default=DEFAULT_AFTER)
    args = parser.parse_args()
    return asyncio.run(_run(args.execute, args.evidence, args.before_output, args.after_output))


if __name__ == "__main__":
    raise SystemExit(main())
