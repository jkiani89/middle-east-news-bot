"""Phase 2C.1 tests: Telegraph publication paths through the Publication Ledger.

Every test uses the isolated ``newsbot_test`` PostgreSQL database, an in-memory fake
Telegraph client and a minimal fake TelegraphReport session. No Telegraph HTTP request
is made and no account is created.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date
from typing import Any
from unittest.mock import AsyncMock
from urllib.parse import urlparse

import httpx
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

import app.reports.telegraph_client as telegraph_client_module
from app.database.models import PublicationOperation
from app.publication_integration import (
    PublicationLedgerAdapter,
    classify_telegraph_failure,
    telegraph_content_hash,
    telegraph_index_operation_id,
    telegraph_scope_key,
    telegraph_topic_create_operation_id,
)
from app.publication_operations import (
    STATUS_FAILED,
    STATUS_IN_FLIGHT,
    STATUS_PUBLISHED,
    STATUS_UNKNOWN,
    OperationLedgerError,
    begin_operation,
    finish_operation,
)
from app.reports.telegraph_client import (
    TelegraphAmbiguousError,
    TelegraphClient,
    TelegraphNotConfiguredError,
    TelegraphPage,
    TelegraphRejectedError,
)
from app.reports.telegraph_report import (
    TELEGRAPH_COMPLETED,
    TELEGRAPH_PARTIAL,
    _recover_pending_page,
    build_topic_part,
    publish_telegraph_report,
)

REPORT_DATE = date(2026, 11, 17)
SLOT_HOUR = 20


def _assert_test_database(sync_dsn: str) -> None:
    parsed = urlparse(sync_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError(
            "Refusing to run Telegraph Ledger tests against a non-test database"
        )


@pytest.fixture
async def ledger_db(sync_test_dsn):
    _assert_test_database(sync_test_dsn)
    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    engine = create_async_engine(dsn, future=True, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(
                lambda sync_conn: PublicationOperation.__table__.create(
                    sync_conn, checkfirst=True
                )
            )
    except Exception as exc:  # noqa: BLE001 - keep unit-only runs usable
        await engine.dispose()
        pytest.skip(f"PostgreSQL not reachable: {exc}")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        await session.execute(delete(PublicationOperation))
        await session.commit()
    yield factory
    async with factory() as session:
        await session.execute(delete(PublicationOperation))
        await session.commit()
    await engine.dispose()


async def _rows(factory: Any) -> list[PublicationOperation]:
    async with factory() as session:
        return list(
            await session.scalars(
                select(PublicationOperation).order_by(PublicationOperation.operation_id)
            )
        )


class _Session:
    def __init__(self, row=None):
        self.row = row
        self.commits = 0

    async def scalar(self, stmt):  # noqa: ARG002 - only the slot lookup is used
        return self.row

    def add(self, obj):
        self.row = obj

    async def commit(self):
        self.commits += 1


class _FailNthCommitFactory:
    def __init__(self, inner: Any, *, fail_on_commit: int) -> None:
        self._inner = inner
        self._fail_on = fail_on_commit
        self.commit_count = 0

    def __call__(self) -> Any:
        inner_session = self._inner()
        outer = self

        class _Session:
            async def __aenter__(self) -> _Session:
                await inner_session.__aenter__()
                return self

            async def __aexit__(self, *args: Any) -> Any:
                return await inner_session.__aexit__(*args)

            def __getattr__(self, name: str) -> Any:
                return getattr(inner_session, name)

            async def commit(self) -> Any:
                outer.commit_count += 1
                if outer.commit_count == outer._fail_on:
                    raise RuntimeError("simulated commit failure")
                return await inner_session.commit()

        return _Session()


class FakeTelegraphClient:
    """Deterministic fake Telegraph client. No network is involved."""

    def __init__(self) -> None:
        self.created: list[tuple[str, str]] = []
        self.edited: list[tuple[str, str]] = []
        self.calls: list[tuple[str, str]] = []
        self.contents: dict[str, list[dict[str, Any]]] = {}
        self.titles: dict[str, str] = {}
        self.existing_pages: list[dict[str, Any]] = []
        self.remote_pages: dict[str, list[dict[str, Any]]] = {}
        self.read_pages: list[str] = []
        self.create_script: list[BaseException | None] = []
        self.edit_script: list[BaseException | None] = []
        self.on_create = None
        self.on_edit = None
        self.token_calls = 0

    async def ensure_token(self) -> str:
        self.token_calls += 1
        return "stored-token"

    async def create_page(self, title, content, author_name=None, author_url=None):
        self.calls.append(("create", title))
        if self.on_create is not None:
            await self.on_create(self)
        error = self.create_script.pop(0) if self.create_script else None
        if error is not None:
            raise error
        path = f"p{len(self.created) + 1}"
        self.created.append((path, title))
        self.contents[path] = content
        self.titles[path] = title
        return TelegraphPage(path=path, url=f"https://telegra.ph/{path}", title=title)

    async def edit_page(self, path, title, content, author_name=None):
        self.calls.append(("edit", path))
        if self.on_edit is not None:
            await self.on_edit(self)
        error = self.edit_script.pop(0) if self.edit_script else None
        if error is not None:
            raise error
        self.edited.append((path, title))
        self.contents[path] = content
        self.titles[path] = title
        return TelegraphPage(path=path, url=f"https://telegra.ph/{path}", title=title)

    async def get_page(self, path: str, return_content: bool = False) -> dict[str, Any]:
        self.read_pages.append(path)
        nodes = self.remote_pages.get(path)
        if nodes is None:
            nodes = self.contents.get(path)
        if nodes is None:
            from app.reports.telegraph_client import TelegraphError

            raise TelegraphError(f"page {path} not found")
        payload: dict[str, Any] = {
            "path": path,
            "url": f"https://telegra.ph/{path}",
            "title": self.titles.get(path, ""),
        }
        if return_content:
            payload["content"] = json.dumps(nodes, ensure_ascii=False)
        return payload

    async def list_page_window(self, offset: int = 0, limit: int = 200):
        batch = list(self.existing_pages)[offset : offset + limit]
        return batch, len(self.existing_pages)

    async def list_pages(self, offset: int = 0, limit: int = 200) -> list[dict[str, Any]]:
        pages, _total = await self.list_page_window(offset=offset, limit=limit)
        return pages

    async def list_pages_until_end(self):
        pages, offset = [], 0
        while True:
            batch = await self.list_pages(offset=offset, limit=200)
            pages.extend(batch)
            if len(batch) < 200:
                return pages, True
            offset += 200


def _item(
    event_id: int,
    *,
    headline: str = "تیتر خبری رویداد",
    topic_key: str = "ir",
    summary_chars: int = 120,
) -> dict[str, Any]:
    return {
        "event_id": event_id,
        "topic_key": topic_key,
        "topic_fa": "ایران و آمریکا" if topic_key == "ir" else "سایر تحولات",
        "headline_fa": headline,
        "summary_fa": "خ" * summary_chars,
        "primary_source": "IRNA",
        "primary_url": f"https://irna.ir/news/{event_id}",
        "first_seen_at": "2026-11-17T19:30:00+00:00",
        "verification_status": "unconfirmed",
        "verification_status_fa": "❓ تأییدنشده (تک‌منبعی)",
        "additional_sources": [],
    }


def _adapter(factory: Any) -> PublicationLedgerAdapter:
    return PublicationLedgerAdapter(session_factory=factory)


async def _publish(
    session: _Session,
    client: Any,
    items: list[dict[str, Any]],
    ledger: Any,
    **kwargs: Any,
) -> dict[str, Any]:
    return await publish_telegraph_report(
        session,
        report_date=REPORT_DATE,
        slot_hour=SLOT_HOUR,
        client=client,
        items=items,
        ledger=ledger,
        **kwargs,
    )


def _topic_rows(rows: list[PublicationOperation], kind: str):
    return [row for row in rows if row.kind == kind]


@pytest.mark.asyncio
async def test_topic_create_success_records_the_ledger_path(ledger_db):
    ledger = _adapter(ledger_db)
    client = FakeTelegraphClient()
    session = _Session()

    result = await _publish(session, client, [_item(1)], ledger)

    assert result["status"] == TELEGRAPH_COMPLETED
    rows = await _rows(ledger_db)
    creates = _topic_rows(rows, "telegraph_topic_create")
    assert len(creates) == 1
    assert creates[0].status == STATUS_PUBLISHED
    payload = json.loads(creates[0].result_ref or "")
    assert payload["path"] == session.row.topic_pages["ir"]["path"]
    assert payload["url"] == session.row.topic_pages["ir"]["url"]
    index_rows = _topic_rows(rows, "telegraph_index_create")
    assert len(index_rows) == 1
    assert index_rows[0].status == STATUS_PUBLISHED
    # The index is created only after the topic page finished.
    assert client.calls[0][0] == "create"
    assert client.calls[-1][0] == "create"


@pytest.mark.asyncio
async def test_topic_create_timeout_is_unknown_and_blocks_rerun(ledger_db):
    ledger = _adapter(ledger_db)
    client = FakeTelegraphClient()
    client.create_script = [TelegraphAmbiguousError("Telegraph createPage timed out")]
    session = _Session()

    result = await _publish(session, client, [_item(1)], ledger)

    assert result["status"] == TELEGRAPH_PARTIAL
    rows = await _rows(ledger_db)
    creates = _topic_rows(rows, "telegraph_topic_create")
    assert len(creates) == 1
    assert creates[0].status == STATUS_UNKNOWN
    assert creates[0].event_id
    assert creates[0].failure_stage == "ambiguous_outcome"
    assert _topic_rows(rows, "telegraph_index_create") == []

    retry = FakeTelegraphClient()
    with pytest.raises(OperationLedgerError):
        await _publish(session, retry, [_item(1)], ledger)

    assert retry.calls == []
    assert retry.created == []
    rows_after = await _rows(ledger_db)
    assert [row.operation_id for row in rows_after] == [row.operation_id for row in rows]


@pytest.mark.asyncio
async def test_attempt_change_does_not_create_a_new_operation_id(ledger_db):
    ledger = _adapter(ledger_db)
    session = _Session()
    await _publish(session, FakeTelegraphClient(), [_item(1)], ledger, attempt=1)
    before = [row.operation_id for row in await _rows(ledger_db)]

    retry = FakeTelegraphClient()
    await _publish(
        session, retry, [_item(1)], ledger, attempt=2, force=True
    )

    after = [row.operation_id for row in await _rows(ledger_db)]
    assert after == before
    assert all("attempt:" not in operation_id for operation_id in after)
    assert retry.created == []
    assert retry.edited == []


@pytest.mark.asyncio
async def test_two_workers_racing_one_scope_send_only_one_create(ledger_db):
    ledger = _adapter(ledger_db)
    first_client = FakeTelegraphClient()
    second_client = FakeTelegraphClient()
    reached = asyncio.Event()
    release = asyncio.Event()

    async def hold_create(_client: FakeTelegraphClient) -> None:
        reached.set()
        await release.wait()

    first_client.on_create = hold_create
    first_session = _Session()
    second_session = _Session()

    first_task = asyncio.create_task(
        _publish(first_session, first_client, [_item(1)], ledger)
    )
    await reached.wait()
    second_task = asyncio.create_task(
        _publish(second_session, second_client, [_item(1)], ledger)
    )
    await asyncio.sleep(0.2)
    release.set()
    results = await asyncio.gather(first_task, second_task, return_exceptions=True)

    successes = [entry for entry in results if isinstance(entry, dict)]
    failures = [entry for entry in results if isinstance(entry, Exception)]
    assert len(successes) == 1
    assert len(failures) == 1
    assert isinstance(failures[0], OperationLedgerError)
    assert second_client.calls == []
    assert len(first_client.created) == 2  # one topic page and one index page
    rows = await _rows(ledger_db)
    assert all(row.status == STATUS_PUBLISHED for row in rows)


@pytest.mark.asyncio
async def test_completion_commit_failure_after_api_success_stays_blocking(ledger_db):
    failing_factory = _FailNthCommitFactory(ledger_db, fail_on_commit=3)
    ledger = _adapter(failing_factory)
    client = FakeTelegraphClient()
    session = _Session()

    with pytest.raises(OperationLedgerError):
        await _publish(session, client, [_item(1)], ledger)

    # The API call succeeded once, and no further page or index was attempted.
    assert len(client.created) == 1
    rows = await _rows(ledger_db)
    creates = _topic_rows(rows, "telegraph_topic_create")
    assert len(creates) == 1
    assert creates[0].status == STATUS_IN_FLIGHT
    assert _topic_rows(rows, "telegraph_index_create") == []

    retry = FakeTelegraphClient()
    with pytest.raises(OperationLedgerError):
        await _publish(session, retry, [_item(1)], _adapter(ledger_db))

    assert retry.calls == []
    assert retry.created == []
    still = _topic_rows(await _rows(ledger_db), "telegraph_topic_create")
    assert still[0].status == STATUS_IN_FLIGHT


@pytest.mark.asyncio
async def test_topic_edit_stages_are_independent_and_idempotent(ledger_db):
    ledger = _adapter(ledger_db)
    session = _Session()
    first_items = [_item(1, headline="خبر نخست")]
    await _publish(session, FakeTelegraphClient(), first_items, ledger)
    topic_path = session.row.topic_pages["ir"]["path"]
    index_path = session.row.index_path

    second_items = first_items + [_item(2, headline="خبر دوم")]
    edited_client = FakeTelegraphClient()
    result = await _publish(
        session, edited_client, second_items, ledger, force=True
    )

    assert result["status"] == TELEGRAPH_COMPLETED
    edited_paths = [path for path, _title in edited_client.edited]
    assert topic_path in edited_paths
    assert index_path in edited_paths
    rows = await _rows(ledger_db)
    topic_edits = _topic_rows(rows, "telegraph_topic_edit")
    index_edits = _topic_rows(rows, "telegraph_index_edit")
    assert topic_edits and all(row.status == STATUS_PUBLISHED for row in topic_edits)
    assert index_edits and all(row.status == STATUS_PUBLISHED for row in index_edits)
    assert len({row.operation_id for row in rows}) == len(rows)
    assert all(":edit:" in row.operation_id for row in topic_edits)

    repeated = FakeTelegraphClient()
    await _publish(session, repeated, second_items, ledger, force=True)
    assert repeated.created == []
    assert repeated.edited == []
    assert [row.operation_id for row in await _rows(ledger_db)] == [
        row.operation_id for row in rows
    ]


@pytest.mark.asyncio
async def test_navigation_and_retirement_use_separate_stages(ledger_db):
    ledger = _adapter(ledger_db)
    session = _Session()
    many = [_item(number, summary_chars=1200) for number in range(1, 31)]
    first = await _publish(session, FakeTelegraphClient(), many, ledger)

    assert first["part_count"] >= 2
    rows = await _rows(ledger_db)
    nav_rows = _topic_rows(rows, "telegraph_topic_nav")
    assert nav_rows and all(row.status == STATUS_PUBLISHED for row in nav_rows)
    assert {row.operation_id for row in nav_rows}.isdisjoint(
        {row.operation_id for row in _topic_rows(rows, "telegraph_topic_create")}
    )

    small = FakeTelegraphClient()
    second = await _publish(session, small, many[:3], ledger, force=True)

    assert second["part_count"] == 1
    retire_rows = _topic_rows(
        [row for row in await _rows(ledger_db) if row.kind == "telegraph_topic_retire"],
        "telegraph_topic_retire",
    )
    assert retire_rows and all(row.status == STATUS_PUBLISHED for row in retire_rows)
    assert any("ادغام" in title for _path, title in small.edited)


@pytest.mark.asyncio
async def test_unknown_edit_blocks_further_edits_and_force(ledger_db):
    ledger = _adapter(ledger_db)
    session = _Session()
    base = [_item(1, headline="خبر نخست")]
    await _publish(session, FakeTelegraphClient(), base, ledger)

    failing = FakeTelegraphClient()
    failing.edit_script = [TelegraphAmbiguousError("Telegraph editPage timed out")]
    result = await _publish(
        session,
        failing,
        base + [_item(2, headline="خبر دوم")],
        ledger,
        force=True,
    )

    assert result["status"] == TELEGRAPH_PARTIAL
    rows = await _rows(ledger_db)
    unknown_edits = [
        row
        for row in rows
        if row.kind == "telegraph_topic_edit" and row.status == STATUS_UNKNOWN
    ]
    assert len(unknown_edits) == 1
    before = [(row.operation_id, row.status) for row in rows]

    retry = FakeTelegraphClient()
    with pytest.raises(OperationLedgerError):
        await _publish(
            session,
            retry,
            base + [_item(2, headline="خبر دوم"), _item(3, headline="خبر سوم")],
            ledger,
            force=True,
            attempt=2,
        )

    assert retry.calls == []
    assert [(row.operation_id, row.status) for row in await _rows(ledger_db)] == before


@pytest.mark.asyncio
async def test_index_create_timeout_is_unknown_and_blocks_retry(ledger_db):
    ledger = _adapter(ledger_db)
    session = _Session()
    client = FakeTelegraphClient()
    # First create is the topic page; the second is the index page.
    client.create_script = [None, TelegraphAmbiguousError("Telegraph index timeout")]

    result = await _publish(session, client, [_item(1)], ledger)

    assert result["status"] == TELEGRAPH_PARTIAL
    rows = await _rows(ledger_db)
    index_creates = _topic_rows(rows, "telegraph_index_create")
    assert len(index_creates) == 1
    assert index_creates[0].status == STATUS_UNKNOWN
    assert session.row.index_path is None

    retry = FakeTelegraphClient()
    with pytest.raises(OperationLedgerError):
        await _publish(
            session,
            retry,
            [_item(1), _item(2)],
            ledger,
            force=True,
        )

    assert retry.calls == []
    assert len(_topic_rows(await _rows(ledger_db), "telegraph_index_create")) == 1


@pytest.mark.asyncio
async def test_recovery_is_blocked_for_unknown_and_in_flight_ledger_rows(ledger_db):
    scope_key = telegraph_scope_key(REPORT_DATE, SLOT_HOUR)
    pending = {
        "title": "x",
        "slot": f"{REPORT_DATE.isoformat()} {SLOT_HOUR:02d}:00",
        "topic_key": "ir",
        "part": 1,
        "item_count": 1,
        "layout_hash": "sha1:" + "a" * 40,
    }
    existing_page = {
        "path": "p1",
        "url": "https://telegra.ph/p1",
        "title": pending["title"],
    }

    for blocking_status in (STATUS_IN_FLIGHT, STATUS_UNKNOWN):
        async with ledger_db() as db_session:
            await db_session.execute(delete(PublicationOperation))
            await db_session.commit()
        operation_id = f"telegraph:test-blocking:{blocking_status}"
        await begin_operation(
            operation_id,
            scope_key,
            kind="telegraph_test",
            path="telegraph:createPage",
            target="telegra.ph",
            session_factory=ledger_db,
        )
        if blocking_status == STATUS_UNKNOWN:
            await finish_operation(
                operation_id,
                outcome=STATUS_UNKNOWN,
                error_code="Timeout",
                event_id="telegraph:test:event",
                failure_stage="ambiguous_outcome",
                session_factory=ledger_db,
            )

        session = _Session()
        from app.reports.telegraph_report import _new_row

        row = _new_row(REPORT_DATE, SLOT_HOUR)
        row.topic_pages = {"ir": {"name_fa": "ایران و آمریکا", "parts": [{
            "part": 1,
            "path": "",
            "url": "",
            "item_count": 1,
            "pending_create": pending,
        }]}}
        row.status = "telegraph_in_progress"
        session.row = row

        client = FakeTelegraphClient()
        client.existing_pages = [existing_page]
        client.remote_pages = {"p1": []}
        with pytest.raises(OperationLedgerError):
            await _publish(session, client, [_item(1)], _adapter(ledger_db))

        # No listing, read, adoption, create or edit happened.
        assert client.calls == []
        assert client.read_pages == []
        assert row.topic_pages["ir"]["parts"][0]["path"] == ""
        assert "orphan" not in row.topic_pages["ir"]["parts"][0]
        rows = await _rows(ledger_db)
        assert len(rows) == 1


@pytest.mark.asyncio
async def test_recover_pending_page_refuses_when_ledger_scope_is_blocked(ledger_db):
    scope_key = telegraph_scope_key(REPORT_DATE, SLOT_HOUR)
    await begin_operation(
        "telegraph:test-direct-block",
        scope_key,
        kind="telegraph_test",
        path="telegraph:createPage",
        target="telegra.ph",
        session_factory=ledger_db,
    )
    client = FakeTelegraphClient()
    client.existing_pages = [{"path": "p1", "title": "x"}]
    record = {
        "part": 1,
        "pending_create": {
            "title": "x",
            "slot": f"{REPORT_DATE.isoformat()} {SLOT_HOUR:02d}:00",
            "topic_key": "ir",
            "part": 1,
            "item_count": 1,
            "layout_hash": "sha1:" + "a" * 40,
        },
    }

    result = await _recover_pending_page(
        client,
        record,
        topic_key="ir",
        topic_name="ایران و آمریکا",
        report_date=REPORT_DATE,
        slot_hour=SLOT_HOUR,
        part=1,
        expected_item_count=1,
        expected_layout_hash="sha1:" + "a" * 40,
        ledger=_adapter(ledger_db),
        scope_key=scope_key,
    )

    assert result is not None
    assert "ledger scope blocked" in result["reason"]
    assert client.read_pages == []
    assert client.calls == []
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_IN_FLIGHT


@pytest.mark.asyncio
async def test_recovery_uses_published_ledger_path_instead_of_creating(ledger_db):
    ledger = _adapter(ledger_db)
    session = _Session()
    items = [_item(1)]
    await _publish(session, FakeTelegraphClient(), items, ledger)
    published_path = session.row.topic_pages["ir"]["path"]
    published_index = session.row.index_path
    rows_before = [row.operation_id for row in await _rows(ledger_db)]

    # Simulate a report row that lost its recorded paths after the API succeeded.
    session.row.status = "telegraph_in_progress"
    session.row.index_path = None
    session.row.index_url = None
    session.row.topic_pages["ir"]["parts"][0].update({"path": "", "url": ""})

    retry = FakeTelegraphClient()
    result = await _publish(session, retry, items, ledger)

    assert result["status"] == TELEGRAPH_COMPLETED
    assert retry.created == []
    assert retry.edited == []
    assert retry.read_pages == []  # no orphan recovery from the outer page listing
    assert session.row.topic_pages["ir"]["path"] == published_path
    assert session.row.index_path == published_index
    assert [row.operation_id for row in await _rows(ledger_db)] == rows_before


@pytest.mark.asyncio
async def test_published_ledger_path_without_existing_page_is_trusted(ledger_db):
    """The Leadger is authoritative: a published path is not created a second time."""
    ledger = _adapter(ledger_db)
    session = _Session()
    items = [_item(1)]
    await _publish(session, FakeTelegraphClient(), items, ledger)
    published_path = session.row.topic_pages["ir"]["path"]

    # Build the stable create identity for the same slot/topic/part.
    title, nodes = build_topic_part(
        "ایران و آمریکا",
        REPORT_DATE,
        SLOT_HOUR,
        items,
        session.row.window_start,
        session.row.window_end,
        topic_key="ir",
    )
    create_id = telegraph_topic_create_operation_id(
        REPORT_DATE, SLOT_HOUR, "ir", 1
    )
    row = next(
        entry for entry in await _rows(ledger_db) if entry.operation_id == create_id
    )
    assert row.status == STATUS_PUBLISHED
    assert json.loads(row.result_ref or "")["path"] == published_path
    assert json.loads(row.result_ref or "")["content_hash"] == telegraph_content_hash(
        title, nodes
    )


@pytest.mark.asyncio
async def test_changed_content_after_lost_path_recovers_create_and_never_recreates(
    ledger_db,
):
    """A published create stays the same identity when content changes.

    The report row has lost the topic and index paths. The rerun must recover both
    paths from the Ledger, edit the topic page for the new content, and send no new
    create request.
    """
    ledger = _adapter(ledger_db)
    session = _Session()
    first_items = [_item(1, headline="خبر نخست")]
    await _publish(session, FakeTelegraphClient(), first_items, ledger)
    topic_path = session.row.topic_pages["ir"]["path"]
    index_path = session.row.index_path

    # The report row lost both paths after the API succeeded.
    session.row.status = "telegraph_in_progress"
    session.row.index_path = None
    session.row.index_url = None
    session.row.topic_pages["ir"]["parts"][0].update({"path": "", "url": ""})
    session.row.topic_pages["ir"].update({"path": "", "url": ""})

    # The report content changes, so layout and content hashes change too.
    changed_items = first_items + [_item(2, headline="خبر دوم")]
    retry = FakeTelegraphClient()
    result = await _publish(session, retry, changed_items, ledger)

    assert result["status"] == TELEGRAPH_COMPLETED
    assert retry.created == []
    assert [kind for kind, _target in retry.calls] == ["edit", "edit"]
    assert [path for path, _title in retry.edited] == [topic_path, index_path]
    assert session.row.topic_pages["ir"]["path"] == topic_path
    assert session.row.index_path == index_path

    rows = await _rows(ledger_db)
    topic_creates = [
        row
        for row in rows
        if row.kind == "telegraph_topic_create"
    ]
    index_creates = [
        row
        for row in rows
        if row.kind == "telegraph_index_create"
    ]
    assert len(topic_creates) == 1
    assert len(index_creates) == 1
    assert topic_creates[0].operation_id == telegraph_topic_create_operation_id(
        REPORT_DATE, SLOT_HOUR, "ir", 1
    )
    assert index_creates[0].operation_id == telegraph_index_operation_id(
        REPORT_DATE, SLOT_HOUR, "create"
    )


@pytest.mark.asyncio
async def test_missing_token_never_calls_create_account(monkeypatch):
    client = TelegraphClient(access_token="")
    client._call = AsyncMock()

    with pytest.raises(TelegraphNotConfiguredError):
        await client.ensure_token()
    with pytest.raises(TelegraphNotConfiguredError):
        await client.create_page("title", [{"tag": "p", "children": ["x"]}])

    client._call.assert_not_awaited()


@pytest.mark.asyncio
async def test_existing_token_is_used_for_create_page():
    client = TelegraphClient(access_token="stored-token-value")
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_call(method: str, **params: Any) -> Any:
        calls.append((method, params))
        return {"path": "p1", "url": "https://telegra.ph/p1", "title": "t"}

    client._call = fake_call  # type: ignore[method-assign]

    token = await client.ensure_token()
    page = await client.create_page("t", [{"tag": "p", "children": ["x"]}])

    assert token == "stored-token-value"
    assert page.path == "p1"
    assert [method for method, _params in calls] == ["createPage"]
    assert calls[0][1]["access_token"] == "stored-token-value"


@pytest.mark.asyncio
async def test_account_token_is_never_written_to_logs(caplog):
    secret = "super-secret-telegraph-token-value"
    client = TelegraphClient(access_token="")
    client._call = AsyncMock(return_value={"access_token": secret})
    caplog.set_level(logging.DEBUG)

    token = await client.create_account()

    assert token == secret
    assert secret not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (httpx.TimeoutException("timeout"), TelegraphAmbiguousError),
        (httpx.ReadTimeout("read timeout"), TelegraphAmbiguousError),
        (httpx.ConnectTimeout("connect timeout"), TelegraphAmbiguousError),
        (httpx.ConnectError("dns failure"), TelegraphAmbiguousError),
        (httpx.RemoteProtocolError("connection reset"), TelegraphAmbiguousError),
        ("http_302", TelegraphAmbiguousError),
        ("http_400", TelegraphRejectedError),
        ("http_401", TelegraphRejectedError),
        ("http_403", TelegraphRejectedError),
        ("http_404", TelegraphRejectedError),
        ("http_408", TelegraphAmbiguousError),
        ("http_429", TelegraphAmbiguousError),
        ("http_500", TelegraphAmbiguousError),
        ("http_503", TelegraphAmbiguousError),
        ("non_json", TelegraphAmbiguousError),
        ("unreadable", TelegraphAmbiguousError),
        ("missing_ok", TelegraphAmbiguousError),
        ("ok_non_bool", TelegraphAmbiguousError),
        ("ok_true_no_result", TelegraphAmbiguousError),
        ("ok_false", TelegraphRejectedError),
    ],
)
async def test_telegraph_error_classification(monkeypatch, failure, expected):
    class _Response:
        def __init__(self, status_code: int, body: Any = None, *, bad_json: bool = False):
            self.status_code = status_code
            self._body = body
            self._bad_json = bad_json

        def json(self) -> Any:
            if self._bad_json:
                raise ValueError("not json")
            return self._body

    class _HttpClient:
        def __init__(self, response=None, exc=None):
            self._response = response
            self._exc = exc

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):  # noqa: ARG002
            if self._exc is not None:
                raise self._exc
            return self._response

    response = None
    exc = None
    if isinstance(failure, Exception):
        exc = failure
    elif failure.startswith("http_"):
        status_code = int(failure.removeprefix("http_"))
        response = _Response(status_code, {"ok": False, "error": "REJECTED"})
    elif failure == "non_json":
        response = _Response(200, bad_json=True)
    elif failure == "unreadable":
        response = _Response(200, ["not", "a", "dict"])
    elif failure == "missing_ok":
        response = _Response(200, {"result": {"path": "p1"}})
    elif failure == "ok_non_bool":
        response = _Response(200, {"ok": "true", "result": {"path": "p1"}})
    elif failure == "ok_true_no_result":
        response = _Response(200, {"ok": True})
    else:  # ok_false
        response = _Response(200, {"ok": False, "error": "REJECTED"})

    def _build_http(timeout=None):  # noqa: ARG001
        return _HttpClient(response=response, exc=exc)

    monkeypatch.setattr(telegraph_client_module.httpx, "AsyncClient", _build_http)
    client = TelegraphClient(access_token="stored-token-value")

    with pytest.raises(expected):
        await client._call("createPage")

    outcome, _error_code, _stage = classify_telegraph_failure(expected("x"))
    if expected is TelegraphRejectedError:
        assert outcome == STATUS_FAILED
    else:
        assert outcome == STATUS_UNKNOWN


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"ok": True, "result": {"path": "p1"}},
        {"ok": "false", "error": "EDGE_PROBE"},
        {"ok": False},
        {"ok": False, "error": ""},
        {"ok": False, "error": "   "},
        {"ok": False, "error": 123},
        {"ok": False, "error": None},
        {"result": {"path": "p1"}},
        ["not", "a", "dict"],
        "<html>gateway error</html>",
    ],
)
async def test_4xx_without_a_telegraph_ok_false_body_is_ambiguous(monkeypatch, body):
    class _Response:
        status_code = 403

        def json(self):
            return body

    class _HttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):  # noqa: ARG002
            return _Response()

    def _build_http(timeout=None):  # noqa: ARG001
        return _HttpClient()

    monkeypatch.setattr(telegraph_client_module.httpx, "AsyncClient", _build_http)
    client = TelegraphClient(access_token="stored-token-value")

    with pytest.raises(TelegraphAmbiguousError):
        await client._call("createPage")


@pytest.mark.asyncio
async def test_4xx_with_a_valid_telegraph_error_body_is_rejected(monkeypatch):
    class _Response:
        status_code = 400

        def json(self):
            return {"ok": False, "error": "PAYLOAD_INVALID"}

    class _HttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):  # noqa: ARG002
            return _Response()

    def _build_http(timeout=None):  # noqa: ARG001
        return _HttpClient()

    monkeypatch.setattr(telegraph_client_module.httpx, "AsyncClient", _build_http)
    client = TelegraphClient(access_token="stored-token-value")

    with pytest.raises(TelegraphRejectedError) as excinfo:
        await client._call("createPage")

    assert "PAYLOAD_INVALID" in str(excinfo.value)
    outcome, _error_code, _stage = classify_telegraph_failure(excinfo.value)
    assert outcome == STATUS_FAILED


@pytest.mark.asyncio
async def test_4xx_with_a_non_json_body_is_ambiguous(monkeypatch):
    class _Response:
        status_code = 404

        def json(self):
            raise ValueError("not json")

    class _HttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):  # noqa: ARG002
            return _Response()

    def _build_http(timeout=None):  # noqa: ARG001
        return _HttpClient()

    monkeypatch.setattr(telegraph_client_module.httpx, "AsyncClient", _build_http)
    client = TelegraphClient(access_token="stored-token-value")

    with pytest.raises(TelegraphAmbiguousError):
        await client._call("createPage")

    outcome, _error_code, _stage = classify_telegraph_failure(
        TelegraphAmbiguousError("x")
    )
    assert outcome == STATUS_UNKNOWN


@pytest.mark.asyncio
async def test_valid_api_response_returns_result(monkeypatch):
    class _Response:
        status_code = 200

        def json(self):
            return {"ok": True, "result": {"path": "p1"}}

    class _HttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):  # noqa: ARG002
            return _Response()

    def _build_http(timeout=None):  # noqa: ARG001
        return _HttpClient()

    monkeypatch.setattr(
        telegraph_client_module.httpx,
        "AsyncClient",
        _build_http,
    )
    client = TelegraphClient(access_token="stored-token-value")

    result = await client._call("getPage", path="p1")

    assert result == {"path": "p1"}


def _fake_http(monkeypatch, body):
    class _Response:
        status_code = 200

        def json(self):
            return body

    class _HttpClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, json=None):  # noqa: ARG002
            return _Response()

    monkeypatch.setattr(
        telegraph_client_module.httpx,
        "AsyncClient",
        lambda timeout=None: _HttpClient(),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {"ok": True, "result": {}},
        {"ok": True, "result": {"url": "https://telegra.ph/p1", "title": "t"}},
        {
            "ok": True,
            "result": {"path": "", "url": "https://telegra.ph/p1", "title": "t"},
        },
    ],
)
async def test_create_page_without_a_page_path_is_ambiguous(monkeypatch, body):
    _fake_http(monkeypatch, body)
    client = TelegraphClient(access_token="stored-token-value")

    with pytest.raises(TelegraphAmbiguousError):
        await client.create_page("t", [{"tag": "p", "children": ["x"]}])


@pytest.mark.asyncio
async def test_edit_page_without_a_path_in_result_keeps_the_callers_path(monkeypatch):
    _fake_http(monkeypatch, {"ok": True, "result": {}})
    client = TelegraphClient(access_token="stored-token-value")

    page = await client.edit_page(
        "known-path", "t", [{"tag": "p", "children": ["x"]}]
    )

    assert page.path == "known-path"
    assert page.url == "https://telegra.ph/known-path"
