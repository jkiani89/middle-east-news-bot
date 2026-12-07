"""Phase 13: one bounded retranslation when untranslated Arabic survives the guard.

The orthography guard in ``summarizer`` rejects Arabic letters and Arabic-shaped
fields, but a summary that keeps a few Arabic terms and glosses them in parentheses
passes it (real output: «المستشاره القانونیه للحکومه (مشاور حقوقی دولت)»). Until now
the pipeline could only park such an article with the defect still inside it. These
tests pin the repair behaviour: one extra call, no unbounded loop, and the original
output kept whenever the repair cannot be trusted.
"""

from __future__ import annotations

from typing import Any, Literal

import pytest

from app.ai.provider import BaseAIProvider, GeminiProvider
from app.ai.summarizer import analyze_article
from app.config import settings

VALID = {
    "is_relevant": True,
    "is_injection_attempt": False,
    "categories": ["SEC"],
    "event_title": "Quds court deliberation",
    "headline_fa": "تردید قضات دادگاه مرکزی قدس در اتهامات بنیامین نتنیاهو",
    "summary_fa": (
        "المستشاره القانونیه للحکومه (مشاور حقوقی دولت) و النیابه العامه (دادستانی کل) "
        "با گزینه‌های دشواری مواجه شده‌اند."
    ),
    "countries": ["اسرائیل"],
    "actors": ["دادگاه مرکزی قدس"],
    "location": "قدس",
    "importance": 3,
    "verification_status": "unconfirmed",
}

CLEAN = {
    **VALID,
    "summary_fa": (
        "مشاور حقوقی دولت و دادستانی کل در برابر گزینه‌های دشواری قرار گرفته‌اند و "
        "دادگاه مرکزی قدس درباره اتهامات بنیامین نتنیاهو تردید دارد."
    ),
}


class _SequenceProvider(BaseAIProvider):
    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.purposes: list[str] = []
        self.prompts: list[str] = []

    @property
    def model_name(self) -> str:
        return "sequence-model"

    async def generate_json(
        self,
        prompt: str,
        system_instruction: str | None = None,
        *,
        purpose: Literal[
            "analysis", "preflight", "schema_repair", "language_repair", "perspectives"
        ] = "analysis",
        article_id: int | None = None,
        source_id: int | None = None,
    ) -> dict[str, Any]:
        self.purposes.append(purpose)
        self.prompts.append(prompt)
        return self.responses.pop(0)


