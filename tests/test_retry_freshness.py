"""Phase 2: the 24h publication guard on the 48h failed-article retry."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ai.provider import MockAIProvider
from app.ai.summarizer import NewsAnalysis
from app.config import settings
from app.database.models import Article, ArticleEvent, Event, Summary
from app.processors import pipeline
from app.processors.pipeline import build_processing_query, expire_stale_retry


def _article(
    now: datetime,
    *,
    status: str = "failed",
    age_hours: float = 25.0,
    collected_hours: float = 1.0,
    attempts: int = 1,
) -> Article:
    return Article(
        id=1,
        source_id=1,
        title="retry",
        original_text="A source body long enough for the analysis step.",
        original_url="https://example.com/retry",
        canonical_url="https://example.com/retry",
        content_hash="hash-retry",
        status=status,
        attempt_count=attempts,
        published_at=now - timedelta(hours=age_hours),
        collected_at=now - timedelta(hours=collected_hours),
    )


def _article_with_delta(
    now: datetime,
    status: str,
    published_delta: timedelta,
    collected_delta: timedelta = timedelta(hours=1),
    attempts: int = 1,
) -> Article:
    article = _article(now, status=status, attempts=attempts)
    article.published_at = now - published_delta
    article.collected_at = now - collected_delta
    return article


def _analysis() -> NewsAnalysis:
    return NewsAnalysis(
        is_relevant=True,
        is_injection_attempt=False,
        categories=["DIP"],
        event_title="Geneva talks",
        headline_fa="نشست منطقه‌ای در ژنو برگزار شد",
        summary_fa="هیئت‌های منطقه‌ای در ژنو درباره آتش‌بس گفت‌وگو کردند.",
        countries=["ایران"],
        actors=["وزارت امور خارجه"],
        location="تهران",
        importance=4,
        verification_status="unconfirmed",
    )


class _Result:
    def __init__(self, items: list[object]):
        self._items = items

    def all(self) -> list[object]:
        return self._items


class _FakeSession:
    """Enough of an AsyncSession for one processing batch, no database."""

    def __init__(self, articles: list[Article]):
        self.articles = articles
        self.clock_value = datetime.now(UTC)
        self.added: list[object] = []
        self.commits = 0
        self.executed: list[object] = []

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        return None

    async def scalars(self, stmt: object) -> _Result:
        return _Result(self.articles)

    async def execute(self, stmt: object) -> _Result:
        self.executed.append(stmt)
        return _Result([(1, "Source A")])

    async def scalar(self, stmt: object) -> int:
        return 1


async def _run(
    monkeypatch: pytest.MonkeyPatch, article: Article
) -> tuple[_FakeSession, AsyncMock]:
    analysis = _analysis()
    monkeypatch.setattr(pipeline, "analyze_article", AsyncMock(return_value=analysis))
    monkeypatch.setattr(pipeline, "_hydrate_article_body", AsyncMock(return_value=None))
    monkeypatch.setattr(pipeline, "_count_event_sources", AsyncMock(return_value=1))
    monkeypatch.setattr(pipeline, "_refresh_event_perspectives", AsyncMock(return_value=None))
    publish = AsyncMock(return_value=True)
    monkeypatch.setattr(pipeline, "_publish_immediate_safely", publish)
    matcher = SimpleNamespace(
        match_or_create_event=AsyncMock(
            return_value=SimpleNamespace(
                event_id=10, is_new_event=True, match_type="initial", confidence=0.9
            )
        )
    )
    monkeypatch.setattr(pipeline, "EventMatcher", lambda: matcher)

    session = _FakeSession([article])
    provider = MockAIProvider(canned_response=analysis.model_dump(mode="json"))
    await pipeline.process_collected_articles(session, provider=provider)
    return session, publish


@pytest.mark.parametrize(
    ("age_hours", "expired"),
    [(23 + 59 / 60, False), (24.0, False), (24 + 1 / 60, True)],
)
def test_freshness_guard_boundaries(age_hours: float, expired: bool) -> None:
    """23:59 and exactly 24:00 may publish; 24:01 must not."""
    now = datetime.now(UTC)
    article = _article(now, age_hours=age_hours)
    article.ai_payload = {"previous_error": "503"}

    assert expire_stale_retry(article, now) is expired
    assert (article.status == "expired") is expired
    assert article.attempt_count == 1
    if expired:
        assert article.ai_payload["previous_error"] == "503"
        assert article.ai_payload["publication_decision"] == "expired_before_publication"


def test_freshness_guard_preserves_the_whole_payload() -> None:
    """Unknown keys and nested dict/list values survive unchanged."""
    now = datetime.now(UTC)
    article = _article(now, age_hours=25)
    original = {
        "previous_error": "503",
        "unknown_key": {"nested": [1, {"deep": True}], "empty": {}},
        "history": [{"attempt": 1, "error": "429"}, {"attempt": 2}],
        "language_repair": {"attempts": 2, "outcomes": ["ok", "failed"]},
    }
    article.ai_payload = copy.deepcopy(original)

    assert expire_stale_retry(article, now) is True
    assert set(article.ai_payload) == set(original) | {
        "publication_decision",
        "stale_retry",
    }
    for key, value in original.items():
        assert article.ai_payload[key] == value


@pytest.mark.parametrize("status", ["summarized", "rejected", "flagged_for_review", "expired"])
def test_freshness_guard_ignores_terminal_statuses(status: str) -> None:
    """Terminal statuses keep their path untouched."""
    now = datetime.now(UTC)
    article = _article(now, status=status, age_hours=30)

    assert expire_stale_retry(article, now) is False
    assert article.status == status


@pytest.mark.parametrize("status", ["collected", "failed"])
@pytest.mark.parametrize(
    ("published_delta", "expired"),
    [(timedelta(hours=24), False), (timedelta(hours=24, seconds=1), True)],
)
def test_gate_covers_both_statuses_at_the_second_boundary(
    status: str, published_delta: timedelta, expired: bool
) -> None:
    """Exactly 24:00 is allowed; 24:00:01 is expired for collected and failed."""
    now = datetime.now(UTC)
    article = _article_with_delta(now, status, published_delta)

    assert expire_stale_retry(article, now) is expired
    assert (article.status == "expired") is expired


@pytest.mark.parametrize(
    ("collected_delta", "expired"),
    [(timedelta(hours=23), False), (timedelta(hours=25), True)],
)
def test_gate_missing_publication_uses_collection_time(
    collected_delta: timedelta, expired: bool
) -> None:
    """With no published_at, the 24h limit is measured from collected_at."""
    now = datetime.now(UTC)
    article = _article_with_delta(now, "collected", timedelta(hours=1), collected_delta)
    article.published_at = None

    assert expire_stale_retry(article, now) is expired


def test_gate_future_publication_is_fresh() -> None:
    """A broken feed clock counts as age 0, never as expired."""
    now = datetime.now(UTC)
    article = _article_with_delta(now, "collected", timedelta(hours=-5))

    assert expire_stale_retry(article, now) is False


def test_gate_naive_publication_is_treated_as_utc() -> None:
    """A naive published_at is compared as UTC instead of raising."""
    now = datetime.now(UTC)
    article = _article_with_delta(now, "collected", timedelta(hours=25))
    article.published_at = (now - timedelta(hours=25)).replace(tzinfo=None)

    assert expire_stale_retry(article, now) is True


def test_gate_expires_collected_after_crossing_the_boundary() -> None:
    """Selected at 23:59 and reaching the gate at 24:01 must not publish."""
    selected_at = datetime(2026, 11, 16, 8, 0, tzinfo=UTC)
    gate_at = selected_at + timedelta(minutes=2)
    article = _article_with_delta(
        selected_at,
        "collected",
        timedelta(hours=23, minutes=59),
        timedelta(hours=1),
    )

    assert expire_stale_retry(article, gate_at) is True
    assert article.status == "expired"


def test_gate_keeps_original_text_and_attempt_count() -> None:
    """Only status and decision metadata change; source text and attempts stay."""
    now = datetime.now(UTC)
    article = _article(now, status="collected", age_hours=25, attempts=2)
    article.original_text = "the source body"
    article.ai_payload = {"previous_error": "503"}

    assert expire_stale_retry(article, now) is True
    assert article.original_text == "the source body"
    assert article.attempt_count == 2
    assert article.ai_payload["previous_error"] == "503"


@pytest.mark.asyncio
async def test_stale_failed_article_expires_without_event_summary_or_publish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """25h old: the retry runs, then the row is parked before any publish side effect."""
    now = datetime.now(UTC)
    article = _article(now, age_hours=25, collected_hours=1, attempts=1)
    article.ai_payload = {"previous_error": "503"}

    session, publish = await _run(monkeypatch, article)

    assert article.status == "expired"
    assert article.attempt_count == 2  # incremented once, never reset
    assert article.last_attempt_at is not None
    assert article.ai_payload["previous_error"] == "503"
    assert article.ai_payload["publication_decision"] == "expired_before_publication"
    assert not any(isinstance(obj, (ArticleEvent, Event, Summary)) for obj in session.added)
    publish.assert_not_called()


@pytest.mark.asyncio
async def test_stale_collected_article_expires_without_side_effects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A collected row that crossed 24h is parked like a stale retry."""
    now = datetime.now(UTC)
    article = _article(now, status="collected", age_hours=25, collected_hours=1, attempts=0)

    session, publish = await _run(monkeypatch, article)

    assert article.status == "expired"
    assert article.attempt_count == 1
    assert not any(isinstance(obj, (ArticleEvent, Event, Summary)) for obj in session.added)
    publish.assert_not_called()


