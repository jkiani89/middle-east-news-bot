"""Phase 2B integration tests: secondary Telegram paths, scheduler and recovery.

All tests use the isolated ``newsbot_test`` PostgreSQL database and fake Telegram
objects. No aiogram Bot is constructed and no Telegram HTTP request is made.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.database.models import PublicationOperation
from app.notifications import alerts
from app.publication_integration import (
    PublicationLedgerAdapter,
    admin_alert_scope_key,
    flag_alert_scope_key,
    make_ledger_key,
    report_scope_key,
    slot_operation_key,
)
from app.publication_operations import (
    STATUS_IN_FLIGHT,
    STATUS_PUBLISHED,
    STATUS_UNKNOWN,
    OperationLedgerError,
    OperationPreSendError,
)
from app.reports.daily_report import group_items_by_topic
from app.scheduler import jobs
from app.telegram.publisher import (
    format_flag_alert,
    publish_daily_card_photo,
    publish_flag_alert,
    split_text,
)
from scripts import run_once
from tests.publication_ledger_fake import FakePublicationLedger


def _assert_test_database(sync_dsn: str) -> None:
    parsed = urlparse(sync_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError(
            "Refusing to run Telegram secondary Ledger tests against a non-test database"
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
    monkeypatch.setattr(
        alerts,
        "_post_telegram_message",
        AsyncMock(side_effect=AssertionError("real alert HTTP must not run")),
    )


class FakeBot:
    """Deterministic fake Telegram bot. No network is involved."""

    def __init__(self, script: list[int | BaseException], *, before_send: Any = None) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []
        self._before_send = before_send

    async def _send(self, kind: str, kwargs: dict[str, Any]) -> Any:
        self.calls.append({"kind": kind, **kwargs})
        if self._before_send is not None:
            await self._before_send(len(self.calls))
        item = self.script[len(self.calls) - 1]
        if isinstance(item, BaseException):
            raise item
        return SimpleNamespace(
            message_id=item,
            chat=SimpleNamespace(type="private"),
        )

    async def send_message(self, **kwargs: Any) -> Any:
        return await self._send("message", kwargs)

    async def send_photo(self, **kwargs: Any) -> Any:
        return await self._send("photo", kwargs)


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


class _FailBeginLedger(FakePublicationLedger):
    async def begin_operation(self, *args: Any, **kwargs: Any) -> Any:
        raise OperationPreSendError("simulated initial Ledger registration failure")


async def _rows(factory: Any) -> list[PublicationOperation]:
    async with factory() as session:
        return list(
            await session.scalars(
                select(PublicationOperation).order_by(PublicationOperation.operation_id)
            )
        )


def _entry(index: int, *, headline: str = "تیتر نمونه", source_name: str | None = None) -> dict:
    return {
        "article_id": index,
        "reason": "number_mismatch",
        "headline_fa": headline,
        "source_name": source_name or f"Source {index}",
        "source_url": f"https://example.com/{index}",
        "numbers": [],
    }


def _item(event_id: int, topic_key: str | None, topic_fa: str) -> dict:
    return {
        "event_id": event_id,
        "topic_key": topic_key,
        "topic_fa": topic_fa,
        "importance": 4,
        "event_type": "MIL",
        "category_fa": "تحولات نظامی و امنیتی",
        "countries": ["ایران"],
        "actors": ["سپاه پاسداران"],
        "location": "تهران",
        "headline_fa": "تیتر خبری فارسی برای آزمون بولتن",
        "summary_fa": "خلاصه فارسی رویداد برای آزمون بخش‌بندی موضوعی بولتن.",
        "verification_status": "confirmed",
        "verification_status_fa": "✅ تأییدشده",
        "primary_source": "IRNA",
        "primary_url": "https://irna.ir/1",
        "additional_sources": [],
        "total_sources_count": 1,
    }


def _telegraph_result(status: str = "telegraph_completed") -> dict:
    return {
        "status": status,
        "index_url": "https://telegra.ph/report-1",
        "index_path": "report-1",
        "pages": {},
        "created": 0,
        "reused": 1,
        "failures": [],
        "skipped": status == "telegraph_completed",
        "item_count": 1,
        "window_start": None,
        "window_end": None,
    }


class _CM:
    def __init__(self):
        self.session = SimpleNamespace()

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *args):
        return False


def _patch_slot_publish(monkeypatch: pytest.MonkeyPatch) -> None:
    sections = group_items_by_topic([_item(1, "ir", "ایران و آمریکا")])
    monkeypatch.setattr("app.scheduler.jobs.generate_slot_bulletins", AsyncMock(
        return_value=(date(2026, 12, 24), sections, "FULL TEXT", {"content_quality": "real"})
    ))
    monkeypatch.setattr(
        "app.scheduler.jobs.publish_telegraph_report",
        AsyncMock(return_value=_telegraph_result()),
    )
    monkeypatch.setattr("app.scheduler.jobs.slot_status", AsyncMock(return_value=None))
    monkeypatch.setattr("app.scheduler.jobs.claim_slot", AsyncMock(return_value="claimed"))
    monkeypatch.setattr("app.scheduler.jobs.release_slot", AsyncMock())
    monkeypatch.setattr("app.scheduler.jobs.mark_slot_published", AsyncMock())
    monkeypatch.setattr("app.scheduler.jobs.mark_slot_telegraph", AsyncMock())
    monkeypatch.setattr("app.scheduler.jobs.record_telegram_status", AsyncMock())


@pytest.mark.asyncio
async def test_flag_alert_success_records_published(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "flag_alert_enabled", True)
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    bot = FakeBot([301])

    sent = await publish_flag_alert(
        [_entry(1)], bot=bot, dry_run=False, ledger=adapter
    )

    assert [entry["message_id"] for entry in sent] == [301]
    assert len(bot.calls) == 1
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_PUBLISHED
    assert '"message_id": 301' in (rows[0].result_ref or "")
    assert rows[0].target == "555"


@pytest.mark.asyncio
async def test_published_flag_alert_is_not_sent_again(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "flag_alert_enabled", True)
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    await publish_flag_alert(
        [_entry(2, headline="old text")],
        bot=FakeBot([302]),
        dry_run=False,
        ledger=adapter,
    )

    retry_bot = FakeBot([999])
    sent = await publish_flag_alert(
        [_entry(2, headline="changed text")],
        bot=retry_bot,
        dry_run=False,
        attempt=2,
        ledger=adapter,
    )

    assert retry_bot.calls == []
    assert [entry["message_id"] for entry in sent] == [302]
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_PUBLISHED
    assert ":attempt:" not in rows[0].operation_id


@pytest.mark.asyncio
async def test_daily_card_success_and_duplicate_are_blocked(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    monkeypatch.setattr(settings, "daily_card_target", "admin")
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    bot = FakeBot([401])

    sent = await publish_daily_card_photo(
        b"jpeg-bytes",
        caption="caption 1",
        filename="daily_card_2026-12-24.jpg",
        operation_key="daily_card:2026-12-24",
        bot=bot,
        dry_run=False,
        ledger=adapter,
    )

    assert sent == [{"chat_id": "555", "message_id": 401, "type": "admin"}]
    assert len(bot.calls) == 1
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_PUBLISHED
    assert rows[0].kind == "telegram_daily_card"

    retry_bot = FakeBot([999])
    sent_again = await publish_daily_card_photo(
        b"jpeg-bytes-changed",
        caption="caption changed",
        filename="daily_card_2026-12-24.jpg",
        operation_key="daily_card:2026-12-24",
        bot=retry_bot,
        dry_run=False,
        attempt=2,
        ledger=adapter,
    )

    assert retry_bot.calls == []
    assert sent_again == [{"chat_id": "555", "message_id": 401, "type": "admin"}]
    rows_after = await _rows(ledger_db)
    assert len(rows_after) == 1
    assert ":attempt:" not in rows_after[0].operation_id


@pytest.mark.asyncio
async def test_alert_timeout_after_send_request_is_unknown(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    received: list[str] = []

    async def fake_alert_bot(text: str) -> Any:
        received.append(text)
        raise TimeoutError("fake bot received the request then timed out")

    sent = await alerts.maybe_send_admin_alert(
        status="failed",
        collected_count=10,
        duration_seconds=100,
        recent_alert_exists=False,
        session=SimpleNamespace(),
        send_func=fake_alert_bot,
        event_id="hourly_job:42",
        ledger=adapter,
    )

    assert sent == []
    assert len(received) == 1
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_UNKNOWN
    assert rows[0].result_ref is None
    assert rows[0].error_code == "TimeoutError"


@pytest.mark.asyncio
async def test_unknown_and_in_flight_operations_block_retry(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "flag_alert_enabled", True)
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)

    alert_scope = admin_alert_scope_key("failed", "hourly_job:55", "555")
    alert_op = make_ledger_key(alert_scope, "message")
    await adapter.begin_operation(
        alert_op,
        alert_scope,
        kind="telegram_admin_alert",
        path="telegram:http_send_message",
        target="555",
    )
    await adapter.finish_operation(
        alert_op,
        outcome=STATUS_UNKNOWN,
        error_code="TimeoutError",
        event_id="event-55",
        failure_stage="ambiguous_outcome",
    )
    send = AsyncMock(return_value=SimpleNamespace(message_id=1))
    sent = await alerts.maybe_send_admin_alert(
        status="failed",
        collected_count=10,
        duration_seconds=100,
        recent_alert_exists=False,
        session=SimpleNamespace(),
        send_func=send,
        event_id="hourly_job:55",
        ledger=adapter,
    )
    assert sent == []
    send.assert_not_awaited()

    entries = [_entry(50)]
    scope = flag_alert_scope_key(
        entries, 1, settings.flag_alert_max_per_run, "555"
    )
    op_id = make_ledger_key(scope, "chunk", "part:1")
    await adapter.begin_operation(
        op_id,
        scope,
        kind="telegram_flag_alert",
        path="telegram:send_message",
        target="555",
    )
    bot = FakeBot([777])
    sent_flag = await publish_flag_alert(
        entries,
        bot=bot,
        dry_run=False,
        chat_id=555,
        ledger=adapter,
    )
    assert sent_flag == []
    assert bot.calls == []


@pytest.mark.asyncio
async def test_initial_ledger_registration_failure_prevents_fake_bot_call(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "flag_alert_enabled", True)
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    monkeypatch.setattr(settings, "daily_card_target", "admin")
    ledger = _FailBeginLedger()

    flag_bot = FakeBot([1])
    sent = await publish_flag_alert(
        [_entry(6)],
        bot=flag_bot,
        dry_run=False,
        ledger=ledger,
    )
    assert sent == []
    assert flag_bot.calls == []

    card_bot = FakeBot([2])
    with pytest.raises(OperationPreSendError):
        await publish_daily_card_photo(
            b"img",
            caption="cap",
            operation_key="daily_card:2026-12-24",
            bot=card_bot,
            dry_run=False,
            ledger=ledger,
        )
    assert card_bot.calls == []


@pytest.mark.asyncio
async def test_completion_commit_failure_keeps_blocking_state(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "flag_alert_enabled", True)
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    failing_factory = _FailNthCommitFactory(ledger_db, fail_on_commit=3)
    adapter = PublicationLedgerAdapter(session_factory=failing_factory)
    bot = FakeBot([701])

    sent = await publish_flag_alert(
        [_entry(7)],
        bot=bot,
        dry_run=False,
        ledger=adapter,
    )

    assert sent == []
    assert len(bot.calls) == 1
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_IN_FLIGHT
    assert rows[0].result_ref is None

    retry_adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    retry_bot = FakeBot([999])
    sent_retry = await publish_flag_alert(
        [_entry(7)],
        bot=retry_bot,
        dry_run=False,
        attempt=2,
        ledger=retry_adapter,
    )
    assert sent_retry == []
    assert retry_bot.calls == []
    rows_after = await _rows(ledger_db)
    assert len(rows_after) == 1
    assert rows_after[0].status == STATUS_IN_FLIGHT


@pytest.mark.asyncio
async def test_recovery_published_slot_does_not_resend(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    monkeypatch.setattr(settings, "telegram_channel_id", "-100777")
    _patch_slot_publish(monkeypatch)
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    first_bot = FakeBot([801, 802])

    first = await jobs.publish_slot_briefing(
        SimpleNamespace(),
        8,
        bot=first_bot,
        dry_run=False,
        report_date=date(2026, 12, 24),
        ledger=adapter,
    )
    assert first["telegram_status"] == "sent"
    assert len(first_bot.calls) == 2

    recovery_bot = FakeBot([999])
    second = await jobs.publish_slot_briefing(
        SimpleNamespace(),
        8,
        bot=recovery_bot,
        dry_run=False,
        report_date=date(2026, 12, 24),
        attempt=2,
        ledger=adapter,
    )
    assert second["telegram_status"] == "sent"
    assert recovery_bot.calls == []
    rows = await _rows(ledger_db)
    assert len(rows) == 2
    assert {row.status for row in rows} == {STATUS_PUBLISHED}


@pytest.mark.asyncio
async def test_recovery_unknown_slot_is_skipped_without_send(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    monkeypatch.setattr(settings, "telegram_channel_id", "-100777")
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    operation_key = slot_operation_key(date(2026, 12, 24), 8)
    channel_scope = report_scope_key(operation_key, "-100777")
    channel_op = make_ledger_key(channel_scope, "channel", "part:1")
    await adapter.begin_operation(
        channel_op,
        channel_scope,
        kind="telegram_report",
        path="telegram:send_message",
        target="-100777",
    )
    await adapter.finish_operation(
        channel_op,
        outcome=STATUS_UNKNOWN,
        error_code="TimeoutError",
        event_id="slot-unknown",
        failure_stage="ambiguous_outcome",
    )

    monkeypatch.setattr("app.scheduler.jobs.SessionLocal", lambda: _CM())
    monkeypatch.setattr("app.scheduler.jobs.slot_status", AsyncMock(return_value=None))
    monkeypatch.setattr(
        "app.scheduler.jobs.slot_candidates",
        lambda now=None: [(date(2026, 12, 24), 8)],
    )
    daily = AsyncMock()
    monkeypatch.setattr("app.scheduler.jobs.daily_report", daily)

    recovered = await jobs.recover_missed_briefings(
        now=datetime(2026, 12, 24, 9, 0, tzinfo=ZoneInfo("Asia/Tehran")),
        ledger=adapter,
    )

    assert recovered == []
    daily.assert_not_awaited()


@pytest.mark.asyncio
async def test_scheduler_rerun_same_identity_has_no_duplicate_send(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    monkeypatch.setattr(settings, "telegram_channel_id", "-100777")
    _patch_slot_publish(monkeypatch)
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    await jobs.publish_slot_briefing(
        SimpleNamespace(),
        8,
        bot=FakeBot([811, 812]),
        dry_run=False,
        report_date=date(2026, 12, 24),
        ledger=adapter,
    )
    rows_before = await _rows(ledger_db)
    assert len(rows_before) == 2

    rerun_bot = FakeBot([999])
    await jobs.publish_slot_briefing(
        SimpleNamespace(),
        8,
        bot=rerun_bot,
        dry_run=False,
        report_date=date(2026, 12, 24),
        attempt=3,
        ledger=adapter,
    )
    rows_after = await _rows(ledger_db)
    assert rerun_bot.calls == []
    assert [row.operation_id for row in rows_after] == [
        row.operation_id for row in rows_before
    ]
    assert all(":attempt:" not in row.operation_id for row in rows_after)
    assert len(rows_after) == 2
    assert {row.status for row in rows_after} == {STATUS_PUBLISHED}


@pytest.mark.asyncio
async def test_concurrent_flag_alerts_only_one_reaches_fake_bot(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "flag_alert_enabled", True)
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    send_started = asyncio.Event()
    release_send = asyncio.Event()

    async def hold_first_send(call_number: int) -> None:
        send_started.set()
        await release_send.wait()

    first_bot = FakeBot([901], before_send=hold_first_send)
    second_bot = FakeBot([902])
    entries = [_entry(11)]

    first_task = asyncio.create_task(
        publish_flag_alert(
            entries,
            bot=first_bot,
            dry_run=False,
            ledger=adapter,
        )
    )
    try:
        await asyncio.wait_for(send_started.wait(), timeout=3)
        second_result = await asyncio.wait_for(
            publish_flag_alert(
                entries,
                bot=second_bot,
                dry_run=False,
                ledger=adapter,
            ),
            timeout=3,
        )
        assert second_result == []
        assert second_bot.calls == []
        release_send.set()
        await asyncio.wait_for(first_task, timeout=3)
    finally:
        release_send.set()
        if not first_task.done():
            await first_task

    assert len(first_bot.calls) == 1
    rows = await _rows(ledger_db)
    assert len(rows) == 1
    assert rows[0].status == STATUS_PUBLISHED


@pytest.mark.asyncio
async def test_run_once_path_uses_ledger_without_real_services(monkeypatch):
    ledger = FakePublicationLedger()
    with (
        patch("scripts.run_once.sync_sources", new_callable=AsyncMock) as sync,
        patch("scripts.run_once.reconcile_interrupted_jobs", new_callable=AsyncMock) as recon,
        patch("scripts.run_once.collect_and_process", new_callable=AsyncMock, return_value=0) as collect,
        patch(
            "scripts.run_once.should_run_daily_report",
            new_callable=AsyncMock,
            return_value=(False, "blocked by ledger"),
        ) as should_report,
        patch(
            "scripts.run_once.should_run_daily_card",
            new_callable=AsyncMock,
            return_value=(False, "blocked by ledger"),
        ) as should_card,
        patch("scripts.run_once.cleanup_gemini_request_log", new_callable=AsyncMock),
        patch("scripts.run_once.cleanup_heavy_columns", new_callable=AsyncMock),
        patch("scripts.run_once.engine", new_callable=AsyncMock),
        patch("scripts.run_once.maybe_send_admin_alert", new_callable=AsyncMock) as admin_alert,
    ):
        exit_code = await run_once.run_batch_pipeline(ledger=ledger)

    assert exit_code == 0
    sync.assert_awaited_once()
    recon.assert_awaited_once()
    collect.assert_awaited_once()
    should_report.assert_awaited_once()
    should_card.assert_awaited_once()
    admin_alert.assert_awaited_once_with(ledger=ledger)


@pytest.mark.asyncio
async def test_run_once_guards_fail_closed_when_ledger_unavailable(monkeypatch):
    class _DownLedger:
        async def block_scope_if_pending(self, scope_key: str) -> Any:
            raise OperationLedgerError("database unavailable")

    class _FakeSessionCtx:
        async def __aenter__(self):
            session = AsyncMock()
            session.scalar.return_value = None
            return session

        async def __aexit__(self, *args):
            return False

    tz = ZoneInfo("Asia/Tehran")
    with (
        patch.object(run_once, "local_now", return_value=datetime(2026, 12, 24, 8, 15, tzinfo=tz)),
        patch.object(run_once, "SessionLocal", return_value=_FakeSessionCtx()),
        patch.object(run_once, "slot_status", AsyncMock(return_value=None)),
    ):
        should_report, report_reason = await run_once.should_run_daily_report(
            slot_hour=8, ledger=_DownLedger()
        )
    assert should_report is False
    assert "Publication Ledger" in report_reason

    with (
        patch.object(run_once, "local_now", return_value=datetime(2026, 12, 24, 7, 15, tzinfo=tz)),
        patch.object(run_once, "SessionLocal", return_value=_FakeSessionCtx()),
    ):
        should_card, card_reason = await run_once.should_run_daily_card(
            ledger=_DownLedger()
        )
    assert should_card is False
    assert "Publication Ledger" in card_reason


@pytest.mark.asyncio
async def test_alert_identity_is_stable_across_timestamp_changes(monkeypatch):
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    ledger = FakePublicationLedger()
    first_send = AsyncMock(return_value=SimpleNamespace(message_id=501))
    t1 = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)

    sent_first = await alerts.maybe_send_admin_alert(
        status="failed",
        collected_count=10,
        duration_seconds=100,
        now=t1,
        recent_alert_exists=False,
        session=SimpleNamespace(),
        send_func=first_send,
        event_id="hourly_job:77",
        ledger=ledger,
    )
    assert sent_first == ["failed"]
    assert first_send.await_count == 1
    first_operations = dict(ledger.operations)

    second_send = AsyncMock(return_value=SimpleNamespace(message_id=502))
    sent_second = await alerts.maybe_send_admin_alert(
        status="failed",
        collected_count=10,
        duration_seconds=100,
        now=t1 + timedelta(hours=1),
        recent_alert_exists=False,
        session=SimpleNamespace(),
        send_func=second_send,
        event_id="hourly_job:77",
        ledger=ledger,
    )
    assert sent_second == ["failed"]
    second_send.assert_not_awaited()
    assert set(ledger.operations) == set(first_operations)
    assert "2026-12-24" not in next(iter(ledger.operations))


@pytest.mark.asyncio
async def test_multipart_flag_alert_does_not_resend_published_part(ledger_db, monkeypatch):
    monkeypatch.setattr(settings, "flag_alert_enabled", True)
    monkeypatch.setattr(settings, "telegram_admin_chat_id", 555)
    adapter = PublicationLedgerAdapter(session_factory=ledger_db)
    entries = [_entry(14, source_name="S" * 5000)]
    chunks = split_text(
        format_flag_alert(entries, 1, max_items=settings.flag_alert_max_per_run),
        limit=3900,
    )
    assert len(chunks) >= 2
    bot = FakeBot([701, TimeoutError("part 2 lost after request")])

    sent = await publish_flag_alert(
        entries,
        bot=bot,
        dry_run=False,
        ledger=adapter,
    )

    assert [entry["message_id"] for entry in sent] == [701]
    assert len(bot.calls) == 2
    rows = await _rows(ledger_db)
    assert len(rows) == 2
    assert sorted(row.status for row in rows) == sorted([STATUS_PUBLISHED, STATUS_UNKNOWN])
    assert any("part:1" in row.operation_id for row in rows)
    assert any("part:2" in row.operation_id for row in rows)

    retry_bot = FakeBot([999])
    retry_sent = await publish_flag_alert(
        entries,
        bot=retry_bot,
        dry_run=False,
        attempt=2,
        ledger=adapter,
    )
    assert retry_sent == []
    assert retry_bot.calls == []
    rows_after = await _rows(ledger_db)
    assert len(rows_after) == 2

