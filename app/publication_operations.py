"""Durable Publication Operation Ledger primitives.

The ledger is deliberately small: one row per logical external publication
operation. A row must be committed as ``in_flight`` before a caller may perform the
side effect. A committed pending row blocks its whole ``scope_key`` for every other
worker. There is no automatic cleanup or stale transition: ``in_flight`` and
``unknown`` stay blocking until an explicit owner resolution records the decision.
An unresolved ``unknown`` row may also be closed as ``published`` only by
``confirm_verified_publication`` with an external result reference and owner
evidence.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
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
RESOLUTION_VERIFIED_PUBLICATION = "verified_publication"
NON_PUBLICATION_RESOLUTION_CLASSIFICATIONS = frozenset(
    {
        RESOLUTION_ACKNOWLEDGED_AMBIGUITY,
        RESOLUTION_VERIFIED_NON_PUBLICATION,
        RESOLUTION_DUPLICATE_RISK_ACCEPTED,
    }
)
RESOLUTION_CLASSIFICATIONS = NON_PUBLICATION_RESOLUTION_CLASSIFICATIONS | {
    RESOLUTION_VERIFIED_PUBLICATION
}

CONFIRMED_NON_PUBLICATION_FAILURE_STAGES = frozenset(
    {"confirmed_non_publication", "confirmed_api_rejection"}
)
AMBIGUOUS_OUTCOME_FAILURE_STAGE = "ambiguous_outcome"
DEFAULT_STALE_IN_FLIGHT_SECONDS = 15 * 60
EXPECTED_CONTENT_HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

RUN_MARKER_KIND = "telegraph_slot_run"
MANIFEST_SCHEMA = "m1b.run_manifest.v1"
REQUIREMENT_KINDS = frozenset(
    {"part_content", "part_navigation", "part_retire", "index_content"}
)


def _validated_expected_content_hash(value: Any) -> str | None:
    """Validate the expected page content hash stored with the in_flight marker.

    ``None`` is allowed for operations that have no page content (or for legacy
    rows). Any real value must be the canonical content hash format used by
    ``PreparedContent.content_hash``. The hash is immutable evidence: no completion
    or resolution transition may change it.
    """
    if value is None:
        return None
    if not isinstance(value, str) or not EXPECTED_CONTENT_HASH_RE.fullmatch(value):
        raise ValueError(
            "expected_content_hash must be None or match sha256:<64 lowercase hex>"
        )
    return value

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


class ManifestError(OperationLedgerError):
    """The run manifest is missing, malformed, or cannot satisfy the contract."""


class ManifestValidationError(ManifestError):
    """The manifest or its child attempts do not satisfy the completion contract."""


class ManifestBindingError(ManifestError):
    """A requirement binding is immutable and cannot be changed."""


def _serialize_manifest(manifest: dict[str, Any]) -> str:
    return json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))


def _require_non_empty(field_name: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


def _factory(session_factory: Any) -> Any:
    return session_factory if session_factory is not None else SessionLocal


def validate_manifest(
    raw: Any,
    *,
    expected_run_id: str | None = None,
    expected_child_scope: str | None = None,
) -> dict[str, Any]:
    """Validate a run manifest and return a normalized copy.

    The manifest is the contract between the Run Marker and its child operations.
    Every required requirement must be listed before the first external write. A
    requirement has one immutable binding, and ``(kind, target)`` and
    ``requirement_id`` are both unique.
    """
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise ManifestValidationError(f"run manifest is not valid JSON: {exc}") from exc
    else:
        data = raw
    if not isinstance(data, dict):
        raise ManifestValidationError("run manifest must be a JSON object")
    if data.get("schema") != MANIFEST_SCHEMA:
        raise ManifestValidationError(
            f"run manifest schema must be {MANIFEST_SCHEMA!r}"
        )
    run_id = data.get("run_id")
    if not isinstance(run_id, str) or not run_id.strip():
        raise ManifestValidationError("run manifest run_id must be a non-empty string")
    if expected_run_id is not None and run_id != expected_run_id:
        raise ManifestValidationError(
            f"run manifest run_id {run_id!r} does not match {expected_run_id!r}"
        )
    child_scope = data.get("child_scope")
    if not isinstance(child_scope, str) or not child_scope.strip():
        raise ManifestValidationError("run manifest child_scope must be a non-empty string")
    if expected_child_scope is not None and child_scope != expected_child_scope:
        raise ManifestValidationError(
            f"run manifest child_scope {child_scope!r} does not match "
            f"{expected_child_scope!r}"
        )
    requirements = data.get("requirements")
    if not isinstance(requirements, list) or not requirements:
        raise ManifestValidationError("run manifest requirements must be a non-empty list")

    seen_ids: set[str] = set()
    seen_pairs: set[tuple[str, str]] = set()
    normalized: list[dict[str, Any]] = []
    for index, req in enumerate(requirements):
        if not isinstance(req, dict):
            raise ManifestValidationError(f"requirement {index} must be an object")
        requirement_id = req.get("requirement_id")
        if not isinstance(requirement_id, str) or not requirement_id.strip():
            raise ManifestValidationError(
                f"requirement {index} requirement_id must be a non-empty string"
            )
        kind = req.get("kind")
        if kind not in REQUIREMENT_KINDS:
            raise ManifestValidationError(
                f"requirement {requirement_id!r} has unsupported kind {kind!r}"
            )
        target = req.get("target")
        if not isinstance(target, str) or not target.strip():
            raise ManifestValidationError(
                f"requirement {requirement_id!r} target must be a non-empty string"
            )
        if req.get("required") is not True:
            raise ManifestValidationError(
                f"requirement {requirement_id!r} must set required=true"
            )
        if requirement_id in seen_ids:
            raise ManifestValidationError(
                f"duplicate requirement_id {requirement_id!r} in run manifest"
            )
        pair = (kind, target)
        if pair in seen_pairs:
            raise ManifestValidationError(
                f"duplicate requirement kind/target {pair!r} in run manifest"
            )
        seen_ids.add(requirement_id)
        seen_pairs.add(pair)

        binding = req.get("binding")
        if binding is not None:
            if not isinstance(binding, dict):
                raise ManifestValidationError(
                    f"requirement {requirement_id!r} binding must be an object or null"
                )
            try:
                binding_hash = _validated_expected_content_hash(
                    binding.get("expected_content_hash")
                )
            except ValueError as exc:
                raise ManifestValidationError(
                    f"requirement {requirement_id!r} binding has an invalid hash"
                ) from exc
            if binding_hash is None:
                raise ManifestValidationError(
                    f"requirement {requirement_id!r} binding requires expected_content_hash"
                )
            bound_at = binding.get("bound_at")
            bound_operation_id = binding.get("bound_operation_id")
            if not isinstance(bound_at, str) or not bound_at.strip():
                raise ManifestValidationError(
                    f"requirement {requirement_id!r} binding requires bound_at"
                )
            if not isinstance(bound_operation_id, str) or not bound_operation_id.strip():
                raise ManifestValidationError(
                    f"requirement {requirement_id!r} binding requires bound_operation_id"
                )
            binding = {
                "expected_content_hash": binding_hash,
                "bound_at": bound_at,
                "bound_operation_id": bound_operation_id,
            }
        normalized.append(
            {
                "requirement_id": requirement_id,
                "kind": kind,
                "target": target,
                "required": True,
                "binding": binding,
            }
        )

    return {
        "schema": MANIFEST_SCHEMA,
        "run_id": run_id,
        "child_scope": child_scope,
        "requirements": normalized,
    }


def build_manifest(
    run_id: str,
    child_scope: str,
    requirements: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build a fresh manifest with every requirement unbound."""
    entries: list[dict[str, Any]] = []
    for req in requirements:
        if not isinstance(req, dict):
            raise ManifestValidationError("manifest requirement must be an object")
        kind = req.get("kind")
        target = req.get("target")
        requirement_id = req.get("requirement_id") or f"{kind}:{target}"
        entries.append(
            {
                "requirement_id": requirement_id,
                "kind": kind,
                "target": target,
                "required": True,
                "binding": None,
            }
        )
    return validate_manifest(
        {
            "schema": MANIFEST_SCHEMA,
            "run_id": run_id,
            "child_scope": child_scope,
            "requirements": entries,
        }
    )


