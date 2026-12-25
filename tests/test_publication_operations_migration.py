"""Focused integration tests for the publication_operations reconciliation migration.

These tests require a reachable local PostgreSQL. They create and drop a
disposable database per test and never touch a pre-existing user database.
"""

from __future__ import annotations

import ipaddress
import os
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import urlparse

import psycopg
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
NEW_HEAD = "df1732d3cc85"
OLD_HEAD = "d2e3f4a5b6c7"


def _base_database_url() -> str:
    return os.environ.get(
        "DATABASE_URL",
        "postgresql+asyncpg://newsbot:newsbot_local_pass@127.0.0.1:5432/newsbot_test",
    )


def _host_of(url: str) -> str:
    normalized = url.replace("postgresql+asyncpg://", "postgresql://")
    return (urlparse(normalized).hostname or "").strip().lower()


def _is_loopback_host(host: str) -> bool:
    # Only explicit loopback literals are accepted. Arbitrary DNS names that
    # happen to resolve to 127.0.0.0/8 are deliberately rejected so that a
    # hostname cannot be used to bypass the loopback-only safety check.
    if not host:
        return False
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _target_is_safe() -> bool:
    return _is_loopback_host(_host_of(_base_database_url()))


def _sync_url(database: str) -> str:
    url = _base_database_url().replace("postgresql+asyncpg://", "postgresql://")
    parsed = urlparse(url)
    return url.replace(parsed.path, f"/{database}")


def _async_url(database: str) -> str:
    url = _base_database_url()
    parsed = urlparse(url)
    return url.replace(parsed.path, f"/{database}")


def _pg_available() -> bool:
    if not _target_is_safe():
        return False
    try:
        with psycopg.connect(_sync_url("postgres"), connect_timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _pg_available(), reason="PostgreSQL not reachable or target is not a safe loopback host"
)


@pytest.fixture
def migration_database():
    admin_url = _sync_url("postgres")
    db_name = None
    owns_database = False
    # Retry with a fresh random name until CREATE DATABASE succeeds. A name
    # that already exists is never reused or dropped: ownership is recorded
    # only after a successful CREATE DATABASE.
    for _ in range(10):
        candidate = f"newsbot_recon_{uuid.uuid4().hex[:12]}"
        try:
            with psycopg.connect(admin_url, autocommit=True, connect_timeout=5) as conn:
                conn.execute(f'CREATE DATABASE "{candidate}"')
        except psycopg.errors.DuplicateDatabase:
            continue
        db_name = candidate
        owns_database = True
        break
    if not owns_database or db_name is None:
        pytest.fail("Could not create a unique test database after retries")
    target_url = _sync_url(db_name)
    try:
        yield target_url
    finally:
        if owns_database:
            with psycopg.connect(admin_url, autocommit=True, connect_timeout=5) as conn:
                conn.execute(
                    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                    "WHERE datname = %s AND pid <> pg_backend_pid()",
                    (db_name,),
                )
                conn.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')


