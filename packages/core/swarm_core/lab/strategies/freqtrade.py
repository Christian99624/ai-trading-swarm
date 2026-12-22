"""Strategies from github.com/freqtrade/freqtrade-strategies (GPL-3.0).

Clean-room re-implementations: the entry and exit rules, ROI tables, stops and trailing settings were read
from the originals and written again against the lab interface; no source code is copied. Parameters are
the values the originals ship with (their hyperopt results where they define buy_params/sell_params).
freqtrade semantics kept: signal on the closed candle, fill at the next open, ROI by minutes in trade,
`exit_profit_only`, trailing stop, `can_short` (strategies without it never short, even in the futures folder).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import talib

from swarm_core.lab import indicators as I
from swarm_core.lab.base import Data, ExitRules, LabStrategy, Plan, Trailing, no_bars, orders_from_signals

LICENSE = "GPL-3.0"
REPO = "freqtrade/freqtrade-strategies"
ROI_A = {60: 0.01, 30: 0.03, 20: 0.04, 0: 0.05}


def _arr(df: pd.DataFrame) -> tuple[np.ndarray, ...]:
    return tuple(df[k].to_numpy(float) for k in ("open", "high", "low", "close", "volume"))


def _plan(df: pd.DataFrame, long, exit_long, short=None, exit_short=None) -> Plan:
    n = len(df)
    long = np.nan_to_num(np.asarray(long, dtype=float)).astype(bool)
    short_b = no_bars(n) if short is None else np.nan_to_num(np.asarray(short, dtype=float)).astype(bool)
    return Plan(orders=orders_from_signals(df, long, short_b),
                exit_long=np.nan_to_num(np.asarray(exit_long, dtype=float)).astype(bool),
                exit_short=(no_bars(n) if exit_short is None
                            else np.nan_to_num(np.asarray(exit_short, float)).astype(bool)),
                flat=no_bars(n), entry_long=long, entry_short=short_b)


class FtStrategy001(LabStrategy):
    code = "ft_strategy001"
    name = "Strategy001 (EMA 20/50 + Heikin Ashi)"
    source = f"{REPO}/user_data/strategies/Strategy001.py"
    license = LICENSE
    timeframe = "5m"
    exits = ExitRules(stoploss=0.10, roi=ROI_A, exit_profit_only=True)
    summary = "Лонг на пересечении EMA20 над EMA50, если свеча Heikin Ashi зелёная и закрылась выше EMA20."
    original = {
        "entry": "crossed_above(EMA20, EMA50) and HA close > EMA20 and HA open < HA close",
        "exit": "crossed_above(EMA50, EMA100) and HA close < EMA20 and HA red; only in profit (exit_profit_only)",
        "sl_tp": "stoploss -10%; minimal_roi {0: 5%, 20m: 4%, 30m: 3%, 60m: 1%}",
        "sizing": "freqtrade stake_amount (fixed stake per trade)",
        "data": "5m OHLCV",
    }
    deviations = []

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        e20, e50, e100 = talib.EMA(c, 20), talib.EMA(c, 50), talib.EMA(c, 100)
        ha = I.heikinashi(df)
        hc, ho = ha["close"].to_numpy(), ha["open"].to_numpy()
        long = I.crossed_above(e20, e50) & (hc > e20) & (ho < hc)
        ex = I.crossed_above(e50, e100) & (hc < e20) & (ho > hc)
        return _plan(df, long, ex)


def _fisher_exit(df: pd.DataFrame) -> np.ndarray:
    _, h, low, c, _ = _arr(df)
    sar = talib.SAR(h, low)
    return (sar > c) & (I.fisher_rsi(talib.RSI(c)) > 0.3)


class FtStrategy002(LabStrategy):
    code = "ft_strategy002"
    name = "Strategy002 (RSI + Stoch + BB + Hammer)"
    source = f"{REPO}/user_data/strategies/Strategy002.py"
    license = LICENSE
    timeframe = "5m"
    exits = ExitRules(stoploss=0.10, roi=ROI_A, exit_profit_only=True)
    summary = "Лонг на перепроданности: RSI<30, Stoch slowK<20, закрытие под нижней BB и свеча-молот."
    original = {
        "entry": "RSI14 < 30 and STOCH slowk < 20 and BB(typical,20,2).lower > close and CDLHAMMER == 100",
        "exit": "SAR > close and fisher(RSI) > 0.3; only in profit",
        "sl_tp": "stoploss -10%; minimal_roi {0: 5%, 20m: 4%, 30m: 3%, 60m: 1%}",
        "sizing": "fixed stake", "data": "5m OHLCV",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        o, h, low, c, _ = _arr(df)
        slowk, _ = talib.STOCH(h, low, c)
        lower, _, _ = I.bollinger(I.typical_price(df), 20, 2)
        long = (talib.RSI(c) < 30) & (slowk < 20) & (lower.to_numpy() > c) & (talib.CDLHAMMER(o, h, low, c) == 100)
        return _plan(df, long, _fisher_exit(df))


class FtStrategy003(LabStrategy):
    code = "ft_strategy003"
    name = "Strategy003 (RSI/MFI/Fisher oversold)"
    source = f"{REPO}/user_data/strategies/Strategy003.py"
    license = LICENSE
    timeframe = "5m"
    exits = ExitRules(stoploss=0.10, roi=ROI_A, exit_profit_only=True)
    summary = "Лонг на глубокой перепроданности (RSI<28, MFI<16, Fisher RSI<-0.94) ниже SMA40 при восходящем EMA."
    original = {
        "entry": "RSI<28, RSI>0, close<SMA40, fisherRSI<-0.94, MFI<16, (EMA50>EMA100 or EMA5 crosses above "
                 "EMA10), STOCHF fastd>fastk, fastd>0",
        "exit": "SAR > close and fisher(RSI) > 0.3; only in profit",
        "sl_tp": "stoploss -10%; minimal_roi {0: 5%, 20m: 4%, 30m: 3%, 60m: 1%}",
        "sizing": "fixed stake", "data": "5m OHLCV",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c, v = _arr(df)
        rsi = talib.RSI(c)
        fastk, fastd = talib.STOCHF(h, low, c)
        long = ((rsi < 28) & (rsi > 0) & (c < talib.SMA(c, 40)) & (I.fisher_rsi(rsi) < -0.94)
                & (talib.MFI(h, low, c, v) < 16)
                & ((talib.EMA(c, 50) > talib.EMA(c, 100)) | I.crossed_above(talib.EMA(c, 5), talib.EMA(c, 10)))
                & (fastd > fastk) & (fastd > 0))
        return _plan(df, long, _fisher_exit(df))


class FtStrategy004(LabStrategy):
    code = "ft_strategy004"
    name = "Strategy004 (ADX + CCI + double StochF)"
    source = f"{REPO}/user_data/strategies/Strategy004.py"
    license = LICENSE
    timeframe = "5m"
    exits = ExitRules(stoploss=0.10, roi=ROI_A, exit_profit_only=True)
    summary = "Лонг при сильном тренде по ADX, CCI<-100 и развороте быстрого стохастика из перепроданности."
    original = {
        "entry": "(ADX14>50 or ADX35>26) and CCI<-100 and prev fastK,fastD<20 (StochF 5) and prev slow fastK,"
                 "fastD<30 (StochF 50) and fastK crosses above fastD and mean volume(12)>0.75",
        "exit": "ADX35<25 and (fastK>70 or fastD>70) and prev fastK<prev fastD and close>EMA5; only in profit",
        "sl_tp": "stoploss -10%; minimal_roi {0: 5%, 20m: 4%, 30m: 3%, 60m: 1%}",
        "sizing": "fixed stake", "data": "5m OHLCV",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c, v = _arr(df)
        adx, slowadx = talib.ADX(h, low, c), talib.ADX(h, low, c, 35)
        fk, fd = talib.STOCHF(h, low, c, 5)
        sk, sd = talib.STOCHF(h, low, c, 50)
        fkp, fdp = pd.Series(fk).shift(1).to_numpy(), pd.Series(fd).shift(1).to_numpy()
        skp, sdp = pd.Series(sk).shift(1).to_numpy(), pd.Series(sd).shift(1).to_numpy()
        meanv = pd.Series(v).rolling(12).mean().to_numpy()
        long = (((adx > 50) | (slowadx > 26)) & (talib.CCI(h, low, c) < -100) & (fkp < 20) & (fdp < 20)
                & (skp < 30) & (sdp < 30) & (fkp < fdp) & (fk > fd) & (meanv > 0.75) & (c > 1e-6))
        ex = (slowadx < 25) & ((fk > 70) | (fd > 70)) & (fkp < fdp) & (c > talib.EMA(c, 5))
        return _plan(df, long, ex)


class FtStrategy005(LabStrategy):
    code = "ft_strategy005"
    name = "Strategy005 (volume spike + Fisher RSI)"
    source = f"{REPO}/user_data/strategies/Strategy005.py"
    license = LICENSE
    timeframe = "5m"
    exits = ExitRules(stoploss=0.10, roi={1440: 0.01, 80: 0.02, 40: 0.03, 20: 0.04, 0: 0.05}, exit_profit_only=True)
    summary = "Лонг на всплеске объёма x4 ниже SMA40, когда нормированный Fisher RSI < 5."
    original = {
        "entry": "volume > 4 x SMA150(volume), close < SMA40, fastd > fastk, RSI > 26, fastd > 1, "
                 "fisherRSI normalised < 5 (shipped buy_params)",
        "exit": "RSI crosses above 74 and MACD < 0 and MINUS_DI > 4 (sell_trigger rsi-macd-minusdi); only in profit",
        "sl_tp": "stoploss -10%; minimal_roi {0: 5%, 20m: 4%, 40m: 3%, 80m: 2%, 1440m: 1%}",
        "sizing": "fixed stake", "data": "5m OHLCV",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c, v = _arr(df)
        rsi = talib.RSI(c)
        fk, fd = talib.STOCHF(h, low, c)
        norma = 50 * (I.fisher_rsi(rsi) + 1)
        vavg = pd.Series(v).rolling(150).mean().to_numpy()
        long = ((c > 2e-6) & (v > vavg * 4) & (c < talib.SMA(c, 40)) & (fd > fk) & (rsi > 26) & (fd > 1)
                & (norma < 5))
        macd, _, _ = talib.MACD(c)
        ex = I.crossed_above(rsi, 74) & (macd < 0) & (talib.MINUS_DI(h, low, c) > 4)
        return _plan(df, long, ex)


class FtSupertrend(LabStrategy):
    code = "ft_supertrend"
    name = "Supertrend (3x Supertrend)"
    source = f"{REPO}/user_data/strategies/Supertrend.py"
    license = LICENSE
    timeframe = "1h"
    exits = ExitRules(stoploss=0.265, roi={0: 0.087, 372: 0.058, 861: 0.029, 2221: 0},
                      trailing=Trailing(positive=0.05, offset=0.144, only_offset_is_reached=False))
    summary = "Лонг, когда три Supertrend (4x8, 7x9, 1x8) показывают вверх; выход, когда три других вниз."
    original = {
        "entry": "supertrend(m=4,p=8), (7,9), (1,8) all 'up' and volume > 0 (shipped buy_params)",
        "exit": "supertrend(1,16), (3,18), (6,18) all 'down'",
        "sl_tp": "stoploss -26.5%; ROI {0: 8.7%, 372m: 5.8%, 861m: 2.9%, 2221m: 0}; trailing 5% after +14.4%",
        "sizing": "fixed stake", "data": "1h OHLCV",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        v = df["volume"].to_numpy()

        def st(m, p, d):
            return I.supertrend_dir(df, p, m) == d

        long = st(4, 8, "up") & st(7, 9, "up") & st(1, 8, "up") & (v > 0)
        ex = st(1, 16, "down") & st(3, 18, "down") & st(6, 18, "down") & (v > 0)
        return _plan(df, long, ex)


class FtHlhb(LabStrategy):
    code = "ft_hlhb"
    name = "HLHB (RSI 50 + EMA 5/10 cross)"
    source = f"{REPO}/user_data/strategies/hlhb.py"
    license = LICENSE
    timeframe = "4h"
    exits = ExitRules(stoploss=0.3211, roi={0: 0.6225, 703: 0.2187, 2849: 0.0363, 5520: 0},
                      trailing=Trailing(positive=0.0117, offset=0.0186, only_offset_is_reached=True),
                      ignore_roi_if_entry_signal=True)
    summary = "Лонг, когда на одной свече RSI(10) пересекает 50 вверх и EMA5 пересекает EMA10 вверх при ADX>25."
    original = {
        "entry": "RSI10 of (open+close)/2 crosses above 50 and EMA5 crosses above EMA10 and ADX > 25",
        "exit": "RSI crosses below 50 and EMA5 crosses below EMA10 and ADX > 25",
        "sl_tp": "stoploss -32.11%; ROI {0: 62%, 703m: 21.9%, 2849m: 3.6%, 5520m: 0}; trailing 1.17% once "
                 "+1.86% reached; ignore_roi_if_entry_signal",
        "sizing": "fixed stake", "data": "4h OHLCV",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        o, h, low, c, v = _arr(df)
        rsi = talib.RSI((c + o) / 2, 10)
        e5, e10 = talib.EMA(c, 5), talib.EMA(c, 10)
        adx = talib.ADX(h, low, c)
        long = I.crossed_above(rsi, 50) & I.crossed_above(e5, e10) & (adx > 25) & (v > 0)
        ex = I.crossed_below(rsi, 50) & I.crossed_below(e5, e10) & (adx > 25) & (v > 0)
        return _plan(df, long, ex)


class FtMultiMa(LabStrategy):
    code = "ft_multima"
    name = "MultiMa (TEMA ladder)"
    source = f"{REPO}/user_data/strategies/MultiMa.py"
    license = LICENSE
    timeframe = "4h"
    warmup = 2300
    exits = ExitRules(stoploss=0.345, roi={0: 0.523, 1553: 0.123, 2332: 0.076, 3169: 0})
    summary = "Лонг, когда TEMA30 ниже TEMA15 и TEMA45 ниже TEMA30; выход, когда любая длинная TEMA выше предыдущей."
    original = {
        "entry": "buy_ma_count=4, gap=15: TEMA(30) < TEMA(15) and TEMA(45) < TEMA(30)",
        "exit": "sell_ma_count=12, gap=68: any TEMA(k*68) > TEMA((k-1)*68) for k=2..11",
        "sl_tp": "stoploss -34.5%; ROI {0: 52.3%, 1553m: 12.3%, 2332m: 7.6%, 3169m: 0}",
        "sizing": "fixed stake", "data": "4h OHLCV",
    }
    deviations = ["TEMA(748) на 4h требует ~2250 свечей истории; в paper-режиме вход работает, а выход по "
                  "сигналу заработает только при такой глубине истории (до того позицию закрывают ROI и стоп)."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        c = df["close"].to_numpy(float)
        tema = {p: talib.TEMA(c, p) for p in sorted({15, 30, 45, *[k * 68 for k in range(1, 12)]})}
        long = (tema[30] < tema[15]) & (tema[45] < tema[30])
        ex = np.zeros(len(df), dtype=bool)
        for k in range(2, 12):
            ex |= np.nan_to_num(tema[k * 68] > tema[(k - 1) * 68]).astype(bool)
        return _plan(df, long, ex)


class FtBinHV45(LabStrategy):
    code = "ft_binhv45"
    limit_entry = True
    name = "BinHV45 (Bollinger 40 dip)"
    source = f"{REPO}/user_data/strategies/berlinguyinca/BinHV45.py"
    license = LICENSE
    timeframe = "5m"
    exits = ExitRules(stoploss=0.05, roi={0: 0.0125})
    summary = "Лонг на резком проколе нижней BB(40): широкая полоса, большое изменение цены, маленькая тень."
    original = {
        "entry": "BB(close,40,2): bbdelta=mid-lower > close*7/1000, |close-prev close| > close*17/1000, "
                 "close-low < bbdelta*25/1000, close < previous lower band, close <= previous close",
        "exit": "no exit signal; ROI 1.25% or stop",
        "sl_tp": "stoploss -5%; ROI 1.25%",
        "sizing": "fixed stake", "data": "1m OHLCV",
    }
    deviations = ["Оригинал на 1m; в лаборатории 5m (истории 1m за 6 лет нет в кеше). Пороги в долях цены, "
                  "поэтому на 5m сигналы реже."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        o, h, low, c, _ = _arr(df)
        lower, mid, _ = I.bollinger(df["close"], 40, 2)
        lower, mid = lower.to_numpy(), mid.to_numpy()
        lprev = pd.Series(lower).shift(1).to_numpy()
        cprev = pd.Series(c).shift(1).to_numpy()
        bbdelta = np.abs(mid - lower)
        long = ((lprev > 0) & (bbdelta > c * 7 / 1000) & (np.abs(c - cprev) > c * 17 / 1000)
                & (np.abs(c - low) < bbdelta * 25 / 1000) & (c < lprev) & (c <= cprev))
        return _plan(df, long, no_bars(len(df)))


class FtClucMay72018(LabStrategy):
    code = "ft_cluc"
    name = "ClucMay72018 (BB dip under EMA50)"
    source = f"{REPO}/user_data/strategies/berlinguyinca/ClucMay72018.py"
    license = LICENSE
    timeframe = "5m"
    exits = ExitRules(stoploss=0.05, roi={0: 0.01})
    summary = "Лонг, когда цена ниже EMA50 и на 1.5% ниже нижней BB; выход над средней линией BB."
    original = {
        "entry": "close < EMA50 and close < 0.985 x BB(typical,20,2).lower and volume < 20 x prev SMA30(volume)",
        "exit": "close > BB middle band",
        "sl_tp": "stoploss -5%; ROI 1%",
        "sizing": "fixed stake", "data": "5m OHLCV",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, _, _, c, v = _arr(df)
        lower, mid, _ = I.bollinger(I.typical_price(df), 20, 2)
        vavg = pd.Series(v).rolling(30).mean().shift(1).to_numpy()
        long = (c < talib.EMA(c, 50)) & (c < 0.985 * lower.to_numpy()) & (v < vavg * 20)
        return _plan(df, long, c > mid.to_numpy())


class FtAdxSma(LabStrategy):
    code = "ft_adxsma"
    limit_entry = True
    name = "FAdxSmaStrategy (ADX + SMA 12/48, futures)"
    source = f"{REPO}/user_data/strategies/futures/FAdxSmaStrategy.py"
    license = LICENSE
    timeframe = "1h"
    sides = "both"
    exits = ExitRules(stoploss=0.05, roi={60: 0.075, 30: 0.1, 0: 0.05})
    summary = "Лонг/шорт на пересечении SMA12 и SMA48 при ADX>30; выход, когда ADX падает ниже 30."
    original = {
        "entry": "ADX14 > 30 and SMA12 crosses above SMA48 (long) / below (short)",
        "exit": "ADX14 < 30 (both sides)",
        "sl_tp": "stoploss -5%; ROI {0: 5%, 30m: 10%, 60m: 7.5%}",
        "sizing": "fixed stake, futures, leverage 1", "data": "1h OHLCV",
    }

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, h, low, c, _ = _arr(df)
        adx = talib.ADX(h, low, c, 14)
        s, lg = talib.SMA(c, 12), talib.SMA(c, 48)
        ex = adx < 30
        return _plan(df, (adx > 30) & I.crossed_above(s, lg), ex, (adx > 30) & I.crossed_below(s, lg), ex)


class FtTrendFollowing(LabStrategy):
    code = "ft_trendfollowing"
    name = "TrendFollowingStrategy (EMA20 + OBV)"
    source = f"{REPO}/user_data/strategies/futures/TrendFollowingStrategy.py"
    license = LICENSE
    timeframe = "5m"
    exits = ExitRules(stoploss=0.265, roi={0: 0.15, 30: 0.1, 60: 0.05},
                      trailing=Trailing(positive=0.05, offset=0.1, only_offset_is_reached=False))
    summary = "Лонг, когда закрытие пересекает EMA20 вверх и OBV растёт."
    original = {
        "entry": "close crosses above EMA20 (pandas ewm) and OBV rising; short mirror defined",
        "exit": "close crosses below EMA20 and OBV rising (as written)",
        "sl_tp": "stoploss -26.5%; ROI {0: 15%, 30m: 10%, 60m: 5%}; trailing 5% after +10%",
        "sizing": "fixed stake", "data": "5m OHLCV",
    }
    deviations = ["В оригинале нет can_short=True, поэтому freqtrade не открывает шорты; порт тоже только лонг."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        _, _, _, c, v = _arr(df)
        trend = df["close"].ewm(span=20, adjust=False).mean().to_numpy()
        obv = talib.OBV(c, v)
        cp, tp = pd.Series(c).shift(1).to_numpy(), pd.Series(trend).shift(1).to_numpy()
        op = pd.Series(obv).shift(1).to_numpy()
        long = (c > trend) & (cp <= tp) & (obv > op)
        ex = (c < trend) & (cp >= tp) & (obv > op)
        return _plan(df, long, ex)


class FtVolatilitySystem(LabStrategy):
    code = "ft_volatility"
    name = "VolatilitySystem (3h close change > 2 ATR)"
    source = f"{REPO}/user_data/strategies/futures/VolatilitySystem.py"
    license = LICENSE
    timeframe = "1h"
    sides = "both"
    sizing = "notional"
    exits = ExitRules()
    summary = "Разворотная система: лонг, если изменение закрытия 3h больше 2 ATR(3h), шорт наоборот; всегда в рынке."
    original = {
        "entry": "on 1h with 3h resample: close_change(3h) > 2 x ATR14(3h) of the previous bar -> long; "
                 "-close_change > that -> short",
        "exit": "opposite entry signal (stop and reverse)",
        "sl_tp": "no stoploss (-100%), ROI 10000%",
        "sizing": "half stake, leverage 2, one add-on of the same stake on a fresh signal",
        "data": "1h OHLCV resampled to 3h",
    }
    deviations = ["Без доливки (position adjustment): позиция = половина ставки x плечо 2 = 1x выделенного капитала."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        r = df.resample("3h", label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
        r["atr"] = talib.ATR(r["high"].to_numpy(float), r["low"].to_numpy(float), r["close"].to_numpy(float), 14) * 2
        r["chg"] = r["close"].diff()
        m = I.align_htf(df, "1h", r, "3h", ["atr", "chg"])
        atr_prev = m["atr"].shift(1).to_numpy()
        chg = m["chg"].to_numpy()
        long = chg > atr_prev
        short = -chg > atr_prev
        return _plan(df, long, short, short, long)


STRATEGIES = [FtStrategy001, FtStrategy002, FtStrategy003, FtStrategy004, FtStrategy005, FtSupertrend, FtHlhb,
              FtMultiMa, FtBinHV45, FtClucMay72018, FtAdxSma, FtTrendFollowing, FtVolatilitySystem]
