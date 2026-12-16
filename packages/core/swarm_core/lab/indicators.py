"""Vectorised indicators for the lab. TA-Lib where the original strategy used TA-Lib (exact same numbers),
plain numpy/pandas for the helpers that came from other libraries (freqtrade `technical`, qtpylib, Jesse).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import talib

TF_SECONDS = {"1m": 60, "3m": 180,
              "5m": 300, "15m": 900, "30m": 1800, "1h": 3600, "3h": 10800, "4h": 14400, "6h": 21600,
              "1d": 86400}


def crossed_above(a: pd.Series | np.ndarray, b: pd.Series | np.ndarray | float) -> np.ndarray:
    """qtpylib.crossed_above: a > b now and a <= b on the previous bar."""
    a = pd.Series(np.asarray(a, dtype=float))
    b = pd.Series(np.broadcast_to(np.asarray(b, dtype=float), a.shape).copy())
    return ((a > b) & (a.shift(1) <= b.shift(1))).to_numpy()


def crossed_below(a, b) -> np.ndarray:
    a = pd.Series(np.asarray(a, dtype=float))
    b = pd.Series(np.broadcast_to(np.asarray(b, dtype=float), a.shape).copy())
    return ((a < b) & (a.shift(1) >= b.shift(1))).to_numpy()


def typical_price(df: pd.DataFrame) -> pd.Series:
    return (df["high"] + df["low"] + df["close"]) / 3


def bollinger(series: pd.Series, window: int = 20, stds: float = 2.0, ddof: int = 1) -> tuple[pd.Series, ...]:
    """(lower, mid, upper). qtpylib uses the sample std (ddof=1), TA-Lib/Jesse the population std (ddof=0)."""
    mid = series.rolling(window).mean()
    sd = series.rolling(window).std(ddof=ddof)
    return mid - stds * sd, mid, mid + stds * sd


def fisher_rsi(rsi: np.ndarray) -> np.ndarray:
    x = 0.1 * (np.asarray(rsi) - 50)
    return (np.exp(2 * x) - 1) / (np.exp(2 * x) + 1)


def heikinashi(df: pd.DataFrame) -> pd.DataFrame:
    """qtpylib.heikinashi."""
    o, h, low, c = (df[k].to_numpy() for k in ("open", "high", "low", "close"))
    ha_close = (o + h + low + c) / 4
    ha_open = np.empty_like(ha_close)
    ha_open[0] = (o[0] + c[0]) / 2
    for i in range(1, len(ha_open)):
        ha_open[i] = (ha_open[i - 1] + ha_close[i - 1]) / 2
    return pd.DataFrame({"open": ha_open, "close": ha_close}, index=df.index)


def supertrend_dir(df: pd.DataFrame, period: int, multiplier: float) -> np.ndarray:
    """freqtrade `technical.supertrend` direction: 'up' / 'down' / '' (ATR = SMA of true range)."""
    high, low, close = (df[k].to_numpy(dtype=float) for k in ("high", "low", "close"))
    n = len(close)
    tr = talib.TRANGE(high, low, close)
    atr = pd.Series(tr).rolling(period).mean().to_numpy()
    bub = (high + low) / 2 + multiplier * atr
    blb = (high + low) / 2 - multiplier * atr
    fub = np.zeros(n)
    flb = np.zeros(n)
    st = np.zeros(n)
    for i in range(period, n):
        fub[i] = bub[i] if bub[i] < fub[i - 1] or close[i - 1] > fub[i - 1] else fub[i - 1]
        flb[i] = blb[i] if blb[i] > flb[i - 1] or close[i - 1] < flb[i - 1] else flb[i - 1]
    for i in range(period, n):
        if st[i - 1] == fub[i - 1]:
            st[i] = fub[i] if close[i] <= fub[i] else flb[i]
        elif st[i - 1] == flb[i - 1]:
            st[i] = flb[i] if close[i] >= flb[i] else fub[i]
    with np.errstate(invalid="ignore"):
        return np.where(st > 0, np.where(close < st, "down", "up"), "")


def kdj(df: pd.DataFrame, fastk: int = 9, slowk: int = 3, slowd: int = 3) -> tuple[np.ndarray, ...]:
    """Jesse ta.kdj defaults: STOCH(9, 3 SMA, 3 SMA), J = 3K - 2D."""
    k, d = talib.STOCH(df["high"].to_numpy(float), df["low"].to_numpy(float), df["close"].to_numpy(float),
                       fastk_period=fastk, slowk_period=slowk, slowk_matype=0, slowd_period=slowd, slowd_matype=0)
    return k, d, 3 * k - 2 * d


def ichimoku_spans(df: pd.DataFrame, conversion: int = 9, base: int = 26, lagging: int = 52,
                   displacement: int = 26) -> tuple[np.ndarray, np.ndarray]:
    """Jesse ta.ichimoku_cloud: the cloud (span A, span B) that sits under the current bar, i.e. computed
    `displacement` bars ago."""
    h, low = df["high"], df["low"]

    def mid(n: int) -> pd.Series:
        return (h.rolling(n).max() + low.rolling(n).min()) / 2

    span_a = ((mid(conversion) + mid(base)) / 2).shift(displacement)
    span_b = mid(lagging).shift(displacement)
    return span_a.to_numpy(), span_b.to_numpy()


def donchian(df: pd.DataFrame, period: int = 20) -> tuple[np.ndarray, np.ndarray]:
    """(upper, lower) over the last `period` bars including the current one."""
    return df["high"].rolling(period).max().to_numpy(), df["low"].rolling(period).min().to_numpy()


def atr(df: pd.DataFrame, n: int = 14) -> np.ndarray:
    return talib.ATR(df["high"].to_numpy(float), df["low"].to_numpy(float), df["close"].to_numpy(float), n)


def adx(df: pd.DataFrame, n: int = 14) -> np.ndarray:
    return talib.ADX(df["high"].to_numpy(float), df["low"].to_numpy(float), df["close"].to_numpy(float), n)


def align_htf(ltf: pd.DataFrame, ltf_tf: str, htf: pd.DataFrame, htf_tf: str, cols: list[str]) -> pd.DataFrame:
    """Higher-timeframe values usable on each lower-timeframe bar: an HTF bar counts only once it has
    closed (no lookahead), exactly like freqtrade's resampled_merge / merge_informative_pair."""
    left = pd.DataFrame({"t": ltf.index + pd.Timedelta(seconds=TF_SECONDS[ltf_tf])})
    right = htf[cols].copy()
    right["t"] = htf.index + pd.Timedelta(seconds=TF_SECONDS[htf_tf])
    out = pd.merge_asof(left, right.sort_values("t"), on="t", direction="backward")
    out.index = ltf.index
    return out[cols]


def session_vwap(df: pd.DataFrame, session_id: np.ndarray) -> np.ndarray:
    """Cumulative VWAP (typical price) restarting at each new session id."""
    tp = typical_price(df).to_numpy()
    v = df["volume"].to_numpy(float)
    g = pd.Series(session_id, index=df.index)
    pv = pd.Series(tp * v, index=df.index).groupby(g).cumsum()
    vv = pd.Series(v, index=df.index).groupby(g).cumsum()
    return (pv / vv.replace(0, np.nan)).to_numpy()