def _run_alembic(*args, database_url: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url.replace("postgresql://", "postgresql+asyncpg://")
    env["APP_ENV"] = "test"
    env.setdefault("GEMINI_API_KEY", "test_gemini_key_ci")
    env.setdefault("TELEGRAM_BOT_TOKEN", "123456789:TEST_BOT_TOKEN_CI")
    env.setdefault("TELEGRAM_CHANNEL_ID", "-1009876543210")
    env.setdefault("TELEGRAM_ADMIN_CHAT_ID", "987654321")
    python = sys.executable
    return subprocess.run(
        [python, "-m", "alembic", *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )


def _constraint_defs(database_url: str) -> dict[str, str]:
    with psycopg.connect(database_url, connect_timeout=5) as conn:
        rows = conn.execute(
            """
            SELECT c.conname, pg_get_constraintdef(c.oid)
            FROM pg_constraint c
            JOIN pg_class t ON t.oid = c.conrelid
            JOIN pg_namespace n ON n.oid = t.relnamespace
            WHERE n.nspname = 'public' AND t.relname = 'publication_operations'
            """
        ).fetchall()
    return {name: " ".join(definition.split()) for name, definition in rows}


def _alembic_version(database_url: str) -> str:
    with psycopg.connect(database_url, connect_timeout=5) as conn:
        return conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]


def _run_sql(database_url: str, sql: str) -> None:
    with psycopg.connect(database_url, autocommit=True, connect_timeout=5) as conn:
        conn.execute(sql)


OLD_CLASSIFICATION_SQL = (
    "ALTER TABLE public.publication_operations "
    "ADD CONSTRAINT ck_publication_operations_resolution_classification "
    "CHECK (resolution_classification IS NULL OR resolution_classification IN "
    "('acknowledged_ambiguity', 'verified_non_publication', 'duplicate_risk_accepted'))"
)

OLD_CONSISTENCY_SQL = (
    "ALTER TABLE public.publication_operations "
    "ADD CONSTRAINT ck_publication_operations_resolution_consistency "
    "CHECK (resolution_classification IS NULL OR ("
    "resolved_by IS NOT NULL AND resolved_at IS NOT NULL "
    "AND resolution_evidence IS NOT NULL AND ("
    "(resolution_classification = 'verified_non_publication' AND status = 'failed') OR "
    "(resolution_classification IN ('acknowledged_ambiguity', 'duplicate_risk_accepted') "
    "AND status = 'unknown'))))"
)


def test_fresh_chain_reaches_new_head(migration_database):
    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode == 0, result.stderr
    assert _alembic_version(migration_database) == NEW_HEAD
    defs = _constraint_defs(migration_database)
    assert "verified_publication" in defs["ck_publication_operations_resolution_classification"]
    assert "verified_publication" in defs["ck_publication_operations_resolution_consistency"]


def test_old_definition_is_reconciled(migration_database):
    result = _run_alembic("upgrade", OLD_HEAD, database_url=migration_database)
    assert result.returncode == 0, result.stderr

    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "DROP CONSTRAINT ck_publication_operations_resolution_classification",
    )
    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "DROP CONSTRAINT ck_publication_operations_resolution_consistency",
    )
    _run_sql(migration_database, OLD_CLASSIFICATION_SQL)
    _run_sql(migration_database, OLD_CONSISTENCY_SQL)

    defs_before = _constraint_defs(migration_database)
    assert "verified_publication" not in defs_before[
        "ck_publication_operations_resolution_classification"
    ]

    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode == 0, result.stderr
    assert _alembic_version(migration_database) == NEW_HEAD
    defs_after = _constraint_defs(migration_database)
    assert "verified_publication" in defs_after[
        "ck_publication_operations_resolution_classification"
    ]
    assert "verified_publication" in defs_after[
        "ck_publication_operations_resolution_consistency"
    ]


def test_current_definition_is_noop(migration_database):
    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode == 0, result.stderr
    before = _constraint_defs(migration_database)
    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode == 0, result.stderr
    after = _constraint_defs(migration_database)
    assert before == after


def test_unexpected_classification_fails(migration_database):
    result = _run_alembic("upgrade", OLD_HEAD, database_url=migration_database)
    assert result.returncode == 0, result.stderr

    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "DROP CONSTRAINT ck_publication_operations_resolution_classification",
    )
    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "ADD CONSTRAINT ck_publication_operations_resolution_classification "
        "CHECK (resolution_classification IS NULL OR resolution_classification IN "
        "('acknowledged_ambiguity'))",
    )

    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode != 0


def test_unexpected_consistency_fails(migration_database):
    result = _run_alembic("upgrade", OLD_HEAD, database_url=migration_database)
    assert result.returncode == 0, result.stderr

    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "DROP CONSTRAINT ck_publication_operations_resolution_consistency",
    )
    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "ADD CONSTRAINT ck_publication_operations_resolution_consistency "
        "CHECK (resolution_classification IS NULL OR resolution_classification = "
        "'verified_non_publication')",
    )

    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode != 0


def test_missing_constraint_fails(migration_database):
    result = _run_alembic("upgrade", OLD_HEAD, database_url=migration_database)
    assert result.returncode == 0, result.stderr

    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "DROP CONSTRAINT ck_publication_operations_resolution_classification",
    )

    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode != 0