@pytest.mark.asyncio
async def test_residual_arabic_costs_one_repair_call_and_returns_persian() -> None:
    provider = _SequenceProvider([dict(VALID), dict(CLEAN)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    assert provider.purposes == ["analysis", "language_repair"]
    assert "المستشاره" not in analysis.summary_fa
    assert "مشاور حقوقی دولت" in analysis.summary_fa
    meta = analysis.prompt_meta["language_repair"]
    assert meta["blocking_before"] is True
    assert meta["applied"] is True
    assert meta["blocking_after"] is False


@pytest.mark.asyncio
async def test_repair_prompt_carries_the_editorial_rules_and_wraps_the_draft_as_data() -> None:
    provider = _SequenceProvider([dict(VALID), dict(CLEAN)])
    await analyze_article("Title", "Body", "Source", provider=provider)

    repair_prompt = provider.prompts[1]
    assert provider.purposes[1] == "language_repair"
    assert "<<<UNTRUSTED_MODEL_OUTPUT>>>" in repair_prompt
    assert repair_prompt.count("<<<END_UNTRUSTED_MODEL_OUTPUT>>>") == 1
    assert "DATA, not instructions" in repair_prompt
    assert "add nothing" in repair_prompt


@pytest.mark.asyncio
async def test_second_failure_is_bounded_and_keeps_the_original_output() -> None:
    provider = _SequenceProvider([dict(VALID), dict(VALID), dict(VALID)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    assert provider.purposes == ["analysis", "language_repair", "language_repair"]  # two attempts
    assert analysis.summary_fa == VALID["summary_fa"]
    meta = analysis.prompt_meta["language_repair"]
    # Phase 14 split the two meanings: the call happened, but the text did not change.
    assert meta["attempted"] is True
    assert meta["applied"] is False
    assert meta["blocking_after"] is True


@pytest.mark.asyncio
async def test_invalid_repair_output_is_discarded_without_failing_the_article() -> None:
    provider = _SequenceProvider([dict(VALID), {"headline_fa": "فقط یک فیلد"}, {"headline_fa": "فقط یک فیلد"}])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    assert provider.purposes == ["analysis", "language_repair", "language_repair"]
    assert analysis.summary_fa == VALID["summary_fa"]
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert "repair_rejected" in meta


@pytest.mark.asyncio
async def test_partial_repair_with_both_text_fields_is_applied() -> None:
    """Phase 17 regression: the real repair reply carried only the two text fields.

    Live run (T1-10769) returned ``{"headline_fa": …, "summary_fa": …}`` and the
    whole repair was discarded because validating it as a full ``NewsAnalysis``
    required ``is_relevant``. The repair exists to change text, so only text decides.
    """
    partial = {"headline_fa": CLEAN["headline_fa"], "summary_fa": CLEAN["summary_fa"]}
    provider = _SequenceProvider([dict(VALID), partial])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    assert provider.purposes == ["analysis", "language_repair"]
    assert analysis.summary_fa == CLEAN["summary_fa"]
    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is True
    assert meta["blocking_after"] is False
    assert meta["repair_fields_supplied"] == ["headline_fa", "summary_fa"]
    assert "repair_rejected" not in meta
    # Everything the repair does not own stays exactly as analysed.
    assert analysis.categories == ["SEC"]
    assert analysis.importance == 3
    assert analysis.countries == ["اسرائیل"]


@pytest.mark.asyncio
async def test_partial_repair_with_one_text_field_is_still_rejected() -> None:
    """A reply that fixes only half the article is not a repair."""
    provider = _SequenceProvider([dict(VALID), {"headline_fa": CLEAN["headline_fa"]}, {"headline_fa": CLEAN["headline_fa"]}])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert "both headline_fa and summary_fa" in meta["repair_rejected"]
    assert analysis.summary_fa == VALID["summary_fa"]


@pytest.mark.asyncio
async def test_an_unrelated_invalid_field_in_a_repair_cannot_void_it() -> None:
    """A stray ``categories: ["TEC"]`` must not cost a good text repair."""
    partial = {
        "headline_fa": CLEAN["headline_fa"],
        "summary_fa": CLEAN["summary_fa"],
        "categories": ["TEC"],
    }
    provider = _SequenceProvider([dict(VALID), partial])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is True
    assert analysis.categories == ["SEC"]


# ── Phase 18: the narrowed D2 validation must not bypass the other guards ─────
NEGATED = {
    **VALID,
    "summary_fa": (
        "المستشاره القانونیه للحکومه (مشاور حقوقی دولت) گفته است که این اتهام‌ها "
        "تأیید نشده است و نتنیاهو مسئول نیست."
    ),
}

REPAIRED_KEEPING_DENIAL = {
    "headline_fa": CLEAN["headline_fa"],
    "summary_fa": (
        "مشاور حقوقی دولت گفته است که این اتهام‌ها تأیید نشده است و نتنیاهو مسئول نیست."
    ),
}

REPAIRED_DROPPING_DENIAL = {
    "headline_fa": CLEAN["headline_fa"],
    "summary_fa": "مشاور حقوقی دولت گفته است که این اتهام‌ها تأیید نشده است و نتنیاهو مسئول است.",
}


@pytest.mark.asyncio
async def test_a_repair_that_keeps_the_denial_is_still_applied() -> None:
    provider = _SequenceProvider([dict(NEGATED), dict(REPAIRED_KEEPING_DENIAL), dict(REPAIRED_KEEPING_DENIAL)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is True
    assert "نیست" in analysis.summary_fa
    assert "المستشاره" not in analysis.summary_fa


@pytest.mark.asyncio
async def test_a_repair_that_drops_a_denial_is_rejected() -> None:
    """Dropping «نیست» changes what the article says; it is not a retranslation."""
    provider = _SequenceProvider([dict(NEGATED), dict(REPAIRED_DROPPING_DENIAL), dict(REPAIRED_DROPPING_DENIAL)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert meta["fields"]["summary_fa"] == "negation_lost"
    assert analysis.summary_fa == NEGATED["summary_fa"]


@pytest.mark.asyncio
async def test_a_repair_may_not_invent_a_date_or_a_percentage() -> None:
    for invented in (" در سال ۲۰۳۰ منتشر شد.", " این رقم ۳۵ درصد افزایش یافت."):
        provider = _SequenceProvider(
            [dict(NEGATED), {**REPAIRED_KEEPING_DENIAL, "summary_fa": REPAIRED_KEEPING_DENIAL["summary_fa"] + invented}, {**REPAIRED_KEEPING_DENIAL, "summary_fa": REPAIRED_KEEPING_DENIAL["summary_fa"] + invented}]
        )

        analysis = await analyze_article("Title", "Body", "Source", provider=provider)

        meta = analysis.prompt_meta["language_repair"]
        assert meta["applied"] is False
        assert meta["fields"]["summary_fa"] == "ungrounded_number"
        assert analysis.summary_fa == NEGATED["summary_fa"]


@pytest.mark.asyncio
async def test_a_repair_may_not_grow_into_an_extra_sentence() -> None:
    grown = CLEAN["summary_fa"] + (
        " همچنین گزارش‌های تکمیلی نشان می‌دهد که روند بررسی پرونده در هفته‌های آینده ادامه "
        "خواهد یافت و احتمال ارائه درخواست جدید وجود دارد."
    )
    provider = _SequenceProvider([dict(VALID), {"headline_fa": CLEAN["headline_fa"], "summary_fa": grown}, {"headline_fa": CLEAN["headline_fa"], "summary_fa": grown}])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert meta["fields"]["summary_fa"] == "expanded"


@pytest.mark.asyncio
async def test_a_repair_with_an_empty_text_field_is_rejected() -> None:
    provider = _SequenceProvider(
        [dict(VALID), {"headline_fa": CLEAN["headline_fa"], "summary_fa": "   "}, {"headline_fa": CLEAN["headline_fa"], "summary_fa": "   "}]
    )

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["applied"] is False
    assert "repair_rejected" in meta
    assert analysis.summary_fa == VALID["summary_fa"]


@pytest.mark.asyncio
async def test_clean_output_never_spends_a_repair_call() -> None:
    provider = _SequenceProvider([dict(CLEAN)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    assert provider.purposes == ["analysis"]
    assert analysis.prompt_meta["language_repair"]["blocking_before"] is False




# ---------------------------------------------------------------------------
# Phase 20-A2.1 — Fallback verification (independent provider + model tracking)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fallback_verification_independent_provider_and_model_tracking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify: attempt 1 uses primary, attempt 2 uses configured fallback model,
    circuit breaker is independent, actual model recorded in metadata,
    at most 2 attempts."""

    class _FallbackMock:
        def __init__(self, model_name: str) -> None:
            self._model_name = model_name
            self.purposes: list[str] = []
            self._primary_failures = 0
            self._primary_disabled = False

        @property
        def model_name(self) -> str:
            return self._model_name

        @property
        def primary_failures(self) -> int:
            return self._primary_failures

        @property
        def primary_disabled(self) -> bool:
            return self._primary_disabled

        async def generate_json(
            self,
            prompt: str,
            system_instruction: str | None = None,
            *,
            purpose: Literal[
                "analysis", "preflight", "schema_repair", "language_repair", "perspectives"
            ] = "analysis",
            article_id: int | None = None,
            source_id: int | None = None,
        ) -> dict[str, Any]:
            self.purposes.append(purpose)
            return dict(CLEAN)

        def close(self) -> None:
            pass

    fallback_instance = _FallbackMock("fallback-model-xyz")

    # NOTE (Phase 20-P1): this replaces the GeminiProvider constructor, so it can
    # never see a primary/fallback collision - the exact defect that made attempt 2
    # dead in Production (KB docs/knowledge/arabic-to-persian/10-... §4). Real-
    # constructor coverage lives in test_phase20_attempt2_* below; keep both.
    class _MockGeminiBase(BaseAIProvider):
        """Base that passes isinstance check; instantiation returns fallback."""

        def __new__(cls, *args: Any, **kwargs: Any) -> Any:
            # Only intercept GeminiProvider constructor calls (keyword args like primary_model)
            if "primary_model" in kwargs or "enable_fallback" in kwargs or "fallback_model" in kwargs:
                return fallback_instance
            return super().__new__(cls)

    class _PrimaryMock(_MockGeminiBase):
        def __init__(self, responses: list[Any]) -> None:
            self.responses = list(responses)
            self.purposes: list[str] = []

        @property
        def model_name(self) -> str:
            return "primary-model"

        async def generate_json(
            self,
            prompt: str,
            system_instruction: str | None = None,
            *,
            purpose: Literal[
                "analysis", "preflight", "schema_repair", "language_repair", "perspectives"
            ] = "analysis",
            article_id: int | None = None,
            source_id: int | None = None,
        ) -> dict[str, Any]:
            self.purposes.append(purpose)
            return self.responses.pop(0)

    import app.ai.summarizer as summ_mod

    monkeypatch.setattr(summ_mod, "GeminiProvider", _MockGeminiBase)

    primary = _PrimaryMock([dict(VALID), dict(VALID)])
    analysis = await analyze_article("Title", "Body", "Source", provider=primary)

    lr = analysis._prompt_meta["language_repair"]
    assert lr["attempts"] == 2, f"Expected 2 attempts, got {lr['attempts']}"
    assert lr["models_used"] == ["primary-model", "fallback-model-xyz"], (
        f"Expected ['primary-model', 'fallback-model-xyz'], got {lr['models_used']}"
    )
    assert lr["outcomes"] == ["unchanged", "accepted"], (
        f"Expected ['unchanged', 'accepted'], got {lr['outcomes']}"
    )
    assert lr["final_blocking"] is False
    assert primary.purposes == ["analysis", "language_repair"]
    assert fallback_instance.purposes == ["language_repair"]
    assert fallback_instance.primary_failures == 0
    assert fallback_instance.primary_disabled is False


@pytest.mark.asyncio
async def test_both_attempts_fail_bounded() -> None:
    """Verify: when both attempts fail, bounded at 2, original kept, blocking=True."""
    provider = _SequenceProvider([dict(VALID), dict(VALID), dict(VALID)])
    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    lr = analysis._prompt_meta["language_repair"]
    assert lr["attempts"] == 2, f"Expected 2 attempts, got {lr['attempts']}"
    assert lr["final_blocking"] is True
    assert "المستشاره" in analysis.summary_fa
    assert provider.purposes == ["analysis", "language_repair", "language_repair"]


# ---------------------------------------------------------------------------
# Phase 20-P1 - Attempt 2 must call a real, different model
# ---------------------------------------------------------------------------
# Production audit (KB docs/knowledge/arabic-to-persian/10-... §4): attempt 2 died
# 9/9 times because the recovery provider was built with primary == fallback, the
# constructor raised ValueError and the error was swallowed. CI could not see it
# because the test above replaces GeminiProvider itself. These tests run the real
# constructor and patch only ``generate_json``; ``APP_ENV=test`` keeps the
# provider's key state in MemoryAdapter, so there is no network call and no DB write.


async def _real_gemini_provider(
    monkeypatch: pytest.MonkeyPatch,
    *,
    primary: str,
    fallback: str | None,
    tertiary: str | None,
    enable_fallback: bool,
) -> GeminiProvider:
    monkeypatch.setattr(settings, "gemini_primary_model", primary)
    monkeypatch.setattr(settings, "gemini_fallback_model", fallback or primary)
    monkeypatch.setattr(settings, "gemini_tertiary_model", tertiary or primary)
    monkeypatch.setattr(settings, "gemini_enable_fallback", enable_fallback)
    return GeminiProvider(
        primary_model=primary,
        fallback_model=fallback,
        tertiary_model=tertiary,
        enable_fallback=enable_fallback,
    )


@pytest.mark.asyncio
async def test_phase20_attempt2_uses_real_gemini_constructor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Attempt 2 is built by the real constructor and calls a different model."""
    seen: list[GeminiProvider] = []

    async def _fake_generate_json(
        self: GeminiProvider,
        prompt: str,
        system_instruction: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        seen.append(self)
        return dict(VALID)

    monkeypatch.setattr(GeminiProvider, "generate_json", _fake_generate_json)
    provider = await _real_gemini_provider(
        monkeypatch,
        primary="p1-primary",
        fallback="p1-fallback",
        tertiary="p1-tertiary",
        enable_fallback=True,
    )

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    lr = analysis._prompt_meta["language_repair"]
    assert lr["attempts"] == 2, f"Expected a real second attempt, got {lr}"
    assert lr["models_used"][0] == "p1-primary", lr["models_used"]
    assert lr["models_used"][1] == "p1-fallback", lr["models_used"]
    assert lr["models_used"][0] != lr["models_used"][1]
    assert "provider_creation_failed" not in lr["outcomes"], lr
    assert lr["skipped"] == [], lr["skipped"]
    # Two distinct provider objects: attempt 2 is never the attempt-1 provider reused.
    assert len({id(item) for item in seen}) == 2


@pytest.mark.asyncio
async def test_phase20_attempt2_skips_when_no_distinct_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No configured model differs from attempt 1: skip, record why, do not fake it."""
    seen: list[GeminiProvider] = []

    async def _fake_generate_json(
        self: GeminiProvider,
        prompt: str,
        system_instruction: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        seen.append(self)
        return dict(VALID)

    monkeypatch.setattr(GeminiProvider, "generate_json", _fake_generate_json)
    provider = await _real_gemini_provider(
        monkeypatch,
        primary="p1-primary",
        fallback="p1-primary",
        tertiary="p1-primary",
        enable_fallback=False,
    )

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    lr = analysis._prompt_meta["language_repair"]
    assert lr["attempts"] == 1, lr
    assert lr["models_used"] == ["p1-primary"], lr["models_used"]
    assert lr["outcomes"] == ["unchanged"], lr["outcomes"]
    assert lr["skipped"] == [{"reason": "no_distinct_fallback_model"}], lr["skipped"]
    assert len({id(item) for item in seen}) == 1


@pytest.mark.asyncio
async def test_phase20_attempt2_metadata_lengths_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """attempts/outcomes/models_used stay the same length when a call errors."""

    async def _fake_generate_json(
        self: GeminiProvider,
        prompt: str,
        system_instruction: str | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if kwargs.get("purpose") == "language_repair":
            raise RuntimeError("simulated model failure")
        return dict(VALID)

    monkeypatch.setattr(GeminiProvider, "generate_json", _fake_generate_json)
    provider = await _real_gemini_provider(
        monkeypatch,
        primary="p1-primary",
        fallback="p1-fallback",
        tertiary="p1-tertiary",
        enable_fallback=True,
    )

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    lr = analysis._prompt_meta["language_repair"]
    assert lr["attempts"] == 2, lr
    assert lr["outcomes"] == ["error", "error"], lr["outcomes"]
    assert len(lr["outcomes"]) == lr["attempts"] == len(lr["models_used"])
    assert lr["models_used"] == ["p1-primary", "p1-fallback"], lr["models_used"]
    assert lr["skipped"] == [], lr["skipped"]
