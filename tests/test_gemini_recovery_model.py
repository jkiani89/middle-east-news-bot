"""Phase D: the second language-repair attempt uses a different Gemini model.

The production path builds a second ``GeminiProvider`` from a model attempt 1 did not
spend. These tests replace the provider class with a controlled fake, so no API call,
key or network access is involved, and they prove three things the helper tests cannot:
the constructor is reached, the model differs, and the metadata records which model
answered.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.ai import summarizer as summarizer_module
from app.ai.summarizer import analyze_article
from app.config import settings

LATIN_GLUE = "ندmam"


def _canned(mixed: bool) -> dict[str, Any]:
    tail = f" {LATIN_GLUE}." if mixed else "."
    return {
        "is_relevant": True,
        "is_injection_attempt": False,
        "categories": ["DIP"],
        "event_title": "Riyadh diplomatic meeting",
        "headline_fa": "نشست دیپلماتیک مقام‌های ارشد در ریاض",
        "summary_fa": (
            "به گزارش منابع، وزیران امور خارجه در ریاض درباره امنیت منطقه رایزنی کردند"
            + tail
        ),
        "countries": ["عربستان سعودی"],
        "actors": ["وزیران امور خارجه"],
        "location": "Riyadh",
        "importance": 4,
        "verification_status": "confirmed",
    }


class FakeGeminiProvider:
    """Controlled stand-in for ``GeminiProvider``: no network, records every instance."""

    created: list[FakeGeminiProvider] = []
    shared: list[dict[str, Any]] = []

    def __init__(
        self,
        primary_model: str,
        fallback_model: str | None = None,
        enable_fallback: bool = True,
        **_: Any,
    ) -> None:
        self.primary_model = primary_model
        self.fallback_model = fallback_model
        self.enable_fallback = enable_fallback
        self._responses: list[dict[str, Any]] = []
        self.calls = 0
        FakeGeminiProvider.created.append(self)

    @property
    def model_name(self) -> str:
        return self.primary_model

    def queue(self, *responses: dict[str, Any]) -> None:
        self._responses.extend(responses)

    async def generate_json(self, prompt: str, system_instruction=None, **kwargs: Any) -> dict:
        self.calls += 1
        if self._responses:
            return self._responses.pop(0)
        # The recovery provider is built inside the code under test, so its answers
        # come from the shared queue instead of an instance queue.
        return FakeGeminiProvider.shared.pop(0)

    def close(self) -> None:
        return None


@pytest.fixture
def fake_gemini(monkeypatch: pytest.MonkeyPatch):
    FakeGeminiProvider.created = []
    monkeypatch.setattr(summarizer_module, "GeminiProvider", FakeGeminiProvider)
    monkeypatch.setattr(settings, "latin_leakage_mode", "block")
    monkeypatch.setattr(settings, "gemini_fallback_model", "model-fallback")
    monkeypatch.setattr(settings, "gemini_tertiary_model", "model-tertiary")
    return FakeGeminiProvider


def _primary(*responses: dict[str, Any]) -> FakeGeminiProvider:
    provider = FakeGeminiProvider(primary_model="model-primary")
    provider.queue(*responses)
    return provider


@pytest.mark.asyncio
async def test_second_attempt_builds_a_provider_on_a_different_model(fake_gemini) -> None:
    provider = _primary(_canned(mixed=True), _canned(mixed=True))
    fake_gemini.shared = [_canned(mixed=False)]  # answer of the recovery provider

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]

    assert meta["attempts"] == 2
    assert meta["recovery_path"] == "fallback_repair"
    assert len(fake_gemini.created) == 2  # primary + one recovery provider
    recovery = fake_gemini.created[1]
    assert recovery.primary_model == "model-fallback"
    assert recovery.primary_model != provider.primary_model
    assert meta["models_used"] == ["model-primary", "model-fallback"]
    assert LATIN_GLUE not in analysis.summary_fa


@pytest.mark.asyncio
async def test_no_second_attempt_when_the_first_one_resolves_blocking(fake_gemini) -> None:
    provider = _primary(_canned(mixed=True), _canned(mixed=False))

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]

    assert meta["attempts"] == 1
    assert len(fake_gemini.created) == 1  # no recovery provider was built
    assert provider.calls == 2


@pytest.mark.asyncio
async def test_duplicate_model_is_never_selected(fake_gemini, monkeypatch) -> None:
    """Both configured recoveries equal the model attempt 1 used: skip, do not repeat."""
    monkeypatch.setattr(settings, "gemini_fallback_model", "model-primary")
    monkeypatch.setattr(settings, "gemini_tertiary_model", "model-primary")
    provider = _primary(_canned(mixed=True), _canned(mixed=True))

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]

    assert meta["attempts"] == 1
    assert len(fake_gemini.created) == 1
    assert {"reason": "no_distinct_fallback_model"} in meta["skipped"]
    assert meta["models_used"] == ["model-primary"]
