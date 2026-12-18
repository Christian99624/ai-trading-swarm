"""Run every lab strategy on every symbol, split in-sample / out-of-sample, write results JSON.

    uv run python -m swarm_core.lab download            # fetch Binance Vision archives (once)
    uv run python -m swarm_core.lab backtest            # all strategies -> data/lab/results.json
    uv run python -m swarm_core.lab backtest --only ft_hlhb js_turtle
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pandas as pd

from swarm_core.lab import data as D
from swarm_core.lab.base import Data, LabStrategy
from swarm_core.lab.engine import Costs, TradeRec, simulate
from swarm_core.lab.metrics import MAX_DD, MIN_PF, MIN_SHARPE, MIN_TRADES, equity_curve, size_trades, stats, verdict
from swarm_core.lab.strategies import ALL

SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "LTCUSDT", "ZECUSDT", "LINKUSDT", "TAOUSDT", "HYPEUSDT"]
START = pd.Timestamp("2021-01-01", tz="UTC")
OOS_START = pd.Timestamp("2024-01-01", tz="UTC")
END = pd.Timestamp("2026-12-01", tz="UTC")
EQUITY0 = 10_000.0
RESULTS_PATH = Path(__file__).with_name("results.json")  # shipped with the package, served by the gateway
TEST_TFS = ("3m", "5m", "15m", "30m", "1h", "4h")  # "Тест <tf>" tabs: every strategy re-run on one timeframe


def results_path(tf: str | None = None) -> Path:
    """Native timeframes -> results.json; a timeframe test -> results-<tf>.json. The nightly runner writes to
    LAB_RESULTS_DIR; until it has a file there, the one shipped with the package is served."""
    name = "results.json" if not tf else f"results-{tf}.json"
    fresh = os.environ.get("LAB_RESULTS_DIR")
    if fresh and (Path(fresh) / name).exists():
        return Path(fresh) / name
    return RESULTS_PATH.with_name(name)


@dataclass
class Run:
    strategy: LabStrategy
    trades: list[TradeRec] = field(default_factory=list)
    gross_trades: list[TradeRec] = field(default_factory=list)


def run_strategy(strat: LabStrategy, frames: dict[str, pd.DataFrame], costs: Costs | None = None,
                 base_tf: str = "5m") -> Run:
    costs = costs or Costs()
    run = Run(strat)
    for sym, base in frames.items():
        data = Data(base, base_tf)
        plan = strat.plan(data)
        df = strat.frame(data)
        times: dict[int, pd.Timestamp] = {}
        run.trades += simulate(df, plan, strat.exits, strat.timeframe, sym, costs, start=START, times=times)
        run.gross_trades += simulate(df, plan, strat.exits, strat.timeframe, sym, Costs.zero(), start=START,
                                     times=times)
    return run


def _split(trades: list[TradeRec]) -> tuple[list[TradeRec], list[TradeRec]]:
    ins = [t for t in trades if START <= t.entry_time < OOS_START]
    oos = [t for t in trades if OOS_START <= t.entry_time < END]
    return ins, oos


def summarize(run: Run, symbols: list[str]) -> dict[str, Any]:
    s = run.strategy
    ns = len(symbols)
    ins, oos = _split(run.trades)
    gins, goos = _split(run.gross_trades)
    st_in = stats(size_trades(ins, s.sizing, EQUITY0, n_symbols=ns), EQUITY0, START, OOS_START)
    st_oos = stats(size_trades(oos, s.sizing, EQUITY0, n_symbols=ns), EQUITY0, OOS_START, END)
    g_in = stats(size_trades(gins, s.sizing, EQUITY0, n_symbols=ns), EQUITY0, START, OOS_START)
    g_oos = stats(size_trades(goos, s.sizing, EQUITY0, n_symbols=ns), EQUITY0, OOS_START, END)
    v, why = verdict(st_in, st_oos)
    full = size_trades(ins + oos, s.sizing, EQUITY0, n_symbols=ns)
    ec = equity_curve(full, EQUITY0, START, END)
    weekly = ec.resample("W").last()
    curve = [[d.strftime("%Y-%m-%d"), round(float(x), 2)] for d, x in weekly.items()]
    per_symbol = {}
    for sym in symbols:
        si = [t for t in ins if t.symbol == sym]
        so = [t for t in oos if t.symbol == sym]
        per_symbol[sym] = {
            "in_sample": _short(stats(size_trades(si, s.sizing, EQUITY0, n_symbols=1), EQUITY0, START, OOS_START)),
            "out_of_sample": _short(stats(size_trades(so, s.sizing, EQUITY0, n_symbols=1), EQUITY0, OOS_START, END)),
        }
    by_year: dict[str, Any] = {}
    for y in range(START.year, END.year + 1):
        a, b = pd.Timestamp(f"{y}-01-01", tz="UTC"), min(pd.Timestamp(f"{y + 1}-01-01", tz="UTC"), END)
        ty = [t for t in ins + oos if a <= t.entry_time < b]
        by_year[str(y)] = _short(stats(size_trades(ty, s.sizing, EQUITY0, n_symbols=ns), EQUITY0, a, b))
    last = sorted(ins + oos, key=lambda t: t.entry_time)[-20:]
    return {
        **s.meta(),
        "verdict": v,
        "verdict_reasons": why,
        "in_sample": st_in,
        "out_of_sample": st_oos,
        "in_sample_before_costs": _short(g_in),
        "out_of_sample_before_costs": _short(g_oos),
        "per_symbol": per_symbol,
        "by_year": by_year,
        "equity": curve,
        "recent_trades": [t.as_dict() for t in last],
    }


def _passes(st: dict[str, Any]) -> bool:
    return (st["trades"] >= MIN_TRADES and st["net_pnl"] > 0 and (st["profit_factor"] or 0) >= MIN_PF
            and (st["sharpe"] or 0) >= MIN_SHARPE and st["max_drawdown"] <= MAX_DD)


def portfolio(name: str, rule: str, members: list[str], runs: dict[str, Run], symbols: list[str]) -> dict[str, Any]:
    """Members share one account; each trade risks 1% / len(members) of current equity (stop-based members)."""
    if not members:
        return {"name": name, "rule": rule, "members": [], "in_sample": None, "out_of_sample": None, "equity": []}
    risk = 0.01 / len(members)
    trades: list[TradeRec] = []
    for code in members:
        for t in runs[code].trades:
            t.tag = code
            trades.append(t)
    ins, oos = _split(trades)
    sz = "risk"
    full = size_trades(ins + oos, sz, EQUITY0, risk=risk, n_symbols=len(symbols))
    ec = equity_curve(full, EQUITY0, START, END).resample("W").last()
    return {
        "name": name, "rule": rule, "members": members, "risk_per_trade": risk,
        "in_sample": stats(size_trades(ins, sz, EQUITY0, risk=risk, n_symbols=len(symbols)), EQUITY0, START, OOS_START),
        "out_of_sample": stats(size_trades(oos, sz, EQUITY0, risk=risk, n_symbols=len(symbols)), EQUITY0, OOS_START,
                               END),
        "equity": [[d.strftime("%Y-%m-%d"), round(float(x), 2)] for d, x in ec.items()],
    }


def build_portfolios(runs: dict[str, Run], results: list[dict[str, Any]], symbols: list[str]) -> list[dict[str, Any]]:
    risk_based = {r["code"] for r in results if r["sizing"] == "risk"}
    is_sel = [r["code"] for r in results if r["code"] in risk_based and _passes(r["in_sample"])]
    oos_sel = [r["code"] for r in results if r["code"] in risk_based and r["verdict"] in ("PASS", "WATCH")]
    return [
        portfolio("Отбор по in-sample", "стратегии со стопом, прошедшие пороги на 2021-2023; OOS 2024-2026 честный, "
                  "отбор его не видел", is_sel, runs, symbols),
        portfolio("Прошедшие OOS", "стратегии со стопом с вердиктом PASS/WATCH; OOS-цифры завышены отбором, "
                  "это кандидаты для paper-трейдинга", oos_sel, runs, symbols),
    ]


def _short(st: dict[str, Any]) -> dict[str, Any]:
    keys = ("trades", "win_rate", "profit_factor", "net_pnl", "return_pct", "max_drawdown", "sharpe", "avg_rr")
    return {k: st.get(k) for k in keys}


def _clean(x: Any) -> Any:
    if isinstance(x, float):
        if x != x:
            return None
        if x in (float("inf"), float("-inf")):
            return 999.0 if x > 0 else -999.0
        return round(x, 6)
    if isinstance(x, dict):
        return {str(k): _clean(v) for k, v in x.items()}
    if isinstance(x, list | tuple):
        return [_clean(v) for v in x]
    if hasattr(x, "item"):
        return _clean(x.item())
    return x


def backtest(only: list[str] | None = None, symbols: list[str] | None = None, out: Path | None = None,
             root: Path | None = None, tf: str | None = None) -> dict[str, Any]:
    """`tf`: run every strategy on this timeframe instead of its own (indicators keep their periods)."""
    symbols = symbols or SYMBOLS
    base_tf = "3m" if tf == "3m" else "5m"
    frames = {s: D.load(s, base_tf, root) for s in symbols}
    frames = {s: f[(f.index >= START - pd.Timedelta(days=400)) & (f.index < END)] for s, f in frames.items()}
    results = []
    runs: dict[str, Run] = {}
    for cls in ALL:
        if only and cls.code not in only:
            continue
        if tf and getattr(cls, "fixed_timeframe", False):
            continue
        t0 = time.perf_counter()
        strat = cls()
        if tf:
            strat.timeframe = tf
        run = run_strategy(strat, frames, base_tf=base_tf)
        runs[cls.code] = run
        r = summarize(run, symbols)
        r["runtime_s"] = round(time.perf_counter() - t0, 1)
        r["native_timeframe"] = cls.timeframe
        results.append(r)
        o = r["out_of_sample"]
        print(f"{cls.code:24} {r['verdict']:6} OOS n={o['trades']:5} PF={o['profit_factor'] or 0:5.2f} "
              f"net={o['net_pnl']:+10.0f} DD={o['max_drawdown']:.1%} SR={o['sharpe'] or 0:+.2f}  "
              f"({r['runtime_s']}s)", flush=True)
    doc = document(results, [] if only else build_portfolios(runs, results, symbols), symbols, tf)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        if only and out.exists():  # merge a partial run into the existing file
            old = json.loads(out.read_text())
            keep = [s for s in old.get("strategies", []) if s["code"] not in {r["code"] for r in results}]
            doc["strategies"] = keep + doc["strategies"]
            doc["portfolios"] = old.get("portfolios", [])
        out.write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    return doc


def document(results: list[dict[str, Any]], portfolios: list[dict[str, Any]], symbols: list[str],
             tf: str | None) -> dict[str, Any]:
    base_tf = "3m" if tf == "3m" else "5m"
    return _clean({
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(),
        "timeframe": tf, "symbols": symbols,
        "venue": (f"Bybit USDT perpetuals (V5 kline, {base_tf})" if D.source() == "bybit"
                  else f"Binance USD-M futures (data.binance.vision, {base_tf} klines)"),
        "source": D.source(),
        "start": START.isoformat(), "oos_start": OOS_START.isoformat(), "end": END.isoformat(),
        "equity0": EQUITY0, "risk_per_trade": 0.01,
        "costs": Costs().__dict__,
        "acceptance": {"min_trades": MIN_TRADES, "min_profit_factor": MIN_PF, "min_sharpe": MIN_SHARPE,
                       "max_drawdown": MAX_DD},
        "strategies": results,
        "portfolios": portfolios,
    })
