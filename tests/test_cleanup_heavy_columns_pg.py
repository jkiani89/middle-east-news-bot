"""Real-PostgreSQL regression tests for cleanup_heavy_columns.

The tests use a unique temporary schema in the local test database so they
never touch existing tables. They are skipped unless the configured PostgreSQL
is the expected loopback test database.
"""

from __future__ import annotations

import ipaddress
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb
from sqlalchemy import event, func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.database import connection as db_connection
from app.database.models import Article
from app.scheduler import jobs

EXPECTED_TEST_DATABASE = "newsbot_test"
ALLOWED_TEST_HOSTS = {"127.0.0.1", "localhost"}
BATCH_SIZE = 1000
APP_NAME = "cleanup_heavy_columns_test"


def _assert_safe_local_dsn(dsn: str) -> None:
    parsed = urlparse(dsn)
    if parsed.scheme not in {"postgresql", "postgresql+asyncpg"}:
        pytest.skip("Unsafe PostgreSQL DSN: unsupported scheme")
    if parsed.hostname not in ALLOWED_TEST_HOSTS:
        pytest.skip("Unsafe PostgreSQL DSN: non-local host")
    if parsed.port != 5432:
        pytest.skip("Unsafe PostgreSQL DSN: unexpected port")
    if parsed.path.lstrip("/") != EXPECTED_TEST_DATABASE:
        pytest.skip("Unsafe PostgreSQL DSN: unexpected database")
    if parsed.query or parsed.fragment:
        pytest.skip("Unsafe PostgreSQL DSN: query or fragment present")


def _server_identity(dsn: str) -> tuple[object, int, str]:
    try:
        with psycopg.connect(dsn, connect_timeout=3) as connection:
            row = connection.execute(
                "SELECT inet_server_addr(), inet_server_port(), current_database()"
            ).fetchone()
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")
    if row is None:
        pytest.skip("Unsafe PostgreSQL server: no identity row")
    address, port, database = row
    if database != EXPECTED_TEST_DATABASE or port != 5432:
        pytest.skip("Unsafe PostgreSQL server: unexpected database or port")
    if isinstance(address, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        parsed_address = address
    elif isinstance(address, str) and address:
        parsed_address = ipaddress.ip_address(address)
    else:
        pytest.skip("Unsafe PostgreSQL server: unknown address")
    if not parsed_address.is_loopback:
        pytest.skip("PostgreSQL server is not loopback (CI/container environment)")
    return address, port, database


@dataclass
class CleanupEnv:
    dsn: str
    schema: str
    engine: AsyncEngine
    factory: async_sessionmaker[AsyncSession]
    updates: list[str]

    def query(self, sql: str, params: tuple = ()) -> list[tuple]:
        with psycopg.connect(self.dsn, autocommit=True) as connection:
            connection.execute(f'SET search_path TO "{self.schema}"')
            return connection.execute(sql, params).fetchall()

    def seed_articles(self, rows: list[tuple[int, datetime, str | None, dict | None]]) -> None:
        with psycopg.connect(self.dsn, autocommit=True) as connection:
            connection.execute(f'SET search_path TO "{self.schema}"')
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO articles (id, collected_at, original_text, ai_payload) VALUES (%s, %s, %s, %s)",
                    [
                        (article_id, collected_at, original_text, Jsonb(ai_payload) if ai_payload is not None else None)
                        for article_id, collected_at, original_text, ai_payload in rows
                    ],
                )

    def digest(self, where_sql: str = "TRUE") -> list[tuple]:
        return self.query(
            "SELECT count(*), md5(coalesce(string_agg("
            "id::text || ':' || coalesce(original_text, '<null>') || ':' || "
            "coalesce(ai_payload::text, '<null>'), ',' ORDER BY id), '')) "
            f"FROM articles WHERE {where_sql}"
        )


