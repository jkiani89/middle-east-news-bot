"""Phase 15 policy A: an item with no source body is parked, never summarised.

A headline-only item cannot be summarised faithfully — the model would have to invent
the story body. The policy is a configuration switch (``title_only_mode``), defaulting to
the old behaviour so the rollout is reversible without a code revert.
"""

from __future__ import annotations

import pytest

from app.config import settings
from app.processors import pipeline
from app.processors.pipeline import _ConcurrentAnalysis, should_flag_title_only


class _Article:
    def __init__(self, text: str) -> None:
        self.id = 1
        self.source_id = 1
        self.title = "عنوان خبر"
        self.original_text = text


def test_the_switch_defaults_to_the_existing_behaviour() -> None:
    assert settings.title_only_mode == "publish"


def test_flag_mode_only_matches_a_body_less_item() -> None:
    assert should_flag_title_only("flag", "") is True
    assert should_flag_title_only("flag", "   \n ") is True
    assert should_flag_title_only("flag", "متن واقعی خبر") is False


def test_publish_mode_and_unknown_values_keep_the_old_behaviour() -> None:
    assert should_flag_title_only("publish", "") is False
    assert should_flag_title_only(None, "") is False
    assert should_flag_title_only("", "") is False
    assert should_flag_title_only("FLAG", "") is True  # case/space insensitive
    assert should_flag_title_only(" flag ", "") is True


@pytest.mark.asyncio
async def test_title_only_item_is_parked_without_spending_a_model_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_hydration(article: object) -> None:
        return None

    async def model_must_not_run(**kwargs: object) -> object:
        raise AssertionError("a title-only item must not reach the model")

    monkeypatch.setattr(pipeline, "_hydrate_article_body", no_hydration)
    monkeypatch.setattr(pipeline, "analyze_article", model_must_not_run)
    monkeypatch.setattr(settings, "title_only_mode", "flag")

    analysis = _ConcurrentAnalysis([], object(), {})
    attempt = await analysis._attempt(_Article(""))

    assert attempt.skipped_title_only is True
    assert attempt.result is None
    assert attempt.error is None


@pytest.mark.asyncio
async def test_a_recovered_body_is_analysed_normally(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hydration runs first: a body fetched in this run must not be parked."""
    async def hydrate(article: _Article) -> None:
        article.original_text = "متن کاملی که همین حالا استخراج شد."

    sentinel = object()
    calls: list[dict[str, object]] = []

    async def fake_analyze(**kwargs: object) -> object:
        calls.append(kwargs)
        return sentinel

    monkeypatch.setattr(pipeline, "_hydrate_article_body", hydrate)
    monkeypatch.setattr(pipeline, "analyze_article", fake_analyze)
    monkeypatch.setattr(settings, "title_only_mode", "flag")

    analysis = _ConcurrentAnalysis([], object(), {})
    attempt = await analysis._attempt(_Article(""))

    assert attempt.skipped_title_only is False
    assert attempt.result is sentinel
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_publish_mode_still_analyses_a_body_less_item(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_hydration(article: object) -> None:
        return None

    sentinel = object()

    async def fake_analyze(**kwargs: object) -> object:
        return sentinel

    monkeypatch.setattr(pipeline, "_hydrate_article_body", no_hydration)
    monkeypatch.setattr(pipeline, "analyze_article", fake_analyze)
    monkeypatch.setattr(settings, "title_only_mode", "publish")

    analysis = _ConcurrentAnalysis([], object(), {})
    attempt = await analysis._attempt(_Article(""))

    assert attempt.skipped_title_only is False
    assert attempt.result is sentinel
