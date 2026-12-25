"""Small in-memory Ledger double for unit tests that do not need PostgreSQL.

The real PostgreSQL integration tests use ``app.publication_operations`` directly.
This double mirrors the subset of the contract the Telegram core depends on so
existing non-database unit tests can still exercise send behavior.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from app.publication_operations import (
    BLOCKING_STATUSES,
    InvalidOperationTransitionError,
    OperationConflictError,
    OperationNotFoundError,
    ScopeBlockedError,
)


class FakePublicationLedger:
    def __init__(self) -> None:
        self.operations: dict[str, SimpleNamespace] = {}

    async def block_scope_if_pending(self, scope_key: str) -> Any:
        blockers = sorted(
            (
                operation
                for operation in self.operations.values()
                if operation.scope_key == scope_key
                and operation.status in BLOCKING_STATUSES
            ),
            key=lambda operation: (operation.started_at, operation.operation_id),
        )
        return blockers[0] if blockers else None

    async def begin_operation(
        self,
        operation_id: str,
        scope_key: str,
        *,
        kind: str,
        path: str,
        target: str,
        **_kwargs: Any,
    ) -> SimpleNamespace:
        if operation_id in self.operations:
            existing = self.operations[operation_id]
            raise OperationConflictError(
                f"operation_id {operation_id!r} already exists with status "
                f"{existing.status!r}; reuse is rejected"
            )
        blocker = await self.block_scope_if_pending(scope_key)
        if blocker is not None:
            raise ScopeBlockedError(scope_key, blocker)
        operation = SimpleNamespace(
            operation_id=operation_id,
            scope_key=scope_key,
            kind=kind,
            path=path,
            target=target,
            status="in_flight",
            started_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            result_ref=None,
            error_code=None,
            event_id=None,
            failure_stage=None,
            resolved_by=None,
            resolved_at=None,
            resolution_evidence=None,
            resolution_classification=None,
        )
        self.operations[operation_id] = operation
        return operation

    async def finish_operation(
        self,
        operation_id: str,
        *,
        outcome: str,
        result_ref: str | None = None,
        error_code: str | None = None,
        event_id: str | None = None,
        failure_stage: str | None = None,
        **_kwargs: Any,
    ) -> SimpleNamespace:
        operation = self.operations.get(operation_id)
        if operation is None:
            raise OperationNotFoundError(
                f"publication operation {operation_id!r} was not found"
            )
        if operation.status != "in_flight":
            raise InvalidOperationTransitionError(
                f"operation {operation_id!r} is {operation.status!r}, "
                "not 'in_flight'; completion cannot overwrite it"
            )
        operation.status = outcome
        operation.result_ref = result_ref
        operation.error_code = error_code
        operation.event_id = event_id
        operation.failure_stage = failure_stage
        operation.updated_at = datetime.now(UTC)
        return operation

    async def get_operation(self, operation_id: str) -> Any:
        return self.operations.get(operation_id)
