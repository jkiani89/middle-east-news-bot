"""Phase 2S: a failed database transaction must never be reused.

Run 52337352351 (2026-12-28 16:30 UTC) showed the sequence these tests pin down:

1. ``_fetch_candidate_summaries`` swallowed a database error and logged an empty message.
2. The session stayed in its failed transaction.
3. The next statement raised ``PendingRollbackError`` and ended the whole batch.

These tests need no PostgreSQL: they use a session double that fails exactly like the
real one on the failure paths that matter.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.exc import PendingRollbackError

from app.processors.event_matcher import _fetch_candidate_summaries
from app.processors.pipeline import collect_and_process


class _ExecuteFails:
    async def execute(self, *_args, **_kwargs):
        raise RuntimeError("connection lost")


@pytest.mark.asyncio
async def test_candidate_summary_lookup_raises_instead_of_reusing_the_session(caplog):
    """A swallowed DB error left a poisoned session; it must surface instead."""
    events = [SimpleNamespace(id=1)]

    with pytest.raises(RuntimeError, match="connection lost"):
        await _fetch_candidate_summaries(_ExecuteFails(), events)

    assert "Candidate summary lookup failed (RuntimeError)" in caplog.text


class _SessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *_exc):
        return False


class _FailingSession:
    """Records rollback/commit order and can fail either one."""

    def __init__(self, *, rollback_ok: bool = True, fail_commit: bool = False):
        self.rollback_ok = rollback_ok
        self.fail_commit = fail_commit
        self.rollback_calls = 0
        self.commit_calls = 0
        self.added: list[object] = []

    def add(self, obj) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.commit_calls += 1
        if self.fail_commit:
            raise RuntimeError("connection lost during commit")

    async def rollback(self) -> None:
        self.rollback_calls += 1
        if not self.rollback_ok:
            raise RuntimeError("connection lost during rollback")

    async def scalar(self, _stmt):
        return 0


def _pending_rollback() -> PendingRollbackError:
    return PendingRollbackError("SELECT 1", {}, RuntimeError("invalid transaction"))


@pytest.mark.asyncio
async def test_collect_and_process_rolls_back_and_keeps_the_original_error(caplog):
    session = _FailingSession()

    with (
        patch("app.processors.pipeline.SessionLocal", return_value=_SessionContext(session)),
        patch("app.processors.pipeline.collect_new_articles", new_callable=AsyncMock, return_value=0),
        patch("app.processors.pipeline.collect_telegram_posts", new_callable=AsyncMock, return_value=0),
        patch(
            "app.processors.pipeline.process_collected_articles",
            new_callable=AsyncMock,
            side_effect=_pending_rollback(),
        ),
    ):
        with pytest.raises(PendingRollbackError):
            await collect_and_process(provider=AsyncMock())

    assert session.rollback_calls == 1
    # The failure record is written after the rollback, in a clean transaction.
    assert session.commit_calls == 2


@pytest.mark.asyncio
async def test_a_broken_session_never_masks_the_original_error(caplog):
    session = _FailingSession(rollback_ok=False)

    with (
        patch("app.processors.pipeline.SessionLocal", return_value=_SessionContext(session)),
        patch("app.processors.pipeline.collect_new_articles", new_callable=AsyncMock, return_value=0),
        patch("app.processors.pipeline.collect_telegram_posts", new_callable=AsyncMock, return_value=0),
        patch(
            "app.processors.pipeline.process_collected_articles",
            new_callable=AsyncMock,
            side_effect=_pending_rollback(),
        ),
    ):
        with pytest.raises(PendingRollbackError):
            await collect_and_process(provider=AsyncMock())

    assert "Could not record the failed batch in JobLog" in caplog.text


class _EmptyScalars:
    def all(self):
        return []


class _CleanupSession:
    def __init__(self):
        self.entered = 0
        self.exited = 0

    async def scalars(self, _stmt):
        return _EmptyScalars()

    async def execute(self, _stmt):  # pragma: no cover - never reached when empty
        raise AssertionError("cleanup must not update when no rows match")

    async def commit(self):  # pragma: no cover - never reached when empty
        raise AssertionError("cleanup must not commit when no rows match")


@pytest.mark.asyncio
async def test_cleanup_heavy_columns_opens_its_own_session(monkeypatch):
    """Cleanup never shares the processing session; it owns and closes its own."""
    import app.database.connection as connection
    from app.scheduler import jobs as jobs_module

    session = _CleanupSession()

    class _CM:
        async def __aenter__(self):
            session.entered += 1
            return session

        async def __aexit__(self, *_exc):
            session.exited += 1
            return False

    monkeypatch.setattr(jobs_module.settings, "app_env", "production")
    monkeypatch.setattr(connection, "SessionLocal", lambda: _CM())

    await jobs_module.cleanup_heavy_columns()

    assert session.entered == 1
    assert session.exited == 1
    assert session.entered == session.exited


class _AnyResult:
    def first(self):
        return (1,)

    def mappings(self):
        return self

    def all(self):
        return []


class _RecordingSession:
    def __init__(self):
        self.params: list[dict] = []
        self.commits = 0

    async def execute(self, _stmt, params=None):
        self.params.append(dict(params or {}))
        return _AnyResult()

    async def commit(self):
        self.commits += 1


@pytest.mark.asyncio
async def test_claim_slot_can_claim_a_published_slot_only_on_request():
    """A repair passes the override; every other caller keeps the published door shut."""
    from datetime import date

    from app.reports.daily_report import claim_slot

    normal = _RecordingSession()
    await claim_slot(normal, date(2031, 1, 2), 8)
    assert normal.params[-1]["allow_published"] is False

    repair = _RecordingSession()
    await claim_slot(repair, date(2031, 1, 2), 20, allow_published=True)
    assert repair.params[-1]["allow_published"] is True


@pytest.mark.asyncio
async def test_a_real_async_session_recovers_after_a_failed_connection():
    """Real asyncpg driver path: a failed connect must leave a usable session.

    No server is needed: port 1 on loopback refuses the connection immediately. This
    proves SQLAlchemy lets the session roll back and try again instead of staying in an
    invalid transaction.
    """
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(
        "postgresql+asyncpg://probe:probe@127.0.0.1:1/newsbot_probe",
        connect_args={"timeout": 2},
        poolclass=NullPool,
    )
    try:
        async with AsyncSession(engine) as session:
            with pytest.raises(Exception) as first:
                await session.execute(text("SELECT 1"))
            assert not isinstance(first.value, PendingRollbackError)

            await session.rollback()

            with pytest.raises(Exception) as second:
                await session.execute(text("SELECT 1"))
            assert not isinstance(second.value, PendingRollbackError)
    finally:
        await engine.dispose()
