"""Entry Agent: finds a concrete setup on the trigger timeframe and proposes entry, stop and target.

Setups (all on closed bars):
- trend_pullback: higher-timeframe trend, price pulled back to EMA21 and closed back in trend direction
- range_reversion: higher-timeframe range, rejection candle at a support/resistance level
- breakout: close beyond a level with volume above 1.5x the 20-bar average
- liquidation_fade: a liquidation cascade on one side, then an absorption candle at the extreme
- funding_reversal: extreme funding, price stretched from EMA21 and a reversal candle against the crowd
- session_breakout: first close beyond the 30-minute opening range of Asia, London or New York
- vwap_reversion: in a range, a wick through the 2-sigma band of the daily VWAP that closes back inside
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from decimal import Decimal

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Levels, Stance
from swarm_core.indicators.ta import Bar, Level, Regime, atr, ema

MIN_RR = 1.5
LIQ_FADE_NOTIONAL = Decimal("1000000")  # USD liquidated on one side in 15m
FUNDING_EXTREME = Decimal("0.0005")  # 0.05% per interval, about 5x the usual rate
SESSIONS = (("Азия", 0), ("Лондон", 7 * 3600), ("Нью-Йорк", 13 * 3600 + 1800))  # opens, seconds after 00:00 UTC
OPENING_RANGE_S = 1800
SESSION_WINDOW_S = 3 * 3600
MIN_SHORT_TARGET = 0.15  # lowest take profit of a short, fraction of entry (Bybit refuses below 10% of the price)
# Setups with a wide stop and a far target (breakout joined them on 22.12.2026). A stop of 1-2 ATR of a 5m bar sits
# inside the noise and the round trip costs 0.2-0.4R; measured on Bybit 2021-2026 (docs/strategy-lab.md) only wide
# stops with a far target pay or, for breakout, stop losing.
WIDE_STOP_ATR_1H = 2.0
WIDE_TARGET_R = 5.0
WIDE_SETUPS = ("trend_pullback", "session_breakout", "breakout")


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


def _trend_against(ctx: AgentContext, side: Stance) -> bool:
    """The trigger timeframe itself trends against the trade (1h and 15m regimes lag a V-shaped reversal)."""
    st = ctx.states.get(ctx.timeframe)
    return st is not None and st.regime is (Regime.TREND_DOWN if side is Stance.LONG else Regime.TREND_UP)


def trend_filter(ctx: AgentContext, side: Stance, close: float) -> str | None:
    """Why a trend setup must not be traded on this side, or None. Missing data means no trade."""
    s = 1 if side is Stance.LONG else -1
    h1, m15, htf = ctx.states.get("1h"), ctx.states.get("15m"), ctx.htf
    if h1 is None or m15 is None or not htf:
        return "нет данных старших таймфреймов"
    if _trend_against(ctx, side):
        return f"{ctx.timeframe} уже в тренде против сделки"
    if s * (h1.close - h1.ema_fast) <= 0 or s * (close - h1.ema_fast) <= 0 or s * (m15.close - m15.ema_fast) <= 0:
        return "цена на 1h/15m уже по другую сторону EMA21"
    if s * (htf["h4_close"] - htf["h4_ema55"]) <= 0:
        return "против тренда 4h (EMA55)"
    if s * (htf["day_close"] - htf["day_sma100"]) <= 0:
        return "против дневного тренда (SMA100)"
    return None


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
        lab = self._lab(ctx)
        if lab:
            return lab
        for setup in (self._liquidation_fade, self._funding_reversal, self._breakout, self._session_breakout,
                      self._trend_pullback, self._range_reversion, self._vwap_reversion):
            op = setup(ctx, bars, a, e21, h1.regime)
            if op:
                return op
        return self.opinion(Stance.NEUTRAL, 0, "нет сетапа на закрытой свече", data={"atr": a, "ema21": e21})

    def _lab(self, ctx: AgentContext) -> AgentOpinion | None:
        """Strategy Lab signal on the strategy's just-closed bar (computed by the service from venue history)."""
        for sig in ctx.lab.get("signals", []):
            if sig.get("signal") not in ("LONG", "SHORT") or sig.get("stop_loss") is None:
                continue
            side = Stance.LONG if sig["signal"] == "LONG" else Stance.SHORT
            tick = ctx.instrument.tick_size
            if sig.get("order_kind") == "limit":  # rests at the strategy's own price, levels as tested
                lv = Levels(entry=_q(sig["entry"], tick), stop_loss=_q(sig["stop_loss"], tick),
                            take_profit=_q(sig["take_profit"], tick))
                return self.opinion(side, 0.7, f"{sig.get('reason', '')}; R:R {lv.rr:.2f}", levels=lv,
                                    strategy=f"lab:{sig['strategy']}", data={"lab": sig})
            entry = ctx.bars[ctx.timeframe][-1].close  # market order now; keep the strategy's stop distance
            dist = abs(sig["entry"] - sig["stop_loss"])
            stop = entry - dist if side is Stance.LONG else entry + dist
            if sig.get("take_profit") is not None:
                tdist = abs(sig["take_profit"] - sig["entry"])
                # a 10R runner target of a short with a wide stop can be below zero, and the exchange refuses it
                tp = entry + tdist if side is Stance.LONG else max(entry - tdist, entry * MIN_SHORT_TARGET)
            else:
                tp = None
            lv = Levels(entry=_q(entry, tick), stop_loss=_q(stop, tick),
                        take_profit=_q(tp if tp is not None else entry, tick))
            why = sig.get("reason", "")
            if sig.get("target_is_runner"):
                why += "; цель-ограничитель, выход по правилам стратегии"
            return self.opinion(side, 0.7, f"{why}; R:R {lv.rr:.2f}", levels=lv, strategy=f"lab:{sig['strategy']}",
                                data={"lab": sig})
        return None

    def _make(self, ctx: AgentContext, side: Stance, stop: float, conf: float, strategy: str,
              why: str, tp: float | None = None) -> AgentOpinion | None:
        entry = ctx.bars[ctx.timeframe][-1].close
        if (side is Stance.LONG and stop >= entry) or (side is Stance.SHORT and stop <= entry):
            return None
        if tp is None:
            tp = _target(side, entry, stop, _levels(ctx))
        tick = ctx.instrument.tick_size
        lv = Levels(entry=_q(entry, tick), stop_loss=_q(stop, tick), take_profit=_q(tp, tick))
        if lv.rr < Decimal(str(MIN_RR)):
            return None
        return self.opinion(side, conf, f"{why}; R:R {lv.rr:.2f}", levels=lv, strategy=strategy)

    def _trend_trade(self, ctx, side: Stance, stop: float, conf: float, strategy: str, why: str) -> AgentOpinion | None:
        """A setup in the direction of every timeframe up to the daily one: wide stop, far target."""
        entry = ctx.bars[ctx.timeframe][-1].close
        if trend_filter(ctx, side, entry):
            return None
        return self._wide_trade(ctx, side, stop, conf, strategy, why + "; тренд 15m–1d в ту же сторону")

    def _wide_trade(self, ctx, side: Stance, stop: float, conf: float, strategy: str, why: str) -> AgentOpinion | None:
        """Stop at the setup's own level but never closer than WIDE_STOP_ATR_1H, target WIDE_TARGET_R."""
        entry = ctx.bars[ctx.timeframe][-1].close
        dist = max(abs(entry - stop), WIDE_STOP_ATR_1H * ctx.states["1h"].atr)
        s = 1 if side is Stance.LONG else -1
        tp = entry + s * WIDE_TARGET_R * dist
        if side is Stance.SHORT:
            tp = max(tp, entry * MIN_SHORT_TARGET)  # a wild 1h bar would put the target at or below zero
        return self._make(ctx, side, entry - s * dist, conf, strategy, why, tp=tp)

    def _trend_pullback(self, ctx, bars: list[Bar], a: float, e21: float, regime: Regime) -> AgentOpinion | None:
        last, prev = bars[-1], bars[-2]
        recent = bars[-6:]
        m15 = ctx.states.get("15m")
        if m15 is None or m15.regime is not regime:
            return None  # tested with 1h and 15m trending together
        if regime is Regime.TREND_UP:
            touched = min(b.low for b in recent[:-1]) <= e21 + 0.3 * a
            if touched and last.close > e21 and last.close > last.open and last.close > prev.high:
                stop = min(b.low for b in recent) - 0.2 * a
                return self._trend_trade(ctx, Stance.LONG, stop, 0.6, "trend_pullback",
                                  "откат к EMA21 в восходящем тренде, закрытие выше максимума предыдущей свечи")
        if regime is Regime.TREND_DOWN:
            touched = max(b.high for b in recent[:-1]) >= e21 - 0.3 * a
            if touched and last.close < e21 and last.close < last.open and last.close < prev.low:
                stop = max(b.high for b in recent) + 0.2 * a
                return self._trend_trade(ctx, Stance.SHORT, stop, 0.6, "trend_pullback",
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
                return self._wide_trade(ctx, Stance.LONG, lv.price - 0.5 * a, 0.55, "breakout",
                                        f"пробой {lv.price:.6g} с объёмом x{last.volume / avg_vol:.1f}")
            if prev.close >= lv.price > last.close and regime is not Regime.TREND_UP:
                return self._wide_trade(ctx, Stance.SHORT, lv.price + 0.5 * a, 0.55, "breakout",
                                        f"пробой {lv.price:.6g} вниз с объёмом x{last.volume / avg_vol:.1f}")
        return None

    def _liquidation_fade(self, ctx, bars: list[Bar], a: float, e21: float, regime: Regime) -> AgentOpinion | None:
        last = bars[-1]
        rng = last.high - last.low
        if rng <= 0:
            return None
        recent, window = bars[-3:], bars[-24:]
        longs_liq = ctx.liquidations.get("sell", Decimal(0))  # forced sells = longs liquidated
        shorts_liq = ctx.liquidations.get("buy", Decimal(0))
        low = min(b.low for b in recent)
        if (longs_liq >= LIQ_FADE_NOTIONAL and low <= min(b.low for b in window)
                and last.close > last.open and (last.close - last.low) / rng >= 0.6
                and self._cascade_over(ctx, recent, e21, Stance.LONG)):
            return self._make(ctx, Stance.LONG, low - 0.3 * a, 0.5, "liquidation_fade",
                              f"каскад ликвидаций лонгов {longs_liq:,.0f} USD за 15м выдохся, свеча каскада выкуплена")
        high = max(b.high for b in recent)
        if (shorts_liq >= LIQ_FADE_NOTIONAL and high >= max(b.high for b in window)
                and last.close < last.open and (last.high - last.close) / rng >= 0.6
                and self._cascade_over(ctx, recent, e21, Stance.SHORT)):
            return self._make(ctx, Stance.SHORT, high + 0.3 * a, 0.5, "liquidation_fade",
                              f"каскад ликвидаций шортов {shorts_liq:,.0f} USD за 15м выдохся, свеча каскада распродана")
        return None

    @staticmethod
    def _cascade_over(ctx, recent: list[Bar], e21: float, side: Stance) -> bool:
        """The cascade has ended, not paused: a later bar closed beyond the whole climax bar, and while the trigger
        timeframe still trends with the cascade the close must also be back on our side of EMA21."""
        last = recent[-1]
        if side is Stance.LONG:
            climax = min(recent, key=lambda b: b.low)
            return climax is not last and last.close > climax.high and (
                not _trend_against(ctx, side) or last.close > e21)
        climax = max(recent, key=lambda b: b.high)
        return climax is not last and last.close < climax.low and (
            not _trend_against(ctx, side) or last.close < e21)

    def _funding_reversal(self, ctx, bars: list[Bar], a: float, e21: float, regime: Regime) -> AgentOpinion | None:
        d = ctx.derivatives or {}
        raw = d.get("funding_avg", d.get("funding_rate"))  # all venues agree it is extreme, not one outlier
        if raw is None:
            return None
        fr = Decimal(str(raw))
        last, prev, recent = bars[-1], bars[-2], bars[-6:]
        pct = f"{fr * 100:.4f}%"
        if fr >= FUNDING_EXTREME and last.high >= e21 + 2 * a and last.close < last.open and last.close < prev.low:
            return self._make(ctx, Stance.SHORT, max(b.high for b in recent) + 0.2 * a, 0.5, "funding_reversal",
                              f"фандинг {pct}: лонги перегреты, цена растянута от EMA21, разворотная свеча")
        if fr <= -FUNDING_EXTREME and last.low <= e21 - 2 * a and last.close > last.open and last.close > prev.high:
            return self._make(ctx, Stance.LONG, min(b.low for b in recent) - 0.2 * a, 0.5, "funding_reversal",
                              f"фандинг {pct}: шорты перегреты, цена растянута от EMA21, разворотная свеча")
        return None

    def _session_breakout(self, ctx, bars: list[Bar], a: float, e21: float, regime: Regime) -> AgentOpinion | None:
        if regime is Regime.HIGH_VOL:
            return None
        last = bars[-1]
        day = last.ts - last.ts % 86400
        avg_vol = sum(b.volume for b in bars[-21:-1]) / 20
        if avg_vol <= 0 or last.volume < 1.2 * avg_vol:
            return None
        for name, offset in SESSIONS:
            start = day + offset
            or_end = start + OPENING_RANGE_S
            if not (or_end <= last.ts < start + SESSION_WINDOW_S):
                continue
            opening = [b for b in bars if start <= b.ts < or_end]
            after = [b for b in bars[:-1] if b.ts >= or_end]
            if len(opening) < 3:
                continue
            hi, lo = max(b.high for b in opening), min(b.low for b in opening)
            mid = (hi + lo) / 2
            if last.close > hi and all(b.close <= hi for b in after) and regime is not Regime.TREND_DOWN:
                return self._trend_trade(ctx, Stance.LONG, mid, 0.5, "session_breakout",
                                  f"пробой диапазона открытия ({name}) {lo:.6g}–{hi:.6g} вверх, объём "
                                  f"x{last.volume / avg_vol:.1f}")
            if last.close < lo and all(b.close >= lo for b in after) and regime is not Regime.TREND_UP:
                return self._trend_trade(ctx, Stance.SHORT, mid, 0.5, "session_breakout",
                                  f"пробой диапазона открытия ({name}) {lo:.6g}–{hi:.6g} вниз, объём "
                                  f"x{last.volume / avg_vol:.1f}")
        return None

    def _vwap_reversion(self, ctx, bars: list[Bar], a: float, e21: float, regime: Regime) -> AgentOpinion | None:
        if regime is not Regime.RANGE:
            return None
        last = bars[-1]
        day = last.ts - last.ts % 86400
        today = [b for b in bars if b.ts >= day]
        vol = sum(b.volume for b in today)
        if len(today) < 12 or vol <= 0:
            return None
        tps = [(b.high + b.low + b.close) / 3 for b in today]
        vwap = sum(t * b.volume for t, b in zip(tps, today, strict=True)) / vol
        sd = math.sqrt(sum(b.volume * (t - vwap) ** 2 for t, b in zip(tps, today, strict=True)) / vol)
        if sd <= 0:
            return None
        lower, upper = vwap - 2 * sd, vwap + 2 * sd
        when = datetime.fromtimestamp(day, UTC).strftime("%d.%m")
        if last.low < lower < last.close < vwap:
            return self._make(ctx, Stance.LONG, last.low - 0.3 * a, 0.45, "vwap_reversion",
                              f"прокол нижней полосы 2σ VWAP {when} и возврат внутрь, цель VWAP {vwap:.6g}", tp=vwap)
        if last.high > upper > last.close > vwap:
            return self._make(ctx, Stance.SHORT, last.high + 0.3 * a, 0.45, "vwap_reversion",
                              f"прокол верхней полосы 2σ VWAP {when} и возврат внутрь, цель VWAP {vwap:.6g}", tp=vwap)
        return None
