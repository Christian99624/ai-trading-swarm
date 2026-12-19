"""Strategies from github.com/jesse-ai/example-strategies (MIT).

Re-implemented against the lab interface. Jesse evaluates on the closed candle and fills market orders at
the current price; the lab fills at the next open, which for continuous crypto markets is the same price
within a tick. `update_position` exits become exit signals. Jesse's sizing (share of balance or % risk) is
recorded in `original`; the lab sizes every stop-based strategy at the platform's 1% risk.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import talib

from swarm_core.lab import indicators as I
from swarm_core.lab.base import Data, LabStrategy, Order, Plan, no_bars

LICENSE = "MIT"
REPO = "jesse-ai/example-strategies"


def _b(x) -> np.ndarray:
    return np.nan_to_num(np.asarray(x, dtype=float)).astype(bool)


def _ohlc(df: pd.DataFrame):
    return tuple(df[k].to_numpy(float) for k in ("open", "high", "low", "close"))


def _plan(df, long, exit_long, short=None, exit_short=None, sl=None, tp=None, exl_profit=None) -> Plan:
    n = len(df)
    long = _b(long)
    short = no_bars(n) if short is None else _b(short)
    orders = []
    for i in np.flatnonzero(long | short):
        side = 1 if long[i] else -1
        s = sl[i] if sl is not None else None
        t = tp[i] if tp is not None else None
        stop = None if s is None or np.isnan(s) else float(df["close"].iat[i] - side * s)
        target = None if t is None or np.isnan(t) else float(df["close"].iat[i] + side * t)
        orders.append(Order(i=int(i), side=side, sl=stop, tp=target))
    return Plan(orders=orders, exit_long=_b(exit_long), exit_short=no_bars(n) if exit_short is None else _b(exit_short),
                flat=no_bars(n), entry_long=long, entry_short=short,
                exit_long_if_profit=None if exl_profit is None else _b(exl_profit))


class JsDonchian(LabStrategy):
    code = "js_donchian"
    limit_entry = True
    name = "Donchian breakout + SMA200"
    source = f"{REPO}/Donchian/__init__.py"
    license = LICENSE
    timeframe = "6h"
    sizing = "notional"
    summary = "Лонг на закрытии выше максимума 20 предыдущих свечей при цене над SMA200; выход ниже минимума 20."
    original = {
        "entry": "close > Donchian(20) upper of the previous candles, filter close > SMA200",
        "exit": "close < Donchian(20) lower of the previous candles",
        "sl_tp": "none", "sizing": "whole balance (size_to_qty)", "data": "6h (results files: BTC/ETH 6h)",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, _, _, c = _ohlc(df)
        up, lo = I.donchian(df, 20)
        up, lo = pd.Series(up).shift(1).to_numpy(), pd.Series(lo).shift(1).to_numpy()
        return _plan(df, (c > up) & (c > talib.SMA(c, 200)), c < lo)


class JsIFR2(LabStrategy):
    code = "js_ifr2"
    name = "IFR2 (RSI2 < 10, Ichimoku + trend mode)"
    source = f"{REPO}/IFR2/__init__.py"
    license = LICENSE
    timeframe = "1h"
    sizing = "notional"
    summary = "Лонг, когда RSI(2) < 10 над облаком Ишимоку в трендовом режиме Hilbert; выход выше максимумов 2 свечей."
    original = {
        "entry": "RSI2 < 10; filters: close above Ichimoku cloud (20/30/120, displacement 60), HT_TRENDMODE == 1",
        "exit": "close > high of the previous candle and > high of the candle before",
        "sl_tp": "none", "sizing": "whole balance", "data": "1h (results files)",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, _, c = _ohlc(df)
        sa, sb = I.ichimoku_spans(df, 20, 30, 120, 60)
        long = (talib.RSI(c, 2) < 10) & (c > sa) & (c > sb) & (talib.HT_TRENDMODE(c) == 1)
        h1, h2 = pd.Series(h).shift(1).to_numpy(), pd.Series(h).shift(2).to_numpy()
        return _plan(df, long, (c > h1) & (c > h2))


class JsKDJ(LabStrategy):
    code = "js_kdj"
    name = "KDJ (J above D)"
    source = f"{REPO}/KDJstrategy/__init__.py"
    license = LICENSE
    timeframe = "1d"
    summary = "Лонг, когда линия J выше D (то есть K выше D); стоп 2 ATR; выход, когда J падает при прибыли или J < D."
    original = {
        "entry": "J > (K and D) — Python evaluates to J > D",
        "exit": "in profit and J below previous J; or J < D",
        "sl_tp": "stop 2 x ATR14", "sizing": "risk 5% of capital to the stop", "data": "1D (results file)",
    }
    deviations = ["Риск 1% на сделку вместо 5% (лимит платформы)."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        k, d, j = I.kdj(df)
        a = I.atr(df, 14)
        jprev = pd.Series(j).shift(1).to_numpy()
        return _plan(df, j > d, j < d, sl=2 * a, exl_profit=jprev > j)


class JsMacdEma(LabStrategy):
    code = "js_macd_ema"
    name = "MACD + EMA100"
    source = f"{REPO}/MACD_EMA/__init__.py"
    license = LICENSE
    timeframe = "1h"
    sizing = "notional"
    summary = "Лонг над EMA100, когда MACD выше сигнальной; выход, когда MACD ниже сигнальной и цена под EMA100."
    original = {
        "entry": "close > EMA100 and MACD(12,26,9) > signal", "exit": "MACD < signal and close < EMA100",
        "sl_tp": "none", "sizing": "whole balance", "data": "1h (README)",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        macd, sig, _ = talib.MACD(c, 12, 26, 9)
        e = talib.EMA(c, 100)
        return _plan(df, (c > e) & (macd > sig), (macd < sig) & (c < e))


class JsMAGen(LabStrategy):
    code = "js_magen"
    name = "MAGen (linear-regression MA cross + ADX)"
    source = f"{REPO}/MAGen/__init__.py"
    license = LICENSE
    timeframe = "4h"
    sides = "both"
    summary = "Пересечение MA(5) и MA(20) (линейная регрессия) при ADX(8) > 13; стоп 2 ATR, цель 5 ATR."
    original = {
        "entry": "fast MA(5) crosses slow MA(20), matype 11 = linear regression, ADX8 > 13",
        "exit": "long: fast < slow and ADX < 15; short mirror",
        "sl_tp": "stop 2 x ATR32, take profit 5 x ATR32", "sizing": "risk 3% of balance",
        "data": "timeframe not stated; 4h used",
    }
    deviations = ["Таймфрейм в оригинале не указан, взят 4h.", "Риск 1% вместо 3%."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c = _ohlc(df)
        fast, slow = talib.LINEARREG(c, 5), talib.LINEARREG(c, 20)
        adx = talib.ADX(h, low, c, 8)
        a = I.atr(df, 32)
        up = (fast > slow) & (pd.Series(fast).shift(1) <= pd.Series(slow).shift(1)).to_numpy()
        dn = (fast < slow) & (pd.Series(fast).shift(1) >= pd.Series(slow).shift(1)).to_numpy()
        return _plan(df, up & (adx > 13), (fast < slow) & (adx < 15), dn & (adx > 13), (fast > slow) & (adx < 15),
                     sl=2 * a, tp=5 * a)


class JsRSI2(LabStrategy):
    code = "js_rsi2"
    name = "RSI2 (Connors)"
    source = f"{REPO}/RSI2/__init__.py"
    license = LICENSE
    timeframe = "3h"
    sides = "both"
    sizing = "notional"
    summary = "Над SMA200 покупка при RSI(2) ≤ 10, под SMA200 продажа при RSI(2) ≥ 90; выход через SMA5."
    original = {
        "entry": "long: price > SMA200 and RSI2 <= 10; short: price < SMA200 and RSI2 >= 90",
        "exit": "long: price > SMA5; short: price < SMA5", "sl_tp": "none", "sizing": "whole balance",
        "data": "3h (results file)",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        s200, s5, rsi = talib.SMA(c, 200), talib.SMA(c, 5), talib.RSI(c, 2)
        return _plan(df, (c > s200) & (rsi <= 10), c > s5, (c < s200) & (rsi >= 90), c < s5)


class JsSMACrossover(LabStrategy):
    code = "js_sma_cross"
    name = "SMA 50/200 crossover"
    source = f"{REPO}/SMACrossover/__init__.py"
    license = LICENSE
    timeframe = "3h"
    sides = "both"
    sizing = "notional"
    summary = "В лонге, пока SMA50 выше SMA200, в шорте, пока ниже; всегда в рынке."
    original = {
        "entry": "long while SMA50 > SMA200, short while SMA50 < SMA200", "exit": "the opposite condition",
        "sl_tp": "none", "sizing": "whole balance", "data": "3h (results file)",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        f, s = talib.SMA(c, 50), talib.SMA(c, 200)
        return _plan(df, f > s, f < s, f < s, f > s)


class JsSimpleBollinger(LabStrategy):
    code = "js_simple_bollinger"
    name = "Simple Bollinger breakout + Ichimoku"
    source = f"{REPO}/SimpleBollinger/__init__.py"
    license = LICENSE
    timeframe = "1h"
    sizing = "notional"
    summary = "Лонг на закрытии выше верхней BB(20, hl2) над облаком Ишимоку; выход ниже средней линии."
    original = {
        "entry": "close > upper Bollinger band (20, 2, source hl2), filter close above Ichimoku cloud",
        "exit": "close < middle band", "sl_tp": "none", "sizing": "whole balance", "data": "1h (README)",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        lower, mid, upper = I.bollinger((df["high"] + df["low"]) / 2, 20, 2, ddof=0)
        sa, sb = I.ichimoku_spans(df)
        return _plan(df, (c > upper.to_numpy()) & (c > sa) & (c > sb), c < mid.to_numpy())


class JsTradingViewRSI(LabStrategy):
    code = "js_tv_rsi"
    name = "TradingView RSI (RSI5 cross 35)"
    source = f"{REPO}/TradingView_RSI/__init__.py"
    license = LICENSE
    timeframe = "1h"
    summary = "Лонг, когда RSI(5) пересекает 35 снизу; стоп −5%, цель +10%; выход, когда RSI падает ниже 75 или 10."
    original = {
        "entry": "RSI5 crosses above 35", "exit": "RSI crosses below 75 or below 10",
        "sl_tp": "stop = price x 0.95, take profit = price x 1.10",
        "sizing": "whole balance x3 (size_to_qty with 3)", "data": "1h (results files)",
    }
    deviations = ["Размер по риску 1% до стопа вместо 3x баланса."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        rsi = talib.RSI(c, 5)
        p = _plan(df, I.crossed_above(rsi, 35), I.crossed_below(rsi, 75) | I.crossed_below(rsi, 10),
                  sl=0.05 * c, tp=0.10 * c)
        return p


class JsDualThrust(LabStrategy):
    code = "js_dual_thrust"
    limit_entry = True
    name = "Dual Thrust"
    source = f"{REPO}/DUAL_THRUST/__init__.py"
    license = LICENSE
    timeframe = "4h"
    sides = "both"
    summary = "Пробой уровней от открытия дня ± k x диапазон 21 свечи; стоп 2 ATR; выход по противоположному пробою."
    original = {
        "entry": "price > day open + 0.71 x max(HC-LL, HH-LC) over 21 candles (long); price < day open - 0.67 x "
                 "max(HC-LL, max(low)-LC) (short; the original uses lows where highs were meant)",
        "exit": "opposite condition", "sl_tp": "stop 2 x ATR14", "sizing": "risk 2% of balance",
        "data": "timeframe not stated; anchor = daily open; 4h used",
    }
    deviations = ["Таймфрейм в оригинале не указан, взят 4h (якорь 1D).", "Риск 1% вместо 2%.",
                  "Сохранена опечатка оригинала: для шорта берётся максимум минимумов, а не максимумов."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c = _ohlc(df)
        n = 21
        hc = pd.Series(c).rolling(n).max()
        lc = pd.Series(c).rolling(n).min()
        hh = pd.Series(h).rolling(n).max()
        ll = pd.Series(low).rolling(n).min()
        hl = pd.Series(low).rolling(n).max()  # original bug kept: max of lows
        day_open = df["open"].groupby(df.index.normalize()).transform("first").to_numpy()
        up = day_open + 0.71 * np.maximum(hc - ll, hh - lc).to_numpy()
        dn = day_open - 0.67 * np.maximum(hc - ll, hl - lc).to_numpy()
        long, short = c > up, c < dn
        a = I.atr(df, 14)
        return _plan(df, long, short, short, long, sl=2 * a)


class JsTurtle(LabStrategy):
    code = "js_turtle"
    name = "Turtle Rules (S1, 20/10 Donchian)"
    source = f"{REPO}/TurtleRules/__init__.py"
    license = LICENSE
    timeframe = "1d"
    sides = "both"
    summary = "Черепахи S1: пробой 20-дневного канала, стоп 2 ATR(20), выход по 10-дневному каналу."
    original = {
        "entry": "high >= 20-bar Donchian upper (long) / low <= lower (short)",
        "exit": "10-bar Donchian opposite band touched, or the opposite entry signal",
        "sl_tp": "stop 2 x ATR20", "sizing": "1% of balance per ATR (unit), pyramiding up to 4 units every 0.5 ATR",
        "data": "timeframe not stated; classic Turtle rules are daily, 1D used",
    }
    deviations = ["Без пирамидинга: одна единица на сигнал (размер — 1% риска до стопа 2 ATR)."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, _ = _ohlc(df)
        up20, lo20 = I.donchian(df, 20)
        up10, lo10 = I.donchian(df, 10)
        long = h >= up20
        short = (low <= lo20) & ~long
        a = I.atr(df, 20)
        exit_short_sig = h >= up10
        exit_long_sig = (low <= lo10) & ~exit_short_sig
        return _plan(df, long, short | exit_long_sig, short, long | exit_short_sig, sl=2 * a)


STRATEGIES = [JsDonchian, JsIFR2, JsKDJ, JsMacdEma, JsMAGen, JsRSI2, JsSMACrossover, JsSimpleBollinger,
              JsTradingViewRSI, JsDualThrust, JsTurtle]
