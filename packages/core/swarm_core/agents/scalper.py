"""Scalper Agent: short-term order flow confirmation. Pure code, never uses the LLM.

Reads book imbalance (top 10 levels), spread, taker delta of the last minutes and CVD slope.
"""

from __future__ import annotations

from decimal import Decimal

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Stance

MAX_SPREAD_BPS = Decimal("8")


def book_imbalance(ctx: AgentContext, depth: int = 10) -> float | None:
    b = ctx.book
    if b is None or not b.bids or not b.asks:
        return None
    bid = sum(lv.qty for lv in b.bids[:depth])
    ask = sum(lv.qty for lv in b.asks[:depth])
    tot = bid + ask
    return float(bid / tot) if tot else None


class ScalperAgent(BaseAgent):
    code = "scalper"
    name = "Scalper Agent"
    role = "Подтверждает вход по потоку ордеров: дисбаланс стакана, дельта, CVD, спред."

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        b = ctx.book
        if b is None or ctx.book_age_s is None or ctx.book_age_s > 5:
            return self.opinion(Stance.NEUTRAL, 0, "нет свежего стакана")
        mid = b.mid
        spread_bps = (b.best_ask - b.best_bid) / mid * 10_000 if mid and b.best_ask and b.best_bid else None
        imb = book_imbalance(ctx)
        recent = ctx.flow[-5:]
        delta = sum(Decimal(str(f["delta"])) for f in recent[-3:]) if recent else Decimal(0)
        vol = sum(Decimal(str(f["buy_volume"])) + Decimal(str(f["sell_volume"])) for f in recent[-3:]) or Decimal(1)
        cvd_slope = (Decimal(str(recent[-1]["cvd"])) - Decimal(str(recent[0]["cvd"]))) if len(recent) >= 2 else None
        data = {"spread_bps": float(spread_bps) if spread_bps is not None else None, "imbalance": imb,
                "delta_3m": float(delta), "delta_ratio": float(delta / vol),
                "cvd_slope_5m": float(cvd_slope) if cvd_slope is not None else None}
        if spread_bps is not None and spread_bps > MAX_SPREAD_BPS:
            return self.opinion(Stance.NEUTRAL, 0.5, f"широкий спред {spread_bps:.1f} bps: вход по рынку дорог",
                                data=data)
        if imb is None or not recent:
            return self.opinion(Stance.NEUTRAL, 0, "нет данных потока ордеров", data=data)
        dr = float(delta / vol)
        score = (imb - 0.5) * 2 * 0.5 + max(-1.0, min(1.0, dr * 3)) * 0.5  # -1..1
        if cvd_slope is not None and (cvd_slope > 0) != (score > 0):
            score *= 0.6
        if score > 0.15:
            return self.opinion(Stance.LONG, min(1.0, abs(score)), f"покупатели доминируют (стакан {imb:.0%} bid, "
                                f"дельта {dr:+.0%})", data=data)
        if score < -0.15:
            return self.opinion(Stance.SHORT, min(1.0, abs(score)), f"продавцы доминируют (стакан {imb:.0%} bid, "
                                f"дельта {dr:+.0%})", data=data)
        return self.opinion(Stance.NEUTRAL, 0.3, "поток ордеров нейтрален", data=data)
