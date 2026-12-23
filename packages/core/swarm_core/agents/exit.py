"""Exit Agent: manages positions opened by agents. Pure code.

Any trade opened with an early take gives up that part of the position first, once.
Strategy Lab trades follow their own rules; trend setups run to their stop or target. For the rest, in order:
1. 1h regime flipped against the position while it is not yet +0.5R: close.
2. Time stop: open for 48 trigger bars and still within +-0.3R: close.
3. +1R or more: move the stop to breakeven, the price where the exit also pays both fees and slippage.
4. +1.5R or more: trail the stop at 1.5 ATR behind the close, never worse than breakeven.
A stop only gets tighter, and only by a step worth a request to the exchange.
"""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Levels, Stance
from swarm_core.agents.entry import WIDE_SETUPS, WIDE_TARGET_R
from swarm_core.indicators.ta import Regime, atr, market_state

TIME_STOP_BARS = 48
SLIPPAGE = Decimal("0.0002")  # expected on the stop order, the same as in the Strategy Lab
MIN_STEP_R = 0.05  # a trailing stop moves in steps of at least this much


def _far_target(m: dict, entry: float, risk: float) -> bool:
    """Opened under the wide-stop rules (target about 5R), not an older position with the near target."""
    tp = m.get("take_profit")
    return tp is not None and abs(float(tp) - entry) / risk >= 0.8 * WIDE_TARGET_R


def near_target(lv: Levels, k: Decimal, tick: Decimal) -> Levels:
    """The same trade with its target at k times the risk; a target already closer stays."""
    long, dist = lv.take_profit > lv.entry, abs(lv.entry - lv.stop_loss) * k
    if abs(lv.take_profit - lv.entry) <= dist:
        return lv
    tp = lv.entry + dist if long else lv.entry - dist
    return lv.model_copy(update={"take_profit": (tp / tick).to_integral_value() * tick})


def _early_take(m: dict, r: float, entry: float, risk: float) -> dict | None:
    """The early take of this trade (written at the entry, so older trades have none) when it is due now."""
    e, tp = m.get("early_take"), m.get("take_profit")
    if not e or m.get("early_done") or r < float(e["r"]):
        return None
    if tp in (None, "None") or abs(float(tp) - entry) / risk <= float(e["r"]) * 1.05:
        return None  # its own target is about as close
    return e


def breakeven(entry: Decimal, long: bool, fee: Decimal, tick: Decimal) -> Decimal:
    """Stop price where the trade nets zero after the entry fee, the exit fee and slippage, rounded in our favour."""
    if long:
        return (entry * (1 + fee) / (1 - fee - SLIPPAGE) / tick).to_integral_value(ROUND_CEILING) * tick
    return (entry * (1 - fee) / (1 + fee + SLIPPAGE) / tick).to_integral_value(ROUND_FLOOR) * tick


class ExitAgent(BaseAgent):
    code = "exit"
    name = "Exit Agent"
    role = "Сопровождает открытые позиции: безубыток, трейлинг-стоп, выход при смене режима и по времени."

    def _reduce(self, early: dict, r: float, base: dict) -> AgentOpinion:
        part = Decimal(str(early["part"]))
        return self.opinion(Stance.INFO, 1, f"{r:+.2f}R: закрываем {part:.0%} позиции, остаток идёт до цели",
                            data=base | {"action": "reduce", "part": str(part), "reason": "early_take"})

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        m = ctx.managed
        bars = ctx.bars.get(ctx.timeframe, [])
        if not m or not bars:
            return self.opinion(Stance.INFO, 1, "нет позиции под управлением", data={"action": "hold"})
        long = m["side"] == "buy"
        entry, init_stop = float(m["entry"]), float(m["initial_stop"])
        cur_stop = float(m["stop_loss"]) if m.get("stop_loss") else init_stop
        risk = abs(entry - init_stop) or 1e-12
        close = bars[-1].close
        r = (close - entry) / risk if long else (entry - close) / risk
        base = {"r": round(r, 2), "close": close, "stop": cur_stop}
        early = _early_take(m, r, entry, risk)
        if str(m.get("strategy", "")).startswith("lab:"):
            # a Strategy Lab position follows its own tested exit rules, not the generic ones below
            lab = ctx.lab.get("exit") or {"action": "hold", "reason": "нет данных лаборатории"}
            act = "close" if lab.get("action") == "close" else "hold"
            if act == "hold" and early:
                return self._reduce(early, r, base)
            return self.opinion(Stance.INFO, 1, f"{m['strategy']}: {lab.get('reason', '')} ({r:+.2f}R)",
                                data=base | {"action": act, "reason": "lab_rule" if act == "close" else None})
        if early:
            return self._reduce(early, r, base)
        if m.get("strategy") in WIDE_SETUPS and (m.get("fixed_target") or _far_target(m, entry, risk)):
            # tested with stop and target only: an early breakeven or a 5m trail would cut the rare 5R winners
            return self.opinion(Stance.INFO, 1, f"широкий стоп: до стопа или цели ({r:+.2f}R)",
                                data=base | {"action": "hold"})
        h1 = market_state(ctx.bars.get("1h", []))
        against = Regime.TREND_DOWN if long else Regime.TREND_UP
        if h1 and h1.regime is against and r < 0.5:
            return self.opinion(Stance.INFO, 1, f"режим 1h сменился на {h1.regime.value}, позиция {r:+.2f}R: выход",
                                data=base | {"action": "close", "reason": "regime_flip"})
        opened = datetime.fromisoformat(m["opened_at"])
        bar_s = (bars[-1].ts - bars[-2].ts) if len(bars) > 1 else 300
        held = (ctx.now - opened).total_seconds() / bar_s
        if held >= TIME_STOP_BARS and abs(r) < 0.3:
            return self.opinion(Stance.INFO, 1, f"{held:.0f} свечей без движения ({r:+.2f}R): выход по времени",
                                data=base | {"action": "close", "reason": "time_stop"})
        if r >= 1.0:
            tick, sign = ctx.instrument.tick_size, 1 if long else -1
            be = new_stop = breakeven(Decimal(m["entry"]), long, ctx.instrument.fee_taker, tick)
            why = f"{r:+.2f}R: стоп в безубыток с учётом комиссий"
            a = atr(bars)[-1]
            if r >= 1.5 and a:
                trail = (Decimal(str(close - sign * 1.5 * a)) / tick).to_integral_value() * tick
                if (trail - be) * sign > 0:
                    new_stop, why = trail, f"{r:+.2f}R: трейлинг-стоп 1.5 ATR"
            cur = Decimal(str(cur_stop))
            step = (new_stop - cur) * sign
            secured = (cur - be) * sign >= 0  # already at breakeven: only a worthwhile step is sent
            valid = (Decimal(str(close)) - new_stop) * sign > 0  # otherwise the stop would fire at once
            if step > 0 and valid and (not secured or float(step) >= MIN_STEP_R * risk):
                return self.opinion(Stance.INFO, 1, why, data=base | {"action": "move_stop",
                                                                      "stop_loss": str(new_stop)})
        return self.opinion(Stance.INFO, 1, f"держим ({r:+.2f}R)", data=base | {"action": "hold"})
