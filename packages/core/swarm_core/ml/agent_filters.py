"""History check of the three filter agents (Positioning, Session, Portfolio) before they touch live trades.

Every rule is fixed here in advance. For each traded strategy the Lab replays its trades (5m, 8 coins, Lab costs,
history of LAB_SOURCE: Bybit on the server), and each trade gets the market picture at the close of its signal
bar: crowd positioning and open interest (15m), the hour and weekday, and Bitcoin's 4h/daily trend. A rule flags
some trades; it is kept for a strategy only when the flagged trades were worse than the rest both in sample
(before 2024) and out of sample (2024 on), and skipping them would not have lowered the out-of-sample net R.
The Session Agent's bad hours are learned in sample only and then checked out of sample.

    uv run python -m swarm_core.ml agent-filters    # writes swarm_core/agents/filters.json and a report
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from swarm_core.agents.positioning import PERIOD, positioning_z, to_period
from swarm_core.lab import data as D
from swarm_core.lab import runner as R
from swarm_core.lab.indicators import TF_SECONDS
from swarm_core.lab.strategies import REGISTRY
from swarm_core.ml import dataset as DS

# live strategies (code, timeframe as traded) and the agents' own setups that still trade
STRATEGIES: tuple[tuple[str, str], ...] = (
    ("sa_msb_ob_cf", "5m"), ("ft_binhv45", "5m"), ("js_dual_thrust", "4h"), ("js_donchian_stop", "6h"),
    ("js_donchian_stop_trend", "6h"), ("ft_adxsma", "4h"),
    ("ag_breakout", "5m"), ("ag_trend_pullback", "5m"), ("ag_session_breakout", "5m"),
)
OOS_START = pd.Timestamp("2024-01-01", tz="UTC")
LIVE_FILE = Path(__file__).resolve().parent.parent / "agents" / "filters.json"

CROWD_Z = 2.0
OI_Z = 2.5
# Session: 4-hour blocks of the entry hour, judged in sample
BLOCK_H = 4
BAD_BLOCK_T = -2.0
# Portfolio: Bitcoin leads; an alt trade against both BTC's 4h and daily trend swims against the whole market
BTC = "BTCUSDT"
# a rule is kept when flagged trades are worse by this much in both periods
MIN_GAP_R = 0.10
MIN_FLAGGED = 15


@dataclass
class Trade:
    code: str
    symbol: str
    side: int
    signal_close: pd.Timestamp
    entry_time: pd.Timestamp
    r: float


def trades_for(code: str, tf: str, frames: dict[str, pd.DataFrame]) -> list[Trade]:
    strat = REGISTRY[code]()
    strat.timeframe = tf
    run = R.run_strategy(strat, frames)
    dt = pd.Timedelta(seconds=TF_SECONDS[tf])
    out = []
    for t in run.trades:
        risk = t.risk_per_unit
        if not risk:
            continue
        out.append(Trade(code, t.symbol, t.side, t.signal_time + dt, t.entry_time, t.net_per_unit / risk))
    return out


# ---- features at the signal close -------------------------------------------------------------------


def positioning_frame(symbol: str) -> pd.DataFrame | None:
    """Rolling z-scores of the crowd's long/short ratio, top traders' ratio (Binance only) and the 1h open interest
    change on 15m periods, as the live agent computes them. History of the venue the Lab runs on (LAB_SOURCE)."""
    if D.source() == "bybit":
        m = DS.load_bybit_positioning(symbol)
        if m is None or m.empty:
            return None
        m = to_period(m)
        return positioning_z(m["ls_all"], None, m["oi"])
    m = DS.load_metrics(symbol)
    if m is None or m.empty:
        return None
    m = to_period(m)
    return positioning_z(m["ls_all"], m["ls_top"], m["oi"], m["taker_ratio"])


def btc_trend_frame(btc_1h: pd.DataFrame) -> pd.DataFrame:
    """BTC +1/-1/0 per hour close: 4h close vs EMA55 and daily close vs SMA100, closed bars only (as htf_trend)."""
    c = btc_1h["close"]
    h4 = c.resample("4h").last().dropna()
    h4_sign = np.sign(h4 - h4.ewm(span=55, adjust=False).mean())
    h4_sign.index = h4_sign.index + pd.Timedelta(hours=4)  # known when the 4h bar closes
    day = c.resample("1D").last().dropna()
    day_sign = np.sign(day - day.rolling(100).mean())
    day_sign.index = day_sign.index + pd.Timedelta(days=1)
    return pd.DataFrame({"btc_h4": h4_sign, "btc_day": day_sign}).sort_index().ffill()


def _asof(frame: pd.DataFrame, t: pd.Timestamp, lag: pd.Timedelta | None = None) -> pd.Series | None:
    pos = frame.index.searchsorted(t - (lag or pd.Timedelta(0)), side="right") - 1
    return frame.iloc[pos] if pos >= 0 else None


def annotate(trades: list[Trade], pos: dict[str, pd.DataFrame], btc: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for t in trades:
        row: dict[str, Any] = {"code": t.code, "symbol": t.symbol, "side": t.side, "r": t.r,
                               "oos": t.signal_close >= OOS_START, "hour": t.signal_close.hour,
                               "weekend": t.signal_close.weekday() >= 5, "t": t.signal_close}
        p = pos.get(t.symbol)
        # rows are stamped with their period start; usable once the period has ended
        s = _asof(p, t.signal_close, pd.Timedelta(PERIOD)) if p is not None else None
        if s is not None:
            row.update({k: s.get(k) for k in ("crowd_z", "top_z", "oi_z", "taker_1h")})
        b = _asof(btc, t.signal_close)
        if b is not None:
            row.update({"btc_h4": b["btc_h4"], "btc_day": b["btc_day"]})
        rows.append(row)
    return pd.DataFrame(rows)


# ---- rules (fixed in advance) ------------------------------------------------------------------------


def crowd_rule(df: pd.DataFrame) -> pd.Series:
    """The crowd (all accounts) is unusually far on the trade's own side."""
    return (df["side"] * df["crowd_z"]) >= CROWD_Z


