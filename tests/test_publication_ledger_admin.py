"""Focused tests for the B02 diagnostic CLI and read-only helpers.

These tests exercise the read-only helpers and CLI against the local test PostgreSQL
and in-memory fakes. No mutation APIs, no production database.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

import psycopg
import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.database.models import PublicationOperation
from app.publication_operations import (
    STATUS_IN_FLIGHT,
    OperationLedgerError,
    assess_run_completion,
    begin_operation,
    list_blocking_operations,
    list_child_operations,
)


def _assert_test_database(sync_dsn: str) -> None:
    parsed = urlparse(sync_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError("Refusing to run operation ledger tests against a non-test database")


@pytest.fixture
async def ledger_db(sync_test_dsn, ensure_test_schema):
    _assert_test_database(sync_test_dsn)
    with psycopg.connect(sync_test_dsn, autocommit=True, connect_timeout=3) as conn:
        row = conn.execute(
            "SELECT to_regclass('public.publication_operations')"
        ).fetchone()
    if row is None or row[0] is None:
        pytest.skip("publication_operations table is missing")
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


async def _begin(factory, op_id, scope, **kw):
    return await begin_operation(
        op_id,
        scope,
        kind=kw.get("kind", "test"),
        path=kw.get("path", "test:path"),
        target=kw.get("target", "test-target"),
        incident_id=kw.get("incident_id", "inc"),
        gate_epoch=kw.get("gate_epoch", 1),
        session_factory=factory,
    )


async def test_list_blocking_operations_empty(ledger_db):
    factory = ledger_db
    res = await list_blocking_operations(session_factory=factory)
    assert res == []


async def test_list_blocking_operations_finds_inflight(ledger_db):
    factory = ledger_db
    await _begin(factory, "op1", "scopeA")
    rows = await list_blocking_operations(session_factory=factory)
    assert len(rows) == 1
    assert rows[0].operation_id == "op1"
    assert rows[0].scope_key == "scopeA"
    assert rows[0].status == STATUS_IN_FLIGHT


async def test_list_blocking_operations_limit(ledger_db):
    factory = ledger_db
    for i in range(5):
        await _begin(factory, f"op{i}", f"scope{i}")
    rows = await list_blocking_operations(session_factory=factory, limit=2)
    assert len(rows) == 2


async def test_list_child_operations_empty(ledger_db):
    factory = ledger_db
    await _begin(factory, "parent1", "scopeP")
    rows = await list_child_operations("parent1", session_factory=factory)
    assert rows == []


async def test_list_child_operations_returns_children(ledger_db):
    factory = ledger_db
    await _begin(factory, "parent1", "scopeP")
    await _begin(factory, "child1", "scopeC", incident_id="parent1")
    rows = await list_child_operations("parent1", session_factory=factory)
    assert len(rows) == 1
    assert rows[0].operation_id == "child1"


async def test_assess_run_completion_not_found(ledger_db):
    factory = ledger_db
    ok, category, message = await assess_run_completion("runX", session_factory=factory)
    assert ok is False
    assert category == "not_found"


async def test_assess_run_completion_manifest_invalid(ledger_db):
    factory = ledger_db
    await _begin(factory, "run1", "scopeR", kind="telegraph_slot_run")
    ok, category, message = await assess_run_completion("run1", session_factory=factory)
    assert ok is False
    assert category == "manifest_invalid"


async def test_assess_run_completion_db_error_propagates(ledger_db, monkeypatch):
    factory = ledger_db
    await _begin(factory, "run2", "scopeR2", kind="telegraph_slot_run")
    import app.publication_operations as po

    class _BoomSession:
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False
        async def get(self, *a, **k):
            raise RuntimeError("db boom")
        async def commit(self):
            pass

    class _BoomFactory:
        def __call__(self):
            return _BoomSession()

    monkeypatch.setattr(po, "_factory", lambda sf: _BoomFactory())
    with pytest.raises(OperationLedgerError):
        await assess_run_completion("run2", session_factory=factory)


# --- Read-only engine / CLI tests ---

async def test_readonly_engine_rejects_write(sync_test_dsn):
    """Verify default_transaction_read_only=on rejects writes (subprocess, fresh import)."""
    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    code = (
        "import asyncio, os\n"
        f"os.environ['DATABASE_URL'] = {dsn!r}\n"
        "from scripts.publication_ledger_admin import _make_ro_engine\n"
        "from sqlalchemy import text\n"
        "async def main():\n"
        "    e = _make_ro_engine()\n"
        "    async with e.connect() as c:\n"
        "        r = await c.execute(text(\"SHOW default_transaction_read_only\"))\n"
        "        print('RO_FLAG=' + str(r.scalar()))\n"
        "        try:\n"
        "            async with c.begin():\n"
        "                await c.execute(text(\"INSERT INTO publication_operations (operation_id, scope_key, kind, path, target, status, started_at, updated_at) VALUES ('x','s','k','p','t','in_flight', now(), now())\"))\n"
        "            print('WRITE=allowed')\n"
        "        except Exception as ex:\n"
        "            print('WRITE=blocked:' + type(ex).__name__)\n"
        "    await e.dispose()\n"
        "asyncio.run(main())\n"
    )
    env = os.environ.copy()
    env["DATABASE_URL"] = dsn
    p = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, text=True, env=env, cwd=str(Path(__file__).parent.parent),
    )
    assert p.returncode == 0, p.stderr
    assert "RO_FLAG=on" in p.stdout
    assert "WRITE=blocked" in p.stdout



async def test_cli_usage_exit_code():
    env = os.environ.copy()
    env["DATABASE_URL"] = os.environ.get("DATABASE_URL", "postgresql+asyncpg://postgres@/newsbot_test?host=/tmp/pgdata5")
    p = subprocess.run(
        [sys.executable, "scripts/publication_ledger_admin.py"],
        capture_output=True, text=True, env=env, cwd=str(Path(__file__).parent.parent),
    )
    assert p.returncode == 2


async def test_cli_diagnose_operation_json(ledger_db, sync_test_dsn):
    factory = ledger_db
    await _begin(factory, "diagop", "scopes")
    env = os.environ.copy()
    env["DATABASE_URL"] = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    p = subprocess.run(
        [sys.executable, "scripts/publication_ledger_admin.py", "diagnose", "operation", "diagop", "--json"],
        capture_output=True, text=True, env=env, cwd=str(Path(__file__).parent.parent),
    )
    assert p.returncode == 0, p.stderr
    data = json.loads(p.stdout)
    assert data["found"] is True
    assert data["operation"]["operation_id"] == "diagop"


async def test_cli_exit_code_1_on_db_failure():
    """CLI returns exit code 1 when the database is unreachable (fail-closed)."""
    env = os.environ.copy()
    # Point at a port where nothing listens.
    env["DATABASE_URL"] = "postgresql+asyncpg://postgres@127.0.0.1:59999/newsbot_test"
    p = subprocess.run(
        [sys.executable, "scripts/publication_ledger_admin.py", "diagnose", "operation", "x", "--json"],
        capture_output=True, text=True, env=env, cwd=str(Path(__file__).parent.parent),
    )
    assert p.returncode == 1, (p.returncode, p.stdout, p.stderr)
    data = json.loads(p.stdout)
    assert "error" in data
    # Underlying DB error text must not leak.
    assert "details withheld" in data["error"] or "unexpected error" in data["error"] or "ledger error" in data["error"]


async def test_cli_readonly_all_subcommands(sync_test_dsn):
    """All four subcommands run successfully under the read-only connection."""
    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    env = os.environ.copy()
    env["DATABASE_URL"] = dsn
    commands = [
        ["diagnose", "operation", "nonexistent"],
        ["diagnose", "scope", "nonexistent-scope"],
        ["diagnose", "run", "nonexistent-run"],
        ["diagnose", "blockers", "--limit", "5"],
    ]
    for cmd in commands:
        p = subprocess.run(
            [sys.executable, "scripts/publication_ledger_admin.py"] + cmd,
            capture_output=True, text=True, env=env, cwd=str(Path(__file__).parent.parent),
        )
        assert p.returncode == 0, (cmd, p.returncode, p.stderr)
        assert "Best-effort, non-atomic diagnostic snapshot" in p.stdout
