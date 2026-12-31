"""Manifest integrity tests for M1b Run/Child Publication Operation Ledger APIs.

All tests use the local test PostgreSQL and real SQLAlchemy sessions. No external
service is contacted.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

import psycopg
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.database.models import PublicationOperation
from app.publication_operations import (
    MANIFEST_SCHEMA,
    RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
    RESOLUTION_VERIFIED_NON_PUBLICATION,
    STATUS_FAILED,
    STATUS_IN_FLIGHT,
    STATUS_PUBLISHED,
    STATUS_UNKNOWN,
    InvalidOperationTransitionError,
    ManifestBindingError,
    ManifestValidationError,
    OperationCompletionError,
    OperationConflictError,
    OperationPreSendError,
    OperationResolutionError,
    begin_child_operation,
    begin_run_operation,
    confirm_run_verified_publication,
    confirm_verified_publication,
    finish_operation,
    finish_run_operation,
    mark_run_incomplete_operation,
    resolve_run_operation,
    validate_manifest,
)

_HASH_A = "sha256:" + "a" * 64
_HASH_B = "sha256:" + "b" * 64
_RUN_SCOPE = "telegraph_run:2026-11-14:08"
_CHILD_SCOPE = "telegraph:2026-11-14:08"
_T0 = datetime(2026, 11, 14, 8, 30, tzinfo=UTC)


def _assert_test_database(sync_dsn: str) -> None:
    parsed = urlparse(sync_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError(
            "Refusing to run operation ledger tests against a non-test database"
        )


@pytest.fixture
async def ledger_db(sync_test_dsn, ensure_test_schema):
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


def _reqs(*pairs: tuple[str, str]) -> list[dict[str, str]]:
    return [
        {
            "requirement_id": f"{kind}:{target}",
            "kind": kind,
            "target": target,
        }
        for kind, target in pairs
    ]


async def _start_run(
    factory,
    *,
    run_id: str = "run-1",
    run_scope: str = _RUN_SCOPE,
    child_scope: str = _CHILD_SCOPE,
    requirements: list[dict[str, str]] | None = None,
):
    return await begin_run_operation(
        run_id,
        run_scope,
        child_scope_key=child_scope,
        owner_identity=f"owner:{run_id}",
        requirements=requirements or _reqs(("part_content", "part:ir:01")),
        session_factory=factory,
    )


async def _begin_child(
    factory,
    run_id: str = "run-1",
    *,
    kind: str = "part_content",
    target: str = "part:ir:01",
    expected_hash: str = _HASH_A,
    suffix: str = "1",
    path: str = "p1",
    now: datetime | None = None,
):
    requirement_id = f"{kind}:{target}"
    return await begin_child_operation(
        run_id,
        f"child:{requirement_id}:{suffix}",
        requirement_id=requirement_id,
        kind=kind,
        path=path,
        target=target,
        expected_content_hash=expected_hash,
        session_factory=factory,
        now=now or _T0,
    )


async def _publish_child(factory, operation_id: str, *, result_ref: str | None = None):
    return await finish_operation(
        operation_id,
        outcome=STATUS_PUBLISHED,
        result_ref=result_ref or f"result:{operation_id}",
        session_factory=factory,
    )


async def _fail_child(factory, operation_id: str):
    return await finish_operation(
        operation_id,
        outcome=STATUS_FAILED,
        error_code="confirmed_failure",
        failure_stage="confirmed_non_publication",
        session_factory=factory,
    )


async def _unknown_child(factory, operation_id: str):
    return await finish_operation(
        operation_id,
        outcome=STATUS_UNKNOWN,
        event_id=f"event:{operation_id}",
        error_code="ambiguous",
        failure_stage="ambiguous_outcome",
        session_factory=factory,
    )


async def _insert_child_row(
    factory,
    *,
    run_id: str,
    operation_id: str,
    kind: str = "part_content",
    target: str = "part:ir:01",
    expected_hash: str = _HASH_A,
    status: str = STATUS_PUBLISHED,
    result_ref: str | None = "result:inserted",
    started_at: datetime | None = None,
    scope_key: str = _CHILD_SCOPE,
):
    async with factory() as session:
        session.add(
            PublicationOperation(
                operation_id=operation_id,
                scope_key=scope_key,
                kind=kind,
                path="p-inserted",
                target=target,
                incident_id=run_id,
                gate_epoch=None,
                expected_content_hash=expected_hash,
                status=status,
                started_at=started_at or (_T0 + timedelta(seconds=10)),
                updated_at=started_at or (_T0 + timedelta(seconds=10)),
                result_ref=result_ref,
            )
        )
        await session.commit()


async def _manifest_of(factory, run_id: str) -> dict:
    async with factory() as session:
        run = await session.get(PublicationOperation, run_id)
        import json

        return json.loads(run.result_ref)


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


async def test_finish_rejects_requirement_without_binding(ledger_db):
    await _start_run(ledger_db)

    with pytest.raises(ManifestValidationError, match="binding"):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
        )

    async with ledger_db() as session:
        run = await session.get(PublicationOperation, "run-1")
        assert run.status == STATUS_IN_FLIGHT


async def test_second_binding_attempt_is_rejected_and_original_unchanged(ledger_db):
    await _start_run(ledger_db)
    first = await _begin_child(ledger_db, expected_hash=_HASH_A)
    await _publish_child(ledger_db, first.operation_id)

    with pytest.raises(ManifestBindingError, match="immutable"):
        await _begin_child(ledger_db, expected_hash=_HASH_B, suffix="2")

    manifest = await _manifest_of(ledger_db, "run-1")
    binding = manifest["requirements"][0]["binding"]
    assert binding["expected_content_hash"] == _HASH_A
    assert binding["bound_operation_id"] == first.operation_id

    async with ledger_db() as session:
        children = list(
            (
                await session.execute(
                    select(PublicationOperation).where(
                        PublicationOperation.incident_id == "run-1"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert [child.operation_id for child in children] == [first.operation_id]


async def test_binding_and_child_rollback_together_on_insert_failure(ledger_db):
    await _start_run(ledger_db)
    failing = _WrapperFactory(ledger_db, _FlushFailingSession)

    with pytest.raises(OperationPreSendError):
        await _begin_child(failing)

    manifest = await _manifest_of(ledger_db, "run-1")
    assert manifest["requirements"][0]["binding"] is None
    async with ledger_db() as session:
        rows = (
            await session.execute(
                select(PublicationOperation).where(
                    PublicationOperation.scope_key == _CHILD_SCOPE
                )
            )
        ).scalars().all()
    assert rows == []


async def test_old_run_child_cannot_satisfy_current_run(ledger_db):
    await _start_run(ledger_db, run_id="run-1")
    child = await _begin_child(ledger_db, run_id="run-1")
    await _publish_child(ledger_db, child.operation_id)
    await finish_run_operation(
        "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
    )

    await _start_run(ledger_db, run_id="run-2")

    with pytest.raises(ManifestValidationError):
        await finish_run_operation(
            "run-2", result_ref='{"status":"published"}', session_factory=ledger_db
        )
    manifest = await _manifest_of(ledger_db, "run-2")
    assert manifest["requirements"][0]["binding"] is None


async def test_failed_attempt_then_published_matching_hash_is_accepted(ledger_db):
    await _start_run(ledger_db)
    first = await _begin_child(ledger_db, suffix="1", now=_T0)
    await _fail_child(ledger_db, first.operation_id)
    second = await _begin_child(ledger_db, suffix="2", now=_T0 + timedelta(seconds=1))
    await _publish_child(ledger_db, second.operation_id)

    finished = await finish_run_operation(
        "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
    )
    assert finished.status == STATUS_PUBLISHED


async def test_published_attempt_then_newer_failed_attempt_is_rejected(ledger_db):
    await _start_run(ledger_db)
    first = await _begin_child(ledger_db, suffix="1", now=_T0)
    await _publish_child(ledger_db, first.operation_id)
    second = await _begin_child(ledger_db, suffix="2", now=_T0 + timedelta(seconds=1))
    await _fail_child(ledger_db, second.operation_id)

    with pytest.raises(ManifestValidationError, match="not published"):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
        )


@pytest.mark.parametrize("blocking_state", ["in_flight", "unknown"])
async def test_new_blocking_attempt_blocks_run_completion(ledger_db, blocking_state):
    await _start_run(ledger_db)
    first = await _begin_child(ledger_db, suffix="1", now=_T0)
    await _publish_child(ledger_db, first.operation_id)
    second = await _begin_child(ledger_db, suffix="2", now=_T0 + timedelta(seconds=1))
    if blocking_state == "unknown":
        await _unknown_child(ledger_db, second.operation_id)

    with pytest.raises(OperationResolutionError):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
        )


async def test_latest_published_different_hash_is_rejected(ledger_db):
    await _start_run(ledger_db)
    first = await _begin_child(ledger_db, suffix="1", now=_T0)
    await _publish_child(ledger_db, first.operation_id)
    await _insert_child_row(
        ledger_db,
        run_id="run-1",
        operation_id="child:tampered",
        expected_hash=_HASH_B,
        started_at=_T0 + timedelta(seconds=1),
    )

    with pytest.raises(ManifestValidationError, match="does not match binding"):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
        )


async def test_equal_attempt_timestamps_fail_closed(ledger_db):
    await _start_run(ledger_db)
    first = await _begin_child(ledger_db, suffix="1", now=_T0)
    await _publish_child(ledger_db, first.operation_id)
    await _insert_child_row(
        ledger_db,
        run_id="run-1",
        operation_id="child:same-time",
        expected_hash=_HASH_A,
        started_at=_T0,
    )

    with pytest.raises(ManifestValidationError, match="ambiguous"):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
        )


async def test_child_not_in_manifest_is_rejected(ledger_db):
    await _start_run(ledger_db)
    child = await _begin_child(ledger_db)
    await _publish_child(ledger_db, child.operation_id)
    await _insert_child_row(
        ledger_db,
        run_id="run-1",
        operation_id="child:unexpected",
        kind="part_retire",
        target="part:zz:01",
        started_at=_T0 + timedelta(seconds=1),
    )

    with pytest.raises(ManifestValidationError, match="not represented"):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
        )


async def test_blocking_child_from_another_run_is_rejected(ledger_db):
    await _start_run(ledger_db, run_id="run-1")
    child = await _begin_child(ledger_db, run_id="run-1")
    await _publish_child(ledger_db, child.operation_id)
    await _insert_child_row(
        ledger_db,
        run_id="other-run",
        operation_id="child:other-run",
        expected_hash=_HASH_B,
        status=STATUS_IN_FLIGHT,
        result_ref=None,
        started_at=_T0 + timedelta(seconds=1),
    )

    with pytest.raises(OperationResolutionError, match="child scope is still blocked"):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
        )


async def test_navigation_requirement_needs_binding_and_successful_attempt(ledger_db):
    target = "part:ir:01"
    await _start_run(
        ledger_db,
        requirements=_reqs(("part_content", target), ("part_navigation", target)),
    )
    content = await _begin_child(ledger_db, kind="part_content", target=target)
    await _publish_child(ledger_db, content.operation_id)

    with pytest.raises(ManifestValidationError, match="no binding"):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
        )

    nav = await _begin_child(
        ledger_db,
        kind="part_navigation",
        target=target,
        suffix="1",
        now=_T0 + timedelta(seconds=1),
    )
    await _fail_child(ledger_db, nav.operation_id)
    with pytest.raises(ManifestValidationError, match="not published"):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
        )


async def test_retire_and_index_require_exact_hash_and_success(ledger_db):
    await _start_run(
        ledger_db,
        requirements=_reqs(
            ("part_retire", "part:ir:02"), ("index_content", "index")
        ),
    )
    retire = await _begin_child(
        ledger_db,
        kind="part_retire",
        target="part:ir:02",
        expected_hash=_HASH_A,
        path="stale",
    )
    await _publish_child(ledger_db, retire.operation_id)

    with pytest.raises(ManifestBindingError):
        await _begin_child(
            ledger_db,
            kind="part_retire",
            target="part:ir:02",
            expected_hash=_HASH_B,
            suffix="2",
        )

    index = await _begin_child(
        ledger_db,
        kind="index_content",
        target="index",
        expected_hash=_HASH_B,
        path="",
        suffix="1",
        now=_T0 + timedelta(seconds=1),
    )
    await _publish_child(ledger_db, index.operation_id)
    finished = await finish_run_operation(
        "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
    )
    assert finished.status == STATUS_PUBLISHED


async def test_all_requirements_fulfilled_publishes_run_with_final_result(ledger_db):
    target = "part:ir:01"
    await _start_run(
        ledger_db,
        requirements=_reqs(
            ("part_content", target), ("index_content", "index")
        ),
    )
    part = await _begin_child(ledger_db, kind="part_content", target=target)
    await _publish_child(ledger_db, part.operation_id, result_ref='{"path":"p1"}')
    index = await _begin_child(
        ledger_db,
        kind="index_content",
        target="index",
        expected_hash=_HASH_B,
        path="",
        suffix="1",
        now=_T0 + timedelta(seconds=1),
    )
    await _publish_child(ledger_db, index.operation_id, result_ref='{"path":"idx"}')

    final = '{"status":"published","index_path":"idx"}'
    finished = await finish_run_operation("run-1", result_ref=final, session_factory=ledger_db)
    assert finished.status == STATUS_PUBLISHED
    assert finished.result_ref == final
    assert finished.resolution_classification is None

    async with ledger_db() as session:
        rows = (
            await session.execute(
                select(PublicationOperation).where(
                    PublicationOperation.incident_id == "run-1"
                )
            )
        ).scalars().all()
    assert {row.status for row in rows} == {STATUS_PUBLISHED}


async def test_manual_confirmation_cannot_bypass_incomplete_manifest(ledger_db):
    await _start_run(
        ledger_db,
        requirements=_reqs(
            ("part_content", "part:ir:01"), ("index_content", "index")
        ),
    )
    part = await _begin_child(ledger_db)
    await _publish_child(ledger_db, part.operation_id)
    await mark_run_incomplete_operation(
        "run-1",
        outcome=STATUS_UNKNOWN,
        error_code="ambiguous",
        event_id="evt-1",
        session_factory=ledger_db,
    )

    with pytest.raises(ManifestValidationError):
        await confirm_run_verified_publication(
            "run-1",
            result_ref='{"status":"published"}',
            resolved_by="owner",
            evidence="checked",
            session_factory=ledger_db,
        )
    async with ledger_db() as session:
        run = await session.get(PublicationOperation, "run-1")
        assert run.status == STATUS_UNKNOWN


async def test_unknown_child_must_be_confirmed_then_run_revalidation_succeeds(
    ledger_db,
):
    target = "part:ir:01"
    await _start_run(
        ledger_db,
        requirements=_reqs(("part_content", target), ("part_navigation", target)),
    )
    content = await _begin_child(ledger_db, kind="part_content", target=target)
    await _publish_child(ledger_db, content.operation_id)
    nav = await _begin_child(
        ledger_db,
        kind="part_navigation",
        target=target,
        suffix="1",
        now=_T0 + timedelta(seconds=1),
    )
    await _unknown_child(ledger_db, nav.operation_id)
    await mark_run_incomplete_operation(
        "run-1",
        outcome=STATUS_UNKNOWN,
        error_code="ambiguous",
        event_id="evt-1",
        session_factory=ledger_db,
    )

    with pytest.raises(OperationResolutionError):
        await begin_child_operation(
            "run-1",
            "child:late",
            requirement_id=f"part_navigation:{target}",
            kind="part_navigation",
            path="p1",
            target=target,
            expected_content_hash=_HASH_B,
            session_factory=ledger_db,
        )

    with pytest.raises(OperationResolutionError):
        await confirm_run_verified_publication(
            "run-1",
            result_ref='{"status":"published"}',
            resolved_by="owner",
            evidence="checked",
            session_factory=ledger_db,
        )
    async with ledger_db() as session:
        child = await session.get(PublicationOperation, nav.operation_id)
        assert child.status == STATUS_UNKNOWN

    await confirm_verified_publication(
        nav.operation_id,
        result_ref='{"path":"p1"}',
        resolved_by="owner",
        evidence="live page matches expected content hash",
        session_factory=ledger_db,
    )
    confirmed = await confirm_run_verified_publication(
        "run-1",
        result_ref='{"status":"published"}',
        resolved_by="owner",
        evidence="all requirements revalidated",
        session_factory=ledger_db,
    )
    assert confirmed.status == STATUS_PUBLISHED
    assert confirmed.resolution_classification == "verified_publication"
    assert confirmed.resolved_by == "owner"
    assert confirmed.resolution_evidence == "all requirements revalidated"


async def test_run_resolution_requires_quiescence_and_no_blocking_child(ledger_db):
    await _start_run(ledger_db)
    child = await _begin_child(ledger_db)
    with pytest.raises(OperationResolutionError, match="child scope must be resolved"):
        await resolve_run_operation(
            "run-1",
            classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
            resolved_by="owner",
            evidence="no page exists",
            quiescence_evidence="worker process stopped, no request in flight",
            session_factory=ledger_db,
        )
    await _fail_child(ledger_db, child.operation_id)

    resolved = await resolve_run_operation(
        "run-1",
        classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
        resolved_by="owner",
        evidence="no page exists",
        quiescence_evidence="worker process stopped, no request in flight",
        session_factory=ledger_db,
    )
    assert resolved.status == STATUS_FAILED
    assert "quiescence:" in resolved.resolution_evidence

    with pytest.raises(ValueError, match="quiescence_evidence"):
        await resolve_run_operation(
            "run-1",
            classification=RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
            resolved_by="owner",
            evidence="e",
            quiescence_evidence="   ",
            session_factory=ledger_db,
        )


async def test_old_worker_cannot_resume_after_run_resolution(ledger_db):
    await _start_run(ledger_db)
    resolved = await resolve_run_operation(
        "run-1",
        classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
        resolved_by="owner",
        evidence="verified no page",
        quiescence_evidence="process stopped, socket closed",
        session_factory=ledger_db,
    )
    assert resolved.status == STATUS_FAILED

    with pytest.raises(OperationResolutionError):
        await _begin_child(ledger_db, suffix="late")
    with pytest.raises(InvalidOperationTransitionError):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
        )
    with pytest.raises(OperationResolutionError, match="only a blocking run"):
        await resolve_run_operation(
            "run-1",
            classification=RESOLUTION_VERIFIED_NON_PUBLICATION,
            resolved_by="owner",
            evidence="again",
            quiescence_evidence="process stopped",
            session_factory=ledger_db,
        )


async def test_commit_failure_leaves_run_blocking_then_retry_succeeds(ledger_db):
    await _start_run(ledger_db)
    child = await _begin_child(ledger_db)
    await _publish_child(ledger_db, child.operation_id)
    failing = _WrapperFactory(ledger_db, _CommitFailingSession)
    with pytest.raises(OperationCompletionError):
        await finish_run_operation(
            "run-1", result_ref='{"status":"published"}', session_factory=failing
        )
    async with ledger_db() as session:
        run = await session.get(PublicationOperation, "run-1")
        assert run.status == STATUS_IN_FLIGHT

    finished = await finish_run_operation(
        "run-1", result_ref='{"status":"published"}', session_factory=ledger_db
    )
    assert finished.status == STATUS_PUBLISHED


async def test_different_slots_proceed_independently(ledger_db):
    run8_scope = "telegraph_run:2026-11-14:08"
    child8_scope = "telegraph:2026-11-14:08"
    run20_scope = "telegraph_run:2026-11-14:20"
    child20_scope = "telegraph:2026-11-14:20"
    await _start_run(
        ledger_db, run_id="run-08", run_scope=run8_scope, child_scope=child8_scope
    )
    blocking = await _begin_child(
        ledger_db, run_id="run-08", suffix="blocking"
    )
    assert blocking.status == STATUS_IN_FLIGHT

    await _start_run(
        ledger_db, run_id="run-20", run_scope=run20_scope, child_scope=child20_scope
    )
    child = await begin_child_operation(
        "run-20",
        "child:run-20",
        requirement_id="part_content:part:ir:01",
        kind="part_content",
        path="p1",
        target="part:ir:01",
        expected_content_hash=_HASH_A,
        session_factory=ledger_db,
    )
    await _publish_child(ledger_db, child.operation_id)
    finished = await finish_run_operation(
        "run-20", result_ref='{"status":"published"}', session_factory=ledger_db
    )
    assert finished.status == STATUS_PUBLISHED

    with pytest.raises(OperationResolutionError, match="still blocked"):
        await finish_run_operation(
            "run-08", result_ref='{"status":"published"}', session_factory=ledger_db
        )


async def test_concurrent_children_preserve_run_then_child_lock_order(ledger_db):
    target = "part:ir:01"
    await _start_run(
        ledger_db,
        requirements=_reqs(("part_content", target), ("part_navigation", target)),
    )
    first, second = await asyncio.gather(
        _begin_child(
            ledger_db, kind="part_content", target=target, now=_T0, suffix="a"
        ),
        _begin_child(
            ledger_db,
            kind="part_navigation",
            target=target,
            expected_hash=_HASH_B,
            now=_T0 + timedelta(seconds=1),
            suffix="b",
        ),
        return_exceptions=True,
    )
    # One child claim wins; the in-flight child blocks the shared Child Scope.
    assert isinstance(first, Exception) ^ isinstance(second, Exception)
    blocked = first if isinstance(first, Exception) else second
    assert isinstance(blocked, OperationConflictError)
    manifest = await _manifest_of(ledger_db, "run-1")
    bound = [req["binding"] for req in manifest["requirements"] if req["binding"]]
    assert len(bound) == 1


async def test_concurrent_child_begin_and_run_resolution_serialize(ledger_db):
    await _start_run(ledger_db)
    result_child, result_resolve = await asyncio.gather(
        _begin_child(ledger_db),
        resolve_run_operation(
            "run-1",
            classification=RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
            resolved_by="owner",
            evidence="quiesced",
            quiescence_evidence="worker stopped, no request in flight",
            session_factory=ledger_db,
        ),
        return_exceptions=True,
    )
    assert isinstance(result_child, Exception) ^ isinstance(result_resolve, Exception)
    if isinstance(result_resolve, Exception):
        assert isinstance(result_resolve, OperationResolutionError)
    else:
        assert isinstance(result_child, OperationResolutionError)


def test_manifest_validation_rejects_malformed_or_optional_requirements():
    good = {
        "schema": MANIFEST_SCHEMA,
        "run_id": "run-x",
        "child_scope": _CHILD_SCOPE,
        "requirements": [
            {
                "requirement_id": "part_content:part:ir:01",
                "kind": "part_content",
                "target": "part:ir:01",
                "required": True,
                "binding": None,
            }
        ],
    }
    assert validate_manifest(good)["schema"] == MANIFEST_SCHEMA

    bad_schema = {**good, "schema": "other"}
    with pytest.raises(ManifestValidationError, match="schema"):
        validate_manifest(bad_schema)

    optional = {
        **good,
        "requirements": [{**good["requirements"][0], "required": False}],
    }
    with pytest.raises(ManifestValidationError, match="required=true"):
        validate_manifest(optional)

    duplicate = {
        **good,
        "requirements": [good["requirements"][0], dict(good["requirements"][0])],
    }
    with pytest.raises(ManifestValidationError, match="duplicate"):
        validate_manifest(duplicate)

    bad_hash = {
        **good,
        "requirements": [
            {
                **good["requirements"][0],
                "binding": {
                    "expected_content_hash": "sha256:not-a-hash",
                    "bound_at": _T0.isoformat(),
                    "bound_operation_id": "child-1",
                },
            }
        ],
    }
    with pytest.raises(ManifestValidationError, match="invalid hash"):
        validate_manifest(bad_hash)


async def test_begin_run_rejects_duplicate_requirement_and_does_not_persist(ledger_db):
    with pytest.raises(ManifestValidationError, match="duplicate"):
        await begin_run_operation(
            "run-dup",
            _RUN_SCOPE,
            child_scope_key=_CHILD_SCOPE,
            owner_identity="owner",
            requirements=[
                {"kind": "part_content", "target": "part:ir:01"},
                {"kind": "part_content", "target": "part:ir:01"},
            ],
            session_factory=ledger_db,
        )
    async with ledger_db() as session:
        assert await session.get(PublicationOperation, "run-dup") is None
