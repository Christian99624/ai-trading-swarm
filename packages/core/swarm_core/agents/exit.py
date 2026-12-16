"""Exit Agent: manages positions opened by agents. Pure code.

Rules, in order:
1. 1h regime flipped against the position while it is not yet +0.5R: close.
2. Time stop: open for 48 trigger bars and still within +-0.3R: close.
3. +1.5R or more: trail the stop at 1.5 ATR behind the close (only tighter).
4. +1R or more: move the stop to breakeven plus 0.05R (covers fees).
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Stance
from swarm_core.indicators.ta import Regime, atr, market_state

TIME_STOP_BARS = 48


class ExitAgent(BaseAgent):
    code = "exit"
    name = "Exit Agent"
    role = "Сопровождает открытые позиции: безубыток, трейлинг-стоп, выход при смене режима и по времени."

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
        if str(m.get("strategy", "")).startswith("lab:"):
            # a Strategy Lab position follows its own tested exit rules, not the generic ones below
            lab = ctx.lab.get("exit") or {"action": "hold", "reason": "нет данных лаборатории"}
            act = "close" if lab.get("action") == "close" else "hold"
            return self.opinion(Stance.INFO, 1, f"{m['strategy']}: {lab.get('reason', '')} ({r:+.2f}R)",
                                data=base | {"action": act, "reason": "lab_rule" if act == "close" else None})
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
        tick = ctx.instrument.tick_size
        new_stop = None
        why = ""
        a = atr(bars)[-1]
        if r >= 1.5 and a:
            trail = close - 1.5 * a if long else close + 1.5 * a
            if (long and trail > cur_stop) or (not long and trail < cur_stop):
                new_stop, why = trail, f"{r:+.2f}R: трейлинг-стоп 1.5 ATR"
        if new_stop is None and r >= 1.0:
            be = entry + 0.05 * risk if long else entry - 0.05 * risk
            if (long and cur_stop < be) or (not long and cur_stop > be):
                new_stop, why = be, f"{r:+.2f}R: стоп в безубыток"
        if new_stop is not None:
            q = (Decimal(str(new_stop)) / tick).to_integral_value() * tick
            return self.opinion(Stance.INFO, 1, why, data=base | {"action": "move_stop", "stop_loss": str(q)})
        return self.opinion(Stance.INFO, 1, f"держим ({r:+.2f}R)", data=base | {"action": "hold"})
