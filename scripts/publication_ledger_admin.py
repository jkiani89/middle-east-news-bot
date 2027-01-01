"""Read-only diagnostic CLI for the Publication Operation Ledger.

This tool is DIAGNOSIS ONLY. It never mutates the ledger, never calls any
mutation API, and never opens a read-write database connection. Every
subcommand runs against a PostgreSQL connection whose session-level GUC
``default_transaction_read_only`` is set to ``on`` at connect time, so the
server itself rejects any write with SQLSTATE 25006.

Usage (diagnosis only):
    python scripts/publication_ledger_admin.py diagnose operation <id> [--json]
    python scripts/publication_ledger_admin.py diagnose scope <scope_key> [--json]
    python scripts/publication_ledger_admin.py diagnose run <run_id> [--json]
    python scripts/publication_ledger_admin.py diagnose blockers [--scope S] [--limit N] [--json]

Exit codes:
    0  diagnosis produced (including not_found / manifest_invalid)
    1  database / ledger / connection failure (fail-closed)
    2  usage error
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from dotenv import load_dotenv  # noqa: E402

env_file = ROOT_DIR / ".env"
if env_file.is_file():
    load_dotenv(env_file)

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine  # noqa: E402

from app.config import settings  # noqa: E402
from app.database.models import PublicationOperation  # noqa: E402
from app.publication_operations import (  # noqa: E402
    RUN_MARKER_KIND,
    assess_run_completion,
    block_scope_if_pending,
    get_operation,
    list_blocking_operations,
    list_child_operations,
    validate_manifest,
)

NON_ATOMIC_NOTE = "Best-effort, non-atomic diagnostic snapshot"


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__!r} is not JSON serializable")


def _safe_error(exc: BaseException) -> str:
    """Convert an exception into a safe, non-leaking message."""
    name = type(exc).__name__
    # OperationLedgerError messages are constructed from operation_id/status only.
    from app.publication_operations import OperationLedgerError

    if isinstance(exc, OperationLedgerError):
        # Never echo the wrapped exception text: it may carry raw DB error
        # details. Keep only the exception type name for diagnostics.
        return f"ledger error: {name}"
    if isinstance(exc, ValueError):
        return f"invalid input: {exc}"
    return f"unexpected error (details withheld): {name}"


def _serialize_operation(op: PublicationOperation | None) -> dict[str, Any] | None:
    if op is None:
        return None
    return {
        "operation_id": op.operation_id,
        "kind": op.kind,
        "scope_key": op.scope_key,
        "status": op.status,
        "started_at": op.started_at,
        "updated_at": op.updated_at,
        "expected_content_hash": op.expected_content_hash,
        "result_ref": op.result_ref,
        "error_code": op.error_code,
        "event_id": op.event_id,
        "failure_stage": op.failure_stage,
        "incident_id": op.incident_id,
        "resolved_by": op.resolved_by,
        "resolved_at": op.resolved_at,
        "resolution_evidence": op.resolution_evidence,
        "resolution_classification": op.resolution_classification,
    }


def _make_ro_engine():
    base_server_settings = dict(settings.asyncpg_connect_args.get("server_settings", {}))
    base_server_settings["default_transaction_read_only"] = "on"
    ro_connect_args = dict(settings.asyncpg_connect_args)
    ro_connect_args["server_settings"] = base_server_settings
    return create_async_engine(
        settings.database_url_for_asyncpg,
        connect_args=ro_connect_args,
        pool_pre_ping=True,
        pool_size=1,
        max_overflow=0,
        pool_recycle=300,
    )


async def _verify_read_only(session) -> None:
    from sqlalchemy import text

    row = await session.execute(text("SELECT current_setting('default_transaction_read_only')"))
    value = row.scalar()
    if value != "on":
        raise RuntimeError("read-only guard not active")
    await session.execute(text("SELECT 1"))


def _print_human(title: str, payload: dict[str, Any]) -> None:
    print(f"=== {title} ===")
    print(f"note: {NON_ATOMIC_NOTE}")
    for key, value in payload.items():
        if isinstance(value, list):
            print(f"{key}: ({len(value)} items)")
            for item in value:
                if isinstance(item, dict):
                    print("  - " + ", ".join(f"{k}={v}" for k, v in item.items()))
                else:
                    print(f"  - {item}")
        elif isinstance(value, dict):
            print(f"{key}:")
            for k, v in value.items():
                print(f"  {k}: {v}")
        else:
            print(f"{key}: {value}")


async def _diagnose_operation(operation_id: str, as_json: bool) -> int:
    engine = _make_ro_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            await _verify_read_only(session)
            await session.commit()
        op = await get_operation(operation_id, session_factory=factory)
        payload = {
            "operation": _serialize_operation(op),
            "found": op is not None,
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=_json_default))
        else:
            _print_human("diagnose operation", payload)
        return 0
    except Exception as exc:  # noqa: BLE001
        msg = _safe_error(exc)
        if as_json:
            print(json.dumps({"error": msg}, ensure_ascii=False, sort_keys=True))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()


async def _diagnose_scope(scope_key: str, as_json: bool) -> int:
    engine = _make_ro_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            await _verify_read_only(session)
            await session.commit()
        blocker = await block_scope_if_pending(scope_key, session_factory=factory)
        blockers = await list_blocking_operations(scope_key=scope_key, session_factory=factory)
        payload = {
            "scope_key": scope_key,
            "blocking_operation": _serialize_operation(blocker),
            "blockers": [_serialize_operation(b) for b in blockers],
            "count": len(blockers),
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=_json_default))
        else:
            _print_human("diagnose scope", payload)
        return 0
    except Exception as exc:  # noqa: BLE001
        msg = _safe_error(exc)
        if as_json:
            print(json.dumps({"error": msg}, ensure_ascii=False, sort_keys=True))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()


async def _diagnose_run(run_id: str, as_json: bool) -> int:
    engine = _make_ro_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            await _verify_read_only(session)
            await session.commit()

        run_op = await get_operation(run_id, session_factory=factory)

        if run_op is None:
            payload = {
                "run": None,
                "found": False,
                "manifest_status": "not_found",
                "owned_children": [],
                "scope_blockers": [],
                "child_scope": None,
                "child_scope_unavailable": True,
                "blocking_status": None,
                "structural_completion": {"ok": False, "category": "not_found", "message": None},
            }
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=_json_default))
            else:
                _print_human("diagnose run", payload)
            return 0

        if run_op.kind != RUN_MARKER_KIND:
            payload = {
                "run": _serialize_operation(run_op),
                "found": True,
                "manifest_status": "not_run_marker",
                "owned_children": [],
                "scope_blockers": [],
                "child_scope": None,
                "child_scope_unavailable": True,
                "blocking_status": run_op.status in ("in_flight", "unknown"),
                "structural_completion": {"ok": False, "category": "not_run_marker", "message": None},
            }
            if as_json:
                print(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=_json_default))
            else:
                _print_human("diagnose run", payload)
            return 0

        # Owned Children — always read, independent of manifest.
        owned = await list_child_operations(run_id, session_factory=factory)

        # Manifest validation — independent read.
        child_scope = None
        manifest_status = "invalid"
        manifest_error = None
        try:
            manifest = validate_manifest(run_op.result_ref, expected_run_id=run_id)
            child_scope = manifest["child_scope"]
            manifest_status = "valid"
        except Exception as exc:  # noqa: BLE001
            manifest_error = _safe_error(exc)
            manifest_status = "invalid"

        # Scope Blockers — only if child_scope is valid (no tentative extraction).
        scope_blockers: list[PublicationOperation] = []
        child_scope_unavailable = child_scope is None
        if child_scope is not None:
            scope_blockers = await list_blocking_operations(
                scope_key=child_scope, session_factory=factory
            )

        # Structural completion check.
        ok, category, message = await assess_run_completion(run_id, session_factory=factory)

        payload = {
            "run": _serialize_operation(run_op),
            "found": True,
            "manifest_status": manifest_status,
            "manifest_error": manifest_error,
            "child_scope": child_scope,
            "child_scope_unavailable": child_scope_unavailable,
            "owned_children": [_serialize_operation(o) for o in owned],
            "scope_blockers": [_serialize_operation(b) for b in scope_blockers],
            "owned_children_count": len(owned),
            "scope_blockers_count": len(scope_blockers),
            "blocking_status": run_op.status in ("in_flight", "unknown"),
            "structural_completion": {"ok": ok, "category": category, "message": message},
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=_json_default))
        else:
            _print_human("diagnose run", payload)
        return 0
    except Exception as exc:  # noqa: BLE001
        msg = _safe_error(exc)
        if as_json:
            print(json.dumps({"error": msg}, ensure_ascii=False, sort_keys=True))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()


async def _diagnose_blockers(scope: str | None, limit: int, as_json: bool) -> int:
    engine = _make_ro_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            await _verify_read_only(session)
            await session.commit()
        blockers = await list_blocking_operations(
            scope_key=scope, limit=limit, session_factory=factory
        )
        payload = {
            "scope": scope,
            "limit": limit,
            "blockers": [_serialize_operation(b) for b in blockers],
            "count": len(blockers),
        }
        if as_json:
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=_json_default))
        else:
            _print_human("diagnose blockers", payload)
        return 0
    except Exception as exc:  # noqa: BLE001
        msg = _safe_error(exc)
        if as_json:
            print(json.dumps({"error": msg}, ensure_ascii=False, sort_keys=True))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only diagnostic CLI for the Publication Operation Ledger"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    diag = sub.add_parser("diagnose", help="Read-only diagnosis")
    diag_sub = diag.add_subparsers(dest="diag_command", required=True)

    op_p = diag_sub.add_parser("operation", help="Diagnose one operation")
    op_p.add_argument("operation_id")
    op_p.add_argument("--json", action="store_true")

    scope_p = diag_sub.add_parser("scope", help="Diagnose a scope")
    scope_p.add_argument("scope_key")
    scope_p.add_argument("--json", action="store_true")

    run_p = diag_sub.add_parser("run", help="Diagnose a run")
    run_p.add_argument("run_operation_id")
    run_p.add_argument("--json", action="store_true")

    blk_p = diag_sub.add_parser("blockers", help="List blocking operations")
    blk_p.add_argument("--scope", default=None)
    blk_p.add_argument("--limit", type=int, default=100)
    blk_p.add_argument("--json", action="store_true")

    return parser


def main(argv=None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command != "diagnose":
        parser.error("only 'diagnose' is available in v1")
        return 2

    if args.diag_command == "operation":
        return asyncio.run(_diagnose_operation(args.operation_id, args.json))
    if args.diag_command == "scope":
        return asyncio.run(_diagnose_scope(args.scope_key, args.json))
    if args.diag_command == "run":
        return asyncio.run(_diagnose_run(args.run_operation_id, args.json))
    if args.diag_command == "blockers":
        if args.limit <= 0:
            print("ERROR: --limit must be positive", file=sys.stderr)
            return 2
        return asyncio.run(_diagnose_blockers(args.scope, args.limit, args.json))

    parser.error("unknown diagnose subcommand")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
