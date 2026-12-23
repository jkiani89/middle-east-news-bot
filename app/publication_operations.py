"""Durable Publication Operation Ledger primitives.

The ledger is deliberately small: one row per logical external publication
operation. A row must be committed as ``in_flight`` before a caller may perform the
side effect. A committed pending row blocks its whole ``scope_key`` for every other
worker. There is no automatic cleanup or stale transition: ``in_flight`` and
``unknown`` stay blocking until an explicit owner resolution records the decision.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.connection import SessionLocal
from app.database.models import PublicationOperation

STATUS_IN_FLIGHT = "in_flight"
STATUS_PUBLISHED = "published"
STATUS_UNKNOWN = "unknown"
STATUS_FAILED = "failed"
OPERATION_STATUSES = frozenset(
    {STATUS_IN_FLIGHT, STATUS_PUBLISHED, STATUS_UNKNOWN, STATUS_FAILED}
)
BLOCKING_STATUSES = (STATUS_IN_FLIGHT, STATUS_UNKNOWN)

RESOLUTION_ACKNOWLEDGED_AMBIGUITY = "acknowledged_ambiguity"
RESOLUTION_VERIFIED_NON_PUBLICATION = "verified_non_publication"
RESOLUTION_DUPLICATE_RISK_ACCEPTED = "duplicate_risk_accepted"
RESOLUTION_CLASSIFICATIONS = frozenset(
    {
        RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
        RESOLUTION_VERIFIED_NON_PUBLICATION,
        RESOLUTION_DUPLICATE_RISK_ACCEPTED,
    }
)

CONFIRMED_NON_PUBLICATION_FAILURE_STAGES = frozenset(
    {"confirmed_non_publication", "confirmed_api_rejection"}
)
AMBIGUOUS_OUTCOME_FAILURE_STAGE = "ambiguous_outcome"
DEFAULT_STALE_IN_FLIGHT_SECONDS = 15 * 60

_SCOPE_LOCK_SQL = text(
    "SELECT pg_advisory_xact_lock(hashtextextended(:scope_key, 0))"
)


class OperationLedgerError(RuntimeError):
    """Base error for the Publication Operation Ledger."""


class OperationPreSendError(OperationLedgerError):
    """No durable marker could be committed; the caller must not publish."""


class OperationConflictError(OperationLedgerError):
    """An operation_id was reused, or another operation blocks the scope."""


class ScopeBlockedError(OperationConflictError):
    """A pending operation already blocks the requested scope."""

    def __init__(self, scope_key: str, blocking_operation: PublicationOperation) -> None:
        self.scope_key = scope_key
        self.blocking_operation_id = blocking_operation.operation_id
        self.blocking_status = blocking_operation.status
        super().__init__(
            f"scope {scope_key!r} is blocked by operation "
            f"{blocking_operation.operation_id!r} ({blocking_operation.status})"
        )


class OperationCompletionError(OperationLedgerError):
    """Writing a completion state failed; the committed marker still stands."""


class OperationNotFoundError(OperationLedgerError):
    """No operation exists for the requested operation_id."""


class OperationResolutionError(OperationLedgerError):
    """An owner resolution request is not valid for the current row."""


class InvalidOperationTransitionError(OperationLedgerError):
    """The requested completion transition is not allowed from the current status."""


def _require_non_empty(field_name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _factory(session_factory: Any) -> Any:
    return session_factory if session_factory is not None else SessionLocal


async def _lock_scope(session: AsyncSession, scope_key: str) -> None:
    """Acquire the transaction-scoped PostgreSQL advisory lock for this scope."""
    await session.execute(_SCOPE_LOCK_SQL, {"scope_key": scope_key})


async def _blocking_operation(
    session: AsyncSession, scope_key: str
) -> PublicationOperation | None:
    stmt = (
        select(PublicationOperation)
        .where(
            PublicationOperation.scope_key == scope_key,
            PublicationOperation.status.in_(BLOCKING_STATUSES),
        )
        .order_by(
            PublicationOperation.started_at.asc(),
            PublicationOperation.operation_id.asc(),
        )
        .limit(1)
    )
    return await session.scalar(stmt)


async def get_operation(
    operation_id: str, *, session_factory: Any = None
) -> PublicationOperation | None:
    """Return one operation row, or ``None`` when it does not exist."""
    _require_non_empty("operation_id", operation_id)
    factory = _factory(session_factory)
    try:
        async with factory() as session:
            return await session.get(PublicationOperation, operation_id)
    except Exception as exc:  # noqa: BLE001 - callers must fail closed
        raise OperationLedgerError(
            f"could not read publication operation {operation_id!r}: {exc}"
        ) from exc


async def block_scope_if_pending(
    scope_key: str, *, session_factory: Any = None
) -> PublicationOperation | None:
    """Return the pending operation blocking the scope, or ``None`` when clear.

    The check takes the same transaction-scoped PostgreSQL advisory lock that
    ``begin_operation`` takes. Database failures raise ``OperationLedgerError``;
    they never return a false "clear" result.
    """
    _require_non_empty("scope_key", scope_key)
    factory = _factory(session_factory)
    try:
        async with factory() as session:
            await _lock_scope(session, scope_key)
            blocker = await _blocking_operation(session, scope_key)
            await session.commit()
            return blocker
    except Exception as exc:  # noqa: BLE001 - callers must fail closed
        raise OperationLedgerError(
            f"could not check publication scope {scope_key!r}: {exc}"
        ) from exc


async def begin_operation(
    operation_id: str,
    scope_key: str,
    *,
    kind: str,
    path: str,
    target: str,
    incident_id: str | None = None,
    gate_epoch: int | None = None,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Commit an ``in_flight`` marker and return it only after the commit succeeds.

    Locking, the pending-scope check, duplicate identity check and insert happen in
    one transaction under a PostgreSQL transaction-scoped advisory lock keyed by
    ``scope_key``. The lock is released only when that transaction ends. The caller
    may perform the external side effect only after this function returns.
    """
    _require_non_empty("operation_id", operation_id)
    _require_non_empty("scope_key", scope_key)
    _require_non_empty("kind", kind)
    _require_non_empty("path", path)
    _require_non_empty("target", target)
    if incident_id is not None:
        _require_non_empty("incident_id", incident_id)
    if gate_epoch is not None and (
        isinstance(gate_epoch, bool) or not isinstance(gate_epoch, int) or gate_epoch < 0
    ):
        raise ValueError("gate_epoch must be a non-negative integer or None")

    factory = _factory(session_factory)
    moment = now or datetime.now(UTC)
    try:
        async with factory() as session:
            try:
                await _lock_scope(session, scope_key)

                existing = await session.get(PublicationOperation, operation_id)
                if existing is not None:
                    raise OperationConflictError(
                        f"operation_id {operation_id!r} already exists "
                        f"with status {existing.status!r}; reuse is rejected"
                    )

                blocker = await _blocking_operation(session, scope_key)
                if blocker is not None:
                    raise ScopeBlockedError(scope_key, blocker)

                operation = PublicationOperation(
                    operation_id=operation_id,
                    scope_key=scope_key,
                    kind=kind,
                    path=path,
                    target=target,
                    incident_id=incident_id,
                    gate_epoch=gate_epoch,
                    status=STATUS_IN_FLIGHT,
                    started_at=moment,
                    updated_at=moment,
                )
                session.add(operation)
                await session.flush()
                await session.commit()
                return operation
            except IntegrityError as exc:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationConflictError(
                    f"operation_id {operation_id!r} conflicts with an existing row"
                ) from exc
            except OperationLedgerError:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise
            except Exception as exc:  # noqa: BLE001 - no permission to publish
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationPreSendError(
                    f"could not commit in_flight marker for {operation_id!r}: {exc}"
                ) from exc
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001 - connection failure before the marker
        raise OperationPreSendError(
            f"could not open ledger transaction for {operation_id!r}: {exc}"
        ) from exc


