"""Report publisher integration with the real Publication Operation Ledger table.

Uses the local test PostgreSQL and a fake Telegraph client. No external service is
contacted.
"""

from __future__ import annotations

import json
from datetime import date
from urllib.parse import urlparse

import psycopg
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.database.models import PublicationOperation, TelegraphReport
from app.reports.telegraph_client import TelegraphError, TelegraphPage
from app.reports.telegraph_report import (
    TELEGRAPH_COMPLETED,
    TELEGRAPH_PARTIAL,
    publish_telegraph_report,
)

REPORT_DATE = date(2026, 11, 14)
SLOT_HOUR = 8


def _assert_test_database(sync_dsn: str) -> None:
    parsed = urlparse(sync_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError(
            "Refusing to run operation ledger tests against a non-test database"
        )


@pytest.fixture
async def integration_db(sync_test_dsn, ensure_test_schema):
    _assert_test_database(sync_test_dsn)
    with psycopg.connect(sync_test_dsn, autocommit=True, connect_timeout=3) as conn:
        rows = conn.execute(
            "SELECT to_regclass('public.publication_operations'), "
            "to_regclass('public.telegraph_reports')"
        ).fetchone()
    if rows is None or rows[0] is None or rows[1] is None:
        pytest.skip("ledger/report tables are missing; run alembic upgrade head")
    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    engine = create_async_engine(dsn, future=True, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        await session.execute(delete(PublicationOperation))
        await session.execute(delete(TelegraphReport))
        await session.commit()

    yield factory

    async with factory() as session:
        await session.execute(delete(PublicationOperation))
        await session.execute(delete(TelegraphReport))
        await session.commit()
    await engine.dispose()


def _item(event_id: int) -> dict:
    return {
        "event_id": event_id,
        "topic_key": "ir",
        "topic_fa": "ایران و آمریکا",
        "headline_fa": f"تیتر خبر شماره {event_id}",
        "summary_fa": "خ" * 1200,
        "primary_source": "IRNA",
        "primary_url": f"https://irna.ir/news/{event_id}",
        "first_seen_at": "2026-11-14T07:30:00+00:00",
        "verification_status": "unconfirmed",
        "verification_status_fa": "❓ تأییدنشده (تک‌منبعی)",
        "additional_sources": [],
    }


class _Client:
    def __init__(self, *, fail_create: bool = False) -> None:
        self.access_token = "token"
        self.allow_account_creation = True
        self.fail_create = fail_create
        self.created: list[str] = []
        self.edited: list[tuple[str, str]] = []

    async def ensure_token(self) -> str:
        return "token"

    async def create_page(self, title, content, author_name=None, author_url=None):
        if self.fail_create and "ایران و آمریکا" in title:
            raise TelegraphError("ambiguous create", remote_outcome="unknown")
        path = f"p{len(self.created) + 1}"
        self.created.append(path)
        return TelegraphPage(path=path, url=f"https://telegra.ph/{path}", title=title)

    async def edit_page(self, path, title, content, author_name=None):
        self.edited.append((path, title))
        return TelegraphPage(path=path, url=f"https://telegra.ph/{path}", title=title)


async def test_report_creates_run_manifest_children_and_completes(integration_db, monkeypatch):
    monkeypatch.setattr(settings, "telegraph_enabled", True)
    monkeypatch.setattr(settings, "telegraph_access_token", "token")
    client = _Client()
    items = [_item(n) for n in range(1, 31)]

    async with integration_db() as session:
        result = await publish_telegraph_report(
            session,
            report_date=REPORT_DATE,
            slot_hour=SLOT_HOUR,
            client=client,
            items=items,
            ledger_factory=integration_db,
        )

    assert result["status"] == TELEGRAPH_COMPLETED
    assert result["part_count"] >= 2

    run_scope = f"telegraph_run:{REPORT_DATE.isoformat()}:{SLOT_HOUR:02d}"
    child_scope = f"telegraph:{REPORT_DATE.isoformat()}:{SLOT_HOUR:02d}"
    async with integration_db() as session:
        rows = (
            await session.execute(select(PublicationOperation))
        ).scalars().all()
    runs = [row for row in rows if row.scope_key == run_scope]
    assert len(runs) == 1
    run = runs[0]
    assert run.kind == "telegraph_slot_run"
    assert run.status == "published"
    assert run.expected_content_hash is None
    assert run.incident_id and "telegraph_publisher:" in run.incident_id
    final_result = json.loads(run.result_ref)
    assert final_result["status"] == TELEGRAPH_COMPLETED
    assert final_result["run_id"] == run.operation_id
    assert "requirements" not in final_result

    children = [
        row
        for row in rows
        if row.scope_key == child_scope and row.incident_id == run.operation_id
    ]
    kinds = [child.kind for child in children]
    assert kinds.count("part_content") == result["part_count"]
    assert kinds.count("part_navigation") == result["part_count"]
    assert kinds.count("index_content") == 1
    assert all(child.status == "published" for child in children)
    assert all(child.result_ref for child in children)
    assert all(
        isinstance(child.expected_content_hash, str)
        and child.expected_content_hash.startswith("sha256:")
        for child in children
    )


async def test_unknown_child_blocks_next_run_without_external_write(
    integration_db, monkeypatch
):
    monkeypatch.setattr(settings, "telegraph_enabled", True)
    monkeypatch.setattr(settings, "telegraph_access_token", "token")
    items = [_item(1)]
    failing = _Client(fail_create=True)

    async with integration_db() as session:
        first = await publish_telegraph_report(
            session,
            report_date=REPORT_DATE,
            slot_hour=SLOT_HOUR,
            client=failing,
            items=items,
            ledger_factory=integration_db,
        )

    assert first["status"] == TELEGRAPH_PARTIAL
    run_scope = f"telegraph_run:{REPORT_DATE.isoformat()}:{SLOT_HOUR:02d}"
    child_scope = f"telegraph:{REPORT_DATE.isoformat()}:{SLOT_HOUR:02d}"
    async with integration_db() as session:
        rows = (
            await session.execute(select(PublicationOperation))
        ).scalars().all()
    run = next(row for row in rows if row.scope_key == run_scope)
    assert run.status == "unknown"
    manifest = json.loads(run.result_ref)
    assert manifest["schema"] == "m1b.run_manifest.v1"
    unknown_children = [
        row
        for row in rows
        if row.scope_key == child_scope and row.status == "unknown"
    ]
    assert len(unknown_children) == 1

    retry = _Client()
    async with integration_db() as session:
        second = await publish_telegraph_report(
            session,
            report_date=REPORT_DATE,
            slot_hour=SLOT_HOUR,
            client=retry,
            items=items,
            ledger_factory=integration_db,
        )

    assert second["status"] == "failed"
    assert any(failure.get("scope") == "ledger" for failure in second["failures"])
    assert retry.created == []
    assert retry.edited == []
    async with integration_db() as session:
        runs = (
            await session.execute(
                select(PublicationOperation).where(
                    PublicationOperation.scope_key == run_scope
                )
            )
        ).scalars().all()
    assert len(runs) == 1