async def begin_run_operation(
    run_operation_id: str,
    run_scope_key: str,
    *,
    child_scope_key: str,
    owner_identity: str,
    requirements: list[dict[str, Any]],
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Commit a Run Marker with its complete, unbound manifest before any write."""
    _require_non_empty("run_operation_id", run_operation_id)
    _require_non_empty("run_scope_key", run_scope_key)
    _require_non_empty("child_scope_key", child_scope_key)
    _require_non_empty("owner_identity", owner_identity)
    manifest = build_manifest(run_operation_id, child_scope_key, requirements)

    factory = _factory(session_factory)
    # DB-generated timestamp when no explicit value is supplied (contract: Attempt
    # ordering uses DB-generated started_at). An explicit value is still honoured so
    # tests can force equal timestamps.
    moment = now or datetime.now(UTC)
    try:
        async with factory() as session:
            try:
                await _lock_scope(session, run_scope_key)
                existing = await session.get(PublicationOperation, run_operation_id)
                if existing is not None:
                    raise OperationConflictError(
                        f"operation_id {run_operation_id!r} already exists "
                        f"with status {existing.status!r}; reuse is rejected"
                    )
                blocker = await _blocking_operation(session, run_scope_key)
                if blocker is not None:
                    raise ScopeBlockedError(run_scope_key, blocker)

                run = PublicationOperation(
                    operation_id=run_operation_id,
                    scope_key=run_scope_key,
                    kind=RUN_MARKER_KIND,
                    path=run_scope_key,
                    target=child_scope_key,
                    incident_id=owner_identity,
                    gate_epoch=None,
                    expected_content_hash=None,
                    status=STATUS_IN_FLIGHT,
                    started_at=(moment if now is not None else func.now()),
                    updated_at=moment,
                    result_ref=_serialize_manifest(manifest),
                )
                session.add(run)
                await session.flush()
                await session.commit()
                await session.refresh(run)
                return run
            except IntegrityError as exc:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationConflictError(
                    f"operation_id {run_operation_id!r} conflicts with an existing row"
                ) from exc
            except OperationLedgerError:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise
            except Exception as exc:  # noqa: BLE001 - fail closed before any write
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationPreSendError(
                    f"could not commit run marker for {run_operation_id!r}: {exc}"
                ) from exc
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001 - connection failure before the marker
        raise OperationPreSendError(
            f"could not open ledger transaction for {run_operation_id!r}: {exc}"
        ) from exc


async def begin_child_operation(
    run_operation_id: str,
    operation_id: str,
    *,
    requirement_id: str,
    kind: str,
    path: str,
    target: str,
    expected_content_hash: str,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Bind one manifest requirement and commit its child ``in_flight`` marker.

    The Run Scope is locked before the Child Scope. The Run Marker is re-read under
    its lock, so an old worker cannot attach a child after the run was resolved or
    completed. Binding and child insertion commit or roll back together.
    """
    _require_non_empty("run_operation_id", run_operation_id)
    _require_non_empty("operation_id", operation_id)
    _require_non_empty("requirement_id", requirement_id)
    if kind not in REQUIREMENT_KINDS:
        raise ManifestValidationError(f"unsupported requirement kind {kind!r}")
    if not isinstance(path, str):
        raise ValueError("path must be a string (empty for an unknown create path)")
    _require_non_empty("target", target)
    try:
        validated_hash = _validated_expected_content_hash(expected_content_hash)
    except ValueError:
        raise
    if validated_hash is None:
        raise ValueError("begin_child_operation requires a non-None expected_content_hash")

    factory = _factory(session_factory)
    moment = now or datetime.now(UTC)
    try:
        async with factory() as session:
            try:
                initial = await session.get(PublicationOperation, run_operation_id)
                if initial is None:
                    raise OperationNotFoundError(
                        f"publication run {run_operation_id!r} was not found"
                    )
                if initial.kind != RUN_MARKER_KIND:
                    raise ManifestValidationError(
                        f"operation {run_operation_id!r} is not a run marker"
                    )
                initial_manifest = validate_manifest(
                    initial.result_ref, expected_run_id=run_operation_id
                )
                run_scope = initial.scope_key
                child_scope = initial_manifest["child_scope"]

                await _lock_scope(session, run_scope)
                await _lock_scope(session, child_scope)

                run = await session.scalar(
                    select(PublicationOperation)
                    .where(PublicationOperation.operation_id == run_operation_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if run is None:
                    raise OperationNotFoundError(
                        f"publication run {run_operation_id!r} was not found"
                    )
                if run.kind != RUN_MARKER_KIND:
                    raise ManifestValidationError(
                        f"operation {run_operation_id!r} is not a run marker"
                    )
                if run.expected_content_hash is not None:
                    raise ManifestValidationError(
                        "run marker expected_content_hash must be None"
                    )
                if run.status != STATUS_IN_FLIGHT:
                    raise OperationResolutionError(
                        f"run {run_operation_id!r} is {run.status!r}; "
                        "only an active run accepts child operations"
                    )
                manifest = validate_manifest(
                    run.result_ref,
                    expected_run_id=run_operation_id,
                    expected_child_scope=child_scope,
                )
                requirement = next(
                    (
                        req
                        for req in manifest["requirements"]
                        if req["requirement_id"] == requirement_id
                    ),
                    None,
                )
                if requirement is None:
                    raise ManifestValidationError(
                        f"requirement {requirement_id!r} is not in run "
                        f"{run_operation_id!r} manifest"
                    )
                if requirement["kind"] != kind or requirement["target"] != target:
                    raise ManifestValidationError(
                        f"requirement {requirement_id!r} does not match "
                        f"kind={kind!r} target={target!r}"
                    )

                existing = await session.get(PublicationOperation, operation_id)
                if existing is not None:
                    raise OperationConflictError(
                        f"operation_id {operation_id!r} already exists "
                        f"with status {existing.status!r}; reuse is rejected"
                    )
                blocker = await _blocking_operation(session, child_scope)
                if blocker is not None:
                    raise ScopeBlockedError(child_scope, blocker)

                binding = requirement.get("binding")
                if binding is None:
                    requirement["binding"] = {
                        "expected_content_hash": validated_hash,
                        "bound_at": moment.isoformat(),
                        "bound_operation_id": operation_id,
                    }
                elif binding["expected_content_hash"] != validated_hash:
                    raise ManifestBindingError(
                        f"requirement {requirement_id!r} is already bound to "
                        f"{binding['expected_content_hash']}; binding is immutable"
                    )

                run.result_ref = _serialize_manifest(manifest)
                run.updated_at = moment
                child = PublicationOperation(
                    operation_id=operation_id,
                    scope_key=child_scope,
                    kind=kind,
                    path=path,
                    target=target,
                    incident_id=run_operation_id,
                    gate_epoch=None,
                    expected_content_hash=validated_hash,
                    status=STATUS_IN_FLIGHT,
                    started_at=(moment if now is not None else func.now()),
                    updated_at=moment,
                )
                session.add(child)
                await session.flush()
                await session.commit()
                await session.refresh(child)
                return child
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
            except Exception as exc:  # noqa: BLE001 - fail closed before any write
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationPreSendError(
                    f"could not commit child marker for {operation_id!r}: {exc}"
                ) from exc
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001 - connection failure before the marker
        raise OperationPreSendError(
            f"could not open ledger transaction for {operation_id!r}: {exc}"
        ) from exc


async def _validate_run_completion(
    session: AsyncSession,
    run: PublicationOperation,
    manifest: dict[str, Any],
) -> None:
    """Validate every requirement against the latest attempt in the Child Scope."""
    child_scope = manifest["child_scope"]
    rows = list(
        (
            await session.execute(
                select(PublicationOperation).where(
                    PublicationOperation.scope_key == child_scope
                )
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        if row.status in BLOCKING_STATUSES:
            raise OperationResolutionError(
                f"child operation {row.operation_id!r} is {row.status!r}; "
                "the child scope is still blocked"
            )

    requirements_by_pair = {
        (req["kind"], req["target"]): req for req in manifest["requirements"]
    }
    run_children = [row for row in rows if row.incident_id == run.operation_id]
    for row in run_children:
        pair = (row.kind, row.target)
        if pair not in requirements_by_pair:
            raise ManifestValidationError(
                f"child operation {row.operation_id!r} kind/target {pair!r} "
                "is not represented in the run manifest"
            )

    attempts_by_pair: dict[tuple[str, str], list[PublicationOperation]] = {}
    for row in run_children:
        attempts_by_pair.setdefault((row.kind, row.target), []).append(row)

    for requirement in manifest["requirements"]:
        requirement_id = requirement["requirement_id"]
        pair = (requirement["kind"], requirement["target"])
        binding = requirement.get("binding")
        if binding is None:
            raise ManifestValidationError(
                f"requirement {requirement_id!r} has no binding"
            )
        expected_hash = binding["expected_content_hash"]
        attempts = attempts_by_pair.get(pair, [])
        if not attempts:
            raise ManifestValidationError(
                f"requirement {requirement_id!r} has no child attempt for this run"
            )
        bound_operation = next(
            (
                attempt
                for attempt in attempts
                if attempt.operation_id == binding["bound_operation_id"]
            ),
            None,
        )
        if bound_operation is None:
            raise ManifestValidationError(
                f"requirement {requirement_id!r} bound_operation_id "
                f"{binding['bound_operation_id']!r} is not a child attempt of this run"
            )
        if bound_operation.expected_content_hash != expected_hash:
            raise ManifestValidationError(
                f"requirement {requirement_id!r} bound child hash does not match binding"
            )

        started_times = [attempt.started_at for attempt in attempts]
        if any(started_at is None for started_at in started_times):
            raise ManifestValidationError(
                f"requirement {requirement_id!r} has an attempt without started_at"
            )
        if len(set(started_times)) != len(started_times):
            raise ManifestValidationError(
                f"requirement {requirement_id!r} has equal attempt timestamps; "
                "attempt order is ambiguous"
            )
        latest = max(attempts, key=lambda attempt: attempt.started_at)
        if latest.status != STATUS_PUBLISHED:
            raise ManifestValidationError(
                f"requirement {requirement_id!r} latest attempt "
                f"{latest.operation_id!r} is {latest.status!r}, not published"
            )
        if not isinstance(latest.result_ref, str) or not latest.result_ref.strip():
            raise ManifestValidationError(
                f"requirement {requirement_id!r} latest attempt has no result_ref"
            )
        if latest.expected_content_hash != expected_hash:
            raise ManifestValidationError(
                f"requirement {requirement_id!r} latest attempt hash "
                f"{latest.expected_content_hash!r} does not match binding {expected_hash!r}"
            )


async def finish_run_operation(
    run_operation_id: str,
    *,
    result_ref: str,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Publish a Run Marker only when every manifest requirement is proven."""
    _require_non_empty("run_operation_id", run_operation_id)
    _require_non_empty("result_ref", result_ref)

    factory = _factory(session_factory)
    moment = now or datetime.now(UTC)
    try:
        async with factory() as session:
            try:
                initial = await session.get(PublicationOperation, run_operation_id)
                if initial is None:
                    raise OperationNotFoundError(
                        f"publication run {run_operation_id!r} was not found"
                    )
                if initial.kind != RUN_MARKER_KIND:
                    raise ManifestValidationError(
                        f"operation {run_operation_id!r} is not a run marker"
                    )
                initial_manifest = validate_manifest(
                    initial.result_ref, expected_run_id=run_operation_id
                )
                run_scope = initial.scope_key
                child_scope = initial_manifest["child_scope"]

                await _lock_scope(session, run_scope)
                await _lock_scope(session, child_scope)

                run = await session.scalar(
                    select(PublicationOperation)
                    .where(PublicationOperation.operation_id == run_operation_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if run is None:
                    raise OperationNotFoundError(
                        f"publication run {run_operation_id!r} was not found"
                    )
                if run.kind != RUN_MARKER_KIND:
                    raise ManifestValidationError(
                        f"operation {run_operation_id!r} is not a run marker"
                    )
                if run.expected_content_hash is not None:
                    raise ManifestValidationError(
                        "run marker expected_content_hash must be None"
                    )
                if run.status != STATUS_IN_FLIGHT:
                    raise InvalidOperationTransitionError(
                        f"run {run_operation_id!r} is {run.status!r}, not 'in_flight'; "
                        "completion cannot overwrite it"
                    )
                manifest = validate_manifest(
                    run.result_ref,
                    expected_run_id=run_operation_id,
                    expected_child_scope=child_scope,
                )
                await _validate_run_completion(session, run, manifest)

                run.status = STATUS_PUBLISHED
                run.result_ref = result_ref
                run.error_code = None
                run.failure_stage = None
                run.updated_at = moment
                await session.commit()
                return run
            except OperationLedgerError:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise
            except Exception as exc:  # noqa: BLE001 - keep the run marker blocking
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationCompletionError(
                    f"could not write run completion for {run_operation_id!r}; "
                    f"the committed run marker remains blocking: {exc}"
                ) from exc
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001 - connection failure while completing
        raise OperationCompletionError(
            f"could not open ledger transaction for {run_operation_id!r}: {exc}; "
            "the committed run marker remains blocking"
        ) from exc


async def mark_run_incomplete_operation(
    run_operation_id: str,
    *,
    outcome: str,
    error_code: str,
    failure_stage: str | None = None,
    event_id: str | None = None,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Close an active Run Marker without publishing it and keep its Manifest.

    ``failed`` is accepted only when the Child Scope has no blocking child.
    ``unknown`` is used when a child outcome is ambiguous and keeps the run
    blocking for manual resolution. The Manifest stays in ``result_ref`` so a
    later ``confirm_run_verified_publication`` can revalidate every requirement.
    """
    _require_non_empty("run_operation_id", run_operation_id)
    if outcome not in (STATUS_FAILED, STATUS_UNKNOWN):
        raise ValueError("outcome must be 'failed' or 'unknown'")
    _require_non_empty("error_code", error_code)
    if outcome == STATUS_FAILED:
        _require_non_empty("failure_stage", failure_stage)
        if failure_stage not in CONFIRMED_NON_PUBLICATION_FAILURE_STAGES:
            raise ValueError(
                "failed requires a confirmed non-publication failure_stage"
            )
    else:
        _require_non_empty("event_id", event_id)
        failure_stage = failure_stage or AMBIGUOUS_OUTCOME_FAILURE_STAGE

    factory = _factory(session_factory)
    moment = now or datetime.now(UTC)
    try:
        async with factory() as session:
            try:
                initial = await session.get(PublicationOperation, run_operation_id)
                if initial is None:
                    raise OperationNotFoundError(
                        f"publication run {run_operation_id!r} was not found"
                    )
                if initial.kind != RUN_MARKER_KIND:
                    raise ManifestValidationError(
                        f"operation {run_operation_id!r} is not a run marker"
                    )
                initial_manifest = validate_manifest(
                    initial.result_ref, expected_run_id=run_operation_id
                )
                run_scope = initial.scope_key
                child_scope = initial_manifest["child_scope"]

                await _lock_scope(session, run_scope)
                await _lock_scope(session, child_scope)

                run = await session.scalar(
                    select(PublicationOperation)
                    .where(PublicationOperation.operation_id == run_operation_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if run is None:
                    raise OperationNotFoundError(
                        f"publication run {run_operation_id!r} was not found"
                    )
                if run.kind != RUN_MARKER_KIND:
                    raise ManifestValidationError(
                        f"operation {run_operation_id!r} is not a run marker"
                    )
                if run.status != STATUS_IN_FLIGHT:
                    raise InvalidOperationTransitionError(
                        f"run {run_operation_id!r} is {run.status!r}, not 'in_flight'; "
                        "completion cannot overwrite it"
                    )
                validate_manifest(
                    run.result_ref,
                    expected_run_id=run_operation_id,
                    expected_child_scope=child_scope,
                )
                if outcome == STATUS_FAILED:
                    blocker = await _blocking_operation(session, child_scope)
                    if blocker is not None:
                        raise OperationResolutionError(
                            f"child operation {blocker.operation_id!r} is "
                            f"{blocker.status!r}; the run must be marked unknown"
                        )

                run.status = outcome
                run.error_code = error_code
                run.failure_stage = failure_stage
                run.event_id = event_id
                run.updated_at = moment
                await session.commit()
                return run
            except OperationLedgerError:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise
            except Exception as exc:  # noqa: BLE001 - keep the run marker blocking
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationCompletionError(
                    f"could not mark run {run_operation_id!r} incomplete: {exc}"
                ) from exc
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OperationCompletionError(
            f"could not open ledger transaction for {run_operation_id!r}: {exc}"
        ) from exc


async def resolve_run_operation(
    run_operation_id: str,
    *,
    classification: str,
    resolved_by: str,
    evidence: str,
    quiescence_evidence: str,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Resolve a blocking Run Marker only after an explicit quiescence proof.

    Age or timeout is not accepted as proof. The caller must document that the old
    worker process is stopped and no remote request from it is in flight. A blocking
    child anywhere in the Child Scope forbids resolution.
    """
    _require_non_empty("run_operation_id", run_operation_id)
    if classification == RESOLUTION_VERIFIED_PUBLICATION:
        raise ValueError(
            "classification 'verified_publication' must use "
            "confirm_run_verified_publication"
        )
    if classification not in NON_PUBLICATION_RESOLUTION_CLASSIFICATIONS:
        raise ValueError(
            "classification must be one of "
            + ", ".join(sorted(NON_PUBLICATION_RESOLUTION_CLASSIFICATIONS))
        )
    _require_non_empty("resolved_by", resolved_by)
    _require_non_empty("evidence", evidence)
    _require_non_empty("quiescence_evidence", quiescence_evidence)

    factory = _factory(session_factory)
    moment = now or datetime.now(UTC)
    combined_evidence = f"{evidence}\nquiescence: {quiescence_evidence}"
    try:
        async with factory() as session:
            try:
                initial = await session.get(PublicationOperation, run_operation_id)
                if initial is None:
                    raise OperationNotFoundError(
                        f"publication run {run_operation_id!r} was not found"
                    )
                if initial.kind != RUN_MARKER_KIND:
                    raise ManifestValidationError(
                        f"operation {run_operation_id!r} is not a run marker"
                    )
                initial_manifest = validate_manifest(
                    initial.result_ref, expected_run_id=run_operation_id
                )
                run_scope = initial.scope_key
                child_scope = initial_manifest["child_scope"]

                await _lock_scope(session, run_scope)
                await _lock_scope(session, child_scope)

                run = await session.scalar(
                    select(PublicationOperation)
                    .where(PublicationOperation.operation_id == run_operation_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if run is None:
                    raise OperationNotFoundError(
                        f"publication run {run_operation_id!r} was not found"
                    )
                if run.kind != RUN_MARKER_KIND:
                    raise ManifestValidationError(
                        f"operation {run_operation_id!r} is not a run marker"
                    )
                if run.status not in BLOCKING_STATUSES:
                    raise OperationResolutionError(
                        f"run {run_operation_id!r} is {run.status!r}; only a blocking "
                        "run can be resolved"
                    )
                if run.resolution_classification is not None:
                    raise OperationResolutionError(
                        f"run {run_operation_id!r} already has an owner resolution"
                    )
                blocker = await _blocking_operation(session, child_scope)
                if blocker is not None:
                    raise OperationResolutionError(
                        f"child operation {blocker.operation_id!r} is "
                        f"{blocker.status!r}; the child scope must be resolved first"
                    )
                manifest = validate_manifest(
                    run.result_ref,
                    expected_run_id=run_operation_id,
                    expected_child_scope=child_scope,
                )
                if manifest["child_scope"] != child_scope:
                    raise ManifestValidationError("run manifest child scope mismatch")

                run.resolved_by = resolved_by
                run.resolved_at = moment
                run.resolution_evidence = combined_evidence
                run.resolution_classification = classification
                run.updated_at = moment
                if classification == RESOLUTION_VERIFIED_NON_PUBLICATION:
                    run.status = STATUS_FAILED
                else:
                    run.status = STATUS_UNKNOWN
                await session.commit()
                return run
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
                    f"could not resolve publication run {run_operation_id!r}: {exc}"
                ) from exc
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise OperationResolutionError(
            f"could not open ledger transaction for {run_operation_id!r}: {exc}"
        ) from exc


async def confirm_run_verified_publication(
    run_operation_id: str,
    *,
    result_ref: str,
    resolved_by: str,
    evidence: str,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Close an unresolved ``unknown`` Run as published with the full manifest proof.

    An unknown child is never promoted here. The child must first be confirmed by
    ``confirm_verified_publication``; this call then revalidates every requirement
    against the latest child attempt before closing the Run.
    """
    _require_non_empty("run_operation_id", run_operation_id)
    _require_non_empty("result_ref", result_ref)
    _require_non_empty("resolved_by", resolved_by)
    _require_non_empty("evidence", evidence)

    factory = _factory(session_factory)
    moment = now or datetime.now(UTC)
    try:
        async with factory() as session:
            try:
                initial = await session.get(PublicationOperation, run_operation_id)
                if initial is None:
                    raise OperationNotFoundError(
                        f"publication run {run_operation_id!r} was not found"
                    )
                if initial.kind != RUN_MARKER_KIND:
                    raise ManifestValidationError(
                        f"operation {run_operation_id!r} is not a run marker"
                    )
                initial_manifest = validate_manifest(
                    initial.result_ref, expected_run_id=run_operation_id
                )
                run_scope = initial.scope_key
                child_scope = initial_manifest["child_scope"]

                await _lock_scope(session, run_scope)
                await _lock_scope(session, child_scope)

                run = await session.scalar(
                    select(PublicationOperation)
                    .where(PublicationOperation.operation_id == run_operation_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                if run is None:
                    raise OperationNotFoundError(
                        f"publication run {run_operation_id!r} was not found"
                    )
                if run.kind != RUN_MARKER_KIND:
                    raise ManifestValidationError(
                        f"operation {run_operation_id!r} is not a run marker"
                    )
                if run.status != STATUS_UNKNOWN:
                    raise OperationResolutionError(
                        f"run {run_operation_id!r} is {run.status!r}; only an 'unknown' "
                        "run can be confirmed as verified publication"
                    )
                if run.resolution_classification is not None:
                    raise OperationResolutionError(
                        f"run {run_operation_id!r} already has an owner resolution"
                    )
                manifest = validate_manifest(
                    run.result_ref,
                    expected_run_id=run_operation_id,
                    expected_child_scope=child_scope,
                )
                await _validate_run_completion(session, run, manifest)

                run.status = STATUS_PUBLISHED
                run.result_ref = result_ref
                run.error_code = None
                run.failure_stage = None
                run.resolved_by = resolved_by
                run.resolved_at = moment
                run.resolution_evidence = evidence
                run.resolution_classification = RESOLUTION_VERIFIED_PUBLICATION
                run.updated_at = moment
                await session.commit()
                return run
            except OperationLedgerError:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise
            except Exception as exc:  # noqa: BLE001 - keep the unknown run blocking
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationResolutionError(
                    f"could not confirm verified publication for run "
                    f"{run_operation_id!r}; the unknown run remains blocking: {exc}"
                ) from exc
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001 - connection failure before the write
        raise OperationResolutionError(
            f"could not open ledger transaction for {run_operation_id!r}: {exc}; "
            "the unknown run remains blocking"
        ) from exc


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


async def list_blocking_operations(
    scope_key: str | None = None,
    *,
    limit: int = 100,
    session_factory: Any = None,
) -> list[PublicationOperation]:
    """Return blocking operations (``in_flight`` or ``unknown``), read-only.

    When ``scope_key`` is given, only rows for that scope are returned. The
    ``limit`` is applied in the database query (never in memory). Ordering is
    deterministic: ``scope_key ASC, started_at ASC, operation_id ASC``.

    Database failures raise ``OperationLedgerError`` (fail-closed); an empty
    list is never returned as a false "clear" result on error.
    """
    if limit is None or isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
        raise ValueError("limit must be a positive integer")
    if scope_key is not None:
        _require_non_empty("scope_key", scope_key)
    factory = _factory(session_factory)
    try:
        async with factory() as session:
            stmt = (
                select(PublicationOperation)
                .where(PublicationOperation.status.in_(BLOCKING_STATUSES))
                .order_by(
                    PublicationOperation.scope_key.asc(),
                    PublicationOperation.started_at.asc(),
                    PublicationOperation.operation_id.asc(),
                )
                .limit(limit)
            )
            if scope_key is not None:
                stmt = stmt.where(PublicationOperation.scope_key == scope_key)
            rows = (await session.execute(stmt)).scalars().all()
            await session.commit()
            return list(rows)
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001 - callers must fail closed
        raise OperationLedgerError(
            f"could not list blocking publication operations: {exc}"
        ) from exc


async def list_child_operations(
    run_operation_id: str,
    *,
    session_factory: Any = None,
) -> list[PublicationOperation]:
    """Return all operations owned by a run (``incident_id == run_operation_id``).

    Read-only. Ownership is determined by ``incident_id``, never by
    ``started_at``. Ordering is deterministic:
    ``started_at ASC, operation_id ASC``.
    """
    _require_non_empty("run_operation_id", run_operation_id)
    factory = _factory(session_factory)
    try:
        async with factory() as session:
            stmt = (
                select(PublicationOperation)
                .where(PublicationOperation.incident_id == run_operation_id)
                .order_by(
                    PublicationOperation.started_at.asc(),
                    PublicationOperation.operation_id.asc(),
                )
            )
            rows = (await session.execute(stmt)).scalars().all()
            await session.commit()
            return list(rows)
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001 - callers must fail closed
        raise OperationLedgerError(
            f"could not list child publication operations for "
            f"{run_operation_id!r}: {exc}"
        ) from exc


async def assess_run_completion(
    run_operation_id: str,
    *,
    session_factory: Any = None,
) -> tuple[bool, str, str | None]:
    """Read-only structural assessment of a run's completion.

    Returns ``(ok, category, message)`` where ``category`` is one of:
    ``"ok"``, ``"not_found"``, ``"not_run_marker"``,
    ``"manifest_invalid"``, ``"validation_failed"``.

    Database failures propagate as ``OperationLedgerError`` and are never
    converted into a normal result. No mutation is performed. The underlying
    ``_validate_run_completion`` logic is reused, not duplicated.
    """
    _require_non_empty("run_operation_id", run_operation_id)
    factory = _factory(session_factory)
    try:
        async with factory() as session:
            run = await session.get(PublicationOperation, run_operation_id)
            if run is None:
                await session.commit()
                return (False, "not_found", None)
            if run.kind != RUN_MARKER_KIND:
                await session.commit()
                return (False, "not_run_marker", None)
            try:
                manifest = validate_manifest(
                    run.result_ref, expected_run_id=run_operation_id
                )
            except ManifestValidationError as exc:
                await session.commit()
                return (False, "manifest_invalid", str(exc))
            try:
                await _validate_run_completion(session, run, manifest)
            except OperationLedgerError as exc:
                await session.commit()
                return (False, "validation_failed", str(exc))
            await session.commit()
            return (True, "ok", None)
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001 - callers must fail closed
        raise OperationLedgerError(
            f"could not assess run completion for {run_operation_id!r}: {exc}"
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
    expected_content_hash: str | None = None,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Commit an ``in_flight`` marker and return it only after the commit succeeds.

    Locking, the pending-scope check, duplicate identity check and insert happen in
    one transaction under a PostgreSQL transaction-scoped advisory lock keyed by
    ``scope_key``. The lock is released only when that transaction ends. The caller
    may perform the external side effect only after this function returns.

    ``expected_content_hash`` is recorded in the same INSERT as the marker. It is
    immutable evidence: later completion or resolution calls never change it, so a
    new operation with a different hash cannot hide an ambiguous earlier operation.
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
    expected_content_hash = _validated_expected_content_hash(expected_content_hash)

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
                    expected_content_hash=expected_content_hash,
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
    quiescence_evidence: str | None = None,
    stale_after_seconds: int = DEFAULT_STALE_IN_FLIGHT_SECONDS,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Apply an explicit non-publication owner resolution to a blocking row.

    * ``verified_non_publication`` -> ``failed``; releases the scope for a separately
      authorized new attempt with a new operation_id.  When the row is still
      ``in_flight``, ``quiescence_evidence`` is required: a stale timestamp alone
      is not proof that the worker stopped.
    * ``acknowledged_ambiguity`` and ``duplicate_risk_accepted`` -> status stays
      ``unknown``; the scope remains blocked from automatic republishing.

    ``verified_publication`` is not accepted here; use
    ``confirm_verified_publication`` so a result reference is always recorded.
    """
    _require_non_empty("operation_id", operation_id)
    if classification == RESOLUTION_VERIFIED_PUBLICATION:
        raise ValueError(
            "classification 'verified_publication' must use "
            "confirm_verified_publication"
        )
    if classification not in NON_PUBLICATION_RESOLUTION_CLASSIFICATIONS:
        raise ValueError(
            "classification must be one of "
            + ", ".join(sorted(NON_PUBLICATION_RESOLUTION_CLASSIFICATIONS))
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
                # Releasing a scope from a stale in_flight child requires an explicit
                # quiescence proof, not just age: a slow worker may still be running.
                if (
                    classification == RESOLUTION_VERIFIED_NON_PUBLICATION
                    and operation.status == STATUS_IN_FLIGHT
                ):
                    _require_non_empty("quiescence_evidence", quiescence_evidence)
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

                combined_evidence = (
                    f"{evidence}\nquiescence: {quiescence_evidence}"
                    if quiescence_evidence
                    else evidence
                )
                operation.resolved_by = resolved_by
                operation.resolved_at = moment
                operation.resolution_evidence = combined_evidence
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


async def confirm_verified_publication(
    operation_id: str,
    *,
    result_ref: str,
    resolved_by: str,
    evidence: str,
    session_factory: Any = None,
    now: datetime | None = None,
) -> PublicationOperation:
    """Close an unresolved ``unknown`` operation as ``published`` with evidence.

    Only an ``unknown`` row without a previous owner resolution is eligible. The
    external result reference, owner identity and evidence are required. The scope
    advisory lock and row lock serialize the transition with every other operation
    on the same scope. If the write or commit fails, the row stays ``unknown`` and
    the scope remains blocked.
    """
    _require_non_empty("operation_id", operation_id)
    _require_non_empty("result_ref", result_ref)
    _require_non_empty("resolved_by", resolved_by)
    _require_non_empty("evidence", evidence)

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
                if operation.status != STATUS_UNKNOWN:
                    raise OperationResolutionError(
                        f"operation {operation_id!r} is {operation.status!r}; "
                        "only 'unknown' rows can be closed as verified publication"
                    )
                if operation.resolution_classification is not None:
                    raise OperationResolutionError(
                        f"operation {operation_id!r} already has an owner resolution"
                    )

                operation.status = STATUS_PUBLISHED
                operation.result_ref = result_ref
                operation.error_code = None
                operation.failure_stage = None
                operation.resolved_by = resolved_by
                operation.resolved_at = moment
                operation.resolution_evidence = evidence
                operation.resolution_classification = RESOLUTION_VERIFIED_PUBLICATION
                operation.updated_at = moment

                await session.commit()
                return operation
            except OperationLedgerError:
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise
            except Exception as exc:  # noqa: BLE001 - keep the unknown marker
                try:
                    await session.rollback()
                except Exception:  # noqa: BLE001 - preserve the primary error
                    pass
                raise OperationResolutionError(
                    f"could not confirm verified publication for "
                    f"{operation_id!r}; the unknown row remains blocking: {exc}"
                ) from exc
    except OperationLedgerError:
        raise
    except Exception as exc:  # noqa: BLE001 - connection failure before the write
        raise OperationResolutionError(
            f"could not open ledger transaction for {operation_id!r}: {exc}; "
            "the unknown row remains blocking"
        ) from exc
