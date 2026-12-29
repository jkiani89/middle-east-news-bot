"""One manual, owner-initiated repair of a historical Telegraph slot.

This path is deliberately small and separate from the batch workflow:

* it never collects news, never calls an AI model and never sends Telegram;
* it never runs a migration or a backup;
* it refuses to touch a slot that is not already delivered;
* it verifies every page that is already online (stored hash and the live body) before
  the first write, and stops with ``content_mismatch`` when anything is unproven.

Exit codes: 0 repaired (or nothing to do), 2 invalid input, 3 no trustworthy slot record,
4 ambiguous Telegram record, 5 content mismatch, 6 publication incomplete, 7 slot claimed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from datetime import date, datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dotenv import load_dotenv  # noqa: E402

env_file = ROOT_DIR / ".env"
if env_file.is_file():
    load_dotenv(env_file)

from app.config import settings  # noqa: E402
from app.database.connection import SessionLocal, engine  # noqa: E402
from app.reports.daily_report import (  # noqa: E402
    claim_slot,
    mark_slot_published,
    mark_slot_telegraph,
    report_slot_hours,
    slot_status,
)
from app.reports.telegraph_client import build_client  # noqa: E402
from app.reports.telegraph_report import (  # noqa: E402
    TELEGRAM_SENT,
    TELEGRAPH_COMPLETED,
    TELEGRAPH_CONTENT_MISMATCH,
    get_report_row,
    publish_telegraph_report,
)

logger = logging.getLogger("telegraph_repair")

EXIT_OK = 0
EXIT_INVALID_INPUT = 2
EXIT_NO_SLOT_RECORD = 3
EXIT_AMBIGUOUS_TELEGRAM = 4
EXIT_CONTENT_MISMATCH = 5
EXIT_INCOMPLETE = 6
EXIT_CLAIM_REFUSED = 7
EXIT_TELEGRAPH_NOT_CONFIGURED = 8


def parse_report_date(raw: str | None) -> date:
    """Strict ``YYYY-MM-DD``; anything else is rejected before any connection."""
    text = (raw or "").strip()
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError(f"invalid report date {text!r}: expected YYYY-MM-DD") from exc
    if parsed.isoformat() != text:
        raise ValueError(f"invalid report date {text!r}: expected YYYY-MM-DD")
    return parsed


def validate_target(report_date_raw: str | None, slot_hour_raw: str | int | None) -> tuple[date, int]:
    """Return the one historical slot this run may touch, or raise ValueError."""
    report_date = parse_report_date(report_date_raw)
    if slot_hour_raw is None or str(slot_hour_raw).strip() == "":
        raise ValueError("slot_hour is required together with report_date")
    try:
        slot_hour = int(str(slot_hour_raw).strip())
    except ValueError as exc:
        raise ValueError(f"invalid slot_hour {slot_hour_raw!r}: expected 8 or 20") from exc
    allowed = sorted(report_slot_hours())
    if slot_hour not in allowed:
        raise ValueError(f"slot_hour must be one of {allowed}, got {slot_hour}")
    return report_date, slot_hour


def _summary(status: str, result: dict | None, failures: list[dict] | None = None) -> dict:
    return {
        "status": status,
        "telegraph_status": (result or {}).get("status"),
        "created": (result or {}).get("created", 0),
        "updated": (result or {}).get("updated", 0),
        "reused": (result or {}).get("reused", 0),
        "failure_count": len((result or {}).get("failures") or failures or []),
        "failures": [
            {
                "scope": entry.get("scope"),
                "topic": entry.get("topic"),
                "part": entry.get("part"),
                "reason": entry.get("reason") or entry.get("error"),
            }
            for entry in ((result or {}).get("failures") or failures or [])
        ],
    }


async def repair(
    report_date: date, slot_hour: int, *, dry_run: bool
) -> tuple[int, dict]:
    """Run the controlled repair and return an exit code with a redacted summary."""
    # Telegraph must be switched on and hold a token before anything is claimed or
    # written. Otherwise the run would reach "disabled" after taking the claim and change
    # stored state for no repair. This path never creates a Telegraph account.
    if not settings.telegraph_enabled:
        return EXIT_TELEGRAPH_NOT_CONFIGURED, {"status": "telegraph_disabled"}
    if not str(settings.telegraph_access_token or "").strip():
        return EXIT_TELEGRAPH_NOT_CONFIGURED, {"status": "telegraph_token_missing"}

    async with SessionLocal() as session:
        state = await slot_status(session, report_date, slot_hour)
        if not state:
            return EXIT_NO_SLOT_RECORD, {"status": "no_slot_record"}
        if state.get("status") != "published":
            return EXIT_NO_SLOT_RECORD, {
                "status": "slot_not_delivered",
                "slot_status": state.get("status"),
            }
        message_ids = state.get("message_ids") or []
        if not isinstance(message_ids, list) or not message_ids:
            # A delivered slot with no recorded message ids cannot be proven not to resend.
            return EXIT_AMBIGUOUS_TELEGRAM, {"status": "telegram_record_ambiguous"}

        row = await get_report_row(session, report_date, slot_hour)
        if row is None:
            return EXIT_NO_SLOT_RECORD, {"status": "no_telegraph_record"}
        if str(row.telegram_status or "") != TELEGRAM_SENT:
            return EXIT_AMBIGUOUS_TELEGRAM, {
                "status": "telegram_status_ambiguous",
                "telegram_status": str(row.telegram_status or ""),
            }
        if str(row.status or "") == TELEGRAPH_COMPLETED:
            return EXIT_OK, {"status": "already_complete"}

        if not dry_run:
            outcome = await claim_slot(session, report_date, slot_hour, allow_published=True)
            if outcome != "claimed":
                logger.warning("Slot %s %02d:00 could not be claimed (%s).", report_date, slot_hour, outcome)
                return EXIT_CLAIM_REFUSED, {"status": "claim_refused", "claim": outcome}

        client = build_client()
        result = await publish_telegraph_report(
            session,
            report_date=report_date,
            slot_hour=slot_hour,
            client=client,
            dry_run=dry_run,
            # Never forced: a forced write is exactly what this path must not do.
            force=False,
            persist=not dry_run,
            protect_published_content=True,
        )
        if dry_run:
            # Nothing was persisted, so the slot stays exactly as it was.
            outcome = str((result or {}).get("status") or "")
            code = EXIT_CONTENT_MISMATCH if outcome == TELEGRAPH_CONTENT_MISMATCH else EXIT_OK
            return code, _summary("dry_run", result)

        status = str((result or {}).get("status") or "")
        if status == TELEGRAPH_COMPLETED:
            await mark_slot_telegraph(
                session, report_date, slot_hour, (result or {}).get("index_url"), status
            )
            await mark_slot_published(session, report_date, slot_hour, message_ids)
            return EXIT_OK, _summary("repaired", result)
        if status == TELEGRAPH_CONTENT_MISMATCH:
            # Nothing was written; keep the slot exactly as it was.
            await mark_slot_published(session, report_date, slot_hour, message_ids)
            return EXIT_CONTENT_MISMATCH, _summary("content_mismatch", result)
        await mark_slot_telegraph(
            session, report_date, slot_hour, (result or {}).get("index_url"), status
        )
        await mark_slot_published(session, report_date, slot_hour, message_ids)
        return EXIT_INCOMPLETE, _summary("incomplete", result)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    parser = argparse.ArgumentParser(
        description="Repair one historical Telegraph slot (manual, owner-initiated)"
    )
    parser.add_argument("--report-date", required=True, help="YYYY-MM-DD of the slot")
    parser.add_argument("--slot-hour", required=True, help="8 or 20")
    parser.add_argument("--dry-run", action="store_true", help="verify only; write nothing")
    args = parser.parse_args(argv)

    try:
        report_date, slot_hour = validate_target(args.report_date, args.slot_hour)
    except ValueError as exc:
        parser.error(str(exc))

    logger.info(
        "Historical Telegraph repair for %s %02d:00 (dry_run=%s).",
        report_date,
        slot_hour,
        args.dry_run,
    )
    try:
        code, summary = asyncio.run(repair(report_date, slot_hour, dry_run=args.dry_run))
    finally:
        try:
            asyncio.run(engine.dispose())
        except Exception:  # noqa: BLE001 - shutdown noise must not change the exit code
            logger.warning("Could not dispose the database engine cleanly.")
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
