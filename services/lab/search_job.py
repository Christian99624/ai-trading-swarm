"""One slice of the night search (swarm_core.lab.search), its own low-priority process started by services.lab.main.

Reads {"budget_s"} as JSON on stdin and works through the search cells until the time is up; the next slice goes on
where this one stopped. State: LAB_RESULTS_DIR/search-state.json. Report for the dashboard: LAB_RESULTS_DIR/search.json.
Finds also get their row in the main lab report, which «+ В торговлю», the auto-pause and the rating read.
Places no orders and does not touch the live set.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from swarm_core.config.settings import get_settings
from swarm_core.lab import data as D
from swarm_core.lab import market_history as H
from swarm_core.lab import runner as R
from swarm_core.lab import search as Q
from swarm_core.lab import validation as V
from swarm_core.lab.strategies import ALL

STATE, REPORT = "search-state.json", "search.json"
FOUND = ("passed", "candidate")
LAB_TRIALS = len(ALL) + Q.SEEN  # results on the exam years that were seen before the search began


def say(progress: float, step: str) -> None:
    print("@" + json.dumps({"progress": round(progress), "step": step}, ensure_ascii=False), flush=True)


def _read(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _write(path: Path, doc: dict[str, Any], indent: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".search.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=indent))
    tmp.replace(path)


def load_coins(symbols: list[str], end: pd.Timestamp) -> dict[str, Any]:
    out = {}
    for s in symbols:
        try:
            f = D.load(s, "5m")
        except FileNotFoundError:  # added to the lab since the last nightly download
            continue
        out[s] = Q.coin_data(f[(f.index >= R.START - pd.Timedelta(days=400)) & (f.index < end)],
                             funding=H.load_funding(s))
    if not out:
        raise RuntimeError("нет свечей: сначала нужен ночной прогон лаборатории")
    return out


def run_cell(cs: list[Q.Candidate], coins: dict[str, Any], train: dict[str, Any], st: dict[str, Any], now: str) -> None:
    """Try every variant of a cell on 2021-2023 and give the exam to the best ones."""
    cell = {}
    for c in cs:
        cell[c.id] = Q.train_stats(Q.trades_of(Q.compile_candidate(c), train), len(train))
    st["tried"] |= cell
    for c in Q.pick(cs, cell):
        # a find is dated when the exam was sat: later slices only refresh it
        st["rows"][c.id] = Q.exam(c, coins, cell[c.id], Q.neighbour_share(c, cell), now)
    st["cells"].append(cs[0].cell)


def refresh(st: dict[str, Any], coins: dict[str, Any]) -> None:
    """New candles: the finds are tested again and get the trades made since they were found."""
    for i, row in list(st["rows"].items()):
        s = row["search"]
        if s.get("ever_found"):
            new = Q.exam(Q.Candidate.from_dict(s), coins, s["train"], s["neighbours"], s["found_at"])
            new["search"]["ever_found"] = True
            st["rows"][i] = new


def judge_all(st: dict[str, Any], lab: dict[str, Any] | None) -> None:
    others = [r for r in (lab or {}).get("strategies", []) if not r["code"].startswith(Q.PREFIX)
              and r["verdict"] != "REJECT"]
    for row in st["rows"].values():
        Q.judge(row, len(st["rows"]), LAB_TRIALS)
        s = row["search"]
        s["ever_found"] = bool(s.get("ever_found")) or s["level"] in FOUND
        s["twin"] = Q.twin(row, others)


def view(row: dict[str, Any]) -> dict[str, Any]:
    s, o, val = row["search"], row["out_of_sample"], row["validation"]
    keys = ("trades", "win_rate", "profit_factor", "avg_r", "return_pct", "max_drawdown", "sharpe")
    return {"id": s["id"], "code": row["code"], "name": row["name"],
            "family": s["family"], "timeframe": s["timeframe"], "level": s["level"],
            "reasons": row["verdict_reasons"], "found_at": s["found_at"], "summary": row["summary"],
            "train": s["train"], "exam": {k: o.get(k) for k in keys}, "neighbours": s["neighbours"],
            "breadth": s["breadth"], "dsr": val["deflated"]["dsr"], "bar_sharpe": val["deflated"]["bar_sharpe_annual"],
            "wf_positive": val["walk_forward"]["positive_share"], "fresh": s["fresh"], "twin": s.get("twin"),
            "ever_found": s["ever_found"], "equity": row["equity"] if s["ever_found"] else [],
            "per_symbol": {k: v["out_of_sample"]["net_pnl"] for k, v in row["per_symbol"].items()
                           if v["out_of_sample"]["trades"]}}


def report(st: dict[str, Any], symbols: list[str], end: pd.Timestamp) -> dict[str, Any]:
    cells = Q.cells()
    done = set(st["cells"])
    order = {"passed": 0, "candidate": 1, "failed": 2}
    rows = sorted((view(r) for r in st["rows"].values()),
                  key=lambda r: (order[r["level"]], -(r["exam"]["sharpe"] or 0)))
    grid = []
    for key, cs in cells.items():
        tried = [st["tried"][c.id] for c in cs if c.id in st["tried"]]
        grid.append({"family": cs[0].family, "title": Q._space(cs[0].family)[0], "timeframe": cs[0].timeframe,
                     "variants": len(cs), "tried": key in done,
                     "profitable": sum(1 for x in tried if x["net_pnl"] > 0) if tried else None,
                     "qualified": sum(1 for x in tried if Q.qualifies(x)) if tried else None,
                     "exams": sum(1 for r in rows if r["family"] == cs[0].family and r["timeframe"] == cs[0].timeframe),
                     "found": sum(1 for r in rows if r["family"] == cs[0].family and r["timeframe"] == cs[0].timeframe
                                  and r["level"] in FOUND)})
    n = len(rows)
    return {"generated_at": datetime.now(UTC).isoformat(), "symbols": symbols, "train_from": R.START.isoformat(),
            "exam_from": R.OOS_START.isoformat(), "end": end.isoformat(), "total": sum(len(c) for c in cells.values()),
            "tried": len(st["tried"]), "qualified": sum(1 for x in st["tried"].values() if Q.qualifies(x)),
            "exams": n, "lab_trials": LAB_TRIALS, "min_dsr": V.MIN_DSR,
            "finished": len(done & set(cells)) == len(cells), "nights": st["nights"][-30:], "cells": grid, "rows": rows}


def merge(rows: list[dict[str, Any]], out: Path) -> None:
    """Finds into the main lab report; its date stays, so the automatic PASS step does not take it for a new run."""
    doc = _read(out / "results.json")
    if doc is None:
        return
    clean = []
    for r in rows:
        r = {**r, "search": {k: v for k, v in r["search"].items() if k != "daily"}}
        clean.append(r)
    codes = {r["code"] for r in clean}
    doc["strategies"] = [s for s in doc["strategies"] if s["code"] not in codes] + clean
    _write(out / "results.json", doc, indent=1)


def save(st: dict[str, Any], symbols: list[str], end: pd.Timestamp, out: Path) -> dict[str, Any]:
    judge_all(st, _read(out / "results.json"))
    _write(out / STATE, st)
    rep = report(st, symbols, end)
    _write(out / REPORT, rep)
    merge([r for r in st["rows"].values() if r["search"]["ever_found"]], out)
    return rep


def main(req: dict[str, Any]) -> dict[str, Any]:
    t0 = time.monotonic()
    budget = float(req.get("budget_s") or 900)
    out = Path(os.environ.get("LAB_RESULTS_DIR") or R.RESULTS_PATH.parent)
    end = pd.Timestamp.now(tz="UTC").floor("D")
    R.END = end
    now = datetime.now(UTC)
    st = _read(out / STATE) or {"tried": {}, "cells": [], "rows": {}, "nights": [], "refreshed": None}
    cells = Q.cells()
    todo = [k for k in cells if k not in st["cells"]]
    stale = st["refreshed"] != end.isoformat()
    if not todo and not stale:
        say(100, "всё проверено")
        return result(report(st, get_settings().lab_symbols, end), st)
    say(0, "загрузка свечей")
    coins = load_coins(get_settings().lab_symbols, end)
    if stale:
        say(3, "новые сделки прежних находок")
        refresh(st, coins)
        st["refreshed"] = end.isoformat()
    train = {s: Q.upto(d, R.OOS_START) for s, d in coins.items()}
    before = (len(st["tried"]), len(st["rows"]), _found(st))
    rep = None
    took = 0.0
    while todo and time.monotonic() - t0 + took <= budget:  # a cell is started only if one like the last still fits
        key = todo.pop(0)
        c0 = cells[key][0]
        say(100 * min(1.0, (time.monotonic() - t0) / budget),
            f"{Q._space(c0.family)[0]} {c0.timeframe}: {len(cells[key])} вариантов")
        t1 = time.monotonic()
        run_cell(cells[key], coins, train, st, now.isoformat())
        took = time.monotonic() - t1
        rep = save(st, list(coins), end, out)  # an interrupted slice loses one cell at most
    if rep is None:
        rep = save(st, list(coins), end, out)
    day = now.date().isoformat()
    if not st["nights"] or st["nights"][-1]["day"] != day:
        st["nights"].append({"day": day, "tried": 0, "exams": 0, "found": 0})
    last = st["nights"][-1]
    last["tried"] += len(st["tried"]) - before[0]
    last["exams"] += len(st["rows"]) - before[1]
    last["found"] += max(0, _found(st) - before[2])
    return result(save(st, list(coins), end, out), st)


def _found(st: dict[str, Any]) -> int:
    return sum(1 for r in st["rows"].values() if r["search"].get("level") in FOUND)


def result(rep: dict[str, Any], st: dict[str, Any]) -> dict[str, Any]:
    """The last line of a slice: what the service stores (swarm_core.lab.search.remember) and shows."""
    keys = ("family", "timeframe", "params", "found_at")
    finds = [{k: r["search"][k] for k in keys} for r in st["rows"].values() if r["search"]["ever_found"]]
    return {"progress": 100, "step": "готово", "finished": rep["finished"], "tried": rep["tried"], "finds": finds}


if __name__ == "__main__":
    print("@" + json.dumps(main(json.loads(sys.stdin.read() or "{}")), ensure_ascii=False), flush=True)
