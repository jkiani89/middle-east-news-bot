"""Tests for the one-slot V1 content-hash backfill."""

from __future__ import annotations

from datetime import date
from urllib.parse import urlparse

import psycopg
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.database.models import TelegraphReport
from app.reports.v1_content_hash_backfill import (
    TARGET_PART_COUNT,
    BackfillError,
    SlotNotAllowedError,
    backfill_v1_content_hashes,
)

REPORT_DATE = date(2026, 12, 20)
SLOT_HOUR = 20


@pytest.fixture
async def integration_db(sync_test_dsn, ensure_test_schema):
    parsed = urlparse(sync_test_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError("Refusing to run backfill tests against a non-test database")
    with psycopg.connect(sync_test_dsn, autocommit=True, connect_timeout=3) as conn:
        rows = conn.execute(
            "SELECT to_regclass('public.telegraph_reports')"
        ).fetchone()
    if rows is None or rows[0] is None:
        pytest.skip("telegraph_reports table is missing; run alembic upgrade head")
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

    yield factory

    async with factory() as session:
        await session.execute(
            TelegraphReport.__table__.delete().where(
                TelegraphReport.report_date == REPORT_DATE,
                TelegraphReport.slot_hour == SLOT_HOUR,
            )
        )
        await session.commit()
    await engine.dispose()



def _parts():
    topics = [
        ("il", 1),
        ("il", 2),
        ("ir", 1),
        ("me", 1),
        ("me", 2),
        ("us", 1),
        ("ye", 1),
        ("other", 1),
        ("ru-ua", 1),
        ("us-cn", 1),
    ]
    parts = []
    for index, (topic, number) in enumerate(topics, start=1):
        parts.append(
            {
                "topic_key": topic,
                "part": number,
                "path": f"path-{topic}-{number}",
                "extra_field": f"keep-{index}",
            }
        )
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
                "extra_field": part["extra_field"],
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
            q["proposed_v1_hash"] for q in proposed if q["topic_key"] == p["topic_key"] and q["part"] == p["part"]
        )
        for p in parts
    }


@pytest.fixture
async def report_row(integration_db):
    parts = _parts()
    topic_pages = _topic_pages(parts)
    proposed = _proposed(parts)
    async with integration_db() as session:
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
    yield parts, proposed, topic_pages
    async with integration_db() as session:
        await session.execute(
            TelegraphReport.__table__.delete().where(
                TelegraphReport.report_date == REPORT_DATE,
                TelegraphReport.slot_hour == SLOT_HOUR,
            )
        )
        await session.commit()


async def test_successful_backfill_commits_and_preserves_jsonb(integration_db, report_row):
    parts, proposed, original_pages = report_row
    live = _live(parts, proposed)

    async with integration_db() as session:
        result = await backfill_v1_content_hashes(
            session,
            report_date=REPORT_DATE,
            slot_hour=SLOT_HOUR,
            proposed_hashes=proposed,
            live_hashes=live,
            dry_run=False,
        )

    assert result["executed"] is True
    assert result["updated_count"] == TARGET_PART_COUNT
    assert result["before_hash_count"] == 0
    assert result["after_hash_count"] == TARGET_PART_COUNT

    async with integration_db() as session:
        row = (
            await session.execute(
                select(TelegraphReport).where(
                    TelegraphReport.report_date == REPORT_DATE,
                    TelegraphReport.slot_hour == SLOT_HOUR,
                )
            )
        ).scalar_one()
        assert row.status == "telegraph_completed"
        assert row.telegram_status == "sent"
        assert row.index_path == "index-path"

        for _topic, part in _active_parts_from_pages(row.topic_pages):
            assert part["content_hash"].startswith("sha256:")
            assert part["content_hash_version"] == 1
            assert part["extra_field"].startswith("keep-")
            assert part["url"].startswith("https://telegra.ph/")

        # Unrelated topic-level fields are preserved.
        for _topic, entry in row.topic_pages.items():
            assert entry.get("unrelated") is True


def _active_parts_from_pages(topic_pages):
    out = []
    for topic, raw in topic_pages.items():
        for part in raw.get("parts", []):
            if not part.get("retired"):
                out.append((topic, part))
    return out


