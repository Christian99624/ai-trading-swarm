"""Shared agent types: context in, opinion out."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from swarm_core.domain.models import Instrument, OrderBook
from swarm_core.indicators.ta import Bar, MarketState


class Stance(StrEnum):
    LONG = "long"
    SHORT = "short"
    NEUTRAL = "neutral"
    BLOCK = "block"  # veto: no trade on this decision
    INFO = "info"  # report only, no vote


class Levels(BaseModel):
    entry: Decimal
    stop_loss: Decimal
    take_profit: Decimal

    @property
    def rr(self) -> Decimal:
        risk = abs(self.entry - self.stop_loss)
        return abs(self.take_profit - self.entry) / risk if risk else Decimal(0)


class LLMUsage(BaseModel):
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal(0)


class AgentOpinion(BaseModel):
    agent: str
    stance: Stance
    confidence: float = Field(ge=0, le=1)
    rationale: str
    data: dict[str, Any] = Field(default_factory=dict)
    levels: Levels | None = None
    strategy: str | None = None
    latency_ms: int = 0
    llm: LLMUsage | None = None
    error: str | None = None


@dataclass(frozen=True)
class NewsItem:
    ts: datetime
    source: str
    title: str
    url: str


@dataclass
class AgentContext:
    venue: str
    symbol: str
    timeframe: str  # trigger timeframe
    now: datetime
    instrument: Instrument
    bars: dict[str, list[Bar]]  # closed bars per timeframe, oldest first
    book: OrderBook | None = None
    book_age_s: float | None = None
    derivatives: dict[str, Any] | None = None  # latest mark/funding/OI snapshot
    flow: list[dict[str, Any]] = field(default_factory=list)  # recent 1m flow bars: delta, cvd
    liquidations: dict[str, Decimal] = field(default_factory=dict)  # notional liquidated per side, last 15m
    equity: Decimal = Decimal(0)
    positions: list[dict[str, Any]] = field(default_factory=list)  # open positions from the portfolio
    # seconds since the swarm last opened a position per side ("long" / "short"), closed ones included
    last_entry_s: dict[str, float] = field(default_factory=dict)
    peer_closes: dict[str, list[float]] = field(default_factory=dict)  # 1h closes for symbols held
    news: list[NewsItem] = field(default_factory=list)
    risk_per_trade: Decimal = Decimal("0.01")
    setup_risk_mult: Decimal = Decimal(1)  # share of risk_per_trade an Entry Agent setup may use (lab: full)
    setup_risk: dict[str, Decimal] = field(default_factory=dict)  # per-setup share, overrides setup_risk_mult
    setup_max_cost_r: dict[str, Decimal] = field(default_factory=dict)  # max round-trip costs / risk per setup
    # higher-timeframe trend from long venue history: day_close, day_sma100, h4_close, h4_ema55 (closed bars only)
    htf: dict[str, float] | None = None
    btc_trend: dict[str, float] | None = None  # the same htf picture for BTCUSDT (Portfolio Agent)
    # latest positioning z-scores (Positioning Agent): crowd_z, top_z, oi_z, taker_1h, rows
    positioning: dict[str, Any] | None = None
    strategy_stats: dict[str, dict[str, Any]] = field(default_factory=dict)  # per strategy code
    risk_shares: dict[str, dict[str, Any]] = field(default_factory=dict)  # lab strategies: lab/quality.py, by code
    managed: dict[str, Any] | None = None  # agent-opened position metadata (Exit Agent)
    memory: list[tuple[dict[str, Any], float]] = field(default_factory=list)  # (features, R) of past trades
    # losing stops of the last hours, newest first: {"symbol", "side" (long|short), "age_s"}
    recent_stops: list[dict[str, Any]] = field(default_factory=list)
    lab: dict[str, Any] = field(default_factory=dict)  # Strategy Lab: {"signals": [...], "exit": {...}}
    states: dict[str, MarketState] = field(default_factory=dict)  # filled by the analyst
    opinions: dict[str, AgentOpinion] = field(default_factory=dict)  # earlier agents in this decision

    def last_close(self, tf: str | None = None) -> float | None:
        bars = self.bars.get(tf or self.timeframe) or []
        return bars[-1].close if bars else None


class BaseAgent(ABC):
    code: str
    name: str
    role: str
    uses_llm: bool = False

    @abstractmethod
    async def evaluate(self, ctx: AgentContext) -> AgentOpinion: ...

    async def run(self, ctx: AgentContext) -> AgentOpinion:
        """Never raises: an agent failure becomes a neutral opinion with the error recorded."""
        t0 = time.perf_counter()
        try:
            op = await self.evaluate(ctx)
        except Exception as e:  # one broken agent must not kill the decision
            op = AgentOpinion(agent=self.code, stance=Stance.NEUTRAL, confidence=0,
                              rationale="agent error", error=f"{type(e).__name__}: {e}")
        op.latency_ms = int((time.perf_counter() - t0) * 1000)
        ctx.opinions[self.code] = op
        return op

    def opinion(self, stance: Stance, confidence: float, rationale: str, **kw: Any) -> AgentOpinion:
        return AgentOpinion(agent=self.code, stance=stance, confidence=round(max(0.0, min(1.0, confidence)), 4),
                            rationale=rationale, **kw)
