"""Real-PostgreSQL tests for Phase A: atomic Article processing claim.

These tests use independent PostgreSQL connections/processes. They prove the database
enforces one valid owner per Article, fences stale workers, and preserves existing
attempt_count and expiry semantics.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import subprocess
import sys
import textwrap
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock
from urllib.parse import urlparse
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.ai.provider import AIServiceUnavailableError, MockAIProvider
from app.ai.summarizer import NewsAnalysis
from app.config import settings
from app.database.models import Article, ArticleEvent, Event, JobLog, Source, Summary
from app.processors import pipeline
from app.processors.pipeline import (
    claim_processing_articles,
    expire_stale_collected,
    process_collected_articles,
    renew_article_claim,
    verify_and_lock_claim,
)


def _assert_test_database(sync_dsn: str) -> None:
    parsed = urlparse(sync_dsn)
    if parsed.path.lstrip("/") != "newsbot_test":
        raise RuntimeError("Refusing to run claim tests against a non-test database")


@pytest.fixture
def test_tag() -> str:
    return f"claim-{uuid4().hex}"


@pytest.fixture
async def claim_db(sync_test_dsn, ensure_test_schema, test_tag):
    """Factory on independent connections plus tagged cleanup."""
    _assert_test_database(sync_test_dsn)
    dsn = sync_test_dsn.replace("postgresql://", "postgresql+asyncpg://")
    engine = create_async_engine(dsn, future=True, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as session:
        max_job_id = await session.scalar(select(func.max(JobLog.id))) or 0

    yield factory, test_tag

    async with factory() as session:
        source_ids = list(
            await session.scalars(
                select(Source.id).where(Source.name.like(f"{test_tag}%"))
            )
        )
        article_ids: list[int] = []
        if source_ids:
            article_ids = list(
                await session.scalars(
                    select(Article.id).where(Article.source_id.in_(source_ids))
                )
            )
        event_ids: set[int] = set()
        if article_ids:
            event_ids = set(
                await session.scalars(
                    select(ArticleEvent.event_id).where(
                        ArticleEvent.article_id.in_(article_ids)
                    )
                )
            )
        if article_ids:
            await session.execute(
                delete(ArticleEvent).where(ArticleEvent.article_id.in_(article_ids))
            )
        if event_ids:
            await session.execute(
                delete(ArticleEvent).where(ArticleEvent.event_id.in_(event_ids))
            )
            await session.execute(delete(Summary).where(Summary.event_id.in_(event_ids)))
            await session.execute(delete(Event).where(Event.id.in_(event_ids)))
        if article_ids:
            await session.execute(delete(Article).where(Article.id.in_(article_ids)))
        if source_ids:
            await session.execute(delete(Source).where(Source.id.in_(source_ids)))
        await session.execute(delete(JobLog).where(JobLog.id > max_job_id))
        await session.commit()
    await engine.dispose()


async def _seed_article(
    factory,
    tag: str,
    suffix: str = "one",
    *,
    status: str = "collected",
    attempt_count: int = 0,
    published_delta: timedelta = timedelta(0),
    collected_delta: timedelta = timedelta(0),
) -> int:
    now = datetime.now(UTC)
    async with factory() as session:
        source = Source(
            name=f"{tag}-{suffix}-source",
            base_url="https://example.test",
            feed_url=None,
            source_type="regional",
            country="IR",
            language="en",
            is_active=True,
        )
        session.add(source)
        await session.flush()
        article = Article(
            source_id=source.id,
            title=f"{tag} article {suffix}",
            original_url=f"https://example.test/{tag}/{suffix}",
            canonical_url=f"https://example.test/{tag}/{suffix}",
            original_language="en",
            original_text="Delegations met in Geneva to discuss a ceasefire.",
            published_at=now - published_delta,
            collected_at=now - collected_delta,
            content_hash=hashlib.sha256(f"{tag}-{suffix}".encode()).hexdigest(),
            status=status,
            attempt_count=attempt_count,
        )
        session.add(article)
        await session.flush()
        article_id = article.id
        await session.commit()
    return article_id


async def _claim(factory, worker_id: str, limit: int = 10, **kwargs):
    async with factory() as session:
        return await claim_processing_articles(session, limit, worker_id=worker_id, **kwargs)


async def _state(factory, article_id: int) -> dict[str, object]:
    async with factory() as session:
        article = await session.get(Article, article_id)
        assert article is not None
        return {
            "status": article.status,
            "attempt_count": article.attempt_count,
            "last_attempt_at": article.last_attempt_at,
            "token": article.processing_claim_token,
            "claimed_at": article.processing_claimed_at,
            "lease": article.processing_lease_expires_at,
            "generation": article.processing_generation,
            "worker_id": article.processing_worker_id,
        }


async def _record_counts(factory, article_id: int) -> tuple[int, int, int]:
    async with factory() as session:
        event_ids = list(
            await session.scalars(
                select(ArticleEvent.event_id).where(ArticleEvent.article_id == article_id)
            )
        )
        links = await session.scalar(
            select(func.count(ArticleEvent.id)).where(ArticleEvent.article_id == article_id)
        )
        if event_ids:
            summaries = await session.scalar(
                select(func.count(Summary.id)).where(Summary.event_id.in_(event_ids))
            )
            events = await session.scalar(
                select(func.count(Event.id)).where(Event.id.in_(event_ids))
            )
        else:
            summaries, events = 0, 0
        return int(links or 0), int(summaries or 0), int(events or 0)


def _analysis(tag: str, *, importance: int = 4) -> NewsAnalysis:
    return NewsAnalysis(
        is_relevant=True,
        is_injection_attempt=False,
        categories=["DIP"],
        event_title=f"نشست دیپلماتیک {tag}",
        headline_fa="نشست دیپلماتیک منطقه‌ای در تهران",
        summary_fa=(
            "به گزارش منابع رسمی، گفتگوهای دیپلماتیک جهت حل "
            "بحران‌های منطقه‌ای برگزار شد."
        ),
        countries=["ایران"],
        actors=["وزارت امور خارجه ایران"],
        location="تهران",
        importance=importance,
        verification_status="unconfirmed",
    )


def _patch_processing(monkeypatch, analysis: NewsAnalysis, *, analyze=None):
    analyzer = analyze or AsyncMock(return_value=analysis)
    monkeypatch.setattr(pipeline, "analyze_article", analyzer)
    monkeypatch.setattr(pipeline, "_hydrate_article_body", AsyncMock(return_value=None))
    monkeypatch.setattr(
        pipeline, "_refresh_event_perspectives", AsyncMock(return_value=None)
    )
    publish = AsyncMock(return_value=True)
    monkeypatch.setattr(pipeline, "_publish_immediate_safely", publish)
    return analyzer, publish


async def _expire_claim(factory, article_id: int) -> None:
    async with factory() as session:
        await session.execute(
            update(Article)
            .where(Article.id == article_id)
            .values(processing_lease_expires_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await session.commit()


async def test_two_workers_claiming_same_article_only_one_wins(claim_db):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)

    first, second = await asyncio.gather(
        _claim(factory, "worker-1"), _claim(factory, "worker-2")
    )

    winners = [(article, claim) for batch in (first, second) for article, claim in batch]
    assert len(winners) == 1
    article, claim = winners[0]
    assert article.id == article_id
    assert claim.generation == 1
    state = await _state(factory, article_id)
    assert state["token"] == claim.token
    assert state["generation"] == 1
    assert state["worker_id"] in {"worker-1", "worker-2"}


async def test_two_workers_claim_different_articles(claim_db):
    factory, tag = claim_db
    first_id = await _seed_article(factory, tag, "first")
    second_id = await _seed_article(factory, tag, "second")

    first, second = await asyncio.gather(
        _claim(factory, "worker-1", limit=1),
        _claim(factory, "worker-2", limit=1),
    )

    first_ids = [article.id for article, _claim_item in first]
    second_ids = [article.id for article, _claim_item in second]
    assert len(first_ids) == 1
    assert len(second_ids) == 1
    assert set(first_ids + second_ids) == {first_id, second_id}


async def test_claim_acquisition_does_not_increment_attempt_count(claim_db):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag, attempt_count=0)

    claimed = await _claim(factory, "worker-1", lease_seconds=60)

    assert len(claimed) == 1
    article, claim = claimed[0]
    state = await _state(factory, article_id)
    assert article.attempt_count == 0
    assert state["attempt_count"] == 0
    assert state["status"] == "collected"
    assert state["token"] == claim.token
    assert state["generation"] == 1
    assert state["claimed_at"] is not None
    assert state["lease"] is not None
    assert state["worker_id"] == "worker-1"


async def test_claim_query_preserves_eligibility_and_expiry_rules(claim_db):
    factory, tag = claim_db
    fresh_id = await _seed_article(factory, tag, "fresh")
    retry_id = await _seed_article(
        factory,
        tag,
        "retry",
        status="failed",
        attempt_count=1,
        published_delta=timedelta(minutes=30),
        collected_delta=timedelta(minutes=30),
    )
    await _seed_article(
        factory,
        tag,
        "exhausted",
        status="failed",
        attempt_count=3,
        published_delta=timedelta(minutes=30),
        collected_delta=timedelta(minutes=30),
    )
    await _seed_article(
        factory,
        tag,
        "stale",
        status="collected",
        published_delta=timedelta(hours=30),
        collected_delta=timedelta(hours=30),
    )

    claimed = await _claim(factory, "worker-1", limit=10)

    claimed_ids = {article.id for article, _claim_item in claimed}
    assert claimed_ids == {fresh_id, retry_id}
    # Claiming itself does not touch the retry counter.
    assert await _state(factory, fresh_id) == await _state(factory, fresh_id)
    assert (await _state(factory, fresh_id))["attempt_count"] == 0
    assert (await _state(factory, retry_id))["attempt_count"] == 1


async def test_expired_claim_can_be_taken_over_with_new_generation(claim_db):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    t0 = datetime.now(UTC)

    first = await _claim(factory, "worker-1", now=t0, lease_seconds=60)
    assert len(first) == 1
    old_article, old_claim = first[0]
    assert old_claim.generation == 1

    mid = await _claim(
        factory, "worker-2", now=t0 + timedelta(seconds=30), lease_seconds=60
    )
    assert mid == []

    takeover = await _claim(
        factory, "worker-2", now=t0 + timedelta(seconds=61), lease_seconds=60
    )
    assert len(takeover) == 1
    new_article, new_claim = takeover[0]
    assert new_article.id == article_id
    assert new_claim.generation == old_claim.generation + 1
    assert new_claim.token != old_claim.token
    assert new_claim.worker_id == "worker-2"

    async with factory() as session:
        assert await renew_article_claim(
            session,
            old_claim.article_id,
            old_claim.token,
            old_claim.generation,
            now=t0 + timedelta(seconds=62),
            lease_seconds=60,
        ) is False
        assert await verify_and_lock_claim(
            session,
            old_article,
            old_claim,
            now=t0 + timedelta(seconds=62),
        ) is False
        await session.rollback()

    async with factory() as session:
        assert await renew_article_claim(
            session,
            new_claim.article_id,
            new_claim.token,
            new_claim.generation,
            now=t0 + timedelta(seconds=62),
            lease_seconds=60,
        ) is True
        assert await verify_and_lock_claim(
            session,
            new_article,
            new_claim,
            now=t0 + timedelta(seconds=62),
        ) is True
        await session.commit()

    state = await _state(factory, article_id)
    assert state["token"] == new_claim.token
    assert state["generation"] == 2
    assert state["worker_id"] == "worker-2"


async def test_renew_article_claim_extends_live_claim_and_rejects_wrong_or_expired(claim_db):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    t0 = datetime.now(UTC)

    claimed = await _claim(factory, "worker-1", now=t0, lease_seconds=60)
    assert len(claimed) == 1
    _article, claim = claimed[0]

    async with factory() as session:
        assert await renew_article_claim(
            session,
            claim.article_id,
            claim.token,
            claim.generation,
            now=t0 + timedelta(seconds=20),
            lease_seconds=60,
        ) is True
        await session.commit()

    state = await _state(factory, article_id)
    assert state["lease"] is not None
    assert abs((state["lease"] - (t0 + timedelta(seconds=80))).total_seconds()) < 1

    async with factory() as session:
        assert await renew_article_claim(
            session,
            claim.article_id,
            "wrong-token",
            claim.generation,
            now=t0 + timedelta(seconds=21),
            lease_seconds=60,
        ) is False
        assert await renew_article_claim(
            session,
            claim.article_id,
            claim.token,
            claim.generation + 1,
            now=t0 + timedelta(seconds=21),
            lease_seconds=60,
        ) is False
        # After the last renewed expiry (t0 + 80s), an expired claim is not revived.
        assert await renew_article_claim(
            session,
            claim.article_id,
            claim.token,
            claim.generation,
            now=t0 + timedelta(seconds=81),
            lease_seconds=60,
        ) is False
        await session.commit()

    still = await _state(factory, article_id)
    assert still["token"] == claim.token
    assert still["lease"] is not None
    assert still["lease"] < t0 + timedelta(seconds=81)


async def test_crash_after_claim_reclaimable_after_lease_expiry(claim_db):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    t0 = datetime.now(UTC)

    claimed = await _claim(factory, "worker-1", now=t0, lease_seconds=60)
    assert len(claimed) == 1
    old_claim = claimed[0][1]

    # Simulate a crashed worker: the session is closed and no heartbeat runs.
    early = await _claim(factory, "worker-2", now=t0 + timedelta(seconds=30))
    assert early == []

    reclaimed = await _claim(factory, "worker-2", now=t0 + timedelta(seconds=61))
    assert len(reclaimed) == 1
    _article, new_claim = reclaimed[0]
    assert new_claim.generation == old_claim.generation + 1
    assert new_claim.token != old_claim.token
    assert (await _state(factory, article_id))["generation"] == 2


async def test_expire_stale_collected_does_not_expire_actively_claimed_article(claim_db):
    factory, tag = claim_db
    claimed_stale_id = await _seed_article(
        factory,
        tag,
        "claimed-stale",
        published_delta=timedelta(hours=30),
        collected_delta=timedelta(hours=30),
    )
    unclaimed_stale_id = await _seed_article(
        factory,
        tag,
        "unclaimed-stale",
        published_delta=timedelta(hours=30),
        collected_delta=timedelta(hours=30),
    )
    now = datetime.now(UTC)
    async with factory() as session:
        await session.execute(
            update(Article)
            .where(Article.id == claimed_stale_id)
            .values(
                processing_claim_token="token-1",
                processing_claimed_at=now,
                processing_lease_expires_at=now + timedelta(minutes=5),
                processing_generation=1,
                processing_worker_id="worker-1",
            )
        )
        await session.commit()

    async with factory() as session:
        expired_now, _oldest = await expire_stale_collected(session)
        await session.commit()

    assert expired_now == 1
    assert (await _state(factory, unclaimed_stale_id))["status"] == "expired"
    claimed_state = await _state(factory, claimed_stale_id)
    assert claimed_state["status"] == "collected"
    assert claimed_state["token"] == "token-1"


@pytest.mark.parametrize(
    "model_error",
    [TimeoutError("model request timed out"), AIServiceUnavailableError("503 unavailable")],
    ids=["timeout", "unavailable"],
)
async def test_model_failure_releases_claim_and_keeps_retry_state(
    claim_db, monkeypatch, model_error
):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    analysis = _analysis(tag)
    analyzer, _publish = _patch_processing(
        monkeypatch,
        analysis,
        analyze=AsyncMock(side_effect=model_error),
    )
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))

    async with factory() as session:
        count = await process_collected_articles(session, limit=10, provider=provider)

    assert count == 0
    assert analyzer.await_count == 1
    state = await _state(factory, article_id)
    assert state["status"] == "failed"
    assert state["attempt_count"] == 1
    assert state["token"] is None
    assert state["lease"] is None
    assert state["worker_id"] is None
    assert state["generation"] == 1

    # The failed row is immediately claimable again as a retry.
    retry = await _claim(factory, "worker-retry")
    assert len(retry) == 1
    assert retry[0][1].generation == 2


async def test_successful_owner_finalizes_exactly_once(claim_db, monkeypatch):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    analysis = _analysis(tag)
    _analyzer, publish = _patch_processing(monkeypatch, analysis)
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))

    async with factory() as session:
        count = await process_collected_articles(session, limit=10, provider=provider)

    assert count == 1
    assert publish.await_count == 1
    state = await _state(factory, article_id)
    assert state["status"] == "summarized"
    assert state["attempt_count"] == 1
    assert state["token"] is None
    assert state["lease"] is None
    assert state["worker_id"] is None
    assert state["generation"] == 1
    assert await _record_counts(factory, article_id) == (1, 1, 1)

    # A rerun cannot process the same terminal Article again.
    async with factory() as session:
        second_count = await process_collected_articles(
            session, limit=10, provider=provider
        )
    assert second_count == 0
    assert publish.await_count == 1
    assert await _record_counts(factory, article_id) == (1, 1, 1)


async def test_finalization_failure_leaves_no_event_or_summary_and_claim_recovers(
    claim_db, monkeypatch
):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    analysis = _analysis(tag)
    _analyzer, _publish = _patch_processing(monkeypatch, analysis)

    async def _boom(*args, **kwargs):
        raise RuntimeError("finalization commit failed")

    monkeypatch.setattr(pipeline, "_finalize_claim_commit", _boom)
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))

    async with factory() as session:
        with pytest.raises(RuntimeError, match="finalization commit failed"):
            await process_collected_articles(session, limit=10, provider=provider)

    state = await _state(factory, article_id)
    assert state["status"] == "collected"
    assert state["attempt_count"] == 0
    assert state["token"] is not None
    assert state["generation"] == 1
    assert await _record_counts(factory, article_id) == (0, 0, 0)

    await _expire_claim(factory, article_id)
    recovered = await _claim(factory, "worker-recovery")
    assert len(recovered) == 1
    assert recovered[0][1].generation == 2
    assert recovered[0][1].token != state["token"]


async def test_stale_worker_cannot_finalize_create_records_or_publish(claim_db, monkeypatch):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    analysis = _analysis(tag, importance=5)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def slow_analyze(*args, **kwargs):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return analysis

    _analyzer, publish = _patch_processing(monkeypatch, analysis, analyze=slow_analyze)
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))

    async with factory() as session_a:
        task = asyncio.create_task(
            process_collected_articles(session_a, limit=10, provider=provider)
        )
        await asyncio.wait_for(started.wait(), timeout=10)

        # Worker A's lease expires and Worker B takes over the Article.
        await _expire_claim(factory, article_id)
        takeover = await _claim(factory, "worker-B")
        assert len(takeover) == 1
        article_b, claim_b = takeover[0]
        assert article_b.id == article_id
        assert claim_b.generation == 2

        release.set()
        count_a = await asyncio.wait_for(task, timeout=10)

    assert count_a == 0
    assert calls == 1
    assert publish.await_count == 0
    state = await _state(factory, article_id)
    assert state["status"] == "collected"
    assert state["attempt_count"] == 0
    assert state["token"] == claim_b.token
    assert state["generation"] == 2
    assert state["worker_id"] == "worker-B"
    assert await _record_counts(factory, article_id) == (0, 0, 0)

    async with factory() as session_b:
        assert await verify_and_lock_claim(session_b, article_b, claim_b) is True
        await session_b.commit()


async def test_heartbeat_renews_claim_while_model_is_slow(claim_db, monkeypatch):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    analysis = _analysis(tag)
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_analyze(*args, **kwargs):
        started.set()
        await release.wait()
        return analysis

    _analyzer, _publish = _patch_processing(monkeypatch, analysis, analyze=slow_analyze)
    monkeypatch.setattr(settings, "article_claim_lease_seconds", 3)
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))

    async with factory() as session_a:
        task = asyncio.create_task(
            process_collected_articles(session_a, limit=10, provider=provider)
        )
        await asyncio.wait_for(started.wait(), timeout=10)

        # Wait past the original 3-second lease; only the heartbeat keeps it valid.
        await asyncio.sleep(3.4)
        competing = await _claim(factory, "worker-competing")
        assert competing == []
        state_mid = await _state(factory, article_id)
        assert state_mid["token"] is not None
        assert state_mid["lease"] > datetime.now(UTC)

        release.set()
        count = await asyncio.wait_for(task, timeout=10)

    assert count == 1
    final_state = await _state(factory, article_id)
    assert final_state["status"] == "summarized"
    assert final_state["token"] is None
    assert await _record_counts(factory, article_id) == (1, 1, 1)


async def test_concurrent_process_runs_do_not_process_same_article_twice(
    claim_db, monkeypatch
):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    analysis = _analysis(tag)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def slow_analyze(*args, **kwargs):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return analysis

    _analyzer, _publish = _patch_processing(monkeypatch, analysis, analyze=slow_analyze)
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))

    async with factory() as session_a:
        task_a = asyncio.create_task(
            process_collected_articles(session_a, limit=10, provider=provider)
        )
        await asyncio.wait_for(started.wait(), timeout=10)

        # A second independent session/connection starts while A owns the claim.
        async with factory() as session_b:
            count_b = await process_collected_articles(
                session_b, limit=10, provider=provider
            )
        assert count_b == 0
        assert calls == 1

        release.set()
        count_a = await asyncio.wait_for(task_a, timeout=10)

    assert count_a == 1
    assert calls == 1
    assert (await _state(factory, article_id))["status"] == "summarized"
    assert await _record_counts(factory, article_id) == (1, 1, 1)


async def test_two_independent_processes_claiming_same_article_only_one_wins(
    claim_db, sync_test_dsn, tmp_path
):
    from urllib.parse import urlparse as _urlparse

    parsed = _urlparse(sync_test_dsn)
    if parsed.hostname not in {"127.0.0.1", "localhost"}:
        pytest.skip("subprocess claim test expects the local test PostgreSQL")
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)

    script = tmp_path / "claim_child.py"
    script.write_text(
        textwrap.dedent(
            """
            import asyncio
            import json
            import sys
            from pathlib import Path

            from app.database.connection import SessionLocal
            from app.processors.pipeline import claim_processing_articles

            async def main() -> None:
                ready = Path(sys.argv[1])
                go = Path(sys.argv[2])
                worker = sys.argv[3]
                ready.write_text("ready")
                while not go.exists():
                    await asyncio.sleep(0.01)
                async with SessionLocal() as session:
                    claimed = await claim_processing_articles(session, 1000, worker_id=worker)
                    print(json.dumps([article.id for article, _claim in claimed]))

            asyncio.run(main())
            """
        )
    )
    env = os.environ.copy()
    env["DATABASE_URL"] = sync_test_dsn.replace(
        "postgresql://", "postgresql+asyncpg://"
    )
    env["APP_ENV"] = "test"
    repo_root = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = repo_root + os.pathsep + env.get("PYTHONPATH", "")

    ready_files = [tmp_path / "ready-1", tmp_path / "ready-2"]
    go_file = tmp_path / "go"
    processes = [
        subprocess.Popen(
            [sys.executable, str(script), str(ready_files[i]), str(go_file), f"proc-{i}"],
            cwd=repo_root,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for i in range(2)
    ]
    try:
        deadline = time.monotonic() + 20
        while not all(p.exists() for p in ready_files):
            if time.monotonic() > deadline:
                raise AssertionError("child processes did not become ready")
            await asyncio.sleep(0.05)
        go_file.write_text("go")
        outputs = []
        for process in processes:
            stdout, stderr = process.communicate(timeout=20)
            assert process.returncode == 0, stderr
            outputs.append(json.loads(stdout.strip().splitlines()[-1]))
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()

    claims_for_article = sum(article_id in ids for ids in outputs)
    assert claims_for_article == 1


async def test_two_concurrent_run_once_collect_and_process_runs_claim_once(
    claim_db, monkeypatch
):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    analysis = _analysis(tag)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def slow_analyze(*args, **kwargs):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return analysis

    _analyzer, _publish = _patch_processing(monkeypatch, analysis, analyze=slow_analyze)
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    monkeypatch.setattr(pipeline, "collect_new_articles", AsyncMock(return_value=0))
    monkeypatch.setattr(pipeline, "collect_telegram_posts", AsyncMock(return_value=0))
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))

    task_a = asyncio.create_task(pipeline.collect_and_process(provider=provider))
    await asyncio.wait_for(started.wait(), timeout=10)
    task_b = asyncio.create_task(pipeline.collect_and_process(provider=provider))
    count_b = await asyncio.wait_for(task_b, timeout=10)
    release.set()
    count_a = await asyncio.wait_for(task_a, timeout=10)

    assert calls == 1
    assert sorted([count_a, count_b]) == [0, 1]
    assert (await _state(factory, article_id))["status"] == "summarized"
    assert await _record_counts(factory, article_id) == (1, 1, 1)


async def test_apscheduler_and_runner_concurrent_only_one_owner(claim_db, monkeypatch):
    from app.scheduler import jobs

    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    analysis = _analysis(tag)
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def slow_analyze(*args, **kwargs):
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return analysis

    _analyzer, _publish = _patch_processing(monkeypatch, analysis, analyze=slow_analyze)
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    monkeypatch.setattr(pipeline, "collect_new_articles", AsyncMock(return_value=0))
    monkeypatch.setattr(pipeline, "collect_telegram_posts", AsyncMock(return_value=0))
    monkeypatch.setattr(jobs, "SessionLocal", factory)
    monkeypatch.setattr(jobs, "collect_new_articles", AsyncMock(return_value=0))
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))

    async def healthy() -> bool:
        return True

    async def pending() -> int:
        return 1

    runner_task = asyncio.create_task(pipeline.collect_and_process(provider=provider))
    await asyncio.wait_for(started.wait(), timeout=10)
    scheduler_job = await asyncio.wait_for(
        jobs.hourly_collection(
            provider=provider, health_checker=healthy, pending_checker=pending
        ),
        timeout=10,
    )
    release.set()
    runner_count = await asyncio.wait_for(runner_task, timeout=10)

    assert calls == 1
    assert runner_count == 1
    assert scheduler_job.processed_count == 0
    assert (await _state(factory, article_id))["status"] == "summarized"
    assert await _record_counts(factory, article_id) == (1, 1, 1)


async def test_run_once_collect_and_process_uses_claim_path(claim_db, monkeypatch):
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    analysis = _analysis(tag)
    _analyzer, _publish = _patch_processing(monkeypatch, analysis)

    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    monkeypatch.setattr(pipeline, "collect_new_articles", AsyncMock(return_value=0))
    monkeypatch.setattr(pipeline, "collect_telegram_posts", AsyncMock(return_value=0))
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))

    count = await pipeline.collect_and_process(provider=provider)

    assert count == 1
    state = await _state(factory, article_id)
    assert state["status"] == "summarized"
    assert state["token"] is None
    assert state["generation"] == 1
    assert await _record_counts(factory, article_id) == (1, 1, 1)


async def test_apscheduler_hourly_collection_uses_claim_path(claim_db, monkeypatch):
    from app.scheduler import jobs

    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)
    analysis = _analysis(tag)
    _analyzer, _publish = _patch_processing(monkeypatch, analysis)

    monkeypatch.setattr(jobs, "SessionLocal", factory)
    monkeypatch.setattr(jobs, "collect_new_articles", AsyncMock(return_value=0))
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))

    async def healthy() -> bool:
        return True

    async def pending() -> int:
        return 1

    job_log = await jobs.hourly_collection(
        provider=provider,
        health_checker=healthy,
        pending_checker=pending,
    )

    assert job_log.status == "success"
    assert job_log.processed_count == 1
    state = await _state(factory, article_id)
    assert state["status"] == "summarized"
    assert state["token"] is None
    assert state["generation"] == 1
    assert await _record_counts(factory, article_id) == (1, 1, 1)


async def test_renewal_does_not_revive_expired_lease_after_row_lock_delay(claim_db):
    """A renewal blocked on a row lock must fail once the lease expired in DB time."""
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)

    claimed_all = await _claim(factory, "worker-1", limit=1000, lease_seconds=1)
    claimed = [item for item in claimed_all if item[0].id == article_id]
    assert len(claimed) == 1
    _article, claim = claimed[0]

    # Hold an exclusive lock on the row so the renewal UPDATE must wait.
    locker = factory()
    await locker.execute(
        select(Article).where(Article.id == article_id).with_for_update()
    )
    await locker.flush()

    async def attempt_renew() -> bool:
        async with factory() as session:
            return await renew_article_claim(
                session,
                claim.article_id,
                claim.token,
                claim.generation,
                lease_seconds=60,
            )

    renewal_task = asyncio.create_task(attempt_renew())
    # Let the lease expire in PostgreSQL while the UPDATE is blocked on the lock.
    await asyncio.sleep(1.5)
    await locker.commit()
    await locker.close()

    renewed = await asyncio.wait_for(renewal_task, timeout=10)
    assert renewed is False

    state = await _state(factory, article_id)
    assert state["token"] == claim.token
    assert state["generation"] == 1
    assert state["lease"] is not None
    assert state["lease"] < datetime.now(UTC)

    # Final verification also rejects the stale claim after expiry.
    async with factory() as session:
        locked = await verify_and_lock_claim(session, _article, claim)
        await session.rollback()
    assert locked is False


async def test_expire_stale_does_not_expire_article_with_valid_lease(claim_db):
    """Operational path uses the DB clock, so a valid lease is not expired."""
    factory, tag = claim_db
    article_id = await _seed_article(
        factory, tag, published_delta=timedelta(hours=30), collected_delta=timedelta(hours=30)
    )
    now = datetime.now(UTC)
    async with factory() as session:
        await session.execute(
            update(Article)
            .where(Article.id == article_id)
            .values(
                processing_claim_token="tok",
                processing_claimed_at=now,
                processing_lease_expires_at=now + timedelta(minutes=5),
                processing_generation=1,
                processing_worker_id="w",
            )
        )
        await session.commit()

    async with factory() as session:
        expired, _oldest = await expire_stale_collected(session)
        await session.commit()

    assert expired == 0
    state = await _state(factory, article_id)
    assert state["status"] == "collected"
    assert state["token"] == "tok"


async def test_claim_lease_not_expired_from_start_with_stale_moment(claim_db, monkeypatch):
    """A stale DB moment used for eligibility does not make the new lease expired."""
    factory, tag = claim_db
    article_id = await _seed_article(factory, tag)

    past = datetime.now(UTC) - timedelta(minutes=10)
    monkeypatch.setattr(pipeline, "_db_now", AsyncMock(return_value=past))

    claimed_all = await _claim(factory, "worker-1", limit=1000, lease_seconds=60)
    claimed = [item for item in claimed_all if item[0].id == article_id]
    assert len(claimed) == 1

    state = await _state(factory, article_id)
    assert state["lease"] is not None
    assert state["lease"] > datetime.now(UTC)


async def test_db_clock_failure_does_not_fallback_to_worker_clock():
    """Operational DB clock fetch failure must propagate, not fall back locally."""
    class FailingSession:
        def scalar(self, stmt):
            raise RuntimeError("db clock unavailable")

    with pytest.raises(RuntimeError):
        await pipeline._db_now(FailingSession())


async def test_invalid_db_clock_value_does_not_fallback_to_worker_clock():
    """A non-datetime DB clock result must raise, not fall back to the Worker clock."""
    class BadSession:
        def scalar(self, stmt):
            return 42

    with pytest.raises(ValueError):
        await pipeline._db_now(BadSession())


async def test_count_pending_invalid_db_clock_value_does_not_fallback():
    """count_pending_articles must fail closed on an invalid DB clock result."""
    from app.scheduler import jobs

    class BadSession:
        def scalar(self, stmt):
            return 42

    with pytest.raises(ValueError):
        await jobs.count_pending_articles(BadSession())


async def test_db_now_accepts_explicit_clock_value():
    """An explicit clock_value (test injection) is accepted as the DB clock."""
    class Session:
        def __init__(self):
            self.clock_value = datetime(2026, 1, 1, tzinfo=UTC)

    value = await pipeline._db_now(Session())
    assert value == datetime(2026, 1, 1, tzinfo=UTC)


async def test_count_pending_accepts_explicit_clock_value():
    """count_pending_articles accepts an explicit clock_value."""
    from app.scheduler import jobs

    class Session:
        def __init__(self):
            self.clock_value = datetime(2026, 1, 1, tzinfo=UTC)
            self._result = 0

        async def scalar(self, stmt):
            return self._result

        async def scalars(self, stmt):
            class R:
                def all(self):
                    return []
            return R()

        async def execute(self, stmt):
            class R:
                rowcount = 0
            return R()

    # Should not raise; returns an int count.
    result = await jobs.count_pending_articles(Session())
    assert isinstance(result, int)
