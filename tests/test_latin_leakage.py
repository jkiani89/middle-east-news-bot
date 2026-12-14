import logging
import re
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ai.persian_lint import (
    bounded_latin_tokens,
    detect_latin_leakage,
    latin_leakage_tokens,
)
from app.ai.provider import MockAIProvider
from app.ai.summarizer import (
    NewsAnalysis,
    _build_language_repair_prompt,
    _repair_field_decision,
    analyze_article,
)
from app.config import settings
from app.database.models import Article
from app.processors.pipeline import (
    DECISION_ARABIC_RESIDUE,
    DECISION_LATIN_LEAKAGE,
    FINAL_STATUS_BLOCKED,
    FINAL_STATUS_LATIN_LEAKAGE,
    decide_final_status,
    process_collected_articles,
)


def _canned(mixed: bool = True) -> dict:
    tail = " ندmam" if mixed else ""
    return {
        "is_relevant": True,
        "is_injection_attempt": False,
        "categories": ["DIP"],
        "event_title": "Riyadh diplomatic meeting",
        "headline_fa": (
            "نشست دیپلماتیک مقام‌های ارشد در ریاض برای بررسی امنیت منطقه‌ای"
            + tail
        ),
        "summary_fa": (
            "به گزارش منابع رسمی، وزیران امور خارجه در ریاض گردهم آمدند و "
            "درباره امنیت منطقه و ادامه گفت‌وگوها رایزنی کردند."
            + tail
        ),
        "countries": ["عربستان سعودی"],
        "actors": ["وزیران امور خارجه"],
        "location": "Riyadh",
        "importance": 4,
        "verification_status": "confirmed",
    }


def test_latin_leakage_detects_glued_tokens() -> None:
    assert latin_leakage_tokens("پاسخ ندmam.") == ["ندmam"]
    assert latin_leakage_tokens("آسیبی نرسmemod.") == ["نرسmemod"]
    assert latin_leakage_tokens("خوانdند") == ["خوانdند"]
    assert latin_leakage_tokens("جرusalem پست") == ["جرusalem"]
    assert latin_leakage_tokens("دنی دانon") == ["دانon"]
    assert latin_leakage_tokens("سعیدResponseWriter") == ["سعیدResponseWriter"]


def test_latin_leakage_ignores_standalone_latin() -> None:
    assert latin_leakage_tokens("USA NATO TASS UKMTO") == []
    assert latin_leakage_tokens("MQ-9 E-1") == []
    assert latin_leakage_tokens("ClashReport،") == []
    assert latin_leakage_tokens("جی‌دی ونس") == []


def test_latin_leakage_zwnj_is_removed() -> None:
    assert latin_leakage_tokens("سعید\u200cResponseWriter") == ["سعیدResponseWriter"]


def test_latin_leakage_boundary_cases() -> None:
    assert latin_leakage_tokens("ند mam") == []
    assert latin_leakage_tokens("ند,mam") == []
    assert latin_leakage_tokens("ند1mam") == []
    assert latin_leakage_tokens("ندMAM") == ["ندMAM"]
    assert latin_leakage_tokens("") == []


def test_detect_latin_leakage_modes() -> None:
    result = detect_latin_leakage("تیتر", "پاسخ ندmam", mode="off")
    assert result["detected"] is False
    assert result["blocking"] is False
    assert result["level"] == "none"
    assert result["signals"]["mixed_tokens"] == []

    result = detect_latin_leakage("تیتر", "پاسخ ندmam", mode="log")
    assert result["detected"] is True
    assert result["blocking"] is False
    assert result["level"] == "log"

    result = detect_latin_leakage("تیتر", "پاسخ ندmam", mode="warn")
    assert result["detected"] is True
    assert result["blocking"] is False
    assert result["level"] == "warn"

    result = detect_latin_leakage("تیتر", "پاسخ ندmam", mode="block")
    assert result["detected"] is True
    assert result["blocking"] is True
    assert result["level"] == "block"

    result = detect_latin_leakage("تیتر", "پاسخ نداده", mode="block")
    assert result["detected"] is False
    assert result["blocking"] is False


def test_bounded_latin_tokens_limits_count_and_length() -> None:
    tokens = ["ن" + "a" * 60] + [f"نx{index}" for index in range(10)]
    bounded = bounded_latin_tokens(tokens)

    assert len(bounded) == 6
    assert all(len(token) <= 40 for token in bounded)
    assert bounded_latin_tokens([]) == []


def test_repair_candidate_with_latin_is_rejected() -> None:
    accepted, reason = _repair_field_decision(
        "پاسخ رسمی دولت به گزارش خبرگزاری درباره رویداد منطقه‌ای ندmam بود.",
        "پاسخ رسمی دولت به گزارش خبرگزاری درباره رویداد منطقه‌ای ندmam بود.",
        "",
        set(),
    )
    assert accepted is False
    assert reason == "still_latin_leakage"


def test_repair_candidate_without_latin_is_accepted() -> None:
    accepted, reason = _repair_field_decision(
        "پاسخ رسمی دولت به گزارش خبرگزاری درباره رویداد منطقه‌ای ندmam بود.",
        "پاسخ رسمی دولت به گزارش خبرگزاری درباره رویداد منطقه‌ای نداد بود.",
        "",
        set(),
    )
    assert accepted is True
    assert reason == "accepted"


