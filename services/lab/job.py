"""One lab stage in its own low-priority process. The nightly run has two stages, each with its own time limit:

1. candles up to last midnight UTC and the main report of the lab strategies on their native timeframes (the report
   live trading and auto-add read);
2. the agents' own setups (split by coins over the workers, then joined) added to the main report, and the
   timeframe tests.

On 26 coins the agents' setups alone took more than the whole 5 h budget, as one task at the very end of the run.
Every report replaces the old one when it is complete.

Progress goes to stdout as `@{json}` lines; services.lab.main turns them into the status the dashboard shows.
"""

from __future__ import annotations

import asyncio
import json
import multiprocessing as mp
import os
import pickle
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import pandas as pd
from swarm_core.adapters.bybit.client import BybitLinear
from swarm_core.config.settings import get_settings
from swarm_core.lab import builder as B
from swarm_core.lab import data as D
from swarm_core.lab import runner as R
from swarm_core.lab import search as Q
from swarm_core.lab.strategies import ALL, REGISTRY

WORKERS = {"5m": 2, "3m": 1}  # two workers on 3m candles need more memory than the container has
AG_CHUNKS = 4  # the agents' setups run on a quarter of the coins per task, so both workers share them
AGENTS = "ag_"  # the agents' own setups share one slow scan of the candles: one task runs them all per chunk
TFS = ["5m", "15m", "30m", "1h", "4h"]  # tests on 5m candles; 3m has its own history
DOWNLOAD_PCT = 10  # share of a stage's progress bar spent on candles

_frames: dict[str, pd.DataFrame] = {}  # inherited by the forked workers, never copied


def say(progress: float, step: str) -> None:
    print("@" + json.dumps({"progress": round(progress), "step": step}, ensure_ascii=False), flush=True)


def tasks(tfs: list[str | None], agents: bool = True) -> list[tuple[str | None, list[str], int | None]]:
    """(timeframe, strategies, coin chunk) units of work, the longest first. A timeframe test of a strategy on its
    own timeframe is the same run as the main report and is taken from there. `agents`: the agents' setups, which
    share one slow scan of the candles, run as AG_CHUNKS tasks over parts of the coins."""
    out: list[tuple[str | None, list[str], int | None]] = []
    for tf in tfs:
        if tf is None and agents:
            ag = [c.code for c in ALL if c.code.startswith(AGENTS)]
            out += [(None, ag, k) for k in range(AG_CHUNKS)] if ag else []
        for c in ALL:
            if c.code.startswith(AGENTS) or (tf is not None and tf != "3m" and tf == c.timeframe):
                continue
            out.append((tf, [c.code], None))
    return out


def work(tf: str | None, codes: list[str], chunk: int | None) -> list[tuple[Any, ...]]:
    """("done", row, trades) for a whole strategy, ("part", code, trades, gross, seconds) for a coin chunk."""
    frames = _frames if chunk is None else {s: f for i, (s, f) in enumerate(_frames.items()) if i % AG_CHUNKS == chunk}
    out: list[tuple[Any, ...]] = []
    for code in codes:
        t0 = time.perf_counter()
        cls = REGISTRY[code]
        strat = cls()
        if tf:
            strat.timeframe = tf
        run = R.run_strategy(strat, frames, base_tf="3m" if tf == "3m" else "5m")
        if chunk is not None:
            out.append(("part", code, run.trades, run.gross_trades, time.perf_counter() - t0))
            continue
        r = R.summarize(run, list(_frames))
        r["runtime_s"] = round(time.perf_counter() - t0, 1)
        r["native_timeframe"] = cls.timeframe
        out.append(("done", r, run.trades if tf is None else []))
    return out


