"""Triple-barrier labels (López de Prado, AFML ch. 3), executed like the Lab engine.

A trade is entered at the open of the bar after the signal bar, plus slippage; it ends at whichever comes first:
the take profit (+1), the stop (-1), or the close of the last bar of the horizon (0). If one bar touches both
the stop and the target, the stop counts, as in `swarm_core.lab.engine`. The label therefore says what our
own execution would have done with that setup, not what the price did in the abstract.

`t1` (exit time) comes with every label: purged CV (`lab/validation.py`) needs it to drop training rows whose
outcome overlaps the test period.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
import talib

from swarm_core.lab.engine import Costs
from swarm_core.lab.indicators import TF_SECONDS


@dataclass(frozen=True)
class Barriers:
    tp_atr: float = 2.0  # take profit, ATR14 multiples from the entry
    sl_atr: float = 1.0
    horizon: int = 24  # bars of the row timeframe


def triple_barrier(df: pd.DataFrame, signal_idx: np.ndarray, side: np.ndarray, sl: np.ndarray, tp: np.ndarray,
                   horizon: int, costs: Costs | None = None, tf: str = "1h") -> pd.DataFrame:
    """Outcome of each setup. `signal_idx`: bar positions whose close produced the signal; `side` +1/-1;
    `sl`/`tp`: absolute prices measured from the signal close and shifted by the fill like a market order in
    the Lab. Returns one row per setup: t0 (entry time), t1 (exit bar close), label, ret (net of costs), bars."""
    costs = costs or Costs()
    o, h, lo, c = (df[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    n = len(df)
    dt = pd.Timedelta(seconds=TF_SECONDS[tf])
    out: dict[str, list] = {k: [] for k in ("t0", "t1", "label", "ret", "bars", "side")}
    kept: list[pd.Timestamp] = []
    for i, s, stop, target in zip(signal_idx, side, sl, tp, strict=True):
        e = i + 1
        if e >= n or not np.isfinite(stop) or not np.isfinite(target):
            continue
        fill = o[e] * (1 + s * costs.slippage)
        shift = fill - c[i]
        st, tg = stop + shift, target + shift
        last = min(n - 1, e + horizon - 1)
        label, exit_px, j = 0, c[last] * (1 - s * costs.slippage), last
        for k in range(e, last + 1):
            hit_sl = lo[k] <= st if s > 0 else h[k] >= st
            hit_tp = h[k] >= tg if s > 0 else lo[k] <= tg
            if hit_sl:
                gap = o[k] < st if s > 0 else o[k] > st
                exit_px = (o[k] if gap else st) * (1 - s * costs.slippage)
                label, j = -1, k
                break
            if hit_tp:
                label, exit_px, j = 1, tg, k
                break
        if label == 0 and e + horizon - 1 > n - 1:
            continue  # horizon runs past the data: outcome unknown yet
        fee_out = costs.maker if label == 1 else costs.taker
        ret = s * (exit_px / fill - 1) - costs.taker - fee_out * exit_px / fill
        kept.append(df.index[i])
        out["t0"].append(df.index[e])
        out["t1"].append(df.index[j] + dt)
        out["label"].append(label)
        out["ret"].append(ret)
        out["bars"].append(j - e + 1)
        out["side"].append(int(s))
    return pd.DataFrame(out, index=pd.DatetimeIndex(kept, name="signal_time"))


def atr_labels(df: pd.DataFrame, tf: str = "1h", barriers: Barriers | None = None,
               costs: Costs | None = None) -> pd.DataFrame:
    """Long and short triple-barrier labels for every bar (signal at its close), ATR-based barriers. Columns:
    y_long, ret_long, t1_long, y_short, ret_short, t1_short, indexed by the signal bar."""
    b = barriers or Barriers()
    c = df["close"].to_numpy(float)
    a = talib.ATR(df["high"].to_numpy(float), df["low"].to_numpy(float), c, 14)
    idx = np.arange(len(df) - 1)
    res = {}
    for name, s in (("long", 1), ("short", -1)):
        side = np.full(len(idx), s)
        sl = c[idx] - s * b.sl_atr * a[idx]
        tp = c[idx] + s * b.tp_atr * a[idx]
        r = triple_barrier(df, idx, side, sl, tp, b.horizon, costs, tf)
        res[f"y_{name}"] = r["label"]
        res[f"ret_{name}"] = r["ret"]
        res[f"t1_{name}"] = r["t1"]
    return pd.DataFrame(res).reindex(df.index)
