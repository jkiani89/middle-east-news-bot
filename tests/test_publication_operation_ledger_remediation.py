"""Standalone follow-up tests for M1a test remediation gaps.

These tests cover two Ledger behaviors and can run on their own:
- ``finish_operation(outcome="published")`` must reject a missing or blank
  ``result_ref`` without changing the row or releasing the scope.
- A failed commit in ``resolve_operation`` must roll back and keep the scope
  blocked.

They use the local test PostgreSQL and real SQLAlchemy sessions. No external
service is contacted.
"""

from __future__ import annotations

from urllib.parse import urlparse

import psycopg
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.database.models import PublicationOperation
from app.publication_operations import (
    RESOLUTION_VERIFIED_NON_PUBLICATION,
    STATUS_IN_FLIGHT,
    STATUS_PUBLISHED,
    STATUS_UNKNOWN,
    OperationResolutionError,
    ScopeBlockedError,
    begin_operation,
    block_scope_if_pending,
    finish_operation,
    get_operation,
    resolve_operation,
)

_VALID_HASH = "sha256:" + "a" * 64


def _assert_test_database(sync_dsn: str) -> None:
    parsed = urlparse(sync_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError(
            "Refusing to run operation ledger tests against a non-test database"
        )


@pytest.fixture
async def ledger_db(sync_test_dsn, ensure_test_schema):
    """Use the migration-created ledger table on the isolated test DB and clean it."""
    _assert_test_database(sync_test_dsn)
    with psycopg.connect(sync_test_dsn, autocommit=True, connect_timeout=3) as conn:
        row = conn.execute(
            "SELECT to_regclass('public.publication_operations')"
        ).fetchone()
    if row is None or row[0] is None:
        pytest.skip(
            "publication_operations table is missing; run alembic upgrade head on newsbot_test"
        )
    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    engine = create_async_engine(dsn, future=True, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        await session.execute(delete(PublicationOperation))
        await session.commit()

    yield factory

    async with factory() as session:
        await session.execute(delete(PublicationOperation))
        await session.commit()
    await engine.dispose()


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


async def _begin_with_hash(
    factory, tag: str, expected_content_hash: str | None, *, suffix: str = "one"
):
    return await begin_operation(
        f"{tag}:{suffix}",
        f"scope:{tag}",
        kind="test",
        path="test:path",
        target="test-target",
        expected_content_hash=expected_content_hash,
        session_factory=factory,
    )


@pytest.mark.parametrize("result_ref", [None, "", "   "])
async def test_finish_published_without_result_ref_is_rejected_without_state_change(
    ledger_db, result_ref
):
    operation = await _begin_with_hash(ledger_db, "published-no-result", _VALID_HASH)
    with pytest.raises(ValueError, match="result_ref"):
        await finish_operation(
            operation.operation_id,
            outcome=STATUS_PUBLISHED,
            result_ref=result_ref,
            session_factory=ledger_db,
        )

    # The rejected call must not write a successful state or release the scope.
    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_IN_FLIGHT
    assert current.result_ref is None
    assert current.error_code is None
    assert current.failure_stage is None
    assert current.expected_content_hash == _VALID_HASH

    blocker = await block_scope_if_pending(
        operation.scope_key, session_factory=ledger_db
    )
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id
    assert blocker.status == STATUS_IN_FLIGHT
    with pytest.raises(ScopeBlockedError):
        await _begin_with_hash(
            ledger_db, "published-no-result", _VALID_HASH, suffix="two"
        )


async def test_resolve_commit_failure_rolls_back_and_keeps_scope_blocked(ledger_db):
    operation = await _begin_with_hash(ledger_db, "resolve-commit-fail", _VALID_HASH)
    await finish_operation(
        operation.operation_id,
        outcome=STATUS_UNKNOWN,
        error_code="network_timeout",
        event_id="evt-resolve-commit-fail",
        session_factory=ledger_db,
    )

    failing = _WrapperFactory(ledger_db, _CommitFailingSession)
    with pytest.raises(OperationResolutionError):
        await resolve_operation(
            operation.operation_id,
            classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
            resolved_by="owner-login",
            evidence="Provider response shows request rejected before delivery",
            session_factory=failing,
        )

    # The failed commit must roll back the resolution fields and keep the row
    # unknown and blocking; a verified_non_publication success would have released it.
    current = await get_operation(operation.operation_id, session_factory=ledger_db)
    assert current is not None
    assert current.status == STATUS_UNKNOWN
    assert current.result_ref is None
    assert current.resolution_classification is None
    assert current.resolved_by is None
    assert current.resolved_at is None
    assert current.resolution_evidence is None
    assert current.expected_content_hash == _VALID_HASH

    blocker = await block_scope_if_pending(
        operation.scope_key, session_factory=ledger_db
    )
    assert blocker is not None
    assert blocker.operation_id == operation.operation_id
    assert blocker.status == STATUS_UNKNOWN
    with pytest.raises(ScopeBlockedError):
        await _begin_with_hash(
            ledger_db, "resolve-commit-fail", _VALID_HASH, suffix="two"
        )
