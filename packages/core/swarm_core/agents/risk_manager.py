"""Risk Manager Agent: pre-trade checks before an order is even proposed. Pure code, never uses the LLM.

The independent risk service re-checks every order with the hard limits; this agent adds
trade-quality rules (R:R, stop distance vs ATR, funding, liquidation cascades) and sizes the trade.
"""

from __future__ import annotations

from decimal import Decimal

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Stance
from swarm_core.indicators.ta import atr
from swarm_core.risk.engine import position_size_for_risk

MIN_RR = Decimal("1.5")
MIN_STOP_ATR = 0.5
MAX_STOP_ATR = 4.0
MAX_ADVERSE_FUNDING = Decimal("0.0005")  # 0.05% per interval against the position
CASCADE_NOTIONAL = Decimal("2000000")  # USD liquidated in 15m on one side


class RiskManagerAgent(BaseAgent):
    code = "risk_manager"
    name = "Risk Manager"
    role = "Проверяет качество сделки (R:R, стоп, фандинг, каскады ликвидаций) и считает размер. Имеет право вето."

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        entry = ctx.opinions.get("entry")
        if not entry or entry.levels is None or entry.stance not in (Stance.LONG, Stance.SHORT):
            return self.opinion(Stance.INFO, 1, "нет предложения на вход")
        lv = entry.levels
        long = entry.stance is Stance.LONG
        checks: list[dict] = []

        def check(name: str, ok: bool, detail: str) -> bool:
            checks.append({"rule": name, "passed": ok, "detail": detail})
            return ok

        bars = ctx.bars.get(ctx.timeframe, [])
        a = atr(bars)[-1] if bars else None
        stop_dist = float(abs(lv.entry - lv.stop_loss))
        ok = check("rr", lv.rr >= MIN_RR, f"R:R {lv.rr:.2f} (мин {MIN_RR})")
        if a:
            ok &= check("stop_distance", MIN_STOP_ATR <= stop_dist / a <= MAX_STOP_ATR,
                        f"стоп {stop_dist / a:.2f} ATR (допустимо {MIN_STOP_ATR}–{MAX_STOP_ATR})")
        funding = Decimal(str((ctx.derivatives or {}).get("funding_rate") or 0))
        adverse = funding if long else -funding
        ok &= check("funding", adverse <= MAX_ADVERSE_FUNDING, f"фандинг {funding * 100:.4f}%")
        liq_against = ctx.liquidations.get("sell" if long else "buy", Decimal(0))
        # a long liquidation (side=sell on most venues) cascade argues against buying into it, and vice versa
        # the liquidation fade trades exactly that cascade, so the check does not apply to it
        ok &= check("liquidation_cascade", entry.strategy == "liquidation_fade" or liq_against < CASCADE_NOTIONAL,
                    f"ликвидации против направления за 15м: {liq_against:,.0f} USD")
        qty = position_size_for_risk(ctx.equity, ctx.risk_per_trade, lv.entry, lv.stop_loss, ctx.instrument)
        ok &= check("size", qty >= ctx.instrument.min_qty,
                    f"размер {qty} при риске {ctx.risk_per_trade * 100}% от {ctx.equity:.2f}")
        data = {"checks": checks, "qty": str(qty), "risk_usd": str((ctx.equity * ctx.risk_per_trade).quantize(
            Decimal("0.01")))}
        if not ok:
            failed = ", ".join(c["detail"] for c in checks if not c["passed"])
            return self.opinion(Stance.BLOCK, 1, f"вето: {failed}", data=data)
        return self.opinion(Stance.INFO, 1, f"проверки пройдены, размер {qty}", data=data)
