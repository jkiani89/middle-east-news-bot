"""Dev-only: render and send one daily seasonal card.

Default mode renders the card and prints its size without touching Telegram.
Pass --send to deliver it for real. Credentials are read from the environment or
from an untracked .env / .env.local file, never from the repository.

Usage:
    python scripts/dev_only/send_daily_card.py                  # render only
    python scripts/dev_only/send_daily_card.py --send           # deliver for real
    python scripts/dev_only/send_daily_card.py --send --target both --date 2026-12-04
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env", override=False)
load_dotenv(ROOT / ".env.local", override=False)

from app.config import settings  # noqa: E402
from app.database.connection import SessionLocal, engine  # noqa: E402
from app.reports.daily_card import fetch_top_iran_headline, render_daily_card  # noqa: E402
from app.reports.persian_dates import format_jalali_long  # noqa: E402
from app.scheduler.jobs import daily_card_job  # noqa: E402
from app.telegram.publisher import publish_daily_card_photo  # noqa: E402


async def main(target_date: date, target: str, send: bool) -> int:
    if not send:
        async with SessionLocal() as session:
            headline = await fetch_top_iran_headline(
                session, target_date, settings.timezone
            )
        image_bytes = render_daily_card(target_date, headline)
        print(f"date={target_date} caption={format_jalali_long(target_date)}")
        print(f"headline={headline!r}")
        print(f"image_bytes={len(image_bytes)}")
        print("Dry run only. Re-run with --send to deliver.")
        await engine.dispose()
        return 0

    job_log = await daily_card_job(
        dry_run=False, target_date=target_date, target=target
    )
    print(f"status={job_log.status} messages={job_log.processed_count}")
    if job_log.error_message:
        print(f"error={job_log.error_message}")
    await engine.dispose()
    return 0 if job_log.status == "success" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true", help="deliver the card for real")
    parser.add_argument(
        "--target",
        default=None,
        help="admin | channel | both (default: settings.daily_card_target)",
    )
    parser.add_argument("--date", default=None, help="YYYY-MM-DD (default: today Tehran)")
    parser.add_argument(
        "--dry-run-publisher",
        action="store_true",
        help="exercise the publisher in dry-run mode (no network) before returning",
    )
    args = parser.parse_args()

    if args.date:
        card_date = date.fromisoformat(args.date)
    else:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        card_date = datetime.now(ZoneInfo(settings.timezone)).date()

    if args.dry_run_publisher:
        async def _dry() -> int:
            async with SessionLocal() as session:
                headline = await fetch_top_iran_headline(
                    session, card_date, settings.timezone
                )
            image_bytes = render_daily_card(card_date, headline)
            sent = await publish_daily_card_photo(
                image_bytes=image_bytes,
                caption=f"📅 {format_jalali_long(card_date)}",
                target=args.target,
                dry_run=True,
            )
            print(f"dry_run_destinations={sent}")
            await engine.dispose()
            return 0

        raise SystemExit(asyncio.run(_dry()))

    raise SystemExit(asyncio.run(main(card_date, args.target or "", args.send)))
