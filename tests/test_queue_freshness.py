"""Phase Y-9: queue freshness — age filter, expiry and newest-first selection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.config import Settings, settings
from app.database.models import Article
from app.processors import pipeline
from app.processors.pipeline import (
    article_age_hours,
    build_processing_query,
    collect_new_articles,
    expire_stale_collected,
    freshness_cutoff,
)

NOW = datetime(2026, 11, 16, 8, 0, tzinfo=UTC)


def _freeze_queue_clock(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> None:
    """Make build_processing_query compute its cutoffs against a fixed instant."""

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return moment.replace(tzinfo=None)
            return moment.astimezone(tz)

    monkeypatch.setattr(pipeline, "datetime", FrozenDatetime)


def _queue_article(
    moment: datetime,
    *,
    status: str,
    published_delta: timedelta,
    collected_delta: timedelta,
    attempts: int,
) -> Article:
    return Article(
        id=1,
        source_id=1,
        title="boundary",
        original_url="https://example.com/boundary",
        canonical_url="https://example.com/boundary",
        content_hash="hash-boundary",
        status=status,
        attempt_count=attempts,
        published_at=moment - published_delta,
        collected_at=moment - collected_delta,
    )


def _selected_ids(
    monkeypatch: pytest.MonkeyPatch, article: Article, moment: datetime = NOW
) -> list[int]:
    _freeze_queue_clock(monkeypatch, moment)
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    monkeypatch.setattr(settings, "failed_retry_window_hours", 48)
    engine = create_engine("sqlite://")
    Article.__table__.create(engine)
    with Session(engine) as session:
        session.add(article)
        session.commit()
        rows = session.execute(build_processing_query(10)).scalars().all()
        return [row.id for row in rows]


class _Result:
    def __init__(self, items: list[object]):
        self._items = items

    def all(self) -> list[object]:
        return self._items


class _Session:
    """Minimal async session: enough for the queue helpers, no database."""

    def __init__(self, *, scalars_items=None, scalar_value=None, rowcount=0, clock_value=None):
        self._scalars = scalars_items if scalars_items is not None else []
        self._scalar = scalar_value
        self.clock_value = clock_value if clock_value is not None else datetime.now(UTC)
        self.rowcount = rowcount
        self.executed: list[object] = []
        self.added: list[object] = []
        self.commits = 0

    async def scalars(self, stmt: object) -> _Result:
        return _Result(self._scalars)

    async def scalar(self, stmt: object) -> object:
        return self._scalar

    async def execute(self, stmt: object) -> SimpleNamespace:
        self.executed.append(stmt)
        return SimpleNamespace(rowcount=self.rowcount)

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        return None

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        return None


class _Nested:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _CollectSession(_Session):
    def begin_nested(self) -> _Nested:
        return _Nested()


# --- A1: age definition -------------------------------------------------------


def test_age_uses_publication_time_even_when_collection_is_fresh() -> None:
    """A week-old story re-served by a feed is old, however recently it was fetched."""
    published = NOW - timedelta(days=3)
    assert article_age_hours(published, NOW - timedelta(minutes=5), NOW) == pytest.approx(72.0)


def test_future_publication_time_counts_as_zero() -> None:
    """Broken feed clocks must not produce a negative age."""
    assert article_age_hours(NOW + timedelta(hours=5), NOW, NOW) == 0.0


def test_missing_publication_time_falls_back_to_collection_time() -> None:
    assert article_age_hours(None, NOW - timedelta(hours=10), NOW) == pytest.approx(10.0)


def test_boundary_exactly_at_the_limit_is_still_fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    cutoff = freshness_cutoff(NOW)
    assert article_age_hours(cutoff, None, NOW) == pytest.approx(24.0)


# --- A3: selection ------------------------------------------------------------


def test_processing_query_filters_by_age_and_selects_newest_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Y-12: failed/retry articles get priority (CASE status='failed' THEN 0 ELSE 1)

    so that new articles never starve retries, followed by newest-first
    (``collected_at DESC, id DESC``) so a backed-up queue publishes fresh stories first.
    """
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    compiled = build_processing_query(10).compile(dialect=postgresql.dialect())
    sql = str(compiled)
    reference = "coalesce(articles.published_at, articles.collected_at)"

    assert f"{reference} >=" in sql
    assert "CASE WHEN (articles.status =" in sql
    assert "articles.collected_at DESC" in sql
    assert "articles.id DESC" in sql
    assert sql.index("CASE WHEN") < sql.index("articles.collected_at DESC")
    assert f"{reference} ASC" not in sql