async def finish_operation(
    operation_id: str,
    *,
    outcome: str,
    result_ref: str | None = None,
    error_code: str | None = None,
    event_id: str | None = None,
    failure_stage: str | None = None,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Write a confirmed completion state for an existing ``in_flight`` row.

    If this write or commit fails, the previously committed ``in_flight`` marker is
    preserved and continues blocking the scope. Ambiguous outcomes must use
    ``unknown``; ``failed`` is accepted only for confirmed non-publication stages.
    """
    _require_non_empty("operation_id", operation_id)
    if outcome not in (STATUS_PUBLISHED, STATUS_FAILED, STATUS_UNKNOWN):
        raise ValueError(
            "outcome must be one of 'published', 'failed', or 'unknown'"
        )

    if outcome == STATUS_PUBLISHED:
        _require_non_empty("result_ref", result_ref)
        if failure_stage is not None:
            raise ValueError("failure_stage is not valid for a published outcome")
    elif outcome == STATUS_FAILED:
        _require_non_empty("error_code", error_code)
        _require_non_empty("failure_stage", failure_stage)
        if failure_stage not in CONFIRMED_NON_PUBLICATION_FAILURE_STAGES:
            raise ValueError(
                "failed requires a confirmed non-publication failure_stage; "
                "ambiguous outcomes must use 'unknown'"
            )
        if result_ref is not None:
            raise ValueError("result_ref is not valid for a failed outcome")
    else:
        _require_non_empty("event_id", event_id)
        if failure_stage in CONFIRMED_NON_PUBLICATION_FAILURE_STAGES:
            raise ValueError(
                "unknown cannot use a confirmed non-publication failure_stage"
            )
        if result_ref is not None:
            raise ValueError("result_ref is not valid for an unknown outcome")
        failure_stage = failure_stage or AMBIGUOUS_OUTCOME_FAILURE_STAGE

    factory = _factory(session_factory)
    moment = now or datetime.now(UTC)
    try:
        async with factory() as session:
            try:
                initial = await session.get(PublicationOperation, operation_id)
                if initial is None:
                    raise OperationNotFoundError(
                        f"publication operation {operation_id!r} was not found"
                    )

                await _lock_scope(session, initial.scope_key)
                operation = await session.scalar(
                    select(PublicationOperation)
                    .where(PublicationOperation.operation_id == operation_id)
                    .with_for_update()
                )
                if operation is None:
                    raise OperationNotFoundError(
                        f"publication operation {operation_id!r} was not found"
                    )
                if operation.status != STATUS_IN_FLIGHT:
                    raise InvalidOperationTransitionError(
                        f"operation {operation_id!r} is {operation.status!r}, "
                        "not 'in_flight'; completion cannot overwrite it"
                    )

                operation.status = outcome
                operation.updated_at = moment
                if outcome == STATUS_PUBLISHED:
                    operation.result_ref = result_ref
                    operation.error_code = None
                    operation.event_id = event_id
                    operation.failure_stage = None
                elif outcome == STATUS_FAILED:
                    operation.result_ref = None
                    operation.error_code = error_code
                    operation.event_id = event_id
                    operation.failure_stage = failure_stage
                else:
                    operation.result_ref = None
                    operation.error_code = error_code
                    operation.event_id = event_id
                    operation.failure_stage = failure_stage

                await session.commit()
                return operation
            except OperationLedgerError:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise
            except Exception as exc:  # noqa: BLE001 - keep the in_flight marker
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationCompletionError(
                    f"could not write completion for {operation_id!r}; "
                    f"the committed in_flight marker remains blocking: {exc}"
                ) from exc
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001 - connection failure while completing
        raise OperationCompletionError(
            f"could not open ledger transaction for {operation_id!r}: {exc}; "
            "the committed in_flight marker remains blocking"
        ) from exc


async def resolve_operation(
    operation_id: str,
    *,
    classification: str,
    resolved_by: str,
    evidence: str,
    stale_after_seconds: int = DEFAULT_STALE_IN_FLIGHT_SECONDS,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Apply an explicit owner resolution to an ``unknown`` or stale ``in_flight`` row.

    * ``verified_non_publication`` -> ``failed``; releases the scope for a separately
      authorized new attempt with a new operation_id.
    * ``acknowledged_ambiguity`` and ``duplicate_risk_accepted`` -> status stays
      ``unknown``; the scope remains blocked from automatic republishing.
    """
    _require_non_empty("operation_id", operation_id)
    if classification not in RESOLUTION_CLASSIFICATIONS:
        raise ValueError(
            "classification must be one of "
            + ", ".join(sorted(RESOLUTION_CLASSIFICATIONS))
        )
    _require_non_empty("resolved_by", resolved_by)
    _require_non_empty("evidence", evidence)
    if (
        isinstance(stale_after_seconds, bool)
        or not isinstance(stale_after_seconds, int)
        or stale_after_seconds < 0
    ):
        raise ValueError("stale_after_seconds must be a non-negative integer")

    factory = _factory(session_factory)
    moment = now or datetime.now(UTC)
    try:
        async with factory() as session:
            try:
                initial = await session.get(PublicationOperation, operation_id)
                if initial is None:
                    raise OperationNotFoundError(
                        f"publication operation {operation_id!r} was not found"
                    )

                await _lock_scope(session, initial.scope_key)
                operation = await session.scalar(
                    select(PublicationOperation)
                    .where(PublicationOperation.operation_id == operation_id)
                    .with_for_update()
                )
                if operation is None:
                    raise OperationNotFoundError(
                        f"publication operation {operation_id!r} was not found"
                    )
                if operation.status not in BLOCKING_STATUSES:
                    raise OperationResolutionError(
                        f"operation {operation_id!r} is {operation.status!r}; "
                        "only 'unknown' or stale 'in_flight' rows can be resolved"
                    )
                if operation.resolution_classification is not None:
                    raise OperationResolutionError(
                        f"operation {operation_id!r} already has an owner resolution"
                    )
                if operation.status == STATUS_IN_FLIGHT:
                    started_at = operation.started_at
                    if started_at is None:
                        raise OperationResolutionError(
                            "in_flight operation has no started_at; staleness cannot be proven"
                        )
                    if started_at.tzinfo is None:
                        started_at = started_at.replace(tzinfo=UTC)
                    cutoff = moment - timedelta(seconds=stale_after_seconds)
                    if started_at > cutoff:
                        raise OperationResolutionError(
                            f"operation {operation_id!r} is still a fresh in_flight claim; "
                            "only a stale in_flight claim may be resolved"
                        )

                operation.resolved_by = resolved_by
                operation.resolved_at = moment
                operation.resolution_evidence = evidence
                operation.resolution_classification = classification
                operation.updated_at = moment
                if classification == RESOLUTION_VERIFIED_NON_PUBLICATION:
                    operation.status = STATUS_FAILED
                else:
                    operation.status = STATUS_UNKNOWN

                await session.commit()
                return operation
            except OperationLedgerError:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise
            except Exception as exc:  # noqa: BLE001
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationResolutionError(
                    f"could not resolve publication operation {operation_id!r}: {exc}"
                ) from exc
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OperationResolutionError(
            f"could not open ledger transaction for {operation_id!r}: {exc}"
        ) from exc