def top_rule(df: pd.DataFrame) -> pd.Series:
    """Top traders' positions are unusually far against the trade."""
    return (-df["side"] * df["top_z"]) >= CROWD_Z


def oi_rule(df: pd.DataFrame) -> pd.Series:
    """Open interest jumped in the last hour: a crowded, fragile move."""
    return df["oi_z"] >= OI_Z


def btc_rule(df: pd.DataFrame) -> pd.Series:
    """An alt trade against Bitcoin's 4h and daily trend at once."""
    against = (df["side"] * df["btc_h4"] < 0) & (df["side"] * df["btc_day"] < 0)
    return against & (df["symbol"] != BTC)


def btc_day_rule(df: pd.DataFrame) -> pd.Series:
    """Any trade, BTC included, against Bitcoin's daily trend."""
    return df["side"] * df["btc_day"] < 0


def weekend_rule(df: pd.DataFrame) -> pd.Series:
    return df["weekend"].astype(bool)


def bad_blocks(df: pd.DataFrame) -> list[int]:
    """4h blocks of the day whose in-sample trades were clearly worse than the strategy's average."""
    ins = df[~df["oos"]]
    if len(ins) < 60:
        return []
    mean = ins["r"].mean()
    out = []
    for blk, g in ins.groupby(ins["hour"] // BLOCK_H):
        if len(g) < MIN_FLAGGED:
            continue
        sd = g["r"].std(ddof=1)
        t = (g["r"].mean() - mean) / (sd / math.sqrt(len(g))) if sd > 0 else 0.0
        if t <= BAD_BLOCK_T:
            out.append(int(blk))
    return out


RULES = {"positioning.crowd": crowd_rule, "positioning.top_traders": top_rule, "positioning.oi_spike": oi_rule,
         "portfolio.btc_against": btc_rule, "portfolio.btc_day": btc_day_rule,
         "session.weekend": weekend_rule}


def pf(r: pd.Series) -> float | None:
    loss = -r[r < 0].sum()
    return float(r[r > 0].sum() / loss) if loss > 0 else None


def judge(df: pd.DataFrame, flag: pd.Series) -> dict[str, Any]:
    flag = flag.fillna(False).astype(bool)
    res: dict[str, Any] = {}
    for name, part in (("is", ~df["oos"]), ("oos", df["oos"])):
        f, k = df[part & flag]["r"], df[part & ~flag]["r"]
        res[name] = {"flagged": len(f), "kept": len(k),
                     "flagged_avg_r": round(float(f.mean()), 3) if len(f) else None,
                     "kept_avg_r": round(float(k.mean()), 3) if len(k) else None,
                     "net_r_all": round(float(df[part]["r"].sum()), 1), "net_r_kept": round(float(k.sum()), 1),
                     "pf_all": pf(df[part]["r"]), "pf_kept": pf(k)}
    ok = all(res[p]["flagged"] >= MIN_FLAGGED and res[p]["kept_avg_r"] is not None
             and res[p]["flagged_avg_r"] is not None
             and res[p]["flagged_avg_r"] <= res[p]["kept_avg_r"] - MIN_GAP_R for p in ("is", "oos"))
    ok = ok and res["oos"]["net_r_kept"] >= res["oos"]["net_r_all"]
    res["keep"] = bool(ok)
    return res


def action(j: dict[str, Any]) -> str:
    """Skip the trade when flagged trades lost money in both periods, otherwise trade it at half size."""
    return "block" if all(j[p]["flagged_avg_r"] < 0 for p in ("is", "oos")) else "half"


def run(symbols: list[str], out: Path | None = None, live: Path = LIVE_FILE) -> dict[str, Any]:
    frames = {s: D.load(s, "5m") for s in symbols}
    pos = {s: f for s in symbols if (f := positioning_frame(s)) is not None}
    btc = btc_trend_frame(D.load(BTC, "1h"))
    report: dict[str, Any] = {"generated_at": pd.Timestamp.now(tz="UTC").isoformat(), "symbols": symbols,
                              "oos_start": str(OOS_START.date()), "strategies": {}}
    live_doc: dict[str, Any] = {"version": 1, "generated_at": report["generated_at"], "source": D.source(),
                                "rules": {},
                                "session_blocks": {}, "block_hours": BLOCK_H,
                                "params": {"crowd_z": CROWD_Z, "oi_z": OI_Z}}
    for code, tf in STRATEGIES:
        trades = trades_for(code, tf, frames)
        df = annotate(trades, pos, btc)
        if df.empty:
            continue
        rep: dict[str, Any] = {"trades": len(df), "rules": {}}
        has_pos = df["crowd_z"].notna() if "crowd_z" in df else pd.Series(False, index=df.index)
        for name, rule in RULES.items():
            sub = df[has_pos] if name.startswith("positioning") else df
            if sub.empty or (name.startswith("positioning") and len(sub) < 60):
                continue
            j = judge(sub.reset_index(drop=True), rule(sub).reset_index(drop=True))
            rep["rules"][name] = j
            if j["keep"]:
                live_doc["rules"].setdefault(name, {})[code] = action(j)
        blocks = bad_blocks(df)
        if blocks:
            j = judge(df, (df["hour"] // BLOCK_H).isin(blocks))
            rep["rules"]["session.hours"] = j | {"blocks": blocks}
            if j["keep"]:
                live_doc["session_blocks"][code] = {"blocks": blocks, "action": action(j)}
        report["strategies"][code] = rep
        print(code, len(df), {k: (v["keep"], v["oos"]["flagged"], v["oos"]["flagged_avg_r"], v["oos"]["kept_avg_r"])
                              for k, v in rep["rules"].items()}, flush=True)
    out = out or DS.default_dir() / "agent_filters" / "report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1, default=str))
    live.parent.mkdir(parents=True, exist_ok=True)
    live.write_text(json.dumps(live_doc, indent=1))
    return report