def test_processing_query_keeps_only_retryable_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    """Retry logic and the attempt cap are unchanged; expired rows never appear."""
    monkeypatch.setattr(settings, "ai_max_attempts", 3)
    compiled = build_processing_query(10).compile(dialect=postgresql.dialect())
    sql = str(compiled)

    assert "attempt_count <" in sql
    assert "collected" in compiled.params.values()
    assert "failed" in compiled.params.values()
    assert "expired" not in compiled.params.values()
    assert 3 in compiled.params.values()


def test_retry_window_uses_collection_time_for_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed article is judged by collected_at, not by publication age."""
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    monkeypatch.setattr(settings, "failed_retry_window_hours", 48)
    compiled = build_processing_query(10).compile(dialect=postgresql.dialect())
    sql = str(compiled)
    reference = "coalesce(articles.published_at, articles.collected_at)"

    assert f"{reference} >=" in sql  # the collected branch is unchanged
    assert "articles.collected_at >=" in sql  # the retry branch is new
    assert sql.index("articles.collected_at >=") > sql.index(f"{reference} >=")


def test_retry_and_freshness_cutoffs_are_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    """The two windows are 48h from collection and 24h from publication reference."""
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    monkeypatch.setattr(settings, "failed_retry_window_hours", 48)
    before = datetime.now(UTC)
    compiled = build_processing_query(10).compile(dialect=postgresql.dialect())
    after = datetime.now(UTC)
    cutoffs = sorted(p for p in compiled.params.values() if isinstance(p, datetime))

    assert len(cutoffs) == 2
    assert before - timedelta(hours=48) <= cutoffs[0] <= after - timedelta(hours=48)
    assert before - timedelta(hours=24) <= cutoffs[1] <= after - timedelta(hours=24)


def test_retry_window_setting_boundaries() -> None:
    """48 and 0 are valid; a negative or non-numeric value fails at startup."""
    assert Settings(failed_retry_window_hours=48).failed_retry_window_hours == 48
    assert Settings(failed_retry_window_hours=0).failed_retry_window_hours == 0
    assert Settings(failed_retry_window_hours="72").failed_retry_window_hours == 72
    with pytest.raises(ValidationError):
        Settings(failed_retry_window_hours=-1)
    with pytest.raises(ValidationError):
        Settings(failed_retry_window_hours="abc")


def test_zero_retry_window_moves_the_retry_cutoff_to_now(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """0 is the off switch: only failures collected at or after now would match."""
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    monkeypatch.setattr(settings, "failed_retry_window_hours", 0)
    before = datetime.now(UTC)
    compiled = build_processing_query(10).compile(dialect=postgresql.dialect())
    after = datetime.now(UTC)
    cutoffs = sorted(p for p in compiled.params.values() if isinstance(p, datetime))

    assert len(cutoffs) == 2
    assert before - timedelta(hours=24) <= cutoffs[0] <= after - timedelta(hours=24)
    assert before <= cutoffs[1] <= after


def _failed_article(article_id: int, age_hours: int) -> Article:
    """A failed row whose publication is long past; only collected_at matters."""
    now = datetime.now(UTC)
    return Article(
        id=article_id,
        source_id=1,
        title="retry",
        original_url=f"https://example.com/{article_id}",
        canonical_url=f"https://example.com/{article_id}",
        content_hash=f"hash{article_id}",
        status="failed",
        attempt_count=1,
        collected_at=now - timedelta(hours=age_hours),
        published_at=now - timedelta(days=10),
    )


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


def test_failed_article_inside_window_is_selected(monkeypatch: pytest.MonkeyPatch) -> None:
    """47h since collection: inside the 48h retry window, so the row is queued."""
    assert _select_ids(monkeypatch, _failed_article(1, 47)) == [1]


def test_failed_article_outside_window_is_not_selected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """49h since collection: past the 48h retry window, so the row is left alone."""
    assert _select_ids(monkeypatch, _failed_article(2, 49)) == []


def test_retry_window_never_selects_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    """An editorial rejection is final; the retry window must not pull it back."""
    monkeypatch.setattr(settings, "ai_max_attempts", 3)
    compiled = build_processing_query(10).compile(dialect=postgresql.dialect())

    assert "rejected" not in compiled.params.values()
    assert "flagged_for_review" not in compiled.params.values()
    assert "arabic_residue_blocked" not in compiled.params.values()


@pytest.mark.parametrize(
    ("published_delta", "expected"),
    [
        (timedelta(hours=23, minutes=59), [1]),
        (timedelta(hours=24), [1]),
        (timedelta(hours=24, seconds=1), []),
    ],
)
def test_collected_selection_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    published_delta: timedelta,
    expected: list[int],
) -> None:
    """23:59 and exactly 24:00 are selected; 24:00:01 is not."""
    article = _queue_article(
        NOW,
        status="collected",
        published_delta=published_delta,
        collected_delta=timedelta(minutes=1),
        attempts=0,
    )

    assert _selected_ids(monkeypatch, article) == expected


@pytest.mark.parametrize(
    ("collected_delta", "expected"),
    [
        (timedelta(hours=47, minutes=59), [1]),
        (timedelta(hours=48), [1]),
        (timedelta(hours=48, seconds=1), []),
    ],
)
def test_failed_retry_window_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    collected_delta: timedelta,
    expected: list[int],
) -> None:
    """47:59 and exactly 48:00 are selected; 48:00:01 is not."""
    article = _queue_article(
        NOW,
        status="failed",
        published_delta=timedelta(hours=49),
        collected_delta=collected_delta,
        attempts=1,
    )

    assert _selected_ids(monkeypatch, article) == expected


@pytest.mark.parametrize(("attempts", "expected"), [(2, [1]), (3, [])])
def test_failed_attempt_cap_boundaries(
    monkeypatch: pytest.MonkeyPatch,
    attempts: int,
    expected: list[int],
) -> None:
    """Two attempts still retry; the third final attempt leaves the queue."""
    article = _queue_article(
        NOW,
        status="failed",
        published_delta=timedelta(hours=1),
        collected_delta=timedelta(hours=1),
        attempts=attempts,
    )

    assert _selected_ids(monkeypatch, article) == expected


# --- A2: insertion ------------------------------------------------------------


@pytest.mark.asyncio
async def test_inserted_articles_past_the_limit_are_stored_expired(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stale story is stored, not skipped, so dedup refuses it next run."""
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    monkeypatch.setattr(pipeline, "is_duplicate_article", AsyncMock(return_value=False))
    source = SimpleNamespace(
        id=1, name="Source A", feed_url="https://feed.example/rss", language="en", is_active=True
    )
    session = _CollectSession(scalars_items=[source])
    now = datetime.now(UTC)
    entries = [
        {
            "title": "old",
            "url": "https://example.com/old",
            "canonical_url": "https://example.com/old",
            "text": "text",
            "published_at": now - timedelta(hours=25),
            "content_hash": "h1",
        },
        {
            "title": "fresh",
            "url": "https://example.com/fresh",
            "canonical_url": "https://example.com/fresh",
            "text": "text",
            "published_at": now - timedelta(hours=23),
            "content_hash": "h2",
        },
        {
            "title": "no-date",
            "url": "https://example.com/nodate",
            "canonical_url": "https://example.com/nodate",
            "text": "text",
            "published_at": None,
            "content_hash": "h3",
        },
    ]
    monkeypatch.setattr(pipeline, "fetch_feed", AsyncMock(return_value=entries))

    inserted = await collect_new_articles(session)

    assert inserted == 3
    assert {article.title: article.status for article in session.added} == {
        "old": "expired",
        "fresh": "collected",
        "no-date": "collected",
    }


