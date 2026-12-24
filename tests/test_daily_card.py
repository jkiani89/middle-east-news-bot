"""Tests for the 07:00 seasonal daily card renderer, Iran selector, and admin routing."""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from PIL import Image

from app.config import settings
from app.reports import daily_card as daily_card_module
from app.reports.daily_card import (
    NO_NEWS_FALLBACK,
    draw_rtl,
    fetch_top_iran_headline,
    format_gregorian_upper,
    is_iran_event,
    render_daily_card,
    season_for_jalali_month,
    shape_rtl,
)
from app.telegram.publisher import publish_daily_card_photo
from scripts import run_once
from tests.publication_ledger_fake import FakePublicationLedger


def test_season_for_jalali_month_maps_all_four_seasons() -> None:
    for m in (1, 2, 3):
        assert season_for_jalali_month(m) == "spring"
    for m in (4, 5, 6):
        assert season_for_jalali_month(m) == "summer"
    for m in (7, 8, 9):
        assert season_for_jalali_month(m) == "autumn"
    for m in (10, 11, 12):
        assert season_for_jalali_month(m) == "winter"


def test_format_gregorian_upper() -> None:
    assert format_gregorian_upper(date(2026, 12, 3)) == "3 DECEMBER 2026"
    assert format_gregorian_upper(date(2026, 3, 21)) == "21 MARCH 2026"


@pytest.mark.parametrize(
    "sample_date",
    [
        date(2026, 3, 21),   # Spring (1 Farvardin)
        date(2026, 6, 22),   # Summer (1 Tir)
        date(2026, 12, 3),   # Autumn (12 Azar)
        date(2026, 12, 22),  # Winter (1 Dey)
    ],
)
def test_render_daily_card_produces_valid_jpeg_for_each_season(sample_date: date) -> None:
    raw = render_daily_card(
        sample_date,
        "اعلام مواضع جدید ایران درباره تحولات امنیتی منطقه و تأکید بر حفظ ثبات در خلیج فارس",
    )
    assert len(raw) > 20_000
    with Image.open(BytesIO(raw)) as img:
        assert img.format == "JPEG"
        assert img.size == (686, 1024)


def test_draw_rtl_leaves_text_unshaped_when_raqm_engine_is_available(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    fake_draw = SimpleNamespace(text=lambda *args, **kwargs: calls.append((args, kwargs)))

    monkeypatch.setattr(daily_card_module, "_HAS_RAQM", True)
    draw_rtl(fake_draw, (10, 20), "آذر ۱۴۰۵", font="F", fill=(1, 2, 3))

    (args, kwargs) = calls[0]
    assert args[0] == (10, 20)
    assert args[1] == "آذر ۱۴۰۵"
    assert kwargs["direction"] == "rtl"
    assert kwargs["language"] == "fa"
    assert kwargs["anchor"] == "mm"


def test_draw_rtl_shapes_exactly_once_when_raqm_engine_is_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []
    fake_draw = SimpleNamespace(text=lambda *args, **kwargs: calls.append((args, kwargs)))

    monkeypatch.setattr(daily_card_module, "_HAS_RAQM", False)
    draw_rtl(fake_draw, (0, 0), "آذر ۱۴۰۵", font="F", fill=(0, 0, 0), anchor="rs")

    (args, kwargs) = calls[0]
    assert args[1] == shape_rtl("آذر ۱۴۰۵")
    assert "direction" not in kwargs
    assert kwargs["anchor"] == "rs"


def test_is_iran_event_checks_countries_and_headline_fallback() -> None:
    assert is_iran_event(["ایران", "عراق"], "خبر") is True
    assert is_iran_event(["Iran"], "news") is True
    assert is_iran_event(["قطر"], "نشست منطقه‌ای در دوحه") is False
    assert is_iran_event([], "تأکید ایران بر امنیت خلیج فارس") is True


@pytest.mark.asyncio
async def test_fetch_top_iran_headline_picks_highest_importance_iran_event() -> None:
    non_iran = SimpleNamespace(countries=["مصر"], title="خبر مصر")
    iran_ev = SimpleNamespace(countries=["ایران", "عراق"], title="عنوان خام")

    result_mock = MagicMock()
    result_mock.all.return_value = [
        (non_iran, "تیتر مهم مصر"),
        (iran_ev, "تأکید تهران بر گسترش همکاری‌های منطقه‌ای"),
    ]
    session = AsyncMock()
    session.execute.return_value = result_mock

    headline = await fetch_top_iran_headline(session, date(2026, 12, 3))
    assert headline == "تأکید تهران بر گسترش همکاری‌های منطقه‌ای"


@pytest.mark.asyncio
async def test_fetch_top_iran_headline_returns_fallback_when_none_found() -> None:
    result_mock = MagicMock()
    result_mock.all.return_value = []
    session = AsyncMock()
    session.execute.return_value = result_mock

    headline = await fetch_top_iran_headline(session, date(2026, 12, 3))
    assert headline == NO_NEWS_FALLBACK


@pytest.mark.asyncio
async def test_publish_daily_card_photo_defaults_to_admin_chat_only(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 123456789)
    monkeypatch.setattr(settings, "telegram_channel_id", "-100999888777")
    monkeypatch.setattr(settings, "daily_card_target", "admin")

    fake_bot = AsyncMock()
    fake_bot.send_photo.return_value = SimpleNamespace(message_id=777)

    sent = await publish_daily_card_photo(
        b"jpeg-bytes",
        caption="📅 پنج‌شنبه ۱۲ آذر ۱۴۰۵",
        bot=fake_bot,
        ledger=FakePublicationLedger(),
    )
    assert sent == [{"chat_id": "123456789", "message_id": 777, "type": "admin"}]
    assert fake_bot.send_photo.await_count == 1
    assert fake_bot.send_photo.await_args.kwargs["chat_id"] == "123456789"


@pytest.mark.asyncio
async def test_should_run_daily_card_window_and_idempotency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "daily_card_enabled", True)
    monkeypatch.setattr(settings, "daily_card_hour", 7)

    class _FakeSessionCtx:
        def __init__(self, existing_id):
            self.existing_id = existing_id

        async def __aenter__(self):
            s = AsyncMock()
            s.scalar.return_value = self.existing_id
            return s

        async def __aexit__(self, *args):
            return False

    tz = ZoneInfo("Asia/Tehran")
    at_07_15 = datetime(2026, 12, 3, 7, 15, tzinfo=tz)
    at_12_00 = datetime(2026, 12, 3, 12, 0, tzinfo=tz)

    with (
        patch.object(run_once, "local_now", return_value=at_07_15),
        patch.object(run_once, "SessionLocal", return_value=_FakeSessionCtx(None)),
    ):
        ok, _ = await run_once.should_run_daily_card(
            force=False, ledger=FakePublicationLedger()
        )
        assert ok is True

    with (
        patch.object(run_once, "local_now", return_value=at_07_15),
        patch.object(run_once, "SessionLocal", return_value=_FakeSessionCtx(42)),
    ):
        ok, reason = await run_once.should_run_daily_card(
            force=False, ledger=FakePublicationLedger()
        )
        assert ok is False
        assert "already sent" in reason

    with (
        patch.object(run_once, "local_now", return_value=at_12_00),
        patch.object(run_once, "SessionLocal", return_value=_FakeSessionCtx(None)),
    ):
        ok, _ = await run_once.should_run_daily_card(
            force=False, ledger=FakePublicationLedger()
        )
        assert ok is False
        ok_forced, _ = await run_once.should_run_daily_card(
            force=True, ledger=FakePublicationLedger()
        )
        assert ok_forced is True