async def test_wrong_slot_is_refused(integration_db, report_row):
    parts, proposed, _original = report_row
    with pytest.raises(SlotNotAllowedError):
        async with integration_db() as session:
            await backfill_v1_content_hashes(
                session,
                report_date=date(2026, 12, 21),
                slot_hour=20,
                proposed_hashes=proposed,
                dry_run=True,
            )


async def test_missing_part_is_refused(integration_db, report_row):
    parts, proposed, _original = report_row
    proposed = [item for item in proposed if item["topic_key"] != "us-cn"]
    # Keep count at 10 by duplicating an unrelated entry? Instead expect count error.
    with pytest.raises(BackfillError):
        async with integration_db() as session:
            await backfill_v1_content_hashes(
                session,
                report_date=REPORT_DATE,
                slot_hour=SLOT_HOUR,
                proposed_hashes=proposed,
                dry_run=True,
            )


async def test_extra_part_is_refused(integration_db, report_row):
    parts, proposed, _original = report_row
    proposed = proposed + [
        {
            "topic_key": "extra",
            "part": 1,
            "path": "extra-path",
            "proposed_v1_hash": "sha256:" + "b" * 64,
        }
    ]
    # Remove one to keep 10? Extra DB part scenario: add a DB part instead.
    # Here proposed has 11 entries -> count error.
    with pytest.raises(BackfillError):
        async with integration_db() as session:
            await backfill_v1_content_hashes(
                session,
                report_date=REPORT_DATE,
                slot_hour=SLOT_HOUR,
                proposed_hashes=proposed,
                dry_run=True,
            )


async def test_path_mismatch_is_refused(integration_db, report_row):
    parts, proposed, _original = report_row
    proposed[0]["path"] = "wrong-path"
    with pytest.raises(BackfillError):
        async with integration_db() as session:
            await backfill_v1_content_hashes(
                session,
                report_date=REPORT_DATE,
                slot_hour=SLOT_HOUR,
                proposed_hashes=proposed,
                dry_run=True,
            )


async def test_malformed_hash_is_refused(integration_db, report_row):
    parts, proposed, _original = report_row
    proposed[0]["proposed_v1_hash"] = "sha256:NOTHEX"
    with pytest.raises(BackfillError):
        async with integration_db() as session:
            await backfill_v1_content_hashes(
                session,
                report_date=REPORT_DATE,
                slot_hour=SLOT_HOUR,
                proposed_hashes=proposed,
                dry_run=True,
            )


async def test_existing_hash_is_refused(integration_db):
    parts = _parts()
    topic_pages = _topic_pages(parts)
    # Add an existing valid hash to one part.
    topic_pages["il"]["parts"][0]["content_hash"] = "sha256:" + "c" * 64
    topic_pages["il"]["parts"][0]["content_hash_version"] = 1
    proposed = _proposed(parts)

    async with integration_db() as session:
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

    with pytest.raises(BackfillError):
        async with integration_db() as session:
            await backfill_v1_content_hashes(
                session,
                report_date=REPORT_DATE,
                slot_hour=SLOT_HOUR,
                proposed_hashes=proposed,
                dry_run=True,
            )

    async with integration_db() as session:
        await session.execute(
            TelegraphReport.__table__.delete().where(
                TelegraphReport.report_date == REPORT_DATE,
                TelegraphReport.slot_hour == SLOT_HOUR,
            )
        )
        await session.commit()


async def test_live_hash_mismatch_is_refused(integration_db, report_row):
    parts, proposed, _original = report_row
    live = _live(parts, proposed)
    live[proposed[0]["topic_key"], proposed[0]["part"], proposed[0]["path"]] = "sha256:" + "f" * 64
    with pytest.raises(BackfillError):
        async with integration_db() as session:
            await backfill_v1_content_hashes(
                session,
                report_date=REPORT_DATE,
                slot_hour=SLOT_HOUR,
                proposed_hashes=proposed,
                live_hashes=live,
                dry_run=True,
            )


async def test_dry_run_does_not_write(integration_db, report_row):
    parts, proposed, original_pages = report_row
    live = _live(parts, proposed)

    async with integration_db() as session:
        result = await backfill_v1_content_hashes(
            session,
            report_date=REPORT_DATE,
            slot_hour=SLOT_HOUR,
            proposed_hashes=proposed,
            live_hashes=live,
            dry_run=True,
        )
    assert result["executed"] is False
    assert result["transaction"] == "rolled_back"

    async with integration_db() as session:
        row = (
            await session.execute(
                select(TelegraphReport).where(
                    TelegraphReport.report_date == REPORT_DATE,
                    TelegraphReport.slot_hour == SLOT_HOUR,
                )
            )
        ).scalar_one()
        for _topic, part in _active_parts_from_pages(row.topic_pages):
            assert part.get("content_hash") is None


