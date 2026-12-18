"""One full lab run in its own low-priority process: candles up to last midnight UTC, the main report on native
timeframes, then the timeframe tests. Every report replaces the old one when it is complete.

Progress goes to stdout as `@{json}` lines; services.lab.main turns them into the status the dashboard shows.
"""

from __future__ import annotations

import asyncio
import json
import multiprocessing as mp
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import pandas as pd
from swarm_core.adapters.bybit.client import BybitLinear
from swarm_core.config.settings import get_settings
from swarm_core.lab import data as D
from swarm_core.lab import runner as R
from swarm_core.lab.strategies import ALL, REGISTRY

WORKERS = {"5m": 2, "3m": 1}  # two workers on 3m candles need more memory than the container has
AGENTS = "ag_"  # the agents' own setups share one slow scan of the candles, so one task runs them all
TFS = ["5m", "15m", "30m", "1h", "4h"]  # tests on 5m candles; 3m has its own history
DOWNLOAD_PCT, MAIN_PCT = 10, 60  # share of the progress bar: candles, everything on 5m candles, then the 3m test

_frames: dict[str, pd.DataFrame] = {}  # inherited by the forked workers, never copied


def say(progress: float, step: str) -> None:
    print("@" + json.dumps({"progress": round(progress), "step": step}, ensure_ascii=False), flush=True)


def tasks(tfs: list[str | None]) -> list[tuple[str | None, list[str]]]:
    """(timeframe, strategies) units of work, the longest first. A timeframe test of a strategy on its own
    timeframe is the same run as the main report and is taken from there."""
    out: list[tuple[str | None, list[str]]] = []
    for tf in tfs:
        if tf is None:
            out.append((None, [c.code for c in ALL if c.code.startswith(AGENTS)]))
        for c in ALL:
            if c.code.startswith(AGENTS) or (tf is not None and tf != "3m" and tf == c.timeframe):
                continue
            out.append((tf, [c.code]))
    return out


def work(tf: str | None, codes: list[str]) -> list[tuple[dict[str, Any], list[Any]]]:
    out = []
    for code in codes:
        t0 = time.perf_counter()
        cls = REGISTRY[code]
        strat = cls()
        if tf:
            strat.timeframe = tf
        run = R.run_strategy(strat, _frames, base_tf="3m" if tf == "3m" else "5m")
        r = R.summarize(run, list(_frames))
        r["runtime_s"] = round(time.perf_counter() - t0, 1)
        r["native_timeframe"] = cls.timeframe
        out.append((r, run.trades if tf is None else []))
    return out


def write(tf: str | None, rows: dict[str, dict[str, Any]], trades: dict[str, list[Any]], out: Path) -> None:
    results = [rows[c.code] for c in ALL if c.code in rows]
    runs = {c: R.Run(REGISTRY[c](), t) for c, t in trades.items()}
    portfolios = R.build_portfolios(runs, results, list(_frames)) if tf is None else []
    doc = R.document(results, portfolios, list(_frames), tf)
    out.mkdir(parents=True, exist_ok=True)
    path = out / ("results.json" if tf is None else f"results-{tf}.json")
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    tmp.replace(path)


def stage(tfs: list[str | None], base_tf: str, end: pd.Timestamp, lo: float, hi: float, out: Path,
          symbols: list[str]) -> None:
    """Run the tests that share one candle set in a pool; write each report as soon as its last task is done."""
    _frames.clear()
    for s in symbols:
        f = D.load(s, base_tf)
        _frames[s] = f[(f.index >= R.START - pd.Timedelta(days=400)) & (f.index < end)]
    todo = tasks(tfs)
    left = {tf: sum(t == tf for t, _ in todo) for tf in tfs}
    rows: dict[str | None, dict[str, dict[str, Any]]] = {tf: {} for tf in tfs}
    trades: dict[str, list[Any]] = {}
    written: set[str | None] = set()
    done = 0
    with ProcessPoolExecutor(WORKERS[base_tf], mp_context=mp.get_context("fork")) as pool:
        futures = {pool.submit(work, tf, codes): tf for tf, codes in todo}
        for fut in as_completed(futures):
            tf = futures[fut]
            for r, t in fut.result():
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
                                if c.timeframe == x and not c.code.startswith(AGENTS)}
                write(x, rows[x], trades if x is None else {}, out)
                written.add(x)


async def download(symbols: list[str], end: pd.Timestamp) -> None:
    ad = BybitLinear()
    try:
        for k, tf in enumerate(("5m", "3m")):
            for i, s in enumerate(symbols if tf == "5m" else [x for x in symbols if x in R.SYMBOLS] or symbols):
                say(DOWNLOAD_PCT * (k * len(symbols) + i) / (2 * len(symbols)), f"свечи {s} {tf}")
                # a coin without history starts where the lab period needs it (Bybit returns from the listing)
                start = (R.START - pd.Timedelta(days=400)) if tf == "5m" else D.load(s, "5m").index[0]
                await D.update_bybit(ad, s, tf, end, default_start=start)
    finally:
        await ad.http.aclose()


def main() -> None:
    out = Path(os.environ["LAB_RESULTS_DIR"])
    symbols = get_settings().lab_symbols  # LAB_SYMBOLS: the coins lab strategies may trade
    end = pd.Timestamp.now(tz="UTC").floor("D")
    R.END = end
    asyncio.run(download(symbols, end))
    stage([None, *TFS], "5m", end, DOWNLOAD_PCT, DOWNLOAD_PCT + MAIN_PCT, out, symbols)
    # 3m candles of every coin do not fit the container's memory: the 3m test stays on the first lab coins
    small = [s for s in symbols if s in R.SYMBOLS] or symbols[: len(R.SYMBOLS)]
    stage(["3m"], "3m", end, DOWNLOAD_PCT + MAIN_PCT, 99, out, small)
    say(99, "готово")


if __name__ == "__main__":
    sys.exit(main())