@pytest.fixture
async def cleanup_env(sync_test_dsn, monkeypatch) -> AsyncIterator[CleanupEnv]:
    _assert_safe_local_dsn(sync_test_dsn)
    _server_identity(sync_test_dsn)

    schema = f"cleanup_repro_{uuid4().hex[:12]}"
    with psycopg.connect(sync_test_dsn, autocommit=True) as connection:
        connection.execute(f'CREATE SCHEMA "{schema}"')
        connection.execute(
            f"""
            CREATE TABLE "{schema}".articles (
                id BIGSERIAL PRIMARY KEY,
                collected_at TIMESTAMPTZ NOT NULL,
                original_text TEXT,
                ai_payload JSONB
            )
            """
        )

    async_dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://", 1)
    engine = create_async_engine(
        async_dsn,
        future=True,
        pool_size=2,
        max_overflow=0,
        connect_args={
            "timeout": 5,
            "command_timeout": 10,
            "server_settings": {
                "search_path": schema,
                "application_name": APP_NAME,
                "statement_timeout": "30000",
                "lock_timeout": "10000",
            },
        },
    )
    factory = async_sessionmaker(engine, expire_on_commit=False)
    updates: list[str] = []

    def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
        if statement.lstrip().upper().startswith("UPDATE"):
            updates.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", _before_cursor_execute)
    monkeypatch.setattr(settings, "app_env", "local_repro")
    monkeypatch.setattr(db_connection, "SessionLocal", factory)

    env = CleanupEnv(dsn=sync_test_dsn, schema=schema, engine=engine, factory=factory, updates=updates)
    yield env

    await engine.dispose()
    with psycopg.connect(sync_test_dsn, autocommit=True) as connection:
        connection.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


def _old_heavy(tag: int = 0) -> tuple[int, datetime, str, dict]:
    return (
        1 + tag,
        datetime.now(UTC) - timedelta(days=30),
        "heavy old text",
        {"summary": "heavy old payload", "tag": tag},
    )


async def _assert_connections_clean(env: CleanupEnv, caplog: pytest.LogCaptureFixture) -> None:
    pool = env.engine.sync_engine.pool
    assert pool.checkedout() == 0
    async with env.factory() as probe:
        assert (await probe.execute(select(func.count()).select_from(Article))).scalar_one() >= 1
    idle_tx = env.query(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE application_name = %s AND state = 'idle in transaction'",
        (APP_NAME,),
    )
    assert idle_tx == [(0,)], idle_tx
    assert "cleanup_heavy_columns failed" not in caplog.text


@pytest.mark.asyncio
async def test_cleanup_writes_sql_null_and_skips_row_on_rerun(cleanup_env: CleanupEnv, caplog) -> None:
    env = cleanup_env
    old_id, old_at, old_text, old_payload = _old_heavy()
    recent_id = old_id + 1
    old_light_id = old_id + 2
    env.seed_articles(
        [
            (old_id, old_at, old_text, old_payload),
            (recent_id, datetime.now(UTC) - timedelta(days=1), "recent text", {"kind": "recent"}),
            (old_light_id, old_at, None, None),
        ]
    )
    before_recent = env.digest("id = 2")
    before_light = env.digest("id = 3")

    with caplog.at_level("INFO", logger="app.scheduler.jobs"):
        await jobs.cleanup_heavy_columns()

    flags = env.query(
        "SELECT original_text IS NULL, ai_payload IS NULL, ai_payload = 'null'::jsonb "
        "FROM articles WHERE id = %s",
        (old_id,),
    )
    # In SQL three-valued logic, NULL = 'null'::jsonb is NULL, never TRUE.
    assert flags == [(True, True, None)], flags
    json_null_is_false = env.query(
        "SELECT COALESCE(ai_payload = 'null'::jsonb, false) FROM articles WHERE id = %s",
        (old_id,),
    )
    assert json_null_is_false == [(False,)], json_null_is_false
    eligible = env.query(
        "SELECT id FROM articles WHERE collected_at < now() - interval '7 days' "
        "AND (original_text IS NOT NULL OR ai_payload IS NOT NULL) AND id = %s",
        (old_id,),
    )
    assert eligible == [], eligible
    assert env.digest("id = 2") == before_recent
    assert env.digest("id = 3") == before_light
    assert env.query("SELECT original_text IS NOT NULL, ai_payload IS NOT NULL FROM articles WHERE id = %s", (recent_id,)) == [
        (True, True)
    ]
    assert env.query("SELECT original_text IS NULL, ai_payload IS NULL FROM articles WHERE id = %s", (old_light_id,)) == [
        (True, True)
    ]
    assert env.query("SELECT count(*) FROM articles") == [(3,)]
    assert env.updates and len(env.updates) == 1
    assert "Cleaned heavy columns for 1 articles" in caplog.text
    await _assert_connections_clean(env, caplog)

    caplog.clear()
    after_first = env.digest()
    with caplog.at_level("INFO", logger="app.scheduler.jobs"):
        await jobs.cleanup_heavy_columns()
    assert env.digest() == after_first
    assert len(env.updates) == 1
    assert "Cleaned heavy columns for 0 articles" in caplog.text
    await _assert_connections_clean(env, caplog)


