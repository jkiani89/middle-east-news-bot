"""DB-backed tests for the pipeline detector-exception path.

These tests use a real PostgreSQL session. They do not modify production code.
"""

from __future__ import annotations

import ipaddress
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock
from urllib.parse import urlparse
from uuid import uuid4

import psycopg
import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ai.provider import MockAIProvider
from app.ai.summarizer import NewsAnalysis
from app.database.models import (
    Article,
    ArticleEvent,
    Event,
    JobLog,
    Source,
    Summary,
)
from app.processors import pipeline as pipeline_module
from app.processors.pipeline import collect_and_process, process_collected_articles

EXPECTED_TEST_DATABASE = "newsbot_test"
ALLOWED_TEST_HOSTS = {"127.0.0.1", "localhost"}


@pytest.fixture
def test_tag() -> str:
    """Unique tag for one test execution."""
    return f"detector-exception-pg-{uuid4().hex}"


def _assert_local_test_postgres_dsn(dsn: str) -> None:
    """Fail closed unless the DSN is the expected local test database."""
    parsed = urlparse(dsn)

    if parsed.scheme not in {"postgresql", "postgresql+asyncpg"}:
        raise RuntimeError("Unsafe PostgreSQL DSN: unsupported scheme")
    if parsed.hostname not in ALLOWED_TEST_HOSTS:
        raise RuntimeError("Unsafe PostgreSQL DSN: non-local host")
    if parsed.port != 5432:
        raise RuntimeError("Unsafe PostgreSQL DSN: unexpected port")
    if parsed.path.lstrip("/") != EXPECTED_TEST_DATABASE:
        raise RuntimeError("Unsafe PostgreSQL DSN: unexpected database")
    if parsed.query or parsed.fragment:
        raise RuntimeError("Unsafe PostgreSQL DSN: query or fragment present")


