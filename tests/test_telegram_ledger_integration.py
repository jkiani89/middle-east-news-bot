"""Phase 2A integration tests: Telegram core + PostgreSQL Ledger + Fake Bot.

These tests use the isolated ``newsbot_test`` PostgreSQL database and never create
an aiogram ``Bot`` or contact Telegram. The Ledger table is created from model
metadata; no Alembic migration is executed by this module.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import urlparse

import pytest
from aiogram.exceptions import TelegramBadRequest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.database.models import PublicationOperation
from app.publication_integration import PublicationLedgerAdapter
from app.publication_operations import (
    AMBIGUOUS_OUTCOME_FAILURE_STAGE,
    STATUS_FAILED,
    STATUS_IN_FLIGHT,
    STATUS_PUBLISHED,
    STATUS_UNKNOWN,
    OperationCompletionError,
    OperationConflictError,
    OperationPreSendError,
    ScopeBlockedError,
    get_operation,
)
from app.telegram.publisher import (
    ImmediateAnalysis,
    format_immediate_analysis,
    publish_admin_report,
    publish_immediate_analysis,
    publish_report,
    split_text,
)


def _assert_test_database(sync_dsn: str) -> None:
    parsed = urlparse(sync_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError(
            "Refusing to run Telegram Ledger tests against a non-test database"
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


@pytest.fixture(autouse=True)
def _forbid_real_bot(monkeypatch):
    def _fail(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("aiogram Bot must not be constructed in Ledger tests")

    monkeypatch.setattr("app.telegram.publisher.Bot", _fail)


class FakeBot:
    """Deterministic fake Telegram bot. No network is involved."""

    def __init__(
        self,
        script: list[int | BaseException],
        *,
        before_send: Any = None,
    ) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []
        self._before_send = before_send

    async def send_message(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._before_send is not None:
            await self._before_send(len(self.calls))
        item = self.script[len(self.calls) - 1]
        if isinstance(item, BaseException):
            raise item
        return SimpleNamespace(message_id=item)


class _FailNthCommitFactory:
    """Wrap a session factory and fail one specific commit call."""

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


def _long_report(chunk_count: int = 2) -> str:
    block = "<b>Headline</b>\n" + ("Content text " * 220) + "\n\n"
    text = block * chunk_count
    assert len(split_text(text, limit=3900)) == chunk_count
    return text


async def _rows(factory: Any) -> list[PublicationOperation]:
    async with factory() as session:
        return list(
            await session.scalars(
                select(PublicationOperation).order_by(PublicationOperation.operation_id)
            )
        )


def _analysis(article_id: int = 77) -> ImmediateAnalysis:
    return ImmediateAnalysis(
        event_title="Regional talks",
        headline_fa="نشست منطقه‌ای",
        summary_fa="خلاصه خبر.",
        source_name="UN News",
        source_url="https://news.un.org/example",
        importance=4,
        article_id=article_id,
        event_id=9,
    )


def _long_analysis(article_id: int = 88) -> ImmediateAnalysis:
    analysis = _analysis(article_id)
    analysis.summary_fa = "ک" * 5000
    assert len(split_text(format_immediate_analysis(analysis), limit=3900)) == 2
    return analysis


@pytest.mark.asyncio
async def test_publish_report_success_records_published_for_every_part(ledger_db):
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    bot = FakeBot([101, 102, 103])
    sent = await publish_report(
        report_date="2026-12-24",
        content_quality="real",
        report_text=_long_report(2),
        bot=bot,
        channel_id="@channel",
        admin_chat_id="12345",
        persist=False,
        ledger=adapter,
    )

    assert len(bot.calls) == 3
    assert [entry["type"] for entry in sent] == ["channel", "channel", "admin"]
    assert [entry["message_id"] for entry in sent] == [101, 102, 103]
    rows = await _rows(ledger_db)
    assert len(rows) == 3
    assert {row.status for row in rows} == {STATUS_PUBLISHED}
    refs = {row.result_ref for row in rows}
    assert any('"message_id": 101' in ref for ref in refs)
    assert any('"message_id": 102' in ref for ref in refs)
    assert any('"message_id": 103' in ref for ref in refs)
    assert (
        await adapter.block_scope_if_pending(rows[0].scope_key) is None
    )


@pytest.mark.asyncio
async def test_publish_admin_report_success_records_published(ledger_db):
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    bot = FakeBot([501])
    sent = await publish_admin_report(
        "admin stats",
        bot=bot,
        admin_chat_id="12345",
        ledger=adapter,
    )
    assert [entry["message_id"] for entry in sent] == [501]
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_PUBLISHED
    assert rows[0].kind == "telegram_admin_report"


@pytest.mark.asyncio
async def test_publish_immediate_analysis_success_records_published(ledger_db):
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    bot = FakeBot([601])
    sent = await publish_immediate_analysis(
        _analysis(article_id=77),
        bot=bot,
        dry_run=False,
        channel_id="@channel",
        delay_seconds=0.0,
        ledger=adapter,
    )
    assert [entry["message_id"] for entry in sent] == [601]
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_PUBLISHED
    assert "article:77" in rows[0].operation_id


@pytest.mark.asyncio
async def test_initial_begin_commit_failure_never_calls_fake_bot(ledger_db):
    # Commit #1 is the scope check; commit #2 is the in_flight marker.
    failing_factory = _FailNthCommitFactory(ledger_db, fail_on_commit=2)
    adapter = PublicationLedgerAdapter(session_factory=failing_factory)
    bot = FakeBot([101])

    with pytest.raises(OperationPreSendError):
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text="<b>one part</b>",
            bot=bot,
            channel_id="@channel",
            persist=False,
            send_admin_summary=False,
            ledger=adapter,
        )

    assert bot.calls == []
    assert await _rows(ledger_db) == []


@pytest.mark.asyncio
async def test_timeout_after_fake_bot_receives_request_stays_unknown_and_blocks_retry(
    ledger_db,
):
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    timeout = TimeoutError("response lost after FakeBot received the request")
    bot = FakeBot([timeout])

    with pytest.raises(TimeoutError):
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text="<b>one part</b>",
            bot=bot,
            channel_id="@channel",
            persist=False,
            send_admin_summary=False,
            ledger=adapter,
        )

    assert len(bot.calls) == 1
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_UNKNOWN
    assert rows[0].result_ref is None
    assert rows[0].error_code == "TimeoutError"
    assert rows[0].failure_stage == AMBIGUOUS_OUTCOME_FAILURE_STAGE
    assert rows[0].event_id is not None

    retry_bot = FakeBot([999])
    with pytest.raises(ScopeBlockedError) as exc_info:
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text="<b>one part</b>",
            bot=retry_bot,
            channel_id="@channel",
            persist=False,
            send_admin_summary=False,
            attempt=2,
            ledger=adapter,
        )
    assert exc_info.value.blocking_operation_id == rows[0].operation_id
    assert exc_info.value.blocking_status == STATUS_UNKNOWN
    assert retry_bot.calls == []


@pytest.mark.asyncio
async def test_in_flight_operation_blocks_retry_before_send(ledger_db):
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    bot = FakeBot([asyncio.CancelledError()])

    with pytest.raises(asyncio.CancelledError):
        await publish_admin_report(
            "admin stats",
            bot=bot,
            admin_chat_id="12345",
            operation_key="inflight-block",
            ledger=adapter,
        )

    assert len(bot.calls) == 1
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_IN_FLIGHT

    retry_bot = FakeBot([999])
    with pytest.raises(ScopeBlockedError) as exc_info:
        await publish_admin_report(
            "admin stats",
            bot=retry_bot,
            admin_chat_id="12345",
            operation_key="inflight-block",
            attempt=2,
            ledger=adapter,
        )
    assert exc_info.value.blocking_operation_id == rows[0].operation_id
    assert exc_info.value.blocking_status == STATUS_IN_FLIGHT
    assert retry_bot.calls == []


@pytest.mark.asyncio
async def test_confirmed_api_rejection_is_failed_and_same_identity_cannot_be_retried(
    ledger_db,
):
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    rejection = TelegramBadRequest(
        method=MagicMock(), message="Bad Request: chat not found"
    )
    bot = FakeBot([rejection])

    with pytest.raises(TelegramBadRequest):
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text="<b>one part</b>",
            bot=bot,
            channel_id="@missing",
            persist=False,
            send_admin_summary=False,
            ledger=adapter,
        )

    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_FAILED
    assert rows[0].result_ref is None
    assert rows[0].failure_stage == "confirmed_api_rejection"
    assert rows[0].error_code == "TelegramBadRequest"

    retry_bot = FakeBot([999])
    with pytest.raises(OperationConflictError):
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text="<b>one part</b>",
            bot=retry_bot,
            channel_id="@missing",
            persist=False,
            send_admin_summary=False,
            ledger=adapter,
        )
    assert retry_bot.calls == []


@pytest.mark.asyncio
async def test_finish_commit_failure_after_success_keeps_in_flight_and_blocks_retry(
    ledger_db,
):
    # Commit #1 is the scope check, #2 is the in_flight marker, #3 is finish.
    failing_factory = _FailNthCommitFactory(ledger_db, fail_on_commit=3)
    adapter = PublicationLedgerAdapter(session_factory=failing_factory)
    bot = FakeBot([701])

    with pytest.raises(OperationCompletionError):
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text="<b>one part</b>",
            bot=bot,
            channel_id="@channel",
            persist=False,
            send_admin_summary=False,
            ledger=adapter,
        )

    assert len(bot.calls) == 1
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_IN_FLIGHT
    assert rows[0].result_ref is None

    retry_adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    retry_bot = FakeBot([999])
    with pytest.raises(ScopeBlockedError):
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text="<b>one part</b>",
            bot=retry_bot,
            channel_id="@channel",
            persist=False,
            send_admin_summary=False,
            ledger=retry_adapter,
        )
    assert retry_bot.calls == []


@pytest.mark.asyncio
async def test_multipart_partial_unknown_does_not_resend_published_part(ledger_db):
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    timeout = TimeoutError("response lost on part 2 after FakeBot received it")
    bot = FakeBot([801, timeout])

    with pytest.raises(TimeoutError):
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text=_long_report(2),
            bot=bot,
            channel_id="@channel",
            persist=False,
            send_admin_summary=False,
            ledger=adapter,
        )

    assert len(bot.calls) == 2
    rows = await _rows(ledger_db)
    assert len(rows) == 2
    by_id = {row.operation_id: row for row in rows}
    published = [row for row in rows if row.status == STATUS_PUBLISHED]
    unknown = [row for row in rows if row.status == STATUS_UNKNOWN]
    assert len(published) == 1
    assert len(unknown) == 1
    assert '"message_id": 801' in published[0].result_ref
    assert published[0].operation_id in by_id
    assert unknown[0].failure_stage == AMBIGUOUS_OUTCOME_FAILURE_STAGE
    assert unknown[0].result_ref is None

    retry_bot = FakeBot([999])
    with pytest.raises(ScopeBlockedError) as exc_info:
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text=_long_report(2),
            bot=retry_bot,
            channel_id="@channel",
            persist=False,
            send_admin_summary=False,
            attempt=2,
            ledger=adapter,
        )
    assert exc_info.value.blocking_operation_id == unknown[0].operation_id
    assert retry_bot.calls == []

    rows_after = await _rows(ledger_db)
    assert len(rows_after) == 2
    part1_after = await get_operation(
        published[0].operation_id, session_factory=ledger_db
    )
    assert part1_after is not None
    assert part1_after.status == STATUS_PUBLISHED
    assert '"message_id": 801' in part1_after.result_ref


@pytest.mark.asyncio
async def test_publish_report_attempt_change_does_not_resend_published_part(ledger_db):
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    rejection = TelegramBadRequest(
        method=MagicMock(), message="Bad Request: part rejected"
    )
    first_bot = FakeBot([801, rejection])

    with pytest.raises(TelegramBadRequest):
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text=_long_report(2),
            bot=first_bot,
            channel_id="@channel",
            persist=False,
            send_admin_summary=False,
            attempt=1,
            ledger=adapter,
        )

    assert len(first_bot.calls) == 2
    rows = await _rows(ledger_db)
    assert len(rows) == 2
    published = [row for row in rows if row.status == STATUS_PUBLISHED]
    failed = [row for row in rows if row.status == STATUS_FAILED]
    assert len(published) == 1 and len(failed) == 1
    assert '"message_id": 801' in published[0].result_ref
    assert ":attempt:" not in published[0].operation_id

    retry_bot = FakeBot([999])
    with pytest.raises(OperationConflictError):
        await publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text=_long_report(2),
            bot=retry_bot,
            channel_id="@channel",
            persist=False,
            send_admin_summary=False,
            attempt=2,
            ledger=adapter,
        )

    assert retry_bot.calls == []
    rows_after = await _rows(ledger_db)
    assert len(rows_after) == 2
    published_after = [
        row for row in rows_after if row.status == STATUS_PUBLISHED
    ]
    assert len(published_after) == 1
    assert published_after[0].operation_id == published[0].operation_id
    assert '"message_id": 801' in published_after[0].result_ref


@pytest.mark.asyncio
async def test_publish_immediate_attempt_change_does_not_resend_published_part(
    ledger_db,
):
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    analysis = _long_analysis(article_id=88)
    rejection = TelegramBadRequest(
        method=MagicMock(), message="Bad Request: part rejected"
    )
    first_bot = FakeBot([811, rejection])

    with pytest.raises(TelegramBadRequest):
        await publish_immediate_analysis(
            analysis,
            bot=first_bot,
            dry_run=False,
            channel_id="@channel",
            delay_seconds=0.0,
            attempt=1,
            ledger=adapter,
        )

    assert len(first_bot.calls) == 2
    rows = await _rows(ledger_db)
    assert len(rows) == 2
    published = [row for row in rows if row.status == STATUS_PUBLISHED]
    failed = [row for row in rows if row.status == STATUS_FAILED]
    assert len(published) == 1 and len(failed) == 1
    assert '"message_id": 811' in published[0].result_ref
    assert ":attempt:" not in published[0].operation_id

    retry_bot = FakeBot([999])
    with pytest.raises(OperationConflictError):
        await publish_immediate_analysis(
            analysis,
            bot=retry_bot,
            dry_run=False,
            channel_id="@channel",
            delay_seconds=0.0,
            attempt=2,
            ledger=adapter,
        )

    assert retry_bot.calls == []
    rows_after = await _rows(ledger_db)
    assert len(rows_after) == 2
    published_after = [
        row for row in rows_after if row.status == STATUS_PUBLISHED
    ]
    assert len(published_after) == 1
    assert published_after[0].operation_id == published[0].operation_id
    assert '"message_id": 811' in published_after[0].result_ref


@pytest.mark.asyncio
async def test_concurrent_same_scope_only_one_request_reaches_fake_bot(ledger_db):
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    send_started = asyncio.Event()
    release_send = asyncio.Event()

    async def hold_first_send(call_number: int) -> None:
        send_started.set()
        await release_send.wait()

    first_bot = FakeBot([901], before_send=hold_first_send)
    second_bot = FakeBot([902])

    first_task = asyncio.create_task(
        publish_report(
            report_date="2026-12-24",
            content_quality="real",
            report_text="<b>one part</b>",
            bot=first_bot,
            channel_id="@channel",
            persist=False,
            send_admin_summary=False,
            ledger=adapter,
        )
    )
    try:
        await asyncio.wait_for(send_started.wait(), timeout=3)
        with pytest.raises(ScopeBlockedError) as exc_info:
            await asyncio.wait_for(
                publish_report(
                    report_date="2026-12-24",
                    content_quality="real",
                    report_text="<b>one part</b>",
                    bot=second_bot,
                    channel_id="@channel",
                    persist=False,
                    send_admin_summary=False,
                    ledger=adapter,
                ),
                timeout=3,
            )
        assert exc_info.value.blocking_status == STATUS_IN_FLIGHT
        assert second_bot.calls == []
        release_send.set()
        await asyncio.wait_for(first_task, timeout=3)
    finally:
        release_send.set()
        if not first_task.done():
            await first_task

    assert len(first_bot.calls) == 1
    assert len(second_bot.calls) == 0
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_PUBLISHED