def test_off_mode_omits_latin_repair_hint_and_gate() -> None:
    current = "پاسخ رسمی دولت به گزارش خبرگزاری درباره رویداد منطقه‌ای ندmam بود."

    rejected, reason = _repair_field_decision(
        current, current, "", set(), latin_leakage_mode="block"
    )
    assert rejected is False
    assert reason == "still_latin_leakage"

    accepted, reason = _repair_field_decision(
        current, current, "", set(), latin_leakage_mode="off"
    )
    assert accepted is True
    assert reason == "accepted"

    analysis = NewsAnalysis.model_construct(
        is_relevant=True,
        categories=["POL"],
        event_title="Test",
        headline_fa="عنوان فارسی",
        summary_fa=current,
        countries=[],
        actors=[],
        location=None,
        importance=3,
        verification_status="unconfirmed",
        is_injection_attempt=False,
    )
    prompt = _build_language_repair_prompt(
        analysis, {"signals": {}}, "Title", "Body", latin_leakage_mode="off"
    )
    assert "mixed with Latin letters" not in prompt


def test_latin_repair_hint_applies_token_bounds() -> None:
    long_token = "ن" + "a" * 60
    tokens = " ".join([long_token] + [f"نx{index}" for index in range(10)])
    analysis = NewsAnalysis.model_construct(
        is_relevant=True,
        categories=["POL"],
        event_title="Test",
        headline_fa="عنوان فارسی",
        summary_fa=f"متن فارسی درباره رویداد {tokens}",
        countries=[],
        actors=[],
        location=None,
        importance=3,
        verification_status="unconfirmed",
        is_injection_attempt=False,
    )
    prompt = _build_language_repair_prompt(analysis, {"signals": {}}, "Title", "Body")
    hint_match = re.search(r"mixed with Latin letters \((.*?)\) that must", prompt)
    assert hint_match is not None
    hint = hint_match.group(1)

    assert "ن" + "a" * 39 in hint
    assert "a" * 40 not in hint
    assert "نx4" in hint
    assert "نx5" not in hint


def test_decide_final_status_latin_leakage() -> None:
    decision = decide_final_status(
        is_injection_attempt=False,
        editorial_exclusion=None,
        matched_topics=[object()],
        is_relevant=True,
        has_nexus=True,
        primary_actor=True,
        number_blocking=False,
        number_check_mode="log",
        residue_blocking=False,
        latin_leakage_blocking=True,
    )
    assert decision.status == FINAL_STATUS_LATIN_LEAKAGE
    assert decision.reason == DECISION_LATIN_LEAKAGE


def test_arabic_residue_wins_when_both_detectors_block() -> None:
    decision = decide_final_status(
        is_injection_attempt=False,
        editorial_exclusion=None,
        matched_topics=[object()],
        is_relevant=True,
        has_nexus=True,
        primary_actor=True,
        number_blocking=False,
        number_check_mode="log",
        residue_blocking=True,
        latin_leakage_blocking=True,
    )
    assert decision.status == FINAL_STATUS_BLOCKED
    assert decision.reason == DECISION_ARABIC_RESIDUE


@pytest.mark.asyncio
async def test_off_mode_does_not_detect_or_record(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "latin_leakage_mode", "off")
    provider = MockAIProvider(canned_response=_canned())

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]

    assert "latin_leakage" not in meta
    assert "latin_leakage_after" not in meta


@pytest.mark.asyncio
async def test_warn_mode_logs_without_blocking(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(settings, "latin_leakage_mode", "warn")
    provider = MockAIProvider(canned_response=_canned())

    with caplog.at_level(logging.WARNING, logger="app.ai.summarizer"):
        analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["latin_leakage"]["level"] == "warn"
    assert meta["latin_leakage"]["blocking"] is False
    assert meta["attempts"] == 0
    assert "Latin script leakage (WARN only, no publish effect)" in caplog.text


async def _run_pipeline(monkeypatch: pytest.MonkeyPatch, mode: str) -> Article:
    monkeypatch.setattr(settings, "latin_leakage_mode", mode)
    article = Article(
        id=401,
        source_id=1,
        title="Diplomatic meeting in Riyadh",
        original_url="https://example.com/riyadh",
        canonical_url="https://example.com/riyadh",
        original_text="Foreign ministers met in Riyadh to discuss regional security.",
        status="collected",
    )

    session = AsyncMock()
    session.add = MagicMock()
    articles = MagicMock()
    articles.all.return_value = [article]
    empty = MagicMock()
    empty.all.return_value = []
    empty.first.return_value = None
    session.scalars.side_effect = [articles, empty, empty]
    execute_mock = MagicMock()
    execute_mock.all.return_value = [(1, "Test Source")]
    session.execute.return_value = execute_mock

    provider = MockAIProvider(canned_response=_canned())
    count = await process_collected_articles(session, limit=10, provider=provider)

    assert count == 1
    assert session.commit.called
    return article


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["off", "log", "warn"])
async def test_pipeline_does_not_block_in_non_block_modes(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    article = await _run_pipeline(monkeypatch, mode)

    assert article.status == "summarized"
    if mode == "off":
        assert "latin_leakage" not in (article.ai_payload or {})
    else:
        assert article.ai_payload["latin_leakage"]["blocking"] is False


@pytest.mark.asyncio
async def test_pipeline_blocks_persistent_latin_leakage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    article = await _run_pipeline(monkeypatch, "block")

    assert article.status == "latin_leakage_blocked"
    assert article.ai_payload["final_status"] == "latin_leakage_blocked"
    assert article.ai_payload["latin_leakage"]["blocking"] is True
