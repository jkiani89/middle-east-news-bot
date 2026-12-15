"""Real-PostgreSQL tests for the daily-report exclusion of blocked events (Phase B).

The exclusion is a SQL condition (``Event.id.not_in(blocked_event_ids)``), so a scripted
session can only prove the shape of the call. These tests build real rows and run the
real query. They need a reachable PostgreSQL (CI provides one as a service container);
locally they skip with the same message as the other database tests.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database.models import Article, ArticleEvent, Event, Source, Summary
from app.reports.daily_report import fetch_report_items, report_window

TAG = "phaseb-report-test"
REPORT_DATE = date(2031, 2, 1)
SLOT_HOUR = 8


@pytest.fixture
async def pg_factory(sync_test_dsn, ensure_test_schema):
    """Async session factory that removes every row this test created."""
    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    engine = create_async_engine(dsn, future=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    yield factory

    async with factory() as session:
        article_ids = (
            await session.scalars(select(Article.id).where(Article.title.like(f"{TAG}%")))
        ).all()
        event_ids = (
            await session.scalars(select(Event.id).where(Event.title.like(f"{TAG}%")))
        ).all()
        if event_ids:
            await session.execute(delete(Summary).where(Summary.event_id.in_(event_ids)))
            await session.execute(
                delete(ArticleEvent).where(ArticleEvent.event_id.in_(event_ids))
            )
        if article_ids:
            await session.execute(
                delete(ArticleEvent).where(ArticleEvent.article_id.in_(article_ids))
            )
            await session.execute(delete(Article).where(Article.id.in_(article_ids)))
        if event_ids:
            await session.execute(delete(Event).where(Event.id.in_(event_ids)))
        await session.execute(delete(Source).where(Source.name.like(f"{TAG}%")))
        await session.commit()
    await engine.dispose()


async def _seed(session) -> tuple[int, int, int]:
    """Three events: healthy, fully blocked, and one with a healthy sibling."""
    _date, window_start, _window_end = report_window(REPORT_DATE, SLOT_HOUR)
    collected = window_start + timedelta(hours=1)

    source = Source(name=f"{TAG}-src")
    session.add(source)
    await session.flush()

    def event(label: str) -> Event:
        row = Event(
            title=f"{TAG} {label}",
            event_type="MIL",
            countries=["ایران"],
            actors=[],
            location="تهران",
            first_seen_at=collected,
            last_updated_at=collected,
            importance=5,
            status="active",
        )
        session.add(row)
        return row

    healthy = event("healthy")
    blocked = event("blocked")
    mixed = event("mixed")
    await session.flush()

    def article(index: int, status: str) -> Article:
        row = Article(
            source_id=source.id,
            title=f"{TAG} article {index}",
            original_url=f"https://example.test/{TAG}/{index}",
            canonical_url=f"https://example.test/{TAG}/{index}",
            content_hash=f"{index:064d}",
            collected_at=collected,
            status=status,
        )
        session.add(row)
        return row

    links = [
        (article(1, "summarized"), healthy),
        (article(2, "latin_leakage_blocked"), blocked),
        (article(3, "summarized"), mixed),
        (article(4, "latin_leakage_blocked"), mixed),
    ]
    await session.flush()
    for art, ev in links:
        session.add(ArticleEvent(article_id=art.id, event_id=ev.id, match_type="initial"))
    for ev in (healthy, blocked, mixed):
        session.add(
            Summary(
                event_id=ev.id,
                headline_fa="تیتر فارسی رویداد آزمایشی",
                summary_fa="خلاصه فارسی رویداد آزمایشی برای بررسی گزارش روزانه.",
                details_fa={"source": f"{TAG}-src", "url": "https://example.test/x"},
                verification_status="unconfirmed",
                model_name="test",
                prompt_version="v2",
            )
        )
    await session.commit()
    return healthy.id, blocked.id, mixed.id


@pytest.mark.asyncio
async def test_blocked_event_is_excluded_and_healthy_event_is_kept(pg_factory) -> None:
    """A Latin-blocked event never reaches the bulletin; a healthy event still does."""
    async with pg_factory() as session:
        healthy_id, blocked_id, _mixed_id = await _seed(session)

    async with pg_factory() as session:
        _date, items, meta = await fetch_report_items(
            session, report_date=REPORT_DATE, slot_hour=SLOT_HOUR, include_all=True
        )

    ids = {item["event_id"] for item in items}
    # The blocked event is the only one removed: the healthy event is the single item.
    assert ids == {healthy_id}
    assert blocked_id not in ids
    assert len(items) == 1
    assert items[0]["review_pending"] is False
    assert meta["flagged_events_included"] == 0


@pytest.mark.asyncio
async def test_same_result_in_the_filtered_bulletin_path(pg_factory) -> None:
    """The non-completeness path follows the same rule."""
    async with pg_factory() as session:
        healthy_id, blocked_id, _mixed_id = await _seed(session)

    async with pg_factory() as session:
        _date, items, _meta = await fetch_report_items(
            session, report_date=REPORT_DATE, slot_hour=SLOT_HOUR, include_all=False
        )

    ids = {item["event_id"] for item in items}
    assert healthy_id in ids
    assert blocked_id not in ids


@pytest.mark.asyncio
async def test_event_with_one_blocked_article_is_excluded_entirely(pg_factory) -> None:
    """Documented current rule: one blocked sibling still removes the event.

    The pipeline cannot build this state (a park creates its own ``flagged`` event and
    EventMatcher only merges into ``active`` events), so this test records the report
    rule rather than a live production path. It would change only with a report redesign
    that can address one article instead of the event.
    """
    async with pg_factory() as session:
        _healthy_id, _blocked_id, mixed_id = await _seed(session)

    async with pg_factory() as session:
        _date, items, _meta = await fetch_report_items(
            session, report_date=REPORT_DATE, slot_hour=SLOT_HOUR, include_all=True
        )

    ids = {item["event_id"] for item in items}
    assert mixed_id not in ids
