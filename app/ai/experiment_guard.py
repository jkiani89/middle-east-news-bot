"""Phase 16/18: hard budget guard for the approved repair experiment (not used by the pipeline).

The experiment is allowed 16 requests, 0.09M input tokens, 0.006M output tokens and
$0.12 in total. A prompt asking the model to stay inside a budget is not a budget, so the
guard sits *below* the call site, refuses the call that would cross a limit, and turns off
the timeout retry so nothing outside the counter can be spent.

Phase 18: the guard now counts two different things, because Phase 17 showed they differ.
A *logical call* is one prompt served. An *HTTP attempt* is one request sent — a 503 on
the primary model is an attempt even though no token was billed. The cap is enforced on
attempts *before* the request leaves, so a fallback chain or an open circuit breaker can
never buy extra requests.

Prices are the official Gemini Developer API paid-tier prices read on 2026-12-03
(https://ai.google.dev/gemini-api/docs/pricing), USD per 1M tokens. They are constants
here on purpose: an experiment must not silently follow a price change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.ai.provider import GeminiProvider

# USD per 1,000,000 tokens: (input, output). Standard tier, not Batch/Flex.
MODEL_PRICES: dict[str, tuple[float, float]] = {
    "gemini-3.8-flash": (0.75, 3.75),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
}


class ExperimentBudgetExceeded(RuntimeError):
    """Raised *before* a call that would cross the approved experiment budget."""


@dataclass
class ExperimentGuard:
    """Counts HTTP attempts and tokens; refuses anything past the approved ceiling."""

    max_requests: int = 16
    max_http_attempts: int = 16
    max_input_tokens: int = 90_000
    max_output_tokens: int = 6_000
    max_usd: float = 0.12
    requests: int = 0
    http_attempts: int = 0
    failed_http_attempts: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    usd: float = 0.0
    per_request: list[dict[str, Any]] = field(default_factory=list)

    def begin_call(self) -> None:
        """Count one logical call (one prompt), before it is dispatched."""
        if self.requests >= self.max_requests:
            raise ExperimentBudgetExceeded(
                f"request cap reached ({self.requests}/{self.max_requests}); "
                "no further call is allowed"
            )
        self.requests += 1

    def before(self, model: str) -> None:
        """Count one HTTP attempt and refuse it if it would cross a limit.

        Called immediately before the request is sent, so a refusal means nothing left
        the machine. Tokens and cost are checked here too: they cannot be inspected
        before the answer, so the guard stops as soon as a previous call already crossed
        the ceiling.
        """
        if self.http_attempts >= self.max_http_attempts:
            raise ExperimentBudgetExceeded(
                f"http attempt cap reached ({self.http_attempts}/{self.max_http_attempts}); "
                "no further call is allowed"
            )
        if self.input_tokens > self.max_input_tokens or self.output_tokens > self.max_output_tokens:
            raise ExperimentBudgetExceeded(
                f"token cap reached (in {self.input_tokens}/{self.max_input_tokens}, "
                f"out {self.output_tokens}/{self.max_output_tokens})"
            )
        if self.usd >= self.max_usd:
            raise ExperimentBudgetExceeded(f"cost cap reached (${self.usd:.4f}/${self.max_usd:.2f})")
        if model not in MODEL_PRICES:
            raise ExperimentBudgetExceeded(f"model {model!r} has no confirmed tariff; refusing to spend")
        self.http_attempts += 1
        self.per_request.append(
            {
                "attempt": self.http_attempts,
                "model": model,
                "input_tokens": 0,
                "output_tokens": 0,
                "usd": 0.0,
                "ok": None,
            }
        )

    def failed(self, exc: BaseException) -> None:
        """Record an attempt that raised (503, timeout, auth, network) — it still counts."""
        self.failed_http_attempts += 1
        if self.per_request:
            self.per_request[-1]["ok"] = False
            self.per_request[-1]["error"] = f"{type(exc).__name__}: {exc}"[:200]

    def after(self, model: str, usage: dict[str, int | None] | None) -> dict[str, Any]:
        usage = usage or {}
        prompt_tokens = int(usage.get("prompt_token_count") or 0)
        output_tokens = int(
            (usage.get("candidates_token_count") or 0) + (usage.get("thoughts_token_count") or 0)
        )
        price_in, price_out = MODEL_PRICES[model]
        cost = prompt_tokens / 1_000_000 * price_in + output_tokens / 1_000_000 * price_out
        self.input_tokens += prompt_tokens
        self.output_tokens += output_tokens
        self.usd += cost
        row = self.per_request[-1] if self.per_request else {
            "attempt": self.http_attempts,
            "model": model,
        }
        row.update(
            {
                "model": model,
                "input_tokens": prompt_tokens,
                "output_tokens": output_tokens,
                "usd": round(cost, 6),
                "ok": True,
            }
        )
        return row

    def summary(self) -> dict[str, Any]:
        return {
            "requests": self.requests,
            "max_requests": self.max_requests,
            "http_attempts": self.http_attempts,
            "max_http_attempts": self.max_http_attempts,
            "failed_http_attempts": self.failed_http_attempts,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "usd": round(self.usd, 6),
            "max_usd": self.max_usd,
        }


def rotator_config() -> Any:
    """Rotator config with exactly one attempt per model.

    ``gemini_rotator`` loops ``range(1, max_retries + 1)``, so ``max_retries=0`` runs no
    attempt at all and then re-raises ``None`` (Phase 17 hit this). 1 means one try.
    """
    from gemini_rotator import RotatorConfig

    return RotatorConfig(max_retries=1)


class GuardedGeminiProvider(GeminiProvider):
    """GeminiProvider with the experiment guard attached and every retry path disabled."""

    def __init__(self, *args: Any, guard: ExperimentGuard | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.guard = guard or ExperimentGuard()

    async def generate_json(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """One prompt served is one logical call, counted before it is dispatched."""
        self.guard.begin_call()
        return await super().generate_json(*args, **kwargs)

    async def _execute_model(  # type: ignore[override]
        self,
        model: str,
        prompt: str,
        system_instruction: str | None,
        extra_config: dict[str, Any],
        timeout: float | None = None,
        *,
        article_id: int | None = None,
        source_id: int | None = None,
        operation: str = "analysis",
    ) -> Any:
        self.guard.before(model)
        try:
            response = await super()._execute_model(
                model,
                prompt,
                system_instruction,
                extra_config,
                timeout=timeout,
                article_id=article_id,
                source_id=source_id,
                operation=operation,
            )
        except BaseException as exc:  # noqa: BLE001 - a failed attempt is still an attempt
            self.guard.failed(exc)
            raise
        self.guard.after(model, self._extract_usage_metadata(response))
        return response

    async def _execute_model_with_timeout_retry(  # type: ignore[override]
        self,
        model: str,
        prompt: str,
        system_instruction: str | None,
        extra_config: dict[str, Any],
        *,
        timeout: float,
        attempts: int,
        purpose: str,
        article_id: int | None = None,
        source_id: int | None = None,
    ) -> Any:
        """Exactly one attempt: the experiment may not retry outside the request counter."""
        return await self._execute_model(
            model,
            prompt,
            system_instruction,
            extra_config,
            timeout=timeout,
            article_id=article_id,
            source_id=source_id,
            operation=purpose,
        )