def _assert_postgres_server_identity(dsn: str) -> None:
    """Check the connected server itself, not only the DSN spelling."""
    try:
        with psycopg.connect(dsn, connect_timeout=3) as connection:
            row = connection.execute(
                "SELECT inet_server_addr(), inet_server_port(), current_database()"
            ).fetchone()
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")

    if row is None:
        raise RuntimeError("Unsafe PostgreSQL server: no identity row")

    server_address, server_port, database_name = row
    if database_name != EXPECTED_TEST_DATABASE:
        raise RuntimeError("Unsafe PostgreSQL server: unexpected database")
    if isinstance(server_address, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        parsed_address = server_address
    elif isinstance(server_address, str) and server_address:
        try:
            parsed_address = ipaddress.ip_address(server_address)
        except ValueError as exc:
            raise RuntimeError("Unsafe PostgreSQL server: invalid address") from exc
    else:
        raise RuntimeError("Unsafe PostgreSQL server: unknown address")
    if not parsed_address.is_loopback:
        raise RuntimeError("Unsafe PostgreSQL server: non-loopback address")
    if server_port != 5432:
        raise RuntimeError("Unsafe PostgreSQL server: unexpected port")


@pytest.fixture
async def pg_factory(sync_test_dsn, test_tag, request):
    """Real PostgreSQL session factory with tagged cleanup."""
    _assert_local_test_postgres_dsn(sync_test_dsn)
    _assert_postgres_server_identity(sync_test_dsn)
    request.getfixturevalue("ensure_test_schema")

    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    _assert_local_test_postgres_dsn(dsn.replace("postgresql+asyncpg://", "postgresql://"))

    engine = create_async_engine(dsn, future=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    yield factory

    async with factory() as session:
        article_ids = list(
            await session.scalars(
                select(Article.id).where(Article.title.like(f"{test_tag}%"))
            )
        )
        tagged_event_ids = list(
            await session.scalars(
                select(Event.id).where(Event.title.like(f"{test_tag}%"))
            )
        )
        related_event_ids = list(
            await session.scalars(
                select(ArticleEvent.event_id).where(
                    ArticleEvent.article_id.in_(article_ids or [-1])
                )
            )
        )
        candidate_event_ids = sorted(set(tagged_event_ids + related_event_ids))

        if article_ids:
            await session.execute(
                delete(ArticleEvent).where(
                    ArticleEvent.article_id.in_(article_ids)
                )
            )

        safe_event_ids = []
        for event_id in candidate_event_ids:
            remaining_links = list(
                await session.scalars(
                    select(ArticleEvent.id).where(
                        ArticleEvent.event_id == event_id
                    )
                )
            )
            if not remaining_links:
                safe_event_ids.append(event_id)

        if safe_event_ids:
            await session.execute(
                delete(Summary).where(
                    Summary.event_id.in_(safe_event_ids)
                )
            )
            await session.execute(
                delete(Event).where(Event.id.in_(safe_event_ids))
            )
        if article_ids:
            await session.execute(
                delete(Article).where(Article.id.in_(article_ids))
            )
        await session.execute(
            delete(Source).where(Source.name.like(f"{test_tag}%"))
        )
        await session.execute(
            delete(JobLog).where(JobLog.job_name.like(f"{test_tag}%"))
        )
        await session.commit()

    await engine.dispose()


def _analysis() -> NewsAnalysis:
    return NewsAnalysis(
        is_relevant=True,
        is_injection_attempt=False,
        categories=["POL"],
        event_title="نشست منطقه‌ای",
        headline_fa="نشست منطقه‌ای در بغداد برگزار شد",
        summary_fa="وزیران امور خارجه دو کشور در بغداد درباره امنیت منطقه گفت‌وگو کردند.",
        countries=["عراق"],
        actors=["وزارت امور خارجه"],
        location="بغداد",
        importance=4,
        verification_status="unconfirmed",
    )


async def _seed_articles(session, tag: str) -> tuple[int, int, datetime]:
    """Seed one committed article and one collected article."""
    now = datetime.now(timezone.utc)

    source = Source(name=f"{tag}-src")
    session.add(source)
    await session.flush()

    prior = Article(
        source_id=source.id,
        title=f"{tag} prior",
        original_url=f"https://example.test/{tag}/prior",
        canonical_url=f"https://example.test/{tag}/prior",
        original_language="ar",
        original_text="خبر قبلی",
        published_at=now,
        collected_at=now,
        content_hash=f"{tag}-prior".ljust(64, "0"),
        status="summarized",
        attempt_count=0,
        last_attempt_at=None,
    )
    current = Article(
        source_id=source.id,
        title=f"{tag} current",
        original_url=f"https://example.test/{tag}/current",
        canonical_url=f"https://example.test/{tag}/current",
        original_language="ar",
        original_text="خبر جاری",
        published_at=now,
        collected_at=now,
        content_hash=f"{tag}-current".ljust(64, "0"),
        status="collected",
        attempt_count=2,
        last_attempt_at=now - timedelta(hours=1),
    )

    session.add_all([prior, current])
    await session.flush()
    await session.commit()

    return prior.id, current.id, current.last_attempt_at


async def _assert_no_related_event_or_summary(session, article_id: int) -> None:
    """Assert that no ArticleEvent links the article to an Event."""
    linked_event_ids = list(
        await session.scalars(
            select(ArticleEvent.event_id).where(
                ArticleEvent.article_id == article_id
            )
        )
    )
    assert linked_event_ids == []


async def test_process_collected_articles_detector_exception_rolls_back(
    pg_factory, monkeypatch, test_tag
):
    """Session close rolls back uncommitted changes after the exception."""
    analysis = _analysis()

    async with pg_factory() as seed_session:
        prior_id, current_id, last_attempt_at = await _seed_articles(
            seed_session, test_tag
        )

    monkeypatch.setattr(
        pipeline_module, "analyze_article", AsyncMock(return_value=analysis)
    )
    monkeypatch.setattr(
        pipeline_module,
        "detect_arabic_residue",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("detector boom")
        ),
    )
    monkeypatch.setattr(
        pipeline_module, "_hydrate_article_body", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        pipeline_module, "_count_event_sources", AsyncMock(return_value=1)
    )
    monkeypatch.setattr(
        pipeline_module, "_refresh_event_perspectives", AsyncMock(return_value=None)
    )
    publish_mock = AsyncMock(return_value=None)
    monkeypatch.setattr(
        pipeline_module, "_publish_immediate_safely", publish_mock
    )

    async with pg_factory() as session:
        with pytest.raises(RuntimeError, match="detector boom"):
            await process_collected_articles(
                session, limit=10, provider=MockAIProvider(
                    canned_response=analysis.model_dump(mode="json")
                )
            )
        assert session.in_transaction() is True

    async with pg_factory() as verify:
        current = await verify.get(Article, current_id)
        assert current is not None
        assert current.status == "collected"
        assert current.attempt_count == 2
        assert current.last_attempt_at == last_attempt_at

        prior = await verify.get(Article, prior_id)
        assert prior is not None
        assert prior.status == "summarized"
        assert prior.attempt_count == 0
        assert prior.last_attempt_at is None

        await _assert_no_related_event_or_summary(verify, current_id)

    publish_mock.assert_not_called()


async def test_collect_and_process_detector_exception_marks_job_failed(
    pg_factory, monkeypatch, test_tag
):
    """Explicit rollback occurs before the failed JobLog is committed."""
    analysis = _analysis()

    async with pg_factory() as seed_session:
        _prior_id, current_id, last_attempt_at = await _seed_articles(
            seed_session, test_tag
        )

    def tagged_job_log(*args, **kwargs):
        kwargs = dict(kwargs)
        kwargs["job_name"] = f"{test_tag}-hourly_collection"
        return JobLog(*args, **kwargs)

    monkeypatch.setattr(pipeline_module, "SessionLocal", pg_factory)
    monkeypatch.setattr(pipeline_module, "JobLog", tagged_job_log)
    monkeypatch.setattr(
        pipeline_module, "collect_new_articles", AsyncMock(return_value=0)
    )
    monkeypatch.setattr(
        pipeline_module, "collect_telegram_posts", AsyncMock(return_value=0)
    )
    monkeypatch.setattr(
        pipeline_module, "analyze_article", AsyncMock(return_value=analysis)
    )
    monkeypatch.setattr(
        pipeline_module,
        "detect_arabic_residue",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("detector boom")
        ),
    )
    monkeypatch.setattr(
        pipeline_module, "_hydrate_article_body", AsyncMock(return_value=None)
    )
    monkeypatch.setattr(
        pipeline_module, "_count_event_sources", AsyncMock(return_value=1)
    )
    monkeypatch.setattr(
        pipeline_module, "_refresh_event_perspectives", AsyncMock(return_value=None)
    )
    publish_mock = AsyncMock(return_value=None)
    monkeypatch.setattr(
        pipeline_module, "_publish_immediate_safely", publish_mock
    )

    with pytest.raises(RuntimeError, match="detector boom"):
        await collect_and_process(
            provider=MockAIProvider(canned_response=analysis.model_dump(mode="json"))
        )

    async with pg_factory() as verify:
        job = (
            await verify.execute(
                select(JobLog)
                .where(JobLog.job_name == f"{test_tag}-hourly_collection")
                .order_by(JobLog.id.desc())
                .limit(1)
            )
        ).scalars().first()
        assert job is not None
        assert job.status == "failed"

        current = await verify.get(Article, current_id)
        assert current is not None
        assert current.status == "collected"
        assert current.attempt_count == 2
        assert current.last_attempt_at == last_attempt_at

        await _assert_no_related_event_or_summary(verify, current_id)

    publish_mock.assert_not_called()
