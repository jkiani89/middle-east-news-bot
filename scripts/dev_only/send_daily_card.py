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
import json
import logging
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

load_dotenv(ROOT / ".env", override=False)
load_dotenv(ROOT / ".env.local", override=False)

from app.config import settings  # noqa: E402
from app.database.connection import SessionLocal, engine  # noqa: E402
from app.reports.daily_card import fetch_top_iran_headline, render_daily_card  # noqa: E402
from app.reports.persian_dates import format_jalali_long  # noqa: E402
from app.telegram.publisher import publish_daily_card_photo  # noqa: E402


async def main(target_date: date, target: str, send: bool) -> int:
    async with SessionLocal() as session:
        headline = await fetch_top_iran_headline(session, target_date, settings.timezone)

    image_bytes = render_daily_card(target_date, headline)
    caption = f"📅 {format_jalali_long(target_date)}"
    print(f"date={target_date} caption={caption}")
    print(f"headline={headline!r}")
    print(f"image_bytes={len(image_bytes)}")

    if not send:
        print("Dry run only. Re-run with --send to deliver.")
        await engine.dispose()
        return 0

    sent = await publish_daily_card_photo(
        image_bytes=image_bytes,
        caption=caption,
        filename=f"daily_card_{target_date.isoformat()}.jpg",
        target=target or None,
        dry_run=False,
    )
    print(f"sent={json.dumps(sent, ensure_ascii=False)}")
    await engine.dispose()
    if not sent:
        print("No destination configured; nothing was sent.")
        return 1
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true", help="deliver the card for real")
    parser.add_argument(
        "--target",
        default=None,
        help="admin | channel | both (default: settings.daily_card_target)",
    )
    parser.add_argument("--date", default=None, help="YYYY-MM-DD (default: today Tehran)")
    args = parser.parse_args()

    if args.date:
        card_date = date.fromisoformat(args.date)
    else:
        card_date = datetime.now(ZoneInfo(settings.timezone)).date()

    raise SystemExit(asyncio.run(main(card_date, args.target or "", args.send)))
