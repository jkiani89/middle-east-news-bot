"""Concurrency tests for the V1 content-hash backfill."""

from __future__ import annotations

import asyncio
from datetime import date
from urllib.parse import urlparse

import psycopg
import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.database.models import TelegraphReport
from app.reports.v1_content_hash_backfill import BackfillError, backfill_v1_content_hashes

REPORT_DATE = date(2026, 12, 20)
SLOT_HOUR = 20


def _parts():
    topics = [
        ("il", 1), ("il", 2), ("ir", 1), ("me", 1), ("me", 2),
        ("us", 1), ("ye", 1), ("other", 1), ("ru-ua", 1), ("us-cn", 1),
    ]
    parts = []
    for _index, (topic, number) in enumerate(topics, start=1):
        parts.append({"topic_key": topic, "part": number, "path": f"path-{topic}-{number}"})
    return parts


def _topic_pages(parts):
    pages = {}
    for part in parts:
        topic = part["topic_key"]
        pages.setdefault(topic, {"name_fa": topic, "parts": [], "unrelated": True})
        pages[topic]["parts"].append(
            {
                "part": part["part"],
                "path": part["path"],
                "url": f"https://telegra.ph/{part['path']}",
                "item_count": 3,
                "content_hash": None,
                "content_hash_version": None,
            }
        )
    return pages


def _proposed(parts):
    return [
        {
            "topic_key": part["topic_key"],
            "part": part["part"],
            "path": part["path"],
            "proposed_v1_hash": f"sha256:{'a' * 60}{i:04x}",
        }
        for i, part in enumerate(parts, start=1)
    ]


def _live(parts, proposed):
    return {
        (p["topic_key"], p["part"], p["path"]): next(
            q["proposed_v1_hash"] for q in proposed
            if q["topic_key"] == p["topic_key"] and q["part"] == p["part"]
        )
        for p in parts
    }


@pytest.fixture
async def integration_db(sync_test_dsn, ensure_test_schema):
    parsed = urlparse(sync_test_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError("Refusing to run against a non-test database")
    with psycopg.connect(sync_test_dsn, autocommit=True, connect_timeout=3) as conn:
        rows = conn.execute("SELECT to_regclass('public.telegraph_reports')").fetchone()
    if rows is None or rows[0] is None:
        pytest.skip("telegraph_reports table is missing")
    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    engine = create_async_engine(dsn, future=True, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(
            TelegraphReport.__table__.delete().where(
                TelegraphReport.report_date == REPORT_DATE,
                TelegraphReport.slot_hour == SLOT_HOUR,
            )
        )
        await session.commit()
    yield factory, _parts()
    async with factory() as session:
        await session.execute(
            TelegraphReport.__table__.delete().where(
                TelegraphReport.report_date == REPORT_DATE,
                TelegraphReport.slot_hour == SLOT_HOUR,
            )
        )
        await session.commit()
    await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_backfills_one_wins_one_fails(integration_db):
    factory, parts = integration_db
    topic_pages = _topic_pages(parts)
    proposed = _proposed(parts)
    live = _live(parts, proposed)

    async with factory() as session:
        row = TelegraphReport(
            report_date=REPORT_DATE,
            slot_hour=SLOT_HOUR,
            status="telegraph_completed",
            telegram_status="sent",
            topic_pages=topic_pages,
            index_path="index-path",
        )
        session.add(row)
        await session.commit()

    async def worker():
        async with factory() as session:
            return await backfill_v1_content_hashes(
                session,
                report_date=REPORT_DATE,
                slot_hour=SLOT_HOUR,
                proposed_hashes=proposed,
                live_hashes=live,
                dry_run=False,
            )

    results = await asyncio.gather(worker(), worker(), return_exceptions=True)
    successes = [r for r in results if not isinstance(r, Exception)]
    failures = [r for r in results if isinstance(r, Exception)]
    assert len(successes) == 1
    assert len(failures) == 1
    assert isinstance(failures[0], BackfillError)


@pytest.mark.asyncio
async def test_expected_previous_hash_mismatch_aborts(integration_db):
    factory, parts = integration_db
    topic_pages = _topic_pages(parts)
    proposed = _proposed(parts)
    live = _live(parts, proposed)

    async with factory() as session:
        row = TelegraphReport(
            report_date=REPORT_DATE,
            slot_hour=SLOT_HOUR,
            status="telegraph_completed",
            telegram_status="sent",
            topic_pages=topic_pages,
            index_path="index-path",
        )
        session.add(row)
        await session.commit()

    async with factory() as session:
        await backfill_v1_content_hashes(
            session,
            report_date=REPORT_DATE,
            slot_hour=SLOT_HOUR,
            proposed_hashes=proposed,
            live_hashes=live,
            dry_run=False,
        )

    wrong_previous = dict.fromkeys(_live(parts, proposed), "sha256:" + "0" * 64)
    async with factory() as session:
        with pytest.raises(BackfillError):
            await backfill_v1_content_hashes(
                session,
                report_date=REPORT_DATE,
                slot_hour=SLOT_HOUR,
                proposed_hashes=proposed,
                live_hashes=live,
                dry_run=False,
                allow_overwrite=True,
                expected_previous_hashes=wrong_previous,
            )
