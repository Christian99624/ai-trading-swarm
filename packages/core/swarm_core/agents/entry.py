"""Entry Agent: finds a concrete setup on the trigger timeframe and proposes entry, stop and target.

Setups (all on closed bars):
- trend_pullback: higher-timeframe trend, price pulled back to EMA21 and closed back in trend direction
- range_reversion: higher-timeframe range, rejection candle at a support/resistance level
- breakout: close beyond a level with volume above 1.5x the 20-bar average
"""

from __future__ import annotations

from decimal import Decimal

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Levels, Stance
from swarm_core.indicators.ta import Bar, Level, Regime, atr, ema

MIN_RR = 1.5


def _q(x: float, tick: Decimal) -> Decimal:
    return (Decimal(str(x)) / tick).to_integral_value() * tick


def _levels(ctx: AgentContext) -> list[Level]:
    out: list[Level] = []
    for tf in ("1h", "15m"):
        st = ctx.states.get(tf)
        if st:
            out.extend(st.levels)
    return out


def _target(side: Stance, entry: float, stop: float, levels: list[Level]) -> float:
    """Nearest opposing level giving at least MIN_RR, otherwise a 2R target."""
    risk = abs(entry - stop)
    if side is Stance.LONG:
        cands = sorted(lv.price for lv in levels if lv.price >= entry + MIN_RR * risk)
        return cands[0] if cands else entry + 2 * risk
    cands = sorted((lv.price for lv in levels if lv.price <= entry - MIN_RR * risk), reverse=True)
    return cands[0] if cands else entry - 2 * risk


class EntryAgent(BaseAgent):
    code = "entry"
    name = "Entry Agent"
    role = "Ищет точку входа: откат по тренду, отбой от уровня во флэте, пробой с объёмом. Даёт вход, стоп и цель."

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        bars = ctx.bars.get(ctx.timeframe, [])
        h1 = ctx.states.get("1h")
        if len(bars) < 60 or h1 is None:
            return self.opinion(Stance.NEUTRAL, 0, "недостаточно данных для поиска входа")
        a = atr(bars)[-1]
        e21 = ema([b.close for b in bars], 21)[-1]
        if not a or e21 is None:
            return self.opinion(Stance.NEUTRAL, 0, "индикаторы не готовы")
        for setup in (self._breakout, self._trend_pullback, self._range_reversion):
            op = setup(ctx, bars, a, e21, h1.regime)
            if op:
                return op
        return self.opinion(Stance.NEUTRAL, 0, "нет сетапа на закрытой свече", data={"atr": a, "ema21": e21})

    def _make(self, ctx: AgentContext, side: Stance, stop: float, conf: float, strategy: str,
              why: str) -> AgentOpinion | None:
        entry = ctx.bars[ctx.timeframe][-1].close
        if (side is Stance.LONG and stop >= entry) or (side is Stance.SHORT and stop <= entry):
            return None
        tp = _target(side, entry, stop, _levels(ctx))
        tick = ctx.instrument.tick_size
        lv = Levels(entry=_q(entry, tick), stop_loss=_q(stop, tick), take_profit=_q(tp, tick))
        if lv.rr < Decimal(str(MIN_RR)):
            return None
        return self.opinion(side, conf, f"{why}; R:R {lv.rr:.2f}", levels=lv, strategy=strategy)

    def _trend_pullback(self, ctx, bars: list[Bar], a: float, e21: float, regime: Regime) -> AgentOpinion | None:
        last, prev = bars[-1], bars[-2]
        recent = bars[-6:]
        if regime is Regime.TREND_UP:
            touched = min(b.low for b in recent[:-1]) <= e21 + 0.3 * a
            if touched and last.close > e21 and last.close > last.open and last.close > prev.high:
                stop = min(b.low for b in recent) - 0.2 * a
                return self._make(ctx, Stance.LONG, stop, 0.6, "trend_pullback",
                                  "откат к EMA21 в восходящем тренде, закрытие выше максимума предыдущей свечи")
        if regime is Regime.TREND_DOWN:
            touched = max(b.high for b in recent[:-1]) >= e21 - 0.3 * a
            if touched and last.close < e21 and last.close < last.open and last.close < prev.low:
                stop = max(b.high for b in recent) + 0.2 * a
                return self._make(ctx, Stance.SHORT, stop, 0.6, "trend_pullback",
                                  "откат к EMA21 в нисходящем тренде, закрытие ниже минимума предыдущей свечи")
        return None

    def _range_reversion(self, ctx, bars: list[Bar], a: float, e21: float, regime: Regime) -> AgentOpinion | None:
        if regime is not Regime.RANGE:
            return None
        last = bars[-1]
        rng = last.high - last.low
        if rng <= 0:
            return None
        for lv in _levels(ctx):
            if lv.touches < 2:
                continue
            near = abs(last.low - lv.price) <= 0.3 * a if lv.kind == "support" else abs(last.high - lv.price) <= 0.3 * a
            if not near:
                continue
            if lv.kind == "support" and (last.close - last.low) / rng >= 0.6:
                return self._make(ctx, Stance.LONG, min(last.low, lv.price) - 0.3 * a, 0.5, "range_reversion",
                                  f"отбой от поддержки {lv.price:.6g} ({lv.touches} касаний) во флэте")
            if lv.kind == "resistance" and (last.high - last.close) / rng >= 0.6:
                return self._make(ctx, Stance.SHORT, max(last.high, lv.price) + 0.3 * a, 0.5, "range_reversion",
                                  f"отбой от сопротивления {lv.price:.6g} ({lv.touches} касаний) во флэте")
        return None

    def _breakout(self, ctx, bars: list[Bar], a: float, e21: float, regime: Regime) -> AgentOpinion | None:
        if regime is Regime.HIGH_VOL:
            return None
        last, prev = bars[-1], bars[-2]
        avg_vol = sum(b.volume for b in bars[-21:-1]) / 20
        if avg_vol <= 0 or last.volume < 1.5 * avg_vol:
            return None
        for lv in _levels(ctx):
            if lv.touches < 2:
                continue
            if prev.close <= lv.price < last.close and regime is not Regime.TREND_DOWN:
                return self._make(ctx, Stance.LONG, lv.price - 0.5 * a, 0.55, "breakout",
                                  f"пробой {lv.price:.6g} с объёмом x{last.volume / avg_vol:.1f}")
            if prev.close >= lv.price > last.close and regime is not Regime.TREND_UP:
                return self._make(ctx, Stance.SHORT, lv.price + 0.5 * a, 0.55, "breakout",
                                  f"пробой {lv.price:.6g} вниз с объёмом x{last.volume / avg_vol:.1f}")
        return None