def write(tf: str | None, rows: dict[str, dict[str, Any]], trades: dict[str, list[Any]], out: Path) -> None:
    results = [rows[c.code] for c in ALL if c.code in rows]
    runs = {c: R.Run(REGISTRY[c](), t) for c, t in trades.items()}
    portfolios = R.build_portfolios(runs, results, list(_frames)) if tf is None else []
    if tf is None:  # builder strategies and search finds have their own jobs: their rows carry over
        old = _read(out, None) or {}
        results += [s for s in old.get("strategies", []) if s["code"].startswith((B.PREFIX, Q.PREFIX))]
    doc = R.document(results, portfolios, list(_frames), tf)
    out.mkdir(parents=True, exist_ok=True)
    path = out / ("results.json" if tf is None else f"results-{tf}.json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    tmp.replace(path)


def stage(tfs: list[str | None], base_tf: str, end: pd.Timestamp, lo: float, hi: float, out: Path,
          symbols: list[str], *, agents: bool = True, lab: bool = True) -> None:
    """Run the tests that share one candle set in a pool; write each report as soon as its last task is done.
    `lab=False` with None in `tfs`: only the agents' setups, added to the main report the first stage wrote."""
    _frames.clear()
    for s in symbols:
        f = D.load(s, base_tf)
        _frames[s] = f[(f.index >= R.START - pd.Timedelta(days=400)) & (f.index < end)]
    todo = [t for t in tasks(tfs, agents) if lab or t[0] is not None or t[2] is not None]
    left = {tf: sum(t == tf for t, _, _ in todo) for tf in tfs}
    rows: dict[str | None, dict[str, dict[str, Any]]] = {tf: {} for tf in tfs}
    if None not in tfs or not lab:  # the timeframe tests borrow the native-timeframe rows of the first stage
        rows[None] = {s["code"]: s for s in (_read(out, None) or {}).get("strategies", [])}
    trades: dict[str, list[Any]] = {}
    parts: dict[str, list[Any]] = {}
    written: set[str | None] = set()
    done = 0
    with ProcessPoolExecutor(WORKERS[base_tf], mp_context=mp.get_context("fork")) as pool:
        futures = {pool.submit(work, tf, codes, chunk): tf for tf, codes, chunk in todo}
        for fut in as_completed(futures):
            tf = futures[fut]
            for item in fut.result():
                if item[0] == "part":
                    _, code, tr, gross, secs = item
                    acc = parts.setdefault(code, [[], [], 0.0, 0])
                    acc[0] += tr
                    acc[1] += gross
                    acc[2] += secs
                    acc[3] += 1
                    if acc[3] == AG_CHUNKS:
                        run = R.Run(REGISTRY[code](), acc[0], acc[1])
                        r = R.summarize(run, list(_frames))
                        r["runtime_s"] = round(acc[2], 1)
                        r["native_timeframe"] = REGISTRY[code].timeframe
                        rows[None][code] = r
                        trades[code] = run.trades
                    continue
                _, r, t = item
                rows[tf][r["code"]] = r
                if tf is None:
                    trades[r["code"]] = t
            done += 1
            left[tf] -= 1
            say(lo + (hi - lo) * done / len(todo), f"стратегии: {done} из {len(todo)} ({base_tf}-свечи)")
            for x in tfs:
                # the main report comes first: the tests borrow from it
                if x in written or left[x] or (x is not None and None in tfs and left[None]):
                    continue
                if x is not None and x != "3m":
                    rows[x] |= {c.code: rows[None][c.code] for c in ALL
                                if c.timeframe == x and not c.code.startswith(AGENTS) and c.code in rows[None]}
                if x is None and agents:  # the challenge simulator replays them (services.lab.prop_job)
                    save_agent_trades(out, {c: t for c, t in trades.items() if c.startswith(AGENTS)})
                if x is None and not lab:
                    add_agents(out, {c: r for c, r in rows[None].items() if c.startswith(AGENTS)})
                else:
                    write(x, rows[x], trades if x is None else {}, out)
                written.add(x)


def _read(out: Path, tf: str | None) -> dict[str, Any] | None:
    path = out / ("results.json" if tf is None else f"results-{tf}.json")
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def save_agent_trades(out: Path, trades: dict[str, list[Any]]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "agent-trades.tmp"
    tmp.write_bytes(pickle.dumps(trades))
    tmp.replace(out / "agent-trades.pkl")


def add_agents(out: Path, ag: dict[str, dict[str, Any]]) -> None:
    """Put the agents' setups into the main report of the first stage (or replace last night's rows)."""
    doc = _read(out, None)
    if doc is None or not ag:
        return
    keep = [s for s in doc.get("strategies", []) if s["code"] not in ag]
    ag = {c: {k: v for k, v in r.items() if k != "_daily"} for c, r in ag.items()}  # no cross-check: own stage
    order = {c.code: i for i, c in enumerate(ALL)}
    doc["strategies"] = sorted(keep + list(json.loads(json.dumps(R._clean(list(ag.values()))))),
                               key=lambda s: order.get(s["code"], len(order)))
    path = out / "results.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    tmp.replace(path)


async def download(symbols: list[str], end: pd.Timestamp, tf: str, lo: float, hi: float) -> None:
    ad = BybitLinear()
    try:
        for i, s in enumerate(symbols):
            say(lo + (hi - lo) * i / len(symbols), f"свечи {s} {tf}")
            # a coin without history starts where the lab period needs it (Bybit returns from the listing)
            start = (R.START - pd.Timedelta(days=400)) if tf == "5m" else D.load(s, "5m").index[0]
            await D.update_bybit(ad, s, tf, end, default_start=start)
    finally:
        await ad.http.aclose()


def main(part: str = "all") -> None:
    """`part`: "1" (candles + main report), "2" (agents' setups + timeframe tests) or "all"."""
    out = Path(os.environ["LAB_RESULTS_DIR"])
    symbols = get_settings().lab_symbols  # LAB_SYMBOLS: the coins lab strategies may trade
    end = pd.Timestamp.now(tz="UTC").floor("D")
    R.END = end
    # 3m candles of every coin do not fit the container's memory: the 3m test stays on the first lab coins
    small = [s for s in symbols if s in R.SYMBOLS] or symbols[: len(R.SYMBOLS)]
    if part in ("1", "all"):
        asyncio.run(download(symbols, end, "5m", 0, DOWNLOAD_PCT))
        stage([None], "5m", end, DOWNLOAD_PCT, 99, out, symbols, agents=False)
    if part in ("2", "all"):
        asyncio.run(download(small, end, "3m", 0, 5))
        stage([None, *TFS], "5m", end, 5, 80, out, symbols, lab=False)
        stage(["3m"], "3m", end, 80, 99, out, small)
    say(99, "готово")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "all"))
