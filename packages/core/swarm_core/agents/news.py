"""News Agent: blocks entries around high-impact headlines.

Deterministic core: keyword rules on real RSS headlines (asset names + high-impact terms).
With Claude configured, headlines are also classified by the LLM (impact, direction, relevance);
results are cached per headline so each one is paid for once.
"""

from __future__ import annotations

import hashlib
from typing import Literal

from pydantic import BaseModel

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, NewsItem, Stance
from swarm_core.agents.llm import LLMClient
from swarm_core.news.feeds import age_minutes

BLOCK_WINDOW_MIN = 30
LOOKBACK_MIN = 120

ASSET_NAMES: dict[str, tuple[str, ...]] = {
    "BTC": ("bitcoin", "btc"), "ETH": ("ethereum", "ether", "eth"), "SOL": ("solana", "sol"),
    "XRP": ("xrp", "ripple"), "DOGE": ("dogecoin", "doge"), "BNB": ("bnb", "binance coin"),
}
MACRO = ("fed ", "fomc", "powell", "cpi", "inflation", "rate cut", "rate hike", "interest rate", "nonfarm",
         "payrolls", "sec ", "etf", "tariff")
HIGH_IMPACT = ("hack", "exploit", "halt", "delist", "bankrupt", "insolven", "lawsuit", "charges", "ban ",
               "emergency", "crash", "liquidation", "depeg", "outage", "fomc", "cpi", "rate decision", "approves",
               "rejects", "seized")


def base_asset(symbol: str) -> str:
    for q in ("USDT", "USDC", "USD"):
        if symbol.endswith(q):
            return symbol[: -len(q)]
    return symbol


def keyword_relevance(item: NewsItem, symbol: str) -> tuple[bool, bool]:
    """(relevant to this symbol or macro, high impact)."""
    t = f" {item.title.lower()} "
    names = ASSET_NAMES.get(base_asset(symbol), (base_asset(symbol).lower(),))
    relevant = any(f" {n} " in t or f" {n}'" in t or f" {n}," in t or f" {n}:" in t for n in names) or any(
        m in t for m in MACRO)
    high = any(k in t for k in HIGH_IMPACT)
    return relevant, high


class HeadlineView(BaseModel):
    index: int
    relevant: bool
    impact: Literal["low", "medium", "high"]
    direction: Literal["bullish", "bearish", "neutral"]


class HeadlineBatch(BaseModel):
    headlines: list[HeadlineView]


SYSTEM = (
    "You classify crypto and macro news headlines for a short-term futures trading desk. "
    "For each headline decide: relevant (does it plausibly move the named asset in the next hours), "
    "impact (high = likely to move price more than 2% or spike volatility; medium; low) and direction for the asset. "
    "Judge only from the headline text. Return one entry per headline index."
)


class NewsAgent(BaseAgent):
    code = "news"
    name = "News Agent"
    role = "Следит за новостями: блокирует входы вокруг важных событий, учитывает новостной фон."
    uses_llm = True

    def __init__(self, llm: LLMClient | None = None) -> None:
        self.llm = llm
        self.cache: dict[tuple[str, str], HeadlineView] = {}

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        recent = [n for n in ctx.news if age_minutes(n, ctx.now) <= LOOKBACK_MIN]
        if not ctx.news:
            return self.opinion(Stance.NEUTRAL, 0, "новостные ленты недоступны: фон не учитывается",
                                data={"items": 0})
        views, usage = await self._classify(ctx.symbol, recent)
        rows, score, blockers = [], 0.0, []
        for n in recent:
            rel_kw, high_kw = keyword_relevance(n, ctx.symbol)
            v = views.get(self._key(ctx.symbol, n))
            relevant = v.relevant if v else rel_kw
            impact = v.impact if v else ("high" if high_kw else "low")
            direction = v.direction if v else "neutral"
            if not relevant:
                continue
            age = age_minutes(n, ctx.now)
            rows.append({"title": n.title, "source": n.source, "url": n.url, "age_min": round(age),
                         "impact": impact, "direction": direction, "by": "llm" if v else "keywords"})
            if impact == "high" and age <= BLOCK_WINDOW_MIN:
                blockers.append(n.title)
            w = {"high": 1.0, "medium": 0.5, "low": 0.15}[impact] * max(0.2, 1 - age / LOOKBACK_MIN)
            score += w if direction == "bullish" else -w if direction == "bearish" else 0
        data = {"items": rows[:10], "score": round(score, 3)}
        if blockers:
            return self.opinion(Stance.BLOCK, 1, f"важная новость за {BLOCK_WINDOW_MIN} мин: «{blockers[0]}»",
                                data=data, llm=usage)
        if score > 0.4:
            return self.opinion(Stance.LONG, min(1.0, score / 2), "позитивный новостной фон", data=data, llm=usage)
        if score < -0.4:
            return self.opinion(Stance.SHORT, min(1.0, -score / 2), "негативный новостной фон", data=data, llm=usage)
        return self.opinion(Stance.NEUTRAL, 0.5, f"значимых новостей нет ({len(rows)} по теме за 2ч)", data=data,
                            llm=usage)

    @staticmethod
    def _key(symbol: str, n: NewsItem) -> tuple[str, str]:
        return symbol, hashlib.sha1(n.title.encode()).hexdigest()

    async def _classify(self, symbol: str, items: list[NewsItem]):
        views = {k: v for k, v in self.cache.items() if k[0] == symbol}
        todo = [n for n in items if self._key(symbol, n) not in views][:25]
        if not todo or self.llm is None:
            return views, None
        prompt = f"Asset: {base_asset(symbol)} ({symbol} perpetual futures).\nHeadlines:\n" + "\n".join(
            f"{i}. {n.title}" for i, n in enumerate(todo))
        res = await self.llm.structured(self.code, SYSTEM, prompt, HeadlineBatch)
        if res is None:
            return views, None
        batch, usage = res
        for v in batch.headlines:
            if 0 <= v.index < len(todo):
                k = self._key(symbol, todo[v.index])
                self.cache[k] = views[k] = v
        if len(self.cache) > 5000:
            self.cache = dict(list(self.cache.items())[-2000:])
        return views, usage