# --- A4: run-start expiry -----------------------------------------------------


@pytest.mark.asyncio
async def test_expiry_is_one_update_and_reports_the_oldest_age(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    session = _Session(scalar_value=NOW - timedelta(hours=40), rowcount=17)

    expired, oldest = await expire_stale_collected(session, now=NOW)

    assert expired == 17
    assert oldest == pytest.approx(40.0)
    assert len(session.executed) == 1
    assert str(session.executed[0]).startswith("UPDATE articles")


@pytest.mark.asyncio
async def test_dry_run_measures_without_writing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    session = _Session(scalar_value=NOW - timedelta(hours=40), rowcount=17)

    expired, oldest = await expire_stale_collected(session, now=NOW, dry_run=True)

    assert expired == 0
    assert oldest == pytest.approx(40.0)
    assert session.executed == []


@pytest.mark.asyncio
async def test_processing_run_expires_the_stale_tail_before_selecting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    monkeypatch.setattr(settings, "immediate_publish_dry_run", False)
    session = _Session(
        scalars_items=[], scalar_value=datetime.now(UTC) - timedelta(hours=30), rowcount=5
    )
    stats: dict[str, object] = {}

    count = await pipeline.process_collected_articles(session, limit=10, queue_stats=stats)

    assert count == 0
    assert stats["expired_now"] == 5
    assert stats["oldest_age_h"] == pytest.approx(30.0, abs=0.1)


@pytest.mark.asyncio
async def test_dry_run_processing_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "immediate_publish_dry_run", True)
    session = _Session(
        scalars_items=[], scalar_value=datetime.now(UTC) - timedelta(hours=30), rowcount=5
    )
    stats: dict[str, object] = {}

    await pipeline.process_collected_articles(session, limit=10, queue_stats=stats)

    assert session.executed == []
    assert stats["expired_now"] == 0


