"""Daily 07:00 seasonal calendar card generator and top Iran news selector."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import arabic_reshaper
from bidi.algorithm import get_display
from PIL import Image, ImageDraw, ImageFont, features
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import Event, Summary
from app.reports.persian_dates import (
    _JALALI_MONTHS,
    _PERSIAN_WEEKDAYS,
    gregorian_to_jalali,
    to_persian_digits,
)

DEFAULT_ASSETS_DIR = Path(__file__).resolve().parents[2] / "assets" / "daily_card"

TEXT_COLOR = (71, 71, 48)
CRIMSON_COLOR = (122, 22, 34)
NO_NEWS_FALLBACK = "در ۲۴ ساعت گذشته خبر مهمی درباره ایران ثبت نشده است."

_GREGORIAN_MONTHS_UPPER: tuple[str, ...] = (
    "",
    "JANUARY",
    "FEBRUARY",
    "MARCH",
    "APRIL",
    "MAY",
    "JUNE",
    "JULY",
    "AUGUST",
    "SEPTEMBER",
    "OCTOBER",
    "NOVEMBER",
    "DECEMBER",
)

_SEASON_LAYOUT: dict[str, dict[str, Any]] = {
    "spring": {
        "filename": "spring.jpg",
        "dot_y": 343,
        "note_lines": (630, 680, 732, 781),
    },
    "summer": {
        "filename": "summer.jpg",
        "dot_y": 341,
        "note_lines": (627, 682, 733, 787),
    },
    "autumn": {
        "filename": "autumn.jpg",
        "dot_y": 328,
        "note_lines": (622, 680, 736, 791),
    },
    "winter": {
        "filename": "winter.jpg",
        "dot_y": 328,
        "note_lines": (622, 679, 736, 791),
    },
}


def season_for_jalali_month(month: int) -> str:
    """Return the seasonal template key for a Jalali month (1..12)."""
    if 1 <= month <= 3:
        return "spring"
    if 4 <= month <= 6:
        return "summer"
    if 7 <= month <= 9:
        return "autumn"
    return "winter"


def format_gregorian_upper(target_date: date) -> str:
    """Format a Gregorian date in uppercase (e.g. ``3 DECEMBER 2026``)."""
    return f"{target_date.day} {_GREGORIAN_MONTHS_UPPER[target_date.month]} {target_date.year}"


# Pillow's manylinux/macOS wheels bundle libraqm, which already performs bidi
# reordering and Arabic shaping inside ``draw.text(direction="rtl")``. Only a
# BASIC-engine Pillow (no raqm) needs the manual ``shape_rtl`` pass below; doing
# both would reorder and detach the glyphs twice and scramble the card text.
_HAS_RAQM = bool(features.check("raqm"))


def shape_rtl(text: str) -> str:
    """Reshape Persian/Arabic characters and apply bidi ordering for Pillow."""
    return get_display(arabic_reshaper.reshape(text))


def draw_rtl(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
    anchor: str = "mm",
) -> None:
    """Draw Persian text right-to-left exactly once, whatever the text engine."""
    if _HAS_RAQM:
        draw.text(
            xy, text, font=font, fill=fill, anchor=anchor, direction="rtl", language="fa"
        )
    else:
        draw.text(xy, shape_rtl(text), font=font, fill=fill, anchor=anchor)


def _measure_rtl(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont) -> int:
    """Width of ``text`` rendered the same way ``draw_rtl`` renders it."""
    if _HAS_RAQM:
        return int(draw.textlength(text, font=font, direction="rtl", language="fa"))
    bbox = draw.textbbox((0, 0), shape_rtl(text), font=font)
    return bbox[2] - bbox[0]


def _wrap_persian_lines(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: int,
    max_lines: int = 4,
) -> list[str]:
    words = " ".join((text or "").split()).split()
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        candidate = " ".join([*current, word])
        if _measure_rtl(draw, candidate, font) <= max_width or not current:
            current.append(word)
        else:
            lines.append(" ".join(current))
            current = [word]
            if len(lines) >= max_lines:
                break
    if current and len(lines) < max_lines:
        lines.append(" ".join(current))
    return lines


def render_daily_card(
    target_date: date,
    news_text: str,
    assets_dir: Path | None = None,
) -> bytes:
    """Render the seasonal daily card image as JPEG bytes."""
    root = assets_dir or DEFAULT_ASSETS_DIR
    jy, jm, jd = gregorian_to_jalali(target_date)
    season = season_for_jalali_month(jm)
    layout = _SEASON_LAYOUT[season]

    template_path = root / layout["filename"]
    fonts_dir = root / "fonts"
    f_weekday = ImageFont.truetype(str(fonts_dir / "majallab.ttf"), 36)
    f_day = ImageFont.truetype(str(fonts_dir / "majallab.ttf"), 120)
    f_month = ImageFont.truetype(str(fonts_dir / "majallab.ttf"), 44)
    f_greg = ImageFont.truetype(str(fonts_dir / "georgia.ttf"), 16)
    f_note_body = ImageFont.truetype(str(fonts_dir / "majalla.ttf"), 32)

    with Image.open(template_path) as raw_img:
        im = raw_img.convert("RGB")

    draw = ImageDraw.Draw(im)
    cx = im.width // 2
    dot_y = layout["dot_y"]

    weekday_fa = _PERSIAN_WEEKDAYS[target_date.weekday()]
    day_fa = to_persian_digits(jd)
    month_year_fa = to_persian_digits(f"{_JALALI_MONTHS[jm]} {jy}")
    gregorian_str = format_gregorian_upper(target_date)

    draw_rtl(draw, (cx, dot_y - 3), weekday_fa, f_weekday, TEXT_COLOR)
    draw_rtl(draw, (cx, dot_y + 84), day_fa, f_day, CRIMSON_COLOR)
    draw_rtl(draw, (cx, dot_y + 162), month_year_fa, f_month, TEXT_COLOR)
    draw.text((cx, dot_y + 199), gregorian_str, font=f_greg, fill=TEXT_COLOR, anchor="mm")

    body_text = (news_text or "").strip() or NO_NEWS_FALLBACK
    note_lines = layout["note_lines"]
    wrapped = _wrap_persian_lines(
        draw, body_text, f_note_body, max_width=505, max_lines=len(note_lines)
    )
    for idx, line_text in enumerate(wrapped):
        draw_rtl(
            draw,
            (595, note_lines[idx] - 8),
            line_text,
            f_note_body,
            CRIMSON_COLOR,
            anchor="rs",
        )

    buf = BytesIO()
    im.save(buf, format="JPEG", quality=95)
    return buf.getvalue()


def is_iran_event(countries: list[Any] | None, headline: str = "") -> bool:
    """Return True if an event is about Iran."""
    for country in countries or []:
        norm = str(country or "").strip().casefold()
        if norm in {"ایران", "iran"}:
            return True
    return "ایران" in (headline or "")


async def fetch_top_iran_headline(
    session: AsyncSession,
    target_date: date,
    timezone_name: str = "Asia/Tehran",
) -> str:
    """Fetch the highest-importance Iran headline from the previous local day."""
    tz = ZoneInfo(timezone_name)
    yesterday = target_date - timedelta(days=1)
    start_local = datetime.combine(yesterday, time.min, tzinfo=tz)
    end_local = datetime.combine(target_date, time.min, tzinfo=tz)
    start_utc = start_local.astimezone(ZoneInfo("UTC"))
    end_utc = end_local.astimezone(ZoneInfo("UTC"))

    stmt = (
        select(Event, Summary.headline_fa)
        .outerjoin(Summary, Summary.event_id == Event.id)
        .where(
            Event.status != "merged",
            Event.last_updated_at >= start_utc,
            Event.last_updated_at < end_utc,
        )
        .order_by(Event.importance.desc(), Event.last_updated_at.desc())
    )
    rows = (await session.execute(stmt)).all()
    for event, headline_fa in rows:
        candidate = (headline_fa or event.title or "").strip()
        if is_iran_event(event.countries, candidate) and candidate:
            return candidate
    return NO_NEWS_FALLBACK
