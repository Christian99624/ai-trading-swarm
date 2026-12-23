"""Risk Manager Agent: pre-trade checks before an order is even proposed. Pure code, never uses the LLM.

The independent risk service re-checks every order with the hard limits; this agent adds
trade-quality rules (R:R, stop distance vs ATR, funding, liquidation cascades) and sizes the trade.
"""

from __future__ import annotations

from decimal import Decimal

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Stance
from swarm_core.agents.entry import WIDE_SETUPS
from swarm_core.indicators.ta import atr
from swarm_core.risk.engine import position_size_for_risk

MIN_RR = Decimal("1.5")
MIN_STOP_ATR = 0.5
MAX_STOP_ATR = 4.0
MAX_STOP_ATR_1H = 4.0  # wide-stop setups put the stop in 1h ATR
# Strategy Lab stops are built on 4h-1d bars, so ATR of the 5m trigger bar says nothing about them: check % of price
LAB_MIN_STOP, LAB_MAX_STOP = Decimal("0.003"), Decimal("0.30")
SLIPPAGE = Decimal("0.0002")  # expected slippage per side, fraction of price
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
        lab_sig = (entry.data or {}).get("lab") or {}
        if lab_sig.get("order_kind") == "limit":  # tested with its own 1R target; R:R is part of that test
            check("rr", True, f"R:R {lv.rr:.2f} (цель стратегии из лаборатории)")
            ok = True
        else:
            ok = check("rr", lv.rr >= MIN_RR, f"R:R {lv.rr:.2f} (мин {MIN_RR})")
        if (entry.strategy or "").startswith("lab:"):
            pct = abs(lv.entry - lv.stop_loss) / lv.entry
            ok &= check("stop_distance", LAB_MIN_STOP <= pct <= LAB_MAX_STOP,
                        f"стоп {pct * 100:.2f}% цены (допустимо {LAB_MIN_STOP * 100:.1f}–{LAB_MAX_STOP * 100:.0f}%)")
        elif entry.strategy in WIDE_SETUPS and "1h" in ctx.states:
            n = stop_dist / (ctx.states["1h"].atr or 1e-12)
            ok &= check("stop_distance", MIN_STOP_ATR <= n <= MAX_STOP_ATR_1H,
                        f"стоп {n:.2f} ATR 1h (допустимо {MIN_STOP_ATR}–{MAX_STOP_ATR_1H})")
        elif a:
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
        # a stopped trade also pays two taker fees and slippage: size so that all of it fits into the risk budget
        cost = lv.entry * 2 * (ctx.instrument.fee_taker + SLIPPAGE)
        cap = ctx.setup_max_cost_r.get(entry.strategy or "")
        if cap is not None and lv.entry != lv.stop_loss:
            share = cost / abs(lv.entry - lv.stop_loss)
            ok &= check("cost_to_risk", share <= cap,
                        f"комиссии и проскальзывание {share:.0%} от риска (допустимо до {cap:.0%})")
        worst = lv.stop_loss - cost if long else lv.stop_loss + cost
        risk = ctx.risk_per_trade
        quality = ctx.risk_shares.get((entry.strategy or "").removeprefix("lab:"))
        if entry.strategy and not entry.strategy.startswith("lab:"):
            risk *= ctx.setup_risk.get(entry.strategy, ctx.setup_risk_mult)
        elif quality:
            risk *= Decimal(str(quality["share"]))
        elif lab_sig.get("risk_mult"):
            risk *= Decimal(str(lab_sig["risk_mult"]))
        qty = position_size_for_risk(ctx.equity, risk, lv.entry, worst, ctx.instrument)
        ok &= check("size", qty >= ctx.instrument.min_qty,
                    f"размер {qty} при риске {risk * 100:.2f}% от {ctx.equity:.2f}"
                    + (f" ({quality['reason']})" if quality else ""))
        data = {"checks": checks, "qty": str(qty), "risk_usd": str((ctx.equity * risk).quantize(
            Decimal("0.01"))), "share": str(risk / ctx.risk_per_trade if ctx.risk_per_trade else Decimal(1))}
        if not ok:
            failed = ", ".join(c["detail"] for c in checks if not c["passed"])
            return self.opinion(Stance.BLOCK, 1, f"вето: {failed}", data=data)
        return self.opinion(Stance.INFO, 1, f"проверки пройдены, размер {qty}"
                            + (f"; {quality['reason']}" if quality and quality["share"] < quality["base"] else ""),
                            data=data)
