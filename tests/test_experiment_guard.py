"""Phase 16/18: the repair experiment cannot outspend its approval.

The guard sits under the provider call, refuses the request that would cross a limit, and
disables the timeout retry so nothing is spent outside the counter. Phase 17 showed a
gap: the cap counted logical calls, so a 503 on the primary model was an HTTP request
that never reached the counter. Phase 18 counts both, separately, and these tests pin
that a failed attempt is still an attempt.

No test here needs a network or a credential.
"""

from __future__ import annotations

import pytest

from app.ai.experiment_guard import (
    MODEL_PRICES,
    ExperimentBudgetExceeded,
    ExperimentGuard,
    GuardedGeminiProvider,
    rotator_config,
)
from app.ai.provider import GeminiProvider


def test_request_cap_refuses_the_seventeenth_call() -> None:
    guard = ExperimentGuard(max_requests=16)
    for _ in range(16):
        guard.begin_call()
        guard.before("gemini-3.8-flash")
        guard.after("gemini-3.8-flash", {"prompt_token_count": 10, "candidates_token_count": 5})

    with pytest.raises(ExperimentBudgetExceeded, match="request cap"):
        guard.begin_call()

    assert guard.summary()["requests"] == 16


def test_every_failed_http_attempt_counts_and_the_seventeenth_is_refused() -> None:
    """A 503/timeout costs no tokens but is still a request that left the machine."""
    guard = ExperimentGuard(max_requests=16)
    for _ in range(16):
        guard.begin_call()
        guard.before("gemini-3.8-flash")
        guard.failed(RuntimeError("503 UNAVAILABLE"))

    with pytest.raises(ExperimentBudgetExceeded, match="http attempt cap"):
        guard.before("gemini-3.8-flash")

    summary = guard.summary()
    assert summary["http_attempts"] == 16
    assert summary["failed_http_attempts"] == 16
    assert summary["requests"] == 16
    assert summary["input_tokens"] == 0


def test_logical_calls_and_http_attempts_are_counted_separately() -> None:
    """One prompt served by three models is one logical call and three attempts."""
    guard = ExperimentGuard()
    guard.begin_call()
    for model in ("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"):
        guard.before(model)
        guard.failed(RuntimeError("503"))

    summary = guard.summary()
    assert summary["requests"] == 1
    assert summary["http_attempts"] == 3
    assert summary["failed_http_attempts"] == 3
    assert [row["model"] for row in guard.per_request] == [
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
    ]
    assert all(row["ok"] is False for row in guard.per_request)


def test_unknown_model_is_refused_before_spending() -> None:
    guard = ExperimentGuard()
    with pytest.raises(ExperimentBudgetExceeded, match="no confirmed tariff"):
        guard.before("some-other-model")
    assert guard.summary()["http_attempts"] == 0


def test_cost_is_computed_from_the_official_tariff() -> None:
    guard = ExperimentGuard()
    guard.before("gemini-3.8-flash")
    row = guard.after(
        "gemini-3.8-flash", {"prompt_token_count": 1_000_000, "candidates_token_count": 1_000_000}
    )

    price_in, price_out = MODEL_PRICES["gemini-3.8-flash"]
    assert row["usd"] == pytest.approx(price_in + price_out, rel=1e-6)
    assert guard.summary()["usd"] == pytest.approx(price_in + price_out, rel=1e-6)


def test_thinking_tokens_are_counted_as_output() -> None:
    guard = ExperimentGuard()
    guard.before("gemini-3.5-flash-lite")
    guard.after(
        "gemini-3.5-flash-lite",
        {"prompt_token_count": 0, "candidates_token_count": 100, "thoughts_token_count": 50},
    )
    assert guard.summary()["output_tokens"] == 150


def test_token_cap_stops_further_calls() -> None:
    guard = ExperimentGuard(max_input_tokens=1000)
    guard.before("gemini-3.1-flash-lite")
    guard.after("gemini-3.1-flash-lite", {"prompt_token_count": 1001})

    with pytest.raises(ExperimentBudgetExceeded, match="token cap"):
        guard.before("gemini-3.1-flash-lite")


def test_cost_cap_stops_further_calls() -> None:
    # Token caps are lifted so the cost check is the one that fires.
    guard = ExperimentGuard(max_usd=0.01, max_input_tokens=10_000_000)
    guard.before("gemini-3.8-flash")
    guard.after("gemini-3.8-flash", {"prompt_token_count": 1_000_000})

    with pytest.raises(ExperimentBudgetExceeded, match="cost cap"):
        guard.before("gemini-3.8-flash")


def test_rotator_config_allows_exactly_one_attempt() -> None:
    """Phase 17 regression: ``max_retries=0`` made the rotator send nothing at all.

    ``gemini_rotator`` loops ``range(1, max_retries + 1)`` and then re-raises ``None``
    ("exceptions must derive from BaseException"), so zero attempts is a broken config
    and one attempt is the only "no retry" setting that actually calls the API.
    """
    config = rotator_config()
    assert config.max_retries == 1
    assert list(range(1, config.max_retries + 1)) == [1]
    assert list(range(1, 0 + 1)) == []  # what max_retries=0 would have done


@pytest.mark.asyncio
async def test_the_provider_counts_failed_attempts_and_stops_at_the_cap(monkeypatch) -> None:
    """Even when every request fails, the 17th is never sent."""
    sent: list[str] = []

    async def failing_execute(self, model, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        sent.append(model)
        raise RuntimeError("503 UNAVAILABLE")

    monkeypatch.setattr(GeminiProvider, "_execute_model", failing_execute)
    provider = object.__new__(GuardedGeminiProvider)
    provider.guard = ExperimentGuard(max_requests=16)

    for _ in range(16):
        with pytest.raises(RuntimeError, match="503"):
            await provider._execute_model("gemini-3.8-flash", "p", None, {})

    with pytest.raises(ExperimentBudgetExceeded):
        await provider._execute_model("gemini-3.8-flash", "p", None, {})

    assert len(sent) == 16
    assert provider.guard.summary()["failed_http_attempts"] == 16


@pytest.mark.asyncio
async def test_one_logical_call_is_counted_before_it_is_sent(monkeypatch) -> None:
    provider = object.__new__(GuardedGeminiProvider)
    provider.guard = ExperimentGuard(max_requests=1)

    async def fake_generate_json(self, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        raise AssertionError("the second logical call must not be dispatched")

    monkeypatch.setattr(GeminiProvider, "generate_json", fake_generate_json)

    with pytest.raises(AssertionError):
        await provider.generate_json("prompt")
    with pytest.raises(ExperimentBudgetExceeded, match="request cap"):
        await provider.generate_json("prompt")


@pytest.mark.asyncio
async def test_the_experiment_never_retries_outside_the_counter() -> None:
    provider = object.__new__(GuardedGeminiProvider)
    provider.guard = ExperimentGuard()
    calls: list[dict[str, object]] = []

    async def fake_execute(*args: object, **kwargs: object) -> str:
        calls.append(kwargs)
        return "ok"

    provider._execute_model = fake_execute  # type: ignore[method-assign]

    result = await provider._execute_model_with_timeout_retry(
        "gemini-3.8-flash",
        "prompt",
        None,
        {},
        timeout=1.0,
        attempts=3,  # the base class would retry; the experiment must not
        purpose="language_repair",
    )

    assert result == "ok"
    assert len(calls) == 1
    assert calls[0]["operation"] == "language_repair"
