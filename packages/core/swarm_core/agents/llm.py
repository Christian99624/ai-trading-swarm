"""Claude client with a daily USD budget kept in Redis.

Agents call ``LLMClient.structured``; it returns ``None`` (and the agent falls back to its
deterministic core) when no credentials are configured, the budget is spent, or the call fails.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import TypeVar

import anthropic
import redis.asyncio as redis
import structlog
from pydantic import BaseModel

from swarm_core.agents.base import LLMUsage

log = structlog.get_logger("llm")

T = TypeVar("T", bound=BaseModel)

# USD per 1M tokens (input, output). Update when pricing changes.
PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-opus-5-5": (Decimal("4"), Decimal("20")),
    "claude-sonnet-5-5": (Decimal("2"), Decimal("10")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    pin, pout = PRICES.get(model, PRICES["claude-opus-5-5"])
    return (pin * input_tokens + pout * output_tokens) / Decimal(1_000_000)


def spend_key(day: datetime | None = None) -> str:
    return f"llm:spend:{(day or datetime.now(UTC)).strftime('%Y%m%d')}"


class LLMClient:
    def __init__(self, r: redis.Redis, api_key: str | None, model: str, daily_budget_usd: Decimal,
                 effort: str = "low") -> None:
        self.r = r
        self.model = model
        self.budget = daily_budget_usd
        self.effort = effort
        self.client = anthropic.AsyncAnthropic(api_key=api_key, max_retries=1, timeout=60) if api_key else None

    @property
    def configured(self) -> bool:
        return self.client is not None and self.budget > 0

    async def spent_today(self) -> Decimal:
        raw = await self.r.get(spend_key())
        return Decimal(raw.decode()) if raw else Decimal(0)

    async def available(self) -> bool:
        return self.configured and await self.spent_today() < self.budget

    async def _record(self, agent: str, usage: LLMUsage) -> None:
        key = spend_key()
        await self.r.incrbyfloat(key, float(usage.cost_usd))
        await self.r.hincrbyfloat(f"{key}:agents", agent, float(usage.cost_usd))
        await self.r.expire(key, 8 * 86400)
        await self.r.expire(f"{key}:agents", 8 * 86400)

    async def structured(self, agent: str, system: str, prompt: str, schema: type[T],
                         max_tokens: int = 4000) -> tuple[T, LLMUsage] | None:
        if not await self.available():
            return None
        assert self.client
        try:
            resp = await self.client.messages.parse(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                output_config={"effort": self.effort},
                messages=[{"role": "user", "content": prompt}],
                output_format=schema,
            )
        except anthropic.APIConnectionError as e:
            log.warning("llm_unreachable", agent=agent, error=str(e))
            return None
        except anthropic.RateLimitError:
            log.warning("llm_rate_limited", agent=agent)
            return None
        except anthropic.APIStatusError as e:
            log.error("llm_error", agent=agent, status=e.status_code, error=e.message)
            return None
        usage = LLMUsage(model=self.model, input_tokens=resp.usage.input_tokens,
                         output_tokens=resp.usage.output_tokens,
                         cost_usd=cost_usd(self.model, resp.usage.input_tokens, resp.usage.output_tokens))
        await self._record(agent, usage)
        if resp.stop_reason != "end_turn" or resp.parsed_output is None:
            log.warning("llm_no_output", agent=agent, stop_reason=resp.stop_reason)
            return None
        return resp.parsed_output, usage