@pytest.mark.asyncio
async def test_cleanup_more_than_1000_rows_finishes_in_expected_batches(cleanup_env: CleanupEnv, caplog) -> None:
    env = cleanup_env
    now = datetime.now(UTC)
    old_at = now - timedelta(days=30)
    rows = [
        (article_id, old_at, f"old heavy text {article_id}", {"article": article_id})
        for article_id in range(1, 1002)
    ]
    rows.extend(
        (article_id, now - timedelta(days=1), f"recent text {article_id}", {"recent": article_id})
        for article_id in range(1002, 1007)
    )
    rows.extend((article_id, old_at, None, None) for article_id in range(1007, 1012))
    env.seed_articles(rows)
    before_total = env.digest()
    before_recent = env.digest("id BETWEEN 1002 AND 1006")
    before_light = env.digest("id BETWEEN 1007 AND 1011")
    env.updates.clear()

    started = time.perf_counter()
    with caplog.at_level("INFO", logger="app.scheduler.jobs"):
        await jobs.cleanup_heavy_columns()
    elapsed = time.perf_counter() - started

    assert elapsed < 10, elapsed
    eligible = env.query(
        "SELECT count(*) FROM articles WHERE collected_at < now() - interval '7 days' "
        "AND (original_text IS NOT NULL OR ai_payload IS NOT NULL)"
    )
    assert eligible == [(0,)], eligible
    assert env.query(
        "SELECT count(*) FILTER (WHERE original_text IS NULL), "
        "count(*) FILTER (WHERE ai_payload IS NULL), "
        "count(*) FILTER (WHERE ai_payload = 'null'::jsonb) "
        "FROM articles WHERE id <= 1001 OR id BETWEEN 1007 AND 1011"
    ) == [(1006, 1006, 0)]
    assert env.query(
        "SELECT count(*) FILTER (WHERE original_text IS NOT NULL), "
        "count(*) FILTER (WHERE ai_payload IS NOT NULL) FROM articles WHERE id BETWEEN 1002 AND 1006"
    ) == [(5, 5)]
    assert env.digest("id BETWEEN 1002 AND 1006") == before_recent
    assert env.digest("id BETWEEN 1007 AND 1011") == before_light
    assert env.query("SELECT count(*) FROM articles") == [(before_total[0][0],)]
    expected_batches = (1001 + BATCH_SIZE - 1) // BATCH_SIZE
    assert len(env.updates) == expected_batches == 2, len(env.updates)
    assert "Cleaned heavy columns for 1001 articles" in caplog.text
    await _assert_connections_clean(env, caplog)


@pytest.mark.asyncio
async def test_negative_legacy_none_stores_json_null_and_stays_eligible(cleanup_env: CleanupEnv) -> None:
    """Reproduce the old bug: ai_payload=None stores JSONB null and keeps the row eligible."""
    env = cleanup_env
    article_id, collected_at, original_text, ai_payload = _old_heavy()
    env.seed_articles([(article_id, collected_at, original_text, ai_payload)])

    async with env.factory() as session:
        await session.execute(
            update(Article).where(Article.id == article_id).values(original_text=None, ai_payload=None)
        )
        await session.commit()

    legacy_flags = env.query(
        "SELECT original_text IS NULL, ai_payload IS NULL, ai_payload = 'null'::jsonb "
        "FROM articles WHERE id = %s",
        (article_id,),
    )
    assert legacy_flags == [(True, False, True)], legacy_flags
    selected = env.query(
        "SELECT id FROM articles WHERE collected_at < now() - interval '7 days' "
        "AND (original_text IS NOT NULL OR ai_payload IS NOT NULL) AND id = %s",
        (article_id,),
    )
    assert selected == [(article_id,)], selected

    await jobs.cleanup_heavy_columns()

    fixed_flags = env.query(
        "SELECT original_text IS NULL, ai_payload IS NULL, ai_payload = 'null'::jsonb "
        "FROM articles WHERE id = %s",
        (article_id,),
    )
    assert fixed_flags == [(True, True, None)], fixed_flags
    assert env.query(
        "SELECT COALESCE(ai_payload = 'null'::jsonb, false) FROM articles WHERE id = %s",
        (article_id,),
    ) == [(False,)]
    selected_after = env.query(
        "SELECT id FROM articles WHERE collected_at < now() - interval '7 days' "
        "AND (original_text IS NOT NULL OR ai_payload IS NOT NULL) AND id = %s",
        (article_id,),
    )
    assert selected_after == [], selected_after
