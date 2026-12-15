"""Market Analyst: regime, trend and key levels on 15m and 1h. Pure code, no LLM."""

from __future__ import annotations

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Stance
from swarm_core.indicators.ta import Regime, market_state

CONTEXT_TFS = ("15m", "1h")


class MarketAnalyst(BaseAgent):
    code = "market_analyst"
    name = "Market Analyst"
    role = "Определяет режим рынка (тренд, флэт, высокая волатильность), направление и ключевые уровни."

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        for tf in (*CONTEXT_TFS, ctx.timeframe):
            st = market_state(ctx.bars.get(tf, []))
            if st:
                ctx.states[tf] = st
        missing = [tf for tf in CONTEXT_TFS if tf not in ctx.states]
        if missing:
            return self.opinion(Stance.NEUTRAL, 0, f"мало истории свечей для {', '.join(missing)}")
        h1, m15 = ctx.states["1h"], ctx.states["15m"]
        data = {tf: {"regime": st.regime.value, "adx": round(st.adx, 1), "atr_pct": round(st.atr_pct * 100, 3),
                     "atr_vs_median": round(st.atr_vs_median, 2), "ema_fast": st.ema_fast, "ema_slow": st.ema_slow,
                     "levels": [{"price": lv.price, "kind": lv.kind, "touches": lv.touches} for lv in st.levels]}
                for tf, st in ctx.states.items()}
        if Regime.HIGH_VOL in (h1.regime, m15.regime):
            return self.opinion(Stance.NEUTRAL, 0.2, "высокая волатильность: направленный сигнал ненадёжен",
                                data=data)
        up = {Regime.TREND_UP}
        down = {Regime.TREND_DOWN}
        if h1.regime in up and m15.regime in up:
            conf = min(1.0, 0.5 + (h1.adx - 25) / 50 + (m15.adx - 25) / 100)
            return self.opinion(Stance.LONG, conf, f"восходящий тренд на 1h и 15m (ADX {h1.adx:.0f}/{m15.adx:.0f})",
                                data=data)
        if h1.regime in down and m15.regime in down:
            conf = min(1.0, 0.5 + (h1.adx - 25) / 50 + (m15.adx - 25) / 100)
            return self.opinion(Stance.SHORT, conf, f"нисходящий тренд на 1h и 15m (ADX {h1.adx:.0f}/{m15.adx:.0f})",
                                data=data)
        if h1.regime in up and m15.regime is not Regime.TREND_DOWN:
            return self.opinion(Stance.LONG, 0.35, "тренд вверх на 1h, 15m без подтверждения", data=data)
        if h1.regime in down and m15.regime is not Regime.TREND_UP:
            return self.opinion(Stance.SHORT, 0.35, "тренд вниз на 1h, 15m без подтверждения", data=data)
        if h1.regime is Regime.RANGE:
            return self.opinion(Stance.NEUTRAL, 0.5, "флэт на 1h: работают только сделки от границ диапазона",
                                data=data | {"range": True})
        return self.opinion(Stance.NEUTRAL, 0.3, f"режим не определён (1h {h1.regime}, 15m {m15.regime})", data=data)