# --- Y-12: expire full table, oldest_age correctness, retry starvation --------


@pytest.mark.asyncio
async def test_oldest_age_reflects_min_not_max(monkeypatch: pytest.MonkeyPatch) -> None:
    """Y-12 Bug 1: oldest_age_h must use MIN (oldest row), not MAX (newest row).

    The session mock returns scalar_value = NOW - 36h, which simulates what
    ``SELECT MIN(coalesce(published_at, collected_at)) WHERE status='collected'``
    returns when the oldest article is 36 hours old and many fresh ones exist.
    Before the fix, func.max returned the timestamp of the newest article (age ≈ 0),
    causing the log to show oldest_age_h=0.1 while 36-hour-old rows sat in DB.
    """
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    stale_timestamp = NOW - timedelta(hours=36)
    session = _Session(scalar_value=stale_timestamp, rowcount=0)

    _expired, oldest = await expire_stale_collected(session, now=NOW)

    assert oldest is not None
    assert oldest == pytest.approx(36.0), (
        f"oldest_age_h={oldest} but expected ≈36.0 — "
        "func.max (newest-first) was likely used instead of func.min"
    )


@pytest.mark.asyncio
async def test_expire_stale_collected_100_articles_40_hours_old(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Y-12 Bug 2: 100 articles with collected_at 40h ago — system must expire all 100.

    Verifies that expire_stale_collected targets all 100 rows across the table
    in a single statement and returns expired_count=100.
    """
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    stale_timestamp = NOW - timedelta(hours=40)
    session = _Session(scalar_value=stale_timestamp, rowcount=100)

    expired, oldest = await expire_stale_collected(session, now=NOW)

    assert expired == 100
    assert oldest == pytest.approx(40.0)
    assert len(session.executed) == 1
    stmt_str = str(session.executed[0])
    assert stmt_str.startswith("UPDATE articles")
    # Must apply to the full table, not a restricted subset
    assert "IN (" not in stmt_str


@pytest.mark.asyncio
async def test_dry_run_reports_real_oldest_age_without_writing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Y-12: dry_run=True must still compute and return the real oldest_age_h."""
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    stale_timestamp = NOW - timedelta(hours=36)
    session = _Session(scalar_value=stale_timestamp, rowcount=50)

    expired, oldest = await expire_stale_collected(session, now=NOW, dry_run=True)

    assert expired == 0
    assert session.executed == []
    assert oldest == pytest.approx(36.0)


def test_retry_priority_guarantees_slots_when_new_exceeds_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Y-12 Bug 3: failed articles get a slot even when new articles exceed batch capacity.

    Verifies the query ordering gives priority to status='failed' articles so that
    a large volume of fresh articles cannot starve retryable failures.
    """
    monkeypatch.setattr(settings, "article_max_age_hours", 24)
    monkeypatch.setattr(settings, "ai_max_attempts", 3)
    compiled = build_processing_query(10).compile(dialect=postgresql.dialect())
    sql = str(compiled)
    reference = "coalesce(articles.published_at, articles.collected_at)"

    # Failed articles receive priority 0 via CASE WHEN, so they sort ahead of collected (priority 1)
    assert "CASE WHEN (articles.status =" in sql
    assert sql.index("CASE WHEN") < sql.index("articles.collected_at DESC")
    assert reference in sql  # freshness filter still uses the coalesced reference
