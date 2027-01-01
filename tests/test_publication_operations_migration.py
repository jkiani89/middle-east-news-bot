"""Migration tests for the publication_operations ledger (M1a).

The Alembic chain is verified statically everywhere. When a local PostgreSQL test
server is reachable, the real migration is upgraded/downgraded on an isolated
``newsbot_test_*`` database. No production or Aiven database is contacted.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import psycopg
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

from app.database.models import PublicationOperation

LEDGER_REVISION = "e3f4a5b6c7d8"
PARENT_REVISION = "a8b9c0d1e2f3"
REPO_ROOT = Path(__file__).resolve().parents[1]
EXPECTED_COLUMNS = {
    "operation_id",
    "scope_key",
    "kind",
    "path",
    "target",
    "incident_id",
    "gate_epoch",
    "expected_content_hash",
    "status",
    "started_at",
    "updated_at",
    "result_ref",
    "error_code",
    "event_id",
    "failure_stage",
    "resolved_by",
    "resolved_at",
    "resolution_evidence",
    "resolution_classification",
}
EXPECTED_CHECK_CONSTRAINTS = {
    "ck_publication_operations_status",
    "ck_publication_operations_resolution_classification",
    "ck_publication_operations_resolution_consistency",
    "ck_publication_operations_expected_content_hash",
}
EXPECTED_INDEXES = {
    "ix_publication_operations_scope_key",
    "ix_publication_operations_scope_status",
}


def test_publication_operations_revision_sits_on_verified_parent() -> None:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    script = ScriptDirectory.from_config(cfg)
    revision = script.get_revision(LEDGER_REVISION)
    assert revision is not None
    assert revision.down_revision == PARENT_REVISION
    assert script.get_heads() == [LEDGER_REVISION]
    # The historical migration (different branch) must not be reused or edited.
    assert "d2e3f4a5b6c7" not in {rev.revision for rev in script.walk_revisions()}


def _run_alembic(database_url: str, *args: str) -> None:
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url
    env["APP_ENV"] = "test"
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"


def _inspect(cursor) -> tuple[set[str], set[str], set[str], str | None]:
    columns = {
        row[0]
        for row in cursor.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'publication_operations'"
        ).fetchall()
    }
    constraints = {
        row[0]
        for row in cursor.execute(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'public.publication_operations'::regclass"
        ).fetchall()
    }
    indexes = {
        row[0]
        for row in cursor.execute(
            "SELECT indexname FROM pg_indexes "
            "WHERE schemaname = 'public' AND tablename = 'publication_operations'"
        ).fetchall()
    }
    version_rows = cursor.execute("SELECT version_num FROM alembic_version").fetchall()
    version = version_rows[0][0] if len(version_rows) == 1 else None
    return columns, constraints, indexes, version


@pytest.fixture
def temporary_migration_database(sync_test_dsn: str):
    parsed = urlparse(sync_test_dsn)
    base_name = parsed.path.lstrip("/")
    if not base_name.startswith("newsbot_test"):
        pytest.fail(f"Refusing to create migration test DB from {base_name!r}")

    name = f"newsbot_test_m1a_{uuid4().hex[:10]}"
    marker = f"/{base_name}?"
    admin_dsn = sync_test_dsn.replace(marker, "/postgres?", 1)
    temp_sync_dsn = sync_test_dsn.replace(marker, f"/{name}?", 1)
    temp_async_dsn = temp_sync_dsn.replace("postgresql://", "postgresql+asyncpg://", 1)

    try:
        with psycopg.connect(admin_dsn, autocommit=True, connect_timeout=3) as conn:
            conn.execute(f'CREATE DATABASE "{name}"')
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")

    try:
        yield temp_sync_dsn, temp_async_dsn, name
    finally:
        try:
            with psycopg.connect(admin_dsn, autocommit=True, connect_timeout=3) as conn:
                conn.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = %s AND pid <> pg_backend_pid()",
                    (name,),
                )
                conn.execute(f'DROP DATABASE IF EXISTS "{name}"')
        except psycopg.Error:
            pass


def test_real_migration_upgrade_checks_schema_and_downgrade(temporary_migration_database) -> None:
    temp_sync_dsn, temp_async_dsn, _name = temporary_migration_database

    _run_alembic(temp_async_dsn, "upgrade", "head")
    with psycopg.connect(temp_sync_dsn, autocommit=True) as conn:
        columns, constraints, indexes, version = _inspect(conn)
        assert version == LEDGER_REVISION
        assert EXPECTED_COLUMNS <= columns
        assert EXPECTED_CHECK_CONSTRAINTS <= constraints
        assert "pk_publication_operations" in constraints
        assert EXPECTED_INDEXES <= indexes
        nullable = conn.execute(
            "SELECT is_nullable FROM information_schema.columns "
            "WHERE table_name = 'publication_operations' "
            "AND column_name = 'expected_content_hash'"
        ).fetchone()
        assert nullable == ("YES",)
        length = conn.execute(
            "SELECT character_maximum_length FROM information_schema.columns "
            "WHERE table_name = 'publication_operations' "
            "AND column_name = 'expected_content_hash'"
        ).fetchone()
        assert length == (80,)

    # Downgrade to the real parent revision, then upgrade again: the migration is
    # forward-only for deployment but must be able to run from its verified parent.
    _run_alembic(temp_async_dsn, "downgrade", PARENT_REVISION)
    with psycopg.connect(temp_sync_dsn, autocommit=True) as conn:
        table = conn.execute(
            "SELECT to_regclass('public.publication_operations')"
        ).fetchone()
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
        assert table == (None,)
        assert version == (PARENT_REVISION,)

    _run_alembic(temp_async_dsn, "upgrade", "head")
    with psycopg.connect(temp_sync_dsn, autocommit=True) as conn:
        columns, constraints, indexes, version = _inspect(conn)
        assert version == LEDGER_REVISION
        assert EXPECTED_COLUMNS <= columns
        assert EXPECTED_CHECK_CONSTRAINTS <= constraints
        assert EXPECTED_INDEXES <= indexes


def test_migration_model_metadata_has_no_drift(temporary_migration_database) -> None:
    """The ORM model must match the migration schema for publication_operations.

    The check is limited to the new table: the repository already carries unrelated
    nullable drift on a few older tables, which is outside this phase.
    """
    temp_sync_dsn, temp_async_dsn, _name = temporary_migration_database
    _run_alembic(temp_async_dsn, "upgrade", "head")

    engine = create_engine(temp_sync_dsn.replace("postgresql://", "postgresql+psycopg://", 1))
    try:
        inspector = inspect(engine)
        db_columns = {col["name"]: col for col in inspector.get_columns("publication_operations")}
        model_columns = PublicationOperation.__table__.columns
        assert set(db_columns) == set(model_columns.keys())
        for name, column in model_columns.items():
            assert db_columns[name]["nullable"] == column.nullable, name
            if getattr(column.type, "length", None) is not None:
                assert db_columns[name]["type"].length == column.type.length, name

        db_checks = {
            row["name"] for row in inspector.get_check_constraints("publication_operations")
        }
        model_checks = {
            constraint.name
            for constraint in PublicationOperation.__table__.constraints
            if type(constraint).__name__ == "CheckConstraint"
        }
        assert db_checks == model_checks
        assert inspector.get_pk_constraint("publication_operations")["name"] == (
            "pk_publication_operations"
        )
        db_indexes = {row["name"] for row in inspector.get_indexes("publication_operations")}
        model_indexes = {
            index.name for index in PublicationOperation.__table__.indexes
        }
        assert db_indexes == model_indexes == EXPECTED_INDEXES
    finally:
        engine.dispose()
