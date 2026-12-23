"""Hedge Agent: correlation and concentration of the new trade against open positions.

Does not vote on direction. Returns ``size_mult`` that the Decision Engine applies to the trade size,
and blocks a trade that would stack too much correlated exposure in one direction.

The size falls smoothly with the risk already open in similar coins on the same side (risk/share.py). Against the former
step (half size from a correlation of 0.8) this gave on Bybit 2021-2026 the same return for the drawdown and a milder
worst day.
"""

from __future__ import annotations

from decimal import Decimal

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Stance
from swarm_core.indicators.ta import correlation, returns
from swarm_core.risk.share import similarity_mult

HIGH_CORR = 0.8
MAX_CORRELATED_SAME_SIDE = 2  # Strategy Lab trades (their backtest held several at once)
MAX_CORRELATED_SETUPS = 1  # Entry Agent setups: one bet per market direction, not the same short on three coins


class HedgeAgent(BaseAgent):
    code = "hedge"
    name = "Hedge Agent"
    role = "Считает корреляцию с открытыми позициями, ограничивает концентрацию риска и предлагает хедж."

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        entry = ctx.opinions.get("entry")
        side = entry.stance if entry and entry.stance in (Stance.LONG, Stance.SHORT) else None
        if not ctx.positions:
            return self.opinion(Stance.INFO, 1, "открытых позиций нет, концентрации нет", data={"size_mult": 1.0})
        own = ctx.bars.get("1h", [])
        own_ret = returns([b.close for b in own[-101:]])
        rows = []
        same_side_corr = 0
        for p in ctx.positions:
            key = p["key"]
            venue, sym = key.split(":", 1)
            qty = Decimal(p["qty"])
            if sym == ctx.symbol:
                if venue == ctx.venue:
                    return self.opinion(Stance.BLOCK, 1, "по инструменту уже есть позиция (ведёт Exit Agent)",
                                        data={"size_mult": 0.0})
                corr = 1.0
            else:
                closes = ctx.peer_closes.get(sym, [])
                corr = correlation(own_ret, returns(closes[-101:])) if closes else None
            pos_side = Stance.LONG if qty > 0 else Stance.SHORT
            rows.append({"position": key, "side": pos_side.value, "corr_1h": corr,
                         "risk": p.get("risk", 1.0)})
            if side and corr is not None and corr >= HIGH_CORR and pos_side == side:
                same_side_corr += 1
        data = {"correlations": rows, "correlated_same_side": same_side_corr}
        if side is None:
            return self.opinion(Stance.INFO, 1, "нет сигнала на вход, только отчёт по корреляциям",
                                data=data | {"size_mult": 1.0})
        lab = (entry.strategy or "").startswith("lab:")
        if same_side_corr >= (MAX_CORRELATED_SAME_SIDE if lab else MAX_CORRELATED_SETUPS):
            return self.opinion(Stance.BLOCK, 1, f"сильно коррелированных позиций в ту же сторону уже: {same_side_corr}",
                                data=data | {"size_mult": 0.0})
        mult = similarity_mult((r["corr_1h"], r["risk"]) for r in rows if r["side"] == side.value)
        if mult < 0.95:
            return self.opinion(Stance.INFO, 1, "открыты похожие сделки в ту же сторону: размер "
                                f"{mult:.0%} от обычного", data=data | {"size_mult": round(mult, 3)})
        hedging = any(r["corr_1h"] is not None and r["corr_1h"] >= HIGH_CORR and r["side"] != side.value
                      for r in rows)
        why = "сделка частично хеджирует открытую позицию" if hedging else "корреляция с открытыми позициями низкая"
        return self.opinion(Stance.INFO, 1, why, data=data | {"size_mult": 1.0, "hedges_existing": hedging})
