"""Phase A: the Arabic-residue gate honours the off/log/warn/block contract.

The detector is report-only by design. Only ``block`` may stop an article. ``log`` and
``warn`` record the finding and leave publishing to the other gates. ``off`` disables the
gate, its repair hint and its ``ai_payload`` key.

These are pipeline-level tests: the unit result of ``decide_final_status`` is covered
elsewhere, and a mode contract that only exists in a helper would not prove anything.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.ai.provider import MockAIProvider
from app.config import settings
from app.database.models import Article
from app.processors.pipeline import process_collected_articles

# Two Arabic function words plus «ال»-shaped tokens: the documented blocking rule.
ARABIC_LEAKY = {
    "is_relevant": True,
    "is_injection_attempt": False,
    "categories": ["DIP"],
    "event_title": "Riyadh diplomatic meeting",
    "headline_fa": "نشست دیپلماتیک مقام‌های ارشد در ریاض",
    "summary_fa": (
        "به گزارش منابع، المستشاره القانونیه التی قال خلال الاجتماع "
        "درباره امنیت منطقه صحبت کرد."
    ),
    "countries": ["عربستان سعودی"],
    "actors": ["وزیران امور خارجه"],
    "location": "Riyadh",
    "importance": 4,
    "verification_status": "confirmed",
}

ARABIC_AND_LATIN = {
    **ARABIC_LEAKY,
    "summary_fa": ARABIC_LEAKY["summary_fa"] + " پاسخ ندmam بود.",
}

LATIN_ONLY = {
    **ARABIC_LEAKY,
    "summary_fa": (
        "به گزارش منابع، وزیران امور خارجه در ریاض درباره امنیت منطقه "
        "رایزنی کردند ندmam."
    ),
}


async def _run(monkeypatch: pytest.MonkeyPatch, **modes) -> Article:
    both = bool(modes.pop("_both", False))
    latin_only = bool(modes.pop("_latin", False))
    for key, value in modes.items():
        monkeypatch.setattr(settings, key, value)

    article = Article(
        id=701,
        source_id=1,
        title="Diplomatic meeting in Riyadh",
        original_url="https://example.com/riyadh",
        canonical_url="https://example.com/riyadh",
        original_text="Foreign ministers met in Riyadh to discuss regional security.",
        status="collected",
    )
    session = AsyncMock()
    session.clock_value = datetime.now(UTC)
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

    if both:
        payload = ARABIC_AND_LATIN
    elif latin_only:
        payload = LATIN_ONLY
    else:
        payload = ARABIC_LEAKY
    provider = MockAIProvider(canned_response=payload)

    count = await process_collected_articles(session, limit=10, provider=provider)
    assert count == 1
    return article


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["off", "log", "warn"])
async def test_arabic_gate_does_not_park_outside_block(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    article = await _run(
        monkeypatch, arabic_residue_mode=mode, latin_leakage_mode="log"
    )

    assert article.status == "summarized"
    assert article.ai_payload["final_status"] == "publish"
    if mode == "off":
        assert "arabic_residue" not in article.ai_payload
    else:
        # Recorded, and still reported as blocking; only the decision ignores it.
        assert article.ai_payload["arabic_residue"]["blocking"] is True
        # P0: the effective policy travels with the finding, so reports can tell a
        # parked article from a published one that merely carries the record.
        assert article.ai_payload["arabic_residue"]["policy"] == mode


@pytest.mark.asyncio
async def test_arabic_gate_parks_in_block_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    article = await _run(
        monkeypatch, arabic_residue_mode="block", latin_leakage_mode="log"
    )

    assert article.status == "arabic_residue_blocked"
    assert article.ai_payload["final_status_reason"] == "arabic_residue"


@pytest.mark.asyncio
async def test_warn_mode_logs_without_blocking(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="app.processors.pipeline"):
        article = await _run(
            monkeypatch, arabic_residue_mode="warn", latin_leakage_mode="log"
        )

    assert article.status == "summarized"
    assert "Arabic residue (WARN only, no publish effect)" in caplog.text


@pytest.mark.asyncio
async def test_latin_block_still_parks_when_arabic_is_log(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The two gates stay independent: a passing Arabic gate cannot hide Latin."""
    article = await _run(
        monkeypatch, arabic_residue_mode="log", latin_leakage_mode="block", _latin=True
    )

    assert article.status == "latin_leakage_blocked"
    assert article.ai_payload["latin_leakage"]["blocking"] is True


@pytest.mark.asyncio
async def test_arabic_wins_when_both_gates_block(monkeypatch: pytest.MonkeyPatch) -> None:
    article = await _run(
        monkeypatch, arabic_residue_mode="block", latin_leakage_mode="block", _both=True
    )

    assert article.status == "arabic_residue_blocked"
    assert article.ai_payload["latin_leakage"]["blocking"] is True


@pytest.mark.asyncio
async def test_off_disables_the_arabic_repair_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    """``off`` turns the detector off, so no Arabic repair call is spent."""
    monkeypatch.setattr(settings, "arabic_residue_mode", "off")
    provider = MockAIProvider(canned_response=ARABIC_LEAKY)

    from app.ai.summarizer import analyze_article

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]

    assert meta["arabic_residue_mode"] == "off"
    assert meta["attempts"] == 0
    assert meta["blocking_before"] is False
