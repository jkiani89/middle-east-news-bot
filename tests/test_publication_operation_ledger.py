"""Focused tests for the durable Publication Operation Ledger.

These tests use the local test PostgreSQL and real SQLAlchemy sessions. No Telegram,
Telegraph, GitHub, or production database is contacted.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import textwrap
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.database.models import PublicationOperation
from app.publication_operations import (
    AMBIGUOUS_OUTCOME_FAILURE_STAGE,
    RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
    RESOLUTION_DUPLICATE_RISK_ACCEPTED,
    RESOLUTION_VERIFIED_NON_PUBLICATION,
    RESOLUTION_VERIFIED_PUBLICATION,
    STATUS_FAILED,
    STATUS_IN_FLIGHT,
    STATUS_PUBLISHED,
    STATUS_UNKNOWN,
    InvalidOperationTransitionError,
    OperationCompletionError,
    OperationConflictError,
    OperationNotFoundError,
    OperationPreSendError,
    OperationResolutionError,
    ScopeBlockedError,
    begin_operation,
    block_scope_if_pending,
    confirm_verified_publication,
    finish_operation,
    get_operation,
    resolve_operation,
)
from app.publication_owner_auth import OwnerAuthenticationError


def _assert_test_database(sync_dsn: str) -> None:
    parsed = urlparse(sync_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError("Refusing to run operation ledger tests against a non-test database")


@pytest.fixture(autouse=True)
def _owner_credentials(monkeypatch):
    """Configure the owner identity and token used by resolution tests."""
    monkeypatch.setattr(settings, "publication_owner_id", "owner-login")
    monkeypatch.setattr(settings, "publication_owner_token", "owner-test-secret")


@pytest.fixture
async def ledger_db(sync_test_dsn, ensure_test_schema):
    """Create the ledger table from metadata on the isolated test DB and clean it.

    The Alembic migration is intentionally not executed by these tests.
    """
    _assert_test_database(sync_test_dsn)
    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    engine = create_async_engine(dsn, future=True, poolclass=NullPool)
    async with engine.begin() as connection:
        await connection.run_sync(
            lambda sync_conn: PublicationOperation.__table__.create(
                sync_conn, checkfirst=True
            )
        )
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        await session.execute(delete(PublicationOperation))
        await session.commit()

    yield factory

    async with factory() as session:
        await session.execute(delete(PublicationOperation))
        await session.commit()
    await engine.dispose()


def _op_kwargs(tag: str, suffix: str = "one", scope: str | None = None) -> dict[str, str]:
    return {
        "operation_id": f"{tag}:{suffix}",
        "scope_key": scope or f"scope:{tag}",
        "kind": "test",
        "path": "test:path",
        "target": "test-target",
    }


async def _begin(factory, tag: str, suffix: str = "one", scope: str | None = None):
    kwargs = _op_kwargs(tag, suffix, scope)
    return await begin_operation(
        kwargs.pop("operation_id"),
        kwargs.pop("scope_key"),
        **kwargs,
        incident_id="restore-test",
        gate_epoch=1,
        session_factory=factory,
    )


async def _age_started_at(factory, operation_id: str, seconds: int) -> None:
    old = datetime.now(UTC) - timedelta(seconds=seconds)
    async with factory() as session:
        await session.execute(
            update(PublicationOperation)
            .where(PublicationOperation.operation_id == operation_id)
            .values(started_at=old, updated_at=old)
        )
        await session.commit()


class _FlushFailingSession:
    def __init__(self, inner) -> None:
        self._inner = inner

    async def __aenter__(self):
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *args):
        return await self._inner.__aexit__(*args)

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def flush(self):
        raise RuntimeError("simulated insertion failure")


class _CommitFailingSession:
    def __init__(self, inner) -> None:
        self._inner = inner

    async def __aenter__(self):
        await self._inner.__aenter__()
        return self

    async def __aexit__(self, *args):
        return await self._inner.__aexit__(*args)

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def commit(self):
        raise RuntimeError("simulated commit failure")


class _WrapperFactory:
    def __init__(self, factory, wrapper) -> None:
        self._factory = factory
        self._wrapper = wrapper

    def __call__(self):
        return self._wrapper(self._factory())


async def test_begin_commits_in_flight_marker_before_permission(ledger_db):
    kwargs = _op_kwargs("begin-ok")
    operation = await begin_operation(
        kwargs.pop("operation_id"),
        kwargs.pop("scope_key"),
        **kwargs,
        incident_id="restore-1",
        gate_epoch=4,
        session_factory=ledger_db,
    )

    assert operation.status == STATUS_IN_FLIGHT
    assert operation.incident_id == "restore-1"
    assert operation.gate_epoch == 4

    loaded = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert loaded is not None
    assert loaded.status == STATUS_IN_FLIGHT
    assert loaded.started_at is not None
    assert loaded.updated_at is not None

    blocker = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id


async def test_insertion_failure_returns_no_permission(ledger_db):
    failing = _WrapperFactory(ledger_db, _FlushFailingSession)
    kwargs = _op_kwargs("insert-fail")
    with pytest.raises(OperationPreSendError):
        await begin_operation(
            kwargs.pop("operation_id"),
            kwargs.pop("scope_key"),
            **kwargs,
            session_factory=failing,
        )

    assert await get_operation("insert-fail:one", session_factory=ledger_db) is None
    assert (
        await block_scope_if_pending("scope:insert-fail", session_factory=ledger_db)
        is None
    )


async def test_commit_failure_returns_no_permission(ledger_db):
    failing = _WrapperFactory(ledger_db, _CommitFailingSession)
    kwargs = _op_kwargs("commit-fail")
    with pytest.raises(OperationPreSendError):
        await begin_operation(
            kwargs.pop("operation_id"),
            kwargs.pop("scope_key"),
            **kwargs,
            session_factory=failing,
        )

    assert await get_operation("commit-fail:one", session_factory=ledger_db) is None
    assert (
        await block_scope_if_pending("scope:commit-fail", session_factory=ledger_db)
        is None
    )


async def test_finish_published_records_result_and_releases_scope(ledger_db):
    operation = await _begin(ledger_db, "finish-published")
    finished = await finish_operation(
        operation.operation_id,
        outcome=STATUS_PUBLISHED,
        result_ref="message:123",
        session_factory=ledger_db,
    )

    assert finished.status == STATUS_PUBLISHED
    assert finished.result_ref == "message:123"
    assert finished.failure_stage is None
    assert (
        await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
        is None
    )

    # A published operation identity cannot be reused.
    with pytest.raises(OperationConflictError):
        await _begin(ledger_db, "finish-published")
    async with ledger_db() as session:
        count = await session.scalar(select(func.count()).select_from(PublicationOperation))
        assert count == 1
        row = await session.get(PublicationOperation, operation.operation_id)
        assert row is not None
        assert row.status == STATUS_PUBLISHED


async def test_finish_failed_only_for_confirmed_non_publication_and_allows_new_attempt(
    ledger_db,
):
    operation = await _begin(ledger_db, "finish-failed")
    finished = await finish_operation(
        operation.operation_id,
        outcome=STATUS_FAILED,
        error_code="telegram_rejected",
        failure_stage="confirmed_non_publication",
        session_factory=ledger_db,
    )
    assert finished.status == STATUS_FAILED
    assert finished.error_code == "telegram_rejected"
    assert finished.failure_stage == "confirmed_non_publication"
    assert finished.result_ref is None
    assert (
        await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
        is None
    )

    # A confirmed failed operation may be retried only with a new identity; history stays.
    retry = await _begin(ledger_db, "finish-failed", suffix="two")
    assert retry.operation_id != operation.operation_id
    old = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert old is not None and old.status == STATUS_FAILED
    blocked = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocked is not None and blocked.operation_id == retry.operation_id

    with pytest.raises(OperationConflictError):
        await _begin(ledger_db, "finish-failed")


async def test_failed_completion_rejects_ambiguous_failure_stage_and_keeps_in_flight(
    ledger_db,
):
    operation = await _begin(ledger_db, "failed-ambiguous")
    with pytest.raises(ValueError, match="confirmed non-publication"):
        await finish_operation(
            operation.operation_id,
            outcome=STATUS_FAILED,
            error_code="timeout",
            failure_stage="after_send_timeout",
            session_factory=ledger_db,
        )
    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_IN_FLIGHT


async def test_finish_unknown_records_ambiguous_outcome_and_blocks_scope(ledger_db):
    operation = await _begin(ledger_db, "finish-unknown")
    finished = await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        error_code="network_timeout",
        event_id="evt-unknown-1",
        session_factory=ledger_db,
    )
    assert finished.status == STATUS_UNKNOWN
    assert finished.event_id == "evt-unknown-1"
    assert finished.error_code == "network_timeout"
    assert finished.failure_stage == AMBIGUOUS_OUTCOME_FAILURE_STAGE
    assert finished.result_ref is None

    blocker = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id
    assert blocker.status == STATUS_UNKNOWN

    with pytest.raises(ScopeBlockedError) as exc_info:
        await _begin(ledger_db, "finish-unknown", suffix="two")
    assert exc_info.value.blocking_operation_id == operation.operation_id
    assert exc_info.value.blocking_status == STATUS_UNKNOWN


async def test_completion_write_failure_leaves_in_flight_blocking(ledger_db):
    operation = await _begin(ledger_db, "completion-write-fail")
    failing = _WrapperFactory(ledger_db, _CommitFailingSession)
    with pytest.raises(OperationCompletionError):
        await finish_operation(
            operation.operation_id,
            outcome=STATUS_UNKNOWN,
            event_id="evt-1",
            error_code="timeout",
            session_factory=failing,
        )

    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_IN_FLIGHT
    assert current.failure_stage is None

    blocker = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id
    with pytest.raises(ScopeBlockedError):
        await _begin(ledger_db, "completion-write-fail", suffix="two")


async def test_stale_in_flight_blocks_scope_and_is_not_auto_failed(ledger_db):
    operation = await _begin(ledger_db, "stale-in-flight")
    await _age_started_at(ledger_db, operation.operation_id, 3600)

    blocker = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id
    assert blocker.status == STATUS_IN_FLIGHT

    with pytest.raises(ScopeBlockedError):
        await _begin(ledger_db, "stale-in-flight", suffix="two")

    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_IN_FLIGHT
    assert current.resolution_classification is None


async def test_unknown_and_stale_in_flight_have_no_automatic_transition(ledger_db):
    stale = await _begin(ledger_db, "no-auto", suffix="stale")
    await _age_started_at(ledger_db, stale.operation_id, 7200)
    unknown = await _begin(ledger_db, "no-auto", suffix="unknown", scope="scope:no-auto-2")
    await finish_operation(
        unknown.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-no-auto",
        session_factory=ledger_db,
    )

    # Repeated checks must not change either row or release their scopes.
    for _ in range(2):
        assert (
            await block_scope_if_pending("scope:no-auto", session_factory=ledger_db)
        ).status == STATUS_IN_FLIGHT
        assert (
            await block_scope_if_pending("scope:no-auto-2", session_factory=ledger_db)
        ).status == STATUS_UNKNOWN

    assert (
        await get_operation(stale.operation_id, session_factory=ledger_db)
    ).status == STATUS_IN_FLIGHT
    assert (
        await get_operation(unknown.operation_id, session_factory=ledger_db)
    ).status == STATUS_UNKNOWN


async def test_conflicting_operation_id_reuse_is_rejected_without_reset(ledger_db):
    operation = await _begin(ledger_db, "reuse-conflict")
    with pytest.raises(OperationConflictError):
        # Same scope and different scope must both reject reuse.
        await _begin(ledger_db, "reuse-conflict")
    with pytest.raises(OperationConflictError):
        await _begin(ledger_db, "reuse-conflict", scope="scope:other")

    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_IN_FLIGHT
    assert current.scope_key == "scope:reuse-conflict"
    async with ledger_db() as session:
        count = await session.scalar(select(func.count()).select_from(PublicationOperation))
        assert count == 1


async def test_different_scopes_can_proceed_independently(ledger_db):
    first = await _begin(ledger_db, "scope-independent", suffix="a", scope="scope:a")
    second = await _begin(ledger_db, "scope-independent", suffix="b", scope="scope:b")

    assert (
        await block_scope_if_pending("scope:a", session_factory=ledger_db)
    ).operation_id == first.operation_id
    assert (
        await block_scope_if_pending("scope:b", session_factory=ledger_db)
    ).operation_id == second.operation_id

    await finish_operation(
        first.operation_id,
        outcome=STATUS_PUBLISHED,
        result_ref="msg:a",
        session_factory=ledger_db,
    )
    assert await block_scope_if_pending("scope:a", session_factory=ledger_db) is None
    assert (
        await block_scope_if_pending("scope:b", session_factory=ledger_db)
    ).operation_id == second.operation_id


async def test_two_independent_connections_racing_same_scope_only_one_begin_wins(
    ledger_db, sync_test_dsn
):
    _assert_test_database(sync_test_dsn)
    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    scope = f"scope:race-{uuid4().hex}"
    engine_a = create_async_engine(dsn, future=True, poolclass=NullPool)
    engine_b = create_async_engine(dsn, future=True, poolclass=NullPool)
    engine_locker = create_async_engine(dsn, future=True, poolclass=NullPool)
    factory_a = async_sessionmaker(engine_a, expire_on_commit=False)
    factory_b = async_sessionmaker(engine_b, expire_on_commit=False)
    factory_locker = async_sessionmaker(engine_locker, expire_on_commit=False)

    locker = factory_locker()
    await locker.__aenter__()
    await locker.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:scope_key, 0))"),
        {"scope_key": scope},
    )

    async def attempt(factory, suffix: str):
        return await begin_operation(
            f"{scope}:{suffix}",
            scope,
            kind="test",
            path="test:path",
            target="test-target",
            session_factory=factory,
        )

    try:
        task_a = asyncio.create_task(attempt(factory_a, "a"))
        task_b = asyncio.create_task(attempt(factory_b, "b"))
        await asyncio.sleep(0.5)
        assert not task_a.done()
        assert not task_b.done()
        await locker.commit()
        results = await asyncio.gather(task_a, task_b, return_exceptions=True)
    finally:
        await locker.__aexit__(None, None, None)
        await engine_a.dispose()
        await engine_b.dispose()
        await engine_locker.dispose()

    successes = [r for r in results if isinstance(r, PublicationOperation)]
    blocked = [r for r in results if isinstance(r, ScopeBlockedError)]
    assert len(successes) == 1
    assert len(blocked) == 1

    async with ledger_db() as session:
        rows = list(
            await session.scalars(
                select(PublicationOperation).where(PublicationOperation.scope_key == scope)
            )
        )
    assert len(rows) == 1
    assert rows[0].status == STATUS_IN_FLIGHT


async def test_two_independent_processes_racing_same_scope_only_one_begin_wins(
    ledger_db, sync_test_dsn, tmp_path
):
    _assert_test_database(sync_test_dsn)
    parsed = urlparse(sync_test_dsn)
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        pytest.skip("subprocess ledger test expects the local test PostgreSQL")

    scope = f"scope:proc-{uuid4().hex}"
    script = tmp_path / "ledger_child.py"
    script.write_text(
        textwrap.dedent(
            """
            import asyncio
            import json
            import sys
            from pathlib import Path

            from app.publication_operations import ScopeBlockedError, begin_operation

            async def main() -> None:
                ready = Path(sys.argv[1])
                go = Path(sys.argv[2])
                scope = sys.argv[3]
                operation_id = sys.argv[4]
                ready.write_text("ready")
                while not go.exists():
                    await asyncio.sleep(0.01)
                try:
                    operation = await begin_operation(
                        operation_id,
                        scope,
                        kind="test",
                        path="test:path",
                        target="test-target",
                    )
                    print(json.dumps({"ok": True, "operation_id": operation.operation_id}))
                except ScopeBlockedError as exc:
                    print(json.dumps({"ok": False, "error": "blocked", "detail": str(exc)}))

            asyncio.run(main())
            """
        )
    )
    env = os.environ.copy()
    env["DATABASE_URL"] = sync_test_dsn.replace(
        "postgresql://", "postgresql+asyncpg://"
    )
    env["APP_ENV"] = "test"
    repo_root = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = repo_root + os.pathsep + env.get("PYTHONPATH", "")

    ready_files = [tmp_path / "ready-1", tmp_path / "ready-2"]
    go_file = tmp_path / "go"
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                str(script),
                str(ready_files[i]),
                str(go_file),
                scope,
                f"{scope}:proc-{i}",
            ],
            cwd=repo_root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for i in range(2)
    ]
    try:
        deadline = time.monotonic() + 20
        while not all(p.exists() for p in ready_files):
            if time.monotonic() > deadline:
                raise AssertionError("child processes did not become ready")
            await asyncio.sleep(0.05)
        go_file.write_text("go")
        outputs = []
        for process in processes:
            stdout, stderr = process.communicate(timeout=20)
            assert process.returncode == 0, stderr
            outputs.append(json.loads(stdout.strip().splitlines()[-1]))
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()

    assert sum(1 for output in outputs if output["ok"]) == 1
    assert sum(1 for output in outputs if output.get("error") == "blocked") == 1
    async with ledger_db() as session:
        rows = list(
            await session.scalars(
                select(PublicationOperation).where(PublicationOperation.scope_key == scope)
            )
        )
    assert len(rows) == 1


async def test_owner_acknowledgement_does_not_release_scope(ledger_db):
    operation = await _begin(ledger_db, "owner-ack")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-ack",
        session_factory=ledger_db,
    )
    resolved = await resolve_operation(
        operation.operation_id,
        classification=RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
        owner_credential="owner-test-secret",
        evidence="Logs show ambiguous timeout; accepted as unresolved ambiguity",
        session_factory=ledger_db,
        now=datetime.now(UTC),
    )

    assert resolved.status == STATUS_UNKNOWN
    assert resolved.resolution_classification == RESOLUTION_ACKNOWLEDGED_AMBIGUITY
    assert resolved.resolved_by == "owner-login"
    assert resolved.resolved_at is not None
    assert resolved.resolution_evidence is not None

    blocker = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id
    assert blocker.status == STATUS_UNKNOWN
    with pytest.raises(ScopeBlockedError):
        await _begin(ledger_db, "owner-ack", suffix="two")


async def test_verified_non_publication_records_evidence_and_allows_new_attempt(ledger_db):
    operation = await _begin(ledger_db, "owner-verified")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-verified",
        session_factory=ledger_db,
    )
    resolved = await resolve_operation(
        operation.operation_id,
        classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
        owner_credential="owner-test-secret",
        evidence="Provider response shows request rejected before delivery",
        session_factory=ledger_db,
    )

    assert resolved.status == STATUS_FAILED
    assert resolved.resolution_classification == RESOLUTION_VERIFIED_NON_PUBLICATION
    assert resolved.resolved_by == "owner-login"
    assert resolved.resolved_at is not None
    assert resolved.resolution_evidence is not None
    assert (
        await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
        is None
    )

    # History stays, but the same identity cannot be reused.
    old = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert old is not None and old.status == STATUS_FAILED
    with pytest.raises(OperationConflictError):
        await _begin(ledger_db, "owner-verified")

    new_attempt = await _begin(ledger_db, "owner-verified", suffix="new-attempt")
    assert new_attempt.status == STATUS_IN_FLIGHT
    assert new_attempt.operation_id != operation.operation_id


async def test_verified_publication_closes_unknown_with_evidence_and_releases_scope(
    ledger_db,
):
    operation = await _begin(ledger_db, "verified-publication")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        error_code="network_timeout",
        event_id="evt-vp",
        session_factory=ledger_db,
    )

    resolved = await confirm_verified_publication(
        operation.operation_id,
        result_ref="message:4242",
        owner_credential="owner-test-secret",
        evidence="Telegram message 4242 is visible in the target channel",
        session_factory=ledger_db,
    )

    assert resolved.status == STATUS_PUBLISHED
    assert resolved.result_ref == "message:4242"
    assert resolved.error_code is None
    assert resolved.failure_stage is None
    assert resolved.event_id == "evt-vp"
    assert resolved.resolution_classification == RESOLUTION_VERIFIED_PUBLICATION
    assert resolved.resolved_by == "owner-login"
    assert resolved.resolved_at is not None
    assert resolved.resolution_evidence == (
        "Telegram message 4242 is visible in the target channel"
    )
    assert (
        await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
        is None
    )

    # History stays, and the same operation identity cannot be reused.
    old = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert old is not None and old.status == STATUS_PUBLISHED
    with pytest.raises(OperationConflictError):
        await _begin(ledger_db, "verified-publication")


async def test_verified_publication_requires_unknown_and_valid_evidence(ledger_db):
    in_flight = await _begin(ledger_db, "vp-invalid", scope="scope:vp-invalid")
    with pytest.raises(OperationResolutionError, match="only 'unknown'"):
        await confirm_verified_publication(
            in_flight.operation_id,
            result_ref="message:1",
            owner_credential="owner-test-secret",
            evidence="not applicable to an in-flight claim",
            session_factory=ledger_db,
        )
    current = await get_operation(in_flight.operation_id, session_factory=ledger_db)
    assert current is not None and current.status == STATUS_IN_FLIGHT

    unknown = await _begin(
        ledger_db, "vp-invalid", suffix="unknown", scope="scope:vp-invalid-2"
    )
    await finish_operation(
        unknown.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-vp-invalid",
        session_factory=ledger_db,
    )
    with pytest.raises(ValueError, match="result_ref"):
        await confirm_verified_publication(
            unknown.operation_id,
            result_ref="   ",
            owner_credential="owner-test-secret",
            evidence="visible in channel",
            session_factory=ledger_db,
        )
    with pytest.raises(OwnerAuthenticationError):
        await confirm_verified_publication(
            unknown.operation_id,
            result_ref="message:2",
            owner_credential=" ",
            evidence="visible in channel",
            session_factory=ledger_db,
        )
    with pytest.raises(ValueError, match="evidence"):
        await confirm_verified_publication(
            unknown.operation_id,
            result_ref="message:2",
            owner_credential="owner-test-secret",
            evidence="",
            session_factory=ledger_db,
        )
    still_unknown = await get_operation(
        unknown.operation_id, session_factory=ledger_db
    )
    assert still_unknown is not None and still_unknown.status == STATUS_UNKNOWN

    resolved = await resolve_operation(
        unknown.operation_id,
        classification=RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
        owner_credential="owner-test-secret",
        evidence="accepted as unresolved ambiguity",
        session_factory=ledger_db,
    )
    assert resolved.status == STATUS_UNKNOWN
    with pytest.raises(OperationResolutionError, match="already has an owner resolution"):
        await confirm_verified_publication(
            unknown.operation_id,
            result_ref="message:2",
            owner_credential="owner-test-secret",
            evidence="late evidence cannot overwrite an owner resolution",
            session_factory=ledger_db,
        )
    with pytest.raises(OperationNotFoundError):
        await confirm_verified_publication(
            "missing-operation",
            result_ref="message:2",
            owner_credential="owner-test-secret",
            evidence="missing",
            session_factory=ledger_db,
        )


async def test_verified_publication_commit_failure_keeps_unknown_blocked(ledger_db):
    operation = await _begin(ledger_db, "vp-commit-fail")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        error_code="network_timeout",
        event_id="evt-vp-commit-fail",
        session_factory=ledger_db,
    )
    failing = _WrapperFactory(ledger_db, _CommitFailingSession)
    with pytest.raises(OperationResolutionError):
        await confirm_verified_publication(
            operation.operation_id,
            result_ref="message:3",
            owner_credential="owner-test-secret",
            evidence="visible in channel",
            session_factory=failing,
        )

    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_UNKNOWN
    assert current.result_ref is None
    assert current.resolution_classification is None
    assert current.resolved_by is None
    blocker = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id


async def test_multipart_report_partial_unknown_does_not_resend_published_part(
    ledger_db,
):
    """Model publish_report's per-part identities at the Ledger boundary.

    The actual publish_report integration belongs to Phase 2A and is out of scope.
    This test fixes the contract: each part has a stable operation identity and the
    whole report shares one scope. A published part cannot be sent again, and an
    unknown later part blocks the retry until verified publication evidence closes
    it. Only then may the admin summary use the shared scope.
    """
    scope = "scope:telegram-report:2026-12-24"
    part1_id = f"{scope}:channel:part:1"
    part2_id = f"{scope}:channel:part:2"
    admin_id = f"{scope}:admin:summary"
    common = {
        "kind": "telegram_report",
        "path": "telegram:channel",
        "target": "-100123",
        "session_factory": ledger_db,
    }

    await begin_operation(part1_id, scope, **common)
    await finish_operation(
        part1_id,
        outcome=STATUS_PUBLISHED,
        result_ref="message:101",
        session_factory=ledger_db,
    )

    await begin_operation(part2_id, scope, **common)
    await finish_operation(
        part2_id,
        outcome=STATUS_UNKNOWN,
        error_code="network_timeout",
        event_id="evt-part2",
        session_factory=ledger_db,
    )

    # A retry cannot reuse part 1's identity, so it must not resend part 1.
    with pytest.raises(OperationConflictError):
        await begin_operation(part1_id, scope, **common)
    # It also cannot start a new part 2 attempt or the admin summary while part 2
    # remains unknown in the shared report scope.
    with pytest.raises(ScopeBlockedError) as exc_info:
        await begin_operation(f"{part2_id}:retry", scope, **common)
    assert exc_info.value.blocking_operation_id == part2_id
    assert exc_info.value.blocking_status == STATUS_UNKNOWN
    with pytest.raises(ScopeBlockedError):
        await begin_operation(
            admin_id,
            scope,
            kind="telegram_report",
            path="telegram:admin",
            target="123",
            session_factory=ledger_db,
        )

    resolved = await confirm_verified_publication(
        part2_id,
        result_ref="message:102",
        owner_credential="owner-test-secret",
        evidence="Telegram message 102 is visible in the target channel",
        session_factory=ledger_db,
    )
    assert resolved.status == STATUS_PUBLISHED

    admin = await begin_operation(
        admin_id,
        scope,
        kind="telegram_report",
        path="telegram:admin",
        target="123",
        session_factory=ledger_db,
    )
    assert admin.status == STATUS_IN_FLIGHT
    async with ledger_db() as session:
        rows = list(
            await session.scalars(
                select(PublicationOperation).where(
                    PublicationOperation.scope_key == scope
                )
            )
        )
    by_id = {row.operation_id: row for row in rows}
    assert set(by_id) == {part1_id, part2_id, admin_id}
    assert by_id[part1_id].status == STATUS_PUBLISHED
    assert by_id[part1_id].result_ref == "message:101"
    assert by_id[part2_id].status == STATUS_PUBLISHED
    assert by_id[part2_id].result_ref == "message:102"
    assert by_id[admin_id].status == STATUS_IN_FLIGHT


async def test_duplicate_risk_acceptance_is_distinct_and_keeps_scope_blocked(ledger_db):
    operation = await _begin(ledger_db, "owner-duplicate-risk")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-dup",
        session_factory=ledger_db,
    )
    resolved = await resolve_operation(
        operation.operation_id,
        classification=RESOLUTION_DUPLICATE_RISK_ACCEPTED,
        owner_credential="owner-test-secret",
        evidence="Owner explicitly accepts duplicate risk; no retry authorized here",
        session_factory=ledger_db,
    )

    assert resolved.status == STATUS_UNKNOWN
    assert resolved.resolution_classification == RESOLUTION_DUPLICATE_RISK_ACCEPTED
    assert resolved.status != STATUS_FAILED
    assert resolved.resolution_evidence is not None
    assert resolved.resolved_by == "owner-login"

    blocker = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id
    with pytest.raises(ScopeBlockedError):
        await _begin(ledger_db, "owner-duplicate-risk", suffix="two")


async def test_stale_in_flight_can_be_resolved_but_fresh_claim_cannot(ledger_db):
    operation = await _begin(ledger_db, "resolution-staleness")
    with pytest.raises(OperationResolutionError, match="fresh in_flight"):
        await resolve_operation(
            operation.operation_id,
            classification=RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
            owner_credential="owner-test-secret",
            evidence="premature resolution",
            session_factory=ledger_db,
        )

    await _age_started_at(ledger_db, operation.operation_id, 3600)
    resolved = await resolve_operation(
        operation.operation_id,
        classification=RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
        owner_credential="owner-test-secret",
        evidence="stale claim acknowledged",
        session_factory=ledger_db,
    )
    assert resolved.status == STATUS_UNKNOWN
    assert resolved.resolution_classification == RESOLUTION_ACKNOWLEDGED_AMBIGUITY
    assert (
        await get_operation(operation.operation_id, session_factory=ledger_db)
    ).status == STATUS_UNKNOWN


async def test_resolution_requires_evidence_and_rejects_invalid_rows(ledger_db):
    operation = await _begin(ledger_db, "resolution-validation")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_PUBLISHED,
        result_ref="msg:1",
        session_factory=ledger_db,
    )
    with pytest.raises(OperationResolutionError):
        await resolve_operation(
            operation.operation_id,
            classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
            owner_credential="owner-test-secret",
            evidence="not applicable",
            session_factory=ledger_db,
        )
    with pytest.raises(ValueError, match="evidence"):
        await resolve_operation(
            operation.operation_id,
            classification=RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
            owner_credential="owner-test-secret",
            evidence="   ",
            session_factory=ledger_db,
        )
    with pytest.raises(OperationNotFoundError):
        await resolve_operation(
            "missing-operation",
            classification=RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
            owner_credential="owner-test-secret",
            evidence="missing",
            session_factory=ledger_db,
        )


async def test_finish_rejects_non_in_flight_rows(ledger_db):
    operation = await _begin(ledger_db, "finish-once")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-once",
        session_factory=ledger_db,
    )
    with pytest.raises(InvalidOperationTransitionError):
        await finish_operation(
            operation.operation_id,
            outcome=STATUS_FAILED,
            error_code="late_failure",
            failure_stage="confirmed_non_publication",
            session_factory=ledger_db,
        )
    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_UNKNOWN


async def test_owner_resolution_rejects_missing_and_invalid_credentials(ledger_db, caplog):
    operation = await _begin(ledger_db, "owner-auth")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-owner-auth",
        session_factory=ledger_db,
    )
    for bad in (None, "", "   ", "wrong-secret"):
        with pytest.raises(OwnerAuthenticationError) as excinfo:
            await resolve_operation(
                operation.operation_id,
                classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
                owner_credential=bad,
                evidence="trying to resolve without a valid owner credential",
                session_factory=ledger_db,
            )
        assert "owner-test-secret" not in str(excinfo.value)
        assert "wrong-secret" not in str(excinfo.value)
    assert "owner-test-secret" not in caplog.text
    assert "wrong-secret" not in caplog.text

    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_UNKNOWN
    assert current.resolved_by is None
    assert current.resolution_classification is None
    blocker = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id


async def test_verified_publication_rejects_missing_and_invalid_credentials(ledger_db):
    operation = await _begin(ledger_db, "owner-auth-vp")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-owner-auth-vp",
        session_factory=ledger_db,
    )
    for bad in (None, "", "wrong-secret"):
        with pytest.raises(OwnerAuthenticationError):
            await confirm_verified_publication(
                operation.operation_id,
                result_ref="message:9",
                owner_credential=bad,
                evidence="visible in channel",
                session_factory=ledger_db,
            )
    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_UNKNOWN
    assert current.result_ref is None
    assert current.resolved_by is None


async def test_unauthenticated_resolution_fails_before_looking_up_the_row(ledger_db):
    with pytest.raises(OwnerAuthenticationError):
        await resolve_operation(
            "operation-that-does-not-exist",
            classification=RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
            owner_credential="wrong-secret",
            evidence="no proof",
            session_factory=ledger_db,
        )
    with pytest.raises(OwnerAuthenticationError):
        await confirm_verified_publication(
            "operation-that-does-not-exist",
            result_ref="message:12",
            owner_credential="wrong-secret",
            evidence="no proof",
            session_factory=ledger_db,
        )


async def test_forged_resolved_by_argument_does_not_authorize_resolution(ledger_db):
    operation = await _begin(ledger_db, "owner-forged")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-owner-forged",
        session_factory=ledger_db,
    )
    with pytest.raises(TypeError):
        await resolve_operation(
            operation.operation_id,
            classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
            resolved_by="owner-login",
            evidence="caller claims to be the owner",
            session_factory=ledger_db,
        )
    with pytest.raises(TypeError):
        await confirm_verified_publication(
            operation.operation_id,
            result_ref="message:13",
            resolved_by="owner-login",
            evidence="caller claims to be the owner",
            session_factory=ledger_db,
        )
    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_UNKNOWN
    assert current.resolved_by is None


async def test_owner_authentication_fails_closed_when_configuration_is_missing(
    monkeypatch, ledger_db
):
    operation = await _begin(ledger_db, "owner-config-missing")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-owner-config-missing",
        session_factory=ledger_db,
    )
    monkeypatch.setattr(settings, "publication_owner_token", "")
    with pytest.raises(OwnerAuthenticationError):
        await resolve_operation(
            operation.operation_id,
            classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
            owner_credential="owner-test-secret",
            evidence="configured token missing",
            session_factory=ledger_db,
        )
    monkeypatch.setattr(settings, "publication_owner_token", "owner-test-secret")
    monkeypatch.setattr(settings, "publication_owner_id", "  ")
    with pytest.raises(OwnerAuthenticationError):
        await confirm_verified_publication(
            operation.operation_id,
            result_ref="message:10",
            owner_credential="owner-test-secret",
            evidence="configured owner id missing",
            session_factory=ledger_db,
        )
    blocker = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocker is not None


async def test_verified_publication_requires_authenticated_owner_and_evidence(ledger_db):
    operation = await _begin(ledger_db, "owner-vp-proof")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-owner-vp-proof",
        session_factory=ledger_db,
    )
    with pytest.raises(ValueError, match="result_ref"):
        await confirm_verified_publication(
            operation.operation_id,
            result_ref="",
            owner_credential="owner-test-secret",
            evidence="visible in channel",
            session_factory=ledger_db,
        )
    with pytest.raises(ValueError, match="evidence"):
        await confirm_verified_publication(
            operation.operation_id,
            result_ref="message:11",
            owner_credential="owner-test-secret",
            evidence="",
            session_factory=ledger_db,
        )
    still_unknown = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert still_unknown is not None and still_unknown.status == STATUS_UNKNOWN

    resolved = await confirm_verified_publication(
        operation.operation_id,
        result_ref="message:11",
        owner_credential="owner-test-secret",
        evidence="visible in channel",
        session_factory=ledger_db,
    )
    assert resolved.status == STATUS_PUBLISHED
    assert resolved.resolved_by == "owner-login"


async def test_resolution_commit_failure_keeps_row_blocking(ledger_db):
    operation = await _begin(ledger_db, "resolve-commit-fail")
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        event_id="evt-resolve-commit-fail",
        session_factory=ledger_db,
    )
    failing = _WrapperFactory(ledger_db, _CommitFailingSession)
    with pytest.raises(OperationResolutionError):
        await resolve_operation(
            operation.operation_id,
            classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
            owner_credential="owner-test-secret",
            evidence="owner verified non publication",
            session_factory=failing,
        )
    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_UNKNOWN
    assert current.resolved_by is None
    assert current.resolution_classification is None
    blocker = await block_scope_if_pending(operation.scope_key, session_factory=ledger_db)
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id
