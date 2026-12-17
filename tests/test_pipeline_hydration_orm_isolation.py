"""Hydration workers must never mutate SQLAlchemy objects during another flush."""

from __future__ import annotations

import asyncio
import warnings

from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

from app.database.models import Article
from app.processors import pipeline
from app.processors.pipeline import _ConcurrentAnalysis


@compiles(JSONB, "sqlite")
def _compile_jsonb_for_sqlite(_type, _compiler, **_kw):
    """Use SQLite TEXT for this isolated ORM persistence regression test."""
    return "TEXT"


def test_hydration_result_is_applied_after_an_unrelated_orm_flush(monkeypatch):
    """A worker finishing during another row's flush must not lose hydrated text."""
    engine = create_engine("sqlite:///:memory:")
    Article.__table__.create(engine)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)

    rss_text = "RSS summary"
    full_text = "متن کامل بازیابی‌شده از منبع"
    with SessionLocal() as session:
        article_a = Article(
            id=901,
            source_id=1,
            title="خبر اول",
            original_url="https://example.com/a",
            canonical_url="https://example.com/a",
            original_language="en",
            original_text="متن اول",
            content_hash="A" * 64,
            text_source="full_body",
            status="collected",
        )
        article_b = Article(
            id=902,
            source_id=1,
            title="خبر دوم",
            original_url="https://example.com/b",
            canonical_url="https://example.com/b",
            original_language="en",
            original_text=rss_text,
            content_hash="B" * 64,
            text_source="rss_summary",
            status="collected",
        )
        session.add_all([article_a, article_b])
        session.commit()

        async def fetch_full_text(_url: str) -> str:
            return full_text

        async def analyse(**_kwargs):
            return object()

        monkeypatch.setattr(pipeline, "fetch_article_full_text", fetch_full_text)
        monkeypatch.setattr(pipeline, "analyze_article", analyse)
        monkeypatch.setattr(pipeline.settings, "require_full_text_for_ai", True)

        analysis = _ConcurrentAnalysis([article_b], object(), {1: "Source"})
        worker_results = []

        # Run the async worker *inside* another Article's flush callback. The previous
        # implementation mutated article_b while SQLAlchemy was completing article_a's
        # flush, which can reset article_b's pending attribute history.
        @event.listens_for(session, "after_flush_postexec")
        def finish_worker_during_flush(_session, _flush_context):
            if not worker_results:
                worker_results.append(asyncio.run(analysis._attempt(article_b)))

        article_a.status = "summarized"
        with warnings.catch_warnings(record=True) as captured:
            warnings.simplefilter("always")
            session.commit()

        assert not any(
            "Attribute history events accumulated" in str(item.message)
            for item in captured
        )
        assert article_b.original_text == rss_text
        assert article_b.text_source == "rss_summary"
        assert article_b not in session.dirty
        session.expire(article_b, ["original_text", "text_source"])
        assert article_b.original_text == rss_text
        assert article_b.text_source == "rss_summary"

        attempt = worker_results[0]
        assert attempt.hydrated_text == full_text
        assert attempt.hydrated_text_source == "full_body"

        # This is the serial consumer's responsibility: apply the returned values only
        # after the unrelated flush has completed, then persist the article's result.
        article_b.original_text = attempt.hydrated_text
        article_b.text_source = attempt.hydrated_text_source
        article_b.status = "summarized"
        article_b.ai_payload = {"content_quality": {"status": "full_text"}}
        session.commit()

        session.expire_all()
        persisted = session.get(Article, 902)
        assert persisted is not None
        assert persisted.original_text == full_text
        assert persisted.text_source == "full_body"
        assert persisted.status == "summarized"
        assert persisted.ai_payload == {"content_quality": {"status": "full_text"}}

    engine.dispose()


def test_failed_hydration_preserves_nullable_source_text(monkeypatch):
    """A failed fetch must not turn a stored NULL body into an empty string."""
    from types import SimpleNamespace

    async def no_full_text(_url: str) -> None:
        return None

    async def analyse(**_kwargs):
        return object()

    monkeypatch.setattr(pipeline, "fetch_article_full_text", no_full_text)
    monkeypatch.setattr(pipeline, "analyze_article", analyse)
    monkeypatch.setattr(pipeline.settings, "require_full_text_for_ai", True)

    article = SimpleNamespace(
        id=903,
        source_id=1,
        title="خبر بدون متن",
        original_text=None,
        text_source="rss_summary",
        canonical_url="https://example.com/empty",
        original_url="https://example.com/empty",
    )
    attempt = asyncio.run(_ConcurrentAnalysis([], object(), {1: "Source"})._attempt(article))

    assert article.original_text is None
    assert attempt.hydrated_text is None
    assert attempt.hydrated_text_source is None