@pytest.mark.asyncio
async def test_fresh_failed_article_still_retries_and_publishes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """23:59 old: the retry keeps working and the summary is stored."""
    now = datetime.now(UTC)
    article = _article(now, age_hours=23 + 59 / 60, collected_hours=1)

    session, publish = await _run(monkeypatch, article)

    assert article.status == "summarized"
    assert any(isinstance(obj, Summary) for obj in session.added)
    publish.assert_called_once()


def _select_ids(monkeypatch: pytest.MonkeyPatch, article: Article) -> list[int]:
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    monkeypatch.setattr(settings, "failed_retry_window_hours", 48)
    engine = create_engine("sqlite://")
    Article.__table__.create(engine)
    with Session(engine) as session:
        session.add(article)
        session.commit()
        rows = session.execute(build_processing_query(10)).scalars().all()
        return [row.id for row in rows]


def test_failed_article_within_retry_window_is_selected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """47h since collection: still inside the 48h retry window."""
    now = datetime.now(UTC)
    article = _article(now, age_hours=47.5, collected_hours=47)

    assert _select_ids(monkeypatch, article) == [1]


def test_failed_article_outside_retry_window_is_not_selected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """49h since collection: the retry window is closed."""
    now = datetime.now(UTC)
    article = _article(now, age_hours=49.5, collected_hours=49)

    assert _select_ids(monkeypatch, article) == []


def test_successful_article_is_not_reselected(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only collected and failed rows enter the queue; a success never repeats."""
    now = datetime.now(UTC)
    article = _article(now, status="summarized", age_hours=1, collected_hours=1)

    assert _select_ids(monkeypatch, article) == []
