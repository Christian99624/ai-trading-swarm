"""Features for ML models (stage 2 of docs/ml-rl-plan.md).

One row per bar of the row timeframe (`tf`, default 1h). Every value in a row is computable at that bar's
close: the row timeframe's own bars up to and including the row bar, higher timeframes only once their bar
has closed (`align_htf`), funding only once its settlement time has passed. `test_ml.py` checks this by
recomputing features on history cut at random points.

Groups (FreqAI-style: the same block of indicators on several timeframes, plus context):
- per timeframe (`tf`, 4h, 1d): log returns over 1/3/12 bars, realised volatility, ATR %, RSI, position in
  the 20-bar Donchian channel, distance to SMA50, volume z-score, taker-buy share, bar range %;
- daily trend: distance to SMA200 on 1d, the platform's trend filter;
- time: hour and weekday as sine/cosine;
- funding: last settled rate and the mean of the last 3 (Binance USD-M archive; absent -> NaN).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import talib

from swarm_core.lab.data import resample
from swarm_core.lab.indicators import TF_SECONDS, align_htf

CONTEXT_TFS = ("4h", "1d")


def block(df: pd.DataFrame) -> pd.DataFrame:
    """Indicators of one timeframe, each using only bars up to its own row."""
    c = df["close"].to_numpy(float)
    h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float)
    lr = np.log(df["close"]).diff()
    vol = df["volume"].replace(0, np.nan)
    lv = np.log(vol)
    hi20 = df["high"].rolling(20).max()
    lo20 = df["low"].rolling(20).min()
    width = (hi20 - lo20).replace(0, np.nan)
    buy = (df["buy_volume"] / vol).rolling(12).mean() if "buy_volume" in df else np.nan
    out = pd.DataFrame({
        "ret1": lr,
        "ret3": np.log(df["close"]).diff(3),
        "ret12": np.log(df["close"]).diff(12),
        "vol24": lr.rolling(24).std(),
        "atr_pct": talib.ATR(h, lo, c, 14) / c,
        "rsi14": talib.RSI(c, 14),
        "don_pos": (df["close"] - lo20) / width,
        "sma50_dist": df["close"] / df["close"].rolling(50).mean() - 1,
        "vol_z": (lv - lv.rolling(48).mean()) / lv.rolling(48).std(),
        "buy_share": buy,
        "range_pct": (df["high"] - df["low"]) / df["close"],
    }, index=df.index)
    return out.replace([np.inf, -np.inf], np.nan)


def build(base: pd.DataFrame, base_tf: str = "5m", tf: str = "1h", funding: pd.Series | None = None) -> pd.DataFrame:
    """Feature matrix on `tf` bars from `base` candles. `funding`: settled rates indexed by settlement time."""
    rows = base if tf == base_tf else resample(base, tf)
    rows = rows[rows.index + pd.Timedelta(seconds=TF_SECONDS[tf]) <= base.index[-1] + pd.Timedelta(
        seconds=TF_SECONDS[base_tf])]  # only bars whose base candles have all arrived
    feats = block(rows).add_prefix(f"{tf}_")
    for htf in CONTEXT_TFS:
        if TF_SECONDS[htf] <= TF_SECONDS[tf]:
            continue
        hdf = resample(base, htf)
        hb = block(hdf).add_prefix(f"{htf}_")
        if htf == "1d":
            hb["1d_sma200_dist"] = hdf["close"] / hdf["close"].rolling(200).mean() - 1
        feats = feats.join(align_htf(rows, tf, hb, htf, list(hb.columns)))
    close_t = rows.index + pd.Timedelta(seconds=TF_SECONDS[tf])
    hour = close_t.hour + close_t.minute / 60
    feats["hour_sin"] = np.sin(2 * np.pi * hour / 24)
    feats["hour_cos"] = np.cos(2 * np.pi * hour / 24)
    feats["dow_sin"] = np.sin(2 * np.pi * close_t.day_of_week / 7)
    feats["dow_cos"] = np.cos(2 * np.pi * close_t.day_of_week / 7)
    if funding is not None and len(funding):
        f = funding.sort_index()
        fr = pd.DataFrame({"t": f.index, "funding": f.to_numpy(float),
                           "funding_mean3": f.rolling(3, min_periods=1).mean().to_numpy(float)})
        left = pd.DataFrame({"t": close_t})
        m = pd.merge_asof(left, fr, on="t", direction="backward")  # settled at or before the bar's close
        feats["funding"] = m["funding"].to_numpy()
        feats["funding_mean3"] = m["funding_mean3"].to_numpy()
    else:
        feats["funding"] = np.nan
        feats["funding_mean3"] = np.nan
    return feats
