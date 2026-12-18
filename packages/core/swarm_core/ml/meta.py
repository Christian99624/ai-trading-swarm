"""ML filter over strategy signals: meta-labeling (stage 3 of docs/ml-rl-plan.md).

The strategy decides side, entry, stop and exit as before. A LightGBM classifier only answers "take this signal
or skip it": it estimates the chance that the trade closes in profit after costs, from the market features at the
moment of the signal (`ml/features.py`, 1h/4h/1d + funding) and the trade's own shape (side, stop distance in ATR,
which strategy). One pooled model serves all candidate strategies, so it sees several hundred trades instead of
one strategy's few dozen per year.

Walk-forward, no peeking: the model used for a quarter is trained only on trades whose outcome was known before
that quarter began (exit + one strategy bar <= train end, plus a 1-day embargo). The threshold is fixed in
advance: take a signal when the predicted win chance is at least the win rate of the same strategy's training
trades, i.e. the model must rate it above that strategy's average signal of the past. (A first run compared with
the pooled win rate of all strategies; that just switched low-win-rate trend systems off, see docs.)

    uv run python -m swarm_core.ml meta     # writes data/ml/meta/report.json and prints the comparison
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from swarm_core.lab import runner as R
from swarm_core.lab import validation as V
from swarm_core.lab.engine import TradeRec
from swarm_core.lab.indicators import TF_SECONDS
from swarm_core.lab.metrics import size_trades, stats, verdict
from swarm_core.lab.strategies import REGISTRY
from swarm_core.ml import dataset as DS
from swarm_core.ml import features as F

CANDIDATES = ("js_donchian_stop", "js_donchian_stop_trend", "js_dual_thrust", "sa_msb_ob_cf", "ft_binhv45")
FIRST_TEST = pd.Timestamp("2022-07-01", tz="UTC")  # the first quarter the model trades; training needs history
RETRAIN = pd.DateOffset(months=3)
EMBARGO = pd.Timedelta(days=1)
MIN_TRAIN = 150  # trades
LIVE_FILTERED = ("sa_msb_ob_cf",)  # strategies whose live signals the filter gates (see docs/ml-rl-plan.md)
LIVE_MODEL = Path(__file__).parent / "models" / "meta_filter.json"
LGB_PARAMS = dict(n_estimators=150, learning_rate=0.03, num_leaves=7, min_child_samples=30, subsample=0.8,
                  subsample_freq=1, colsample_bytree=0.7, reg_lambda=5.0, verbose=-1)


@dataclass
class Sample:
    code: str
    trade: TradeRec
    known_at: pd.Timestamp  # when the trade's outcome was known
    win: int


@dataclass
class MetaResult:
    samples: list[Sample]
    proba: np.ndarray  # NaN where no model was available yet
    base: np.ndarray  # training win rate of the model that scored each sample
    importance: dict[str, float] = field(default_factory=dict)


def trade_samples(codes: tuple[str, ...], frames: dict[str, pd.DataFrame]) -> list[Sample]:
    out = []
    for code in codes:
        strat = REGISTRY[code]()
        run = R.run_strategy(strat, frames)
        dt = pd.Timedelta(seconds=TF_SECONDS[strat.timeframe])
        for t in run.trades:
            out.append(Sample(code, t, t.exit_time + dt, int(t.net_per_unit > 0)))
    return sorted(out, key=lambda s: (s.trade.signal_time, s.code, s.trade.symbol))


def design(samples: list[Sample], feats: dict[str, pd.DataFrame], codes: tuple[str, ...]) -> pd.DataFrame:
    """Market features as of the signal bar's close plus the trade's own shape."""
    rows = []
    for s in samples:
        t = s.trade
        tf = REGISTRY[s.code].timeframe
        signal_close = t.signal_time + pd.Timedelta(seconds=TF_SECONDS[tf])
        f = feats[t.symbol]
        pos = f.index.searchsorted(signal_close - pd.Timedelta(hours=1), side="right") - 1  # 1h bar closed by then
        rows.append(f.iloc[pos] if pos >= 0 else pd.Series(np.nan, index=f.columns))
    X = pd.DataFrame(rows).reset_index(drop=True)
    X["side"] = [s.trade.side for s in samples]
    atr = X["1h_atr_pct"].to_numpy(float) * np.array([s.trade.entry for s in samples])
    risk = np.array([s.trade.risk_per_unit or np.nan for s in samples])
    X["stop_atr"] = risk / atr
    for c in codes:
        X[f"is_{c}"] = [int(s.code == c) for s in samples]
    return X


def live_columns(X: pd.DataFrame) -> list[str]:
    """Features the live services can compute from Bybit candles: Bybit klines carry no taker-buy volume, and
    the agents do not keep a funding history. The walk-forward was re-run without them (docs)."""
    return [c for c in X.columns if "buy_share" not in c and not c.startswith("funding")]


def export_live(samples: list[Sample], X: pd.DataFrame, codes: tuple[str, ...], out: Path = LIVE_MODEL,
                filtered: tuple[str, ...] = LIVE_FILTERED) -> dict[str, Any]:
    """Final model on every trade, for the live filter (`ml/live_filter.py`, scored without LightGBM)."""
    import lightgbm as lgb

    cols = live_columns(X)
    y = np.array([s.win for s in samples])
    m = lgb.LGBMClassifier(**LGB_PARAMS, random_state=7)
    m.fit(X[cols], y)
    names = np.array([s.code for s in samples])
    doc = {
        "version": 1, "trained_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "trained_until": max(s.known_at for s in samples).isoformat(), "trades": len(samples),
        "candidates": list(codes), "filtered": list(filtered), "columns": cols,
        "thresholds": {c: float(y[names == c].mean()) for c in codes if (names == c).any()},
        "model": m.booster_.dump_model(),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, separators=(",", ":")))
    return doc


def walk_forward(samples: list[Sample], X: pd.DataFrame, end: pd.Timestamp) -> MetaResult:
    import lightgbm as lgb

    sig = pd.DatetimeIndex([s.trade.signal_time for s in samples])
    known = pd.DatetimeIndex([s.known_at for s in samples])
    y = np.array([s.win for s in samples])
    codes = np.array([s.code for s in samples])
    proba = np.full(len(samples), np.nan)
    base = np.full(len(samples), np.nan)
    imp = np.zeros(X.shape[1])
    t0 = FIRST_TEST
    while t0 < end:
        t1 = t0 + RETRAIN
        train = np.flatnonzero(known <= t0 - EMBARGO)
        test = np.flatnonzero((sig >= t0) & (sig < t1))
        if len(train) >= MIN_TRAIN and len(test):
            m = lgb.LGBMClassifier(**LGB_PARAMS, random_state=7)
            m.fit(X.iloc[train], y[train])
            proba[test] = m.predict_proba(X.iloc[test])[:, 1]
            for c in set(codes[test]):  # each strategy against its own past win rate (trend systems win less often)
                same = train[codes[train] == c]
                base[test[codes[test] == c]] = y[same].mean() if len(same) else np.nan
            imp += m.booster_.feature_importance("gain")
        t0 = t1
    total = imp.sum() or 1.0
    importance = {c: round(float(v / total), 4) for c, v in sorted(zip(X.columns, imp, strict=True),
                                                                   key=lambda kv: -kv[1])[:15]}
    return MetaResult(samples, proba, base, importance)


def _mean(x: list[int]) -> float | None:
    return float(np.mean(x)) if x else None


def _take(res: MetaResult, i: int) -> bool:
    """No model yet (NaN) -> the signal is not scored; for the OOS comparison such trades are skipped too."""
    return bool(res.proba[i] >= res.base[i])


def _summary(trades: list[TradeRec], sizing: str, start: pd.Timestamp, end: pd.Timestamp, n_sym: int) -> dict:
    st = stats(size_trades(trades, sizing, R.EQUITY0, n_symbols=n_sym), R.EQUITY0, start, end)
    return {k: st.get(k) for k in ("trades", "win_rate", "profit_factor", "return_pct", "max_drawdown", "sharpe",
                                   "fees")}, st


def compare(res: MetaResult, symbols: list[str], n_trials: int) -> dict[str, Any]:
    """Per strategy: OOS 2024+ without and with the filter, the stricter checks on the filtered version."""
    out: dict[str, Any] = {}
    for code in dict.fromkeys(s.code for s in res.samples):
        strat = REGISTRY[code]()
        idx = [i for i, s in enumerate(res.samples) if s.code == code]
        oos = [i for i in idx if res.samples[i].trade.entry_time >= R.OOS_START]
        all_t = [res.samples[i].trade for i in oos]
        kept = [res.samples[i].trade for i in oos if _take(res, i)]
        before, st_b = _summary(all_t, strat.sizing, R.OOS_START, R.END, len(symbols))
        after, st_a = _summary(kept, strat.sizing, R.OOS_START, R.END, len(symbols))
        curves = {}
        for name, tr in (("all", all_t), ("filtered", kept)):
            ec = R.equity_curve(size_trades(tr, strat.sizing, R.EQUITY0, n_symbols=len(symbols)), R.EQUITY0,
                                R.OOS_START, R.END)
            curves[name] = ec.pct_change().fillna(0.0)
        m = pd.DataFrame(curves)
        dsr = V.deflated_sharpe(m["filtered"].to_numpy(), n_trials=n_trials)
        pbo = V.pbo_cscv(m, n_blocks=10) if m.std().min() > 0 else None
        early = [res.samples[i].trade for i in idx if FIRST_TEST <= res.samples[i].trade.entry_time < R.OOS_START
                 and _take(res, i)]
        _, st_in = _summary(early, strat.sizing, FIRST_TEST, R.OOS_START, len(symbols))
        v_basic, _ = verdict(st_in, st_a)
        stress = st_a["net_pnl"] - (V.COST_STRESS - 1) * st_a["fees"] * (1 + R.SLIP_PER_FEE)
        wf = V.walk_forward_report(m["filtered"], V.walk_forward_windows(R.OOS_START, R.END, pd.DateOffset(0),
                                                                          pd.DateOffset(months=3)))
        val = {"deflated": dsr, "pbo": pbo, "walk_forward": wf, "cost_stress_net_pnl": stress}
        v, why = V.robust_verdict(v_basic, val)
        scored = [i for i in oos if res.proba[i] == res.proba[i] and res.base[i] == res.base[i]]
        out[code] = {
            "oos_without_filter": before, "oos_with_filter": after,
            "kept_share": len(kept) / len(all_t) if all_t else None,
            "win_rate_kept": _mean([res.samples[i].win for i in scored if _take(res, i)]),
            "win_rate_skipped": _mean([res.samples[i].win for i in scored if not _take(res, i)]),
            "dsr": dsr["dsr"], "pbo_filter_vs_none": pbo["pbo"] if pbo else None,
            "wf_positive": wf["positive_share"], "cost_stress_net_pnl": stress,
            "verdict_with_filter": v, "reasons": why,
            "improves": bool((after["profit_factor"] or 0) > (before["profit_factor"] or 0)
                             or after["max_drawdown"] < before["max_drawdown"]),
        }
    return out


def run(codes: tuple[str, ...] = CANDIDATES, symbols: list[str] | None = None, out: Path | None = None,
        export: bool = False) -> dict[str, Any]:
    from swarm_core.lab import data as D

    symbols = symbols or R.SYMBOLS
    frames = {s: D.load(s, "5m") for s in symbols}
    frames = {s: f[(f.index >= R.START - pd.Timedelta(days=400)) & (f.index < R.END)] for s, f in frames.items()}
    feats = {s: F.build(frames[s], "5m", "1h", DS.load_funding(s)) for s in symbols}
    samples = trade_samples(codes, frames)
    X = design(samples, feats, codes)
    if export:
        doc = export_live(samples, X, codes)
        print(f"live model: {LIVE_MODEL} ({doc['trades']} trades, filtered {doc['filtered']})")
    res = walk_forward(samples, X[live_columns(X)] if export else X, R.END)
    report = {
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(), "symbols": symbols, "candidates": list(codes),
        "trades": len(samples), "first_test": FIRST_TEST.isoformat(), "retrain_months": 3,
        "threshold": "predicted win chance >= the strategy's own training win rate", "params": LGB_PARAMS,
        "importance": res.importance,
        "strategies": compare(res, symbols, n_trials=60),
    }
    report = R._clean(report)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=1))
    for code, r in report["strategies"].items():
        a, b = r["oos_without_filter"], r["oos_with_filter"]
        print(f"{code:24} n {a['trades']:4}->{b['trades']:4}  PF {a['profit_factor'] or 0:4.2f}->"
              f"{b['profit_factor'] or 0:4.2f}  DD {a['max_drawdown']:.1%}->{b['max_drawdown']:.1%}  "
              f"SR {a['sharpe'] or 0:+.2f}->{b['sharpe'] or 0:+.2f}  win kept/skipped "
              f"{r['win_rate_kept'] or 0:.0%}/{r['win_rate_skipped'] or 0:.0%}  DSR {r['dsr'] or 0:.2f}  "
              f"{r['verdict_with_filter']}", flush=True)
    return report