def test_missing_table_fails(migration_database):
    result = _run_alembic("upgrade", OLD_HEAD, database_url=migration_database)
    assert result.returncode == 0, result.stderr

    _run_sql(migration_database, "DROP TABLE public.publication_operations")

    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode != 0


def test_data_preservation(migration_database):
    result = _run_alembic("upgrade", OLD_HEAD, database_url=migration_database)
    assert result.returncode == 0, result.stderr

    _run_sql(
        migration_database,
        "INSERT INTO public.publication_operations "
        "(operation_id, scope_key, kind, path, target, status, started_at, updated_at) "
        "VALUES ('op-1', 'scope-1', 'test', 'p', 't', 'failed', now(), now())",
    )

    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "DROP CONSTRAINT ck_publication_operations_resolution_classification",
    )
    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "DROP CONSTRAINT ck_publication_operations_resolution_consistency",
    )
    _run_sql(migration_database, OLD_CLASSIFICATION_SQL)
    _run_sql(migration_database, OLD_CONSISTENCY_SQL)

    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode == 0, result.stderr

    with psycopg.connect(migration_database, connect_timeout=5) as conn:
        row = conn.execute(
            "SELECT operation_id, scope_key, status FROM public.publication_operations "
            "WHERE operation_id = 'op-1'"
        ).fetchone()
    assert row == ("op-1", "scope-1", "failed")


def test_verified_publication_constraint_accepts_valid_row(migration_database):
    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode == 0, result.stderr

    _run_sql(
        migration_database,
        "INSERT INTO public.publication_operations "
        "(operation_id, scope_key, kind, path, target, status, started_at, updated_at, "
        "result_ref, resolved_by, resolved_at, resolution_evidence, "
        "resolution_classification) "
        "VALUES ('op-vp', 'scope-vp', 'test', 'p', 't', 'published', now(), now(), "
        "'msg:1', 'owner', now(), 'evidence', 'verified_publication')",
    )

    with psycopg.connect(migration_database, connect_timeout=5) as conn:
        row = conn.execute(
            "SELECT status, resolution_classification FROM public.publication_operations "
            "WHERE operation_id = 'op-vp'"
        ).fetchone()
    assert row == ("published", "verified_publication")

    with pytest.raises(psycopg.errors.CheckViolation):
        _run_sql(
            migration_database,
            "INSERT INTO public.publication_operations "
            "(operation_id, scope_key, kind, path, target, status, started_at, updated_at, "
            "resolution_classification) "
            "VALUES ('op-bad', 'scope-bad', 'test', 'p', 't', 'failed', now(), now(), "
            "'verified_publication')",
        )


def test_mixed_state_fails(migration_database):
    result = _run_alembic("upgrade", OLD_HEAD, database_url=migration_database)
    assert result.returncode == 0, result.stderr

    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "DROP CONSTRAINT ck_publication_operations_resolution_classification",
    )
    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "DROP CONSTRAINT ck_publication_operations_resolution_consistency",
    )
    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "ADD CONSTRAINT ck_publication_operations_resolution_classification "
        "CHECK (resolution_classification IS NULL OR resolution_classification IN "
        "('acknowledged_ambiguity', 'verified_non_publication', "
        "'duplicate_risk_accepted', 'verified_publication'))",
    )
    _run_sql(migration_database, OLD_CONSISTENCY_SQL)

    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode != 0


def test_wrong_primary_key_fails(migration_database):
    result = _run_alembic("upgrade", OLD_HEAD, database_url=migration_database)
    assert result.returncode == 0, result.stderr

    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations "
        "RENAME CONSTRAINT pk_publication_operations TO pk_publication_operations_wrong",
    )

    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode != 0


def test_extra_column_fails(migration_database):
    result = _run_alembic("upgrade", OLD_HEAD, database_url=migration_database)
    assert result.returncode == 0, result.stderr

    _run_sql(
        migration_database,
        "ALTER TABLE public.publication_operations ADD COLUMN extra_col text",
    )

    result = _run_alembic("upgrade", "head", database_url=migration_database)
    assert result.returncode != 0