async def test_readback_failure_rolls_back(integration_db, report_row):
    parts, proposed, _original = report_row
    live = _live(parts, proposed)

    from app.reports import v1_content_hash_backfill as module

    original_verify = module._verify_readback

    def failing_verify(*args, **kwargs):
        raise module.BackfillError("simulated read-back mismatch")

    module._verify_readback = failing_verify
    try:
        with pytest.raises(module.BackfillError):
            async with integration_db() as session:
                await backfill_v1_content_hashes(
                    session,
                    report_date=REPORT_DATE,
                    slot_hour=SLOT_HOUR,
                    proposed_hashes=proposed,
                    live_hashes=live,
                    dry_run=False,
                )
    finally:
        module._verify_readback = original_verify

    async with integration_db() as session:
        row = (
            await session.execute(
                select(TelegraphReport).where(
                    TelegraphReport.report_date == REPORT_DATE,
                    TelegraphReport.slot_hour == SLOT_HOUR,
                )
            )
        ).scalar_one()
        for _topic, part in _active_parts_from_pages(row.topic_pages):
            assert part.get("content_hash") is None


async def test_extra_db_part_is_refused(integration_db):
    parts = _parts()
    topic_pages = _topic_pages(parts)
    # Add an extra active part to one topic.
    topic_pages["il"]["parts"].append(
        {
            "part": 3,
            "path": "extra-il-3",
            "url": "https://telegra.ph/extra-il-3",
            "item_count": 1,
            "content_hash": None,
            "content_hash_version": None,
            "extra_field": "keep-extra",
        }
    )
    proposed = _proposed(parts)

    async with integration_db() as session:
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

    with pytest.raises(BackfillError):
        async with integration_db() as session:
            await backfill_v1_content_hashes(
                session,
                report_date=REPORT_DATE,
                slot_hour=SLOT_HOUR,
                proposed_hashes=proposed,
                dry_run=True,
            )

    async with integration_db() as session:
        await session.execute(
            TelegraphReport.__table__.delete().where(
                TelegraphReport.report_date == REPORT_DATE,
                TelegraphReport.slot_hour == SLOT_HOUR,
            )
        )
        await session.commit()


async def test_duplicate_active_part_is_refused(integration_db):
    parts = _parts()
    topic_pages = _topic_pages(parts)
    # Keep only the target topic so the row has exactly ten active parts.
    topic_pages = {"il": topic_pages["il"]}
    # 10 active entries: one duplicated key, plus the remaining parts.
    topic_pages["il"]["parts"] = [
        {
            "part": 1,
            "path": "path-il-1",
            "url": "https://telegra.ph/path-il-1",
            "item_count": 3,
            "content_hash": None,
            "content_hash_version": None,
            "extra_field": "keep-1",
        },
        {
            "part": 1,
            "path": "path-il-1",
            "url": "https://telegra.ph/path-il-1",
            "item_count": 3,
            "content_hash": None,
            "content_hash_version": None,
            "extra_field": "duplicate",
        },
    ] + [
        {
            "part": part["part"],
            "path": part["path"],
            "url": f"https://telegra.ph/{part['path']}",
            "item_count": 3,
            "content_hash": None,
            "content_hash_version": None,
            "extra_field": part["extra_field"],
        }
        for part in parts[2:]
    ]
    proposed = _proposed(parts)

    async with integration_db() as session:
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

    with pytest.raises(BackfillError, match="duplicate active DB parts"):
        async with integration_db() as session:
            await backfill_v1_content_hashes(
                session,
                report_date=REPORT_DATE,
                slot_hour=SLOT_HOUR,
                proposed_hashes=proposed,
                dry_run=True,
            )

    async with integration_db() as session:
        await session.execute(
            TelegraphReport.__table__.delete().where(
                TelegraphReport.report_date == REPORT_DATE,
                TelegraphReport.slot_hour == SLOT_HOUR,
            )
        )
        await session.commit()
