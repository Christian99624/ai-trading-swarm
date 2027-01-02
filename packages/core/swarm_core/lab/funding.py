"""Rules on settled funding rates for the night search (swarm_core.lab.search).

Positive funding: longs pay shorts, the crowd stands in longs. How unusual it is for the coin comes as z: the mean rate
of the last days against the last 90 days of the same coin. Three ideas, each both ways:
- fade: the crowd has just become extreme, trade against it at once;
- squeeze: the crowd is extreme and the price breaks out against it;
- quiet: a breakout counts only while the crowd is not already in it.

A rate is used SETTLE_LAG after its settlement, not at once: live, the rates arrive with the lab's regular download.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from swarm_core.lab import indicators as I
from swarm_core.lab.base import Data, ExitRules, LabStrategy, Order, Plan, no_bars

SETTLE_LAG = pd.Timedelta(hours=2)
STALE = pd.Timedelta(hours=26)  # older than this the rate is not known any more: no signal
WINDOW = "90D"
MIN_HISTORY = pd.Timedelta(days=60)
TIME_STOP_DAYS = 10
CHANNEL_EXIT = 20

_stops: dict[str, list[Any]] = {"stop": [2.0, 3.0, 4.0], "target_r": [None, 3.0], "trend": [False, True]}
FAMILIES: dict[str, tuple[str, dict[str, list[Any]]]] = {
    "fund_fade": ("Против толпы по фандингу", {"z": [1.0, 1.5, 2.0], "days": [1, 3], **_stops}),
    "fund_squeeze": ("Пробой против толпы", {"z": [0.5, 1.0, 1.5], "n": [20, 55], **_stops}),
    "fund_quiet": ("Пробой без толпы", {"z": [0.0, 0.5, 1.0], "n": [20, 55], **_stops}),
}
TFS = ("4h", "1d")


def crowding(rates: pd.Series, days: int) -> pd.Series:
    """z of the mean rate of the last `days`, indexed by settlement time. Rates are brought to 8 hours first: some
    coins settle every 4 hours, and the interval of a coin can change."""
    gap = rates.index.to_series().diff().dt.total_seconds().div(3600).clip(1, 8).fillna(8.0)
    r = rates / gap.to_numpy() * 8
    m = r.rolling(f"{days}D").mean()
    past = m.rolling(WINDOW)
    z = (m - past.mean()) / past.std().replace(0.0, np.nan)
    return z.where(z.index - z.index[0] >= MIN_HISTORY) if len(z) else z


def on_bars(z: pd.Series, df: pd.DataFrame, tf: str) -> np.ndarray:
    """The value known at each bar's close."""
    if not len(z):
        return np.full(len(df), np.nan)
    left = pd.DataFrame({"t": df.index + pd.Timedelta(seconds=I.TF_SECONDS[tf])})
    right = pd.DataFrame({"t": z.index + SETTLE_LAG, "z": z.to_numpy()})
    right["t"] = right["t"].astype(left["t"].dtype)
    return pd.merge_asof(left, right, on="t", tolerance=STALE)["z"].to_numpy()


def variant(cid: str, family: str, tf: str, p: dict[str, Any], daily_trend: Any) -> type[LabStrategy]:
    """`daily_trend(data, df, tf)` gives the up / down days, as for the other families."""
    def plan(self: LabStrategy, data: Data) -> Plan:
        df = self.frame(data)
        n = len(df)
        if data.funding is None:
            return Plan(orders=[], exit_long=no_bars(n), exit_short=no_bars(n), flat=no_bars(n))
        z = on_bars(crowding(data.funding, p.get("days", 3)), df, tf)
        c = df["close"].to_numpy(float)
        with np.errstate(invalid="ignore"):
            if family == "fund_fade":
                was = np.r_[np.nan, z[:-1]]
                lg, sh = (z < -p["z"]) & (was >= -p["z"]), (z > p["z"]) & (was <= p["z"])
                xl, xs = z > 0, z < 0
            else:
                hi = df["high"].rolling(p["n"]).max().shift(1).to_numpy()
                lo = df["low"].rolling(p["n"]).min().shift(1).to_numpy()
                was = np.r_[np.nan, c[:-1]]
                up = (c > hi) & (was <= np.r_[np.nan, hi[:-1]])
                down = (c < lo) & (was >= np.r_[np.nan, lo[:-1]])
                crowd = -p["z"] if family == "fund_squeeze" else p["z"]
                lg, sh = up & (z < crowd), down & (z > -crowd)
                xl = c < df["low"].rolling(CHANNEL_EXIT).min().shift(1).to_numpy()
                xs = c > df["high"].rolling(CHANNEL_EXIT).max().shift(1).to_numpy()
        if p["trend"]:
            t_up, t_down = daily_trend(data, df, tf)
            lg, sh = lg & t_up, sh & t_down
        a = I.atr(df, 14)
        orders = []
        for i in np.flatnonzero(lg | sh):
            side = 1 if lg[i] else -1
            dist = p["stop"] * a[i]
            sl = c[i] - side * dist
            tp = c[i] + side * p["target_r"] * dist if p["target_r"] else None
            if dist != dist or dist <= 0 or sl <= 0 or (tp is not None and tp <= 0):
                continue
            orders.append(Order(i=int(i), side=side, sl=float(sl), tp=None if tp is None else float(tp), tag="fund"))
        return Plan(orders=orders, exit_long=xl, exit_short=xs, flat=no_bars(n), entry_long=lg, entry_short=sh)

    bars = int(TIME_STOP_DAYS * 86400 / I.TF_SECONDS[tf])
    exits = ExitRules(time_stop_bars=bars) if family == "fund_fade" else ExitRules()
    return type(f"Funding_{cid}", (LabStrategy,), {
        "timeframe": tf, "license": "своя", "sides": "both", "warmup": 300, "exits": exits, "plan": plan,
        "needs_funding": True,
        "daily_trend": p["trend"], "fixed_timeframe": True, "summary": SUMMARY[family]})


SUMMARY = {
    "fund_fade": "Фандинг монеты стал необычно высоким (или низким) для последних 90 дней: вход против толпы. "
                 "Выход, когда фандинг вернулся к среднему, или через 10 дней.",
    "fund_squeeze": "Толпа стоит в одну сторону, а цена пробивает канал в другую: вход по пробою. "
                    "Выход по обратному пробою 20 свечей.",
    "fund_quiet": "Пробой канала, пока фандинг не показывает, что толпа уже в этой сделке. "
                  "Выход по обратному пробою 20 свечей.",
}
