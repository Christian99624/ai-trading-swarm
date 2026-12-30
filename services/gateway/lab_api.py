"""REST for the Strategy Lab: backtest results (written by `python -m swarm_core.lab backtest`) and the paper
trades of the lab strategies that run live."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from swarm_core.bus import streams as S
from swarm_core.config.settings import get_settings
from swarm_core.db.models import AuditLogRow, DecisionRow, PositionRow
from swarm_core.lab import live_set
from swarm_core.lab import run_state as lab_run
from swarm_core.lab import search as lab_search
from swarm_core.lab.runner import TEST_TFS, results_path
from swarm_core.lab.strategies import REGISTRY

from services.gateway import builder_api
from services.gateway.deps import Session, api, bus

router = APIRouter(prefix=f"{api}/lab")
_cache: dict[str, Any] = {}


def _results(tf: str | None = None) -> dict[str, Any]:
    if tf and tf not in TEST_TFS:
        raise HTTPException(400, f"таймфрейм теста: один из {', '.join(TEST_TFS)}")
    p = Path(results_path(tf))
    if not p.exists():
        cmd = "uv run python -m swarm_core.lab backtest" + (f" --tf {tf}" if tf else "")
        raise HTTPException(404, f"нет результатов: запустите `{cmd}`")
    mtime = p.stat().st_mtime
    key = tf or "native"
    if _cache.get(key, (None,))[0] != mtime:
        _cache[key] = (mtime, json.loads(p.read_text()))
    return _cache[key][1]


@router.get("/timeframes")
def timeframes() -> list[dict[str, Any]]:
    """Which timeframe tests exist and when they were computed."""
    out = []
    for tf in TEST_TFS:
        p = Path(results_path(tf))
        out.append({"tf": tf, "ready": p.exists(),
                    "generated_at": _results(tf)["generated_at"] if p.exists() else None})
    return out


@router.get("/matrix")
def matrix() -> dict[str, Any]:
    """Out-of-sample profit factor, Sharpe and verdict of every strategy on every tested timeframe."""
    rows: dict[str, dict[str, Any]] = {}
    for tf in TEST_TFS:
        if not Path(results_path(tf)).exists():
            continue
        for s in _results(tf)["strategies"]:
            o = s["out_of_sample"]
            r = rows.setdefault(s["code"], {"code": s["code"], "name": s["name"],
                                            "native": s.get("native_timeframe"), "cells": {}})
            r["cells"][tf] = {"pf": o["profit_factor"], "sharpe": o["sharpe"], "trades": o["trades"],
                              "return_pct": o["return_pct"], "max_drawdown": o["max_drawdown"],
                              "verdict": s["verdict"]}
    return {"timeframes": list(TEST_TFS), "rows": list(rows.values())}


@router.get("/results")
async def results(tf: str | None = None) -> dict[str, Any]:
    """Every strategy with in-sample / out-of-sample metrics, verdict, equity curve and the portfolios.
    `tf`: the timeframe test (every strategy re-run on that timeframe) instead of native timeframes."""
    cfg = get_settings()
    doc = _results(tf)
    async with Session() as s:
        live = await live_set.entries(s, cfg)
        auto = await live_set.auto_enabled(s)
        gone = await builder_api.deleted_codes(s) - set(live)
    if gone:  # deleted builder strategies that no longer trade
        doc = doc | {"strategies": [x for x in doc["strategies"] if x["code"] not in gone]}
    codes = [x["code"] for x in doc["strategies"]]
    return doc | {"live": {
        "strategies": list(live), "symbols": cfg.lab_symbols, "mode": cfg.lab_mode, "auto_add": auto,
        "per_strategy": {c: e["symbols"] for c, e in live.items()}, "entries": live,
        "blocked": {c: why for c in codes
                    if (why := live_set.add_blocker(REGISTRY[c], tf) if c in REGISTRY
                        else "стратегия удалена из кода")},
        "suggested": {x["code"]: live_set.lab_symbols(x, cfg.lab_symbols) for x in doc["strategies"]}}}


# ---- live set: which lab strategies trade -----------------------------------------------


class LiveAdd(BaseModel):
    code: str
    timeframe: str | None = None  # the "Тест <tf>" it was chosen on; None: the strategy's own timeframe
    symbols: list[str] | None = None


class LivePatch(BaseModel):
    symbols: list[str]


class LiveRisk(BaseModel):
    full: bool


class LabSettings(BaseModel):
    auto_add: bool


def result_of(code: str, tf: str | None) -> dict[str, Any] | None:
    """Lab report of a strategy on a timeframe; its own timeframe is in the main report."""
    if code in REGISTRY and tf == REGISTRY[code].timeframe:
        tf = None
    if tf is not None and (tf not in TEST_TFS or not Path(results_path(tf)).exists()):
        return None
    return next((x for x in _results(tf)["strategies"] if x["code"] == code), None)


async def _announce(action: str, code: str, e: dict[str, Any] | None = None) -> None:
    await bus.publish(S.AGENT_ACTIONS, {"action": action, "auto": False, "code": code} | (e or {}), kind="lab_set")


@router.get("/live")
async def live_list() -> dict[str, Any]:
    async with Session() as s:
        return {"auto_add": await live_set.auto_enabled(s),
                "strategies": list((await live_set.entries(s, get_settings())).values())}


@router.post("/live", status_code=201)
async def live_add(body: LiveAdd) -> dict[str, Any]:
    """Put a lab strategy into trading, whatever its verdict (a REJECT one too: the dashboard warns, the user decides);
    the agents pick it up at their next decision. A strategy without a stop trades as its `_stop` variant."""
    code = live_set.stop_twin(body.code)
    res = result_of(code, body.timeframe)
    if res is None:
        raise HTTPException(404, "стратегии нет в отчёте лаборатории")
    try:
        async with Session() as s:
            share = None
            if code.startswith(lab_search.PREFIX):  # a find of the night search starts on trial, on Hyperliquid too
                await lab_search.sync(s)
                share = lab_search.TRIAL_RISK
            e = await live_set.add(s, get_settings(), code, res, timeframe=body.timeframe, actor="user",
                                   symbols=body.symbols, risk_mult=share, hl_risk_mult=share)
            await s.commit()
    except live_set.LiveSetError as err:
        raise HTTPException(409, str(err)) from None
    await _announce("added", code, e)
    return e | ({"instead_of": body.code} if code != body.code else {})


@router.patch("/live/{code}")
async def live_patch(code: str, body: LivePatch) -> dict[str, Any]:
    try:
        async with Session() as s:
            await live_set.update_live(s, get_settings(), code, actor="user", symbols=body.symbols)
            await s.commit()
    except live_set.LiveSetError as err:
        raise HTTPException(409, str(err)) from None
    await _announce("symbols", code, {"symbols": body.symbols})
    return {"code": code, "symbols": body.symbols}


@router.put("/live/{code}/risk")
async def live_risk(code: str, body: LiveRisk) -> dict[str, Any]:
    """The strategy's full risk now, or the automatic share: trial and test quality (lab/quality.py)."""
    try:
        async with Session() as s:
            await live_set.set_full_risk(s, get_settings(), code, body.full, actor="user")
            await s.commit()
    except live_set.LiveSetError as err:
        raise HTTPException(409, str(err)) from None
    await _announce("risk", code, {"full": body.full})
    return {"code": code, "full": body.full}


@router.delete("/live/{code}")
async def live_remove(code: str) -> dict[str, Any]:
    """Take a strategy out of trading. An open position keeps its stop, target and exit rules."""
    try:
        async with Session() as s:
            await live_set.update_live(s, get_settings(), code, actor="user", remove=True)
            await s.commit()
    except live_set.LiveSetError as err:
        raise HTTPException(404, str(err)) from None
    await _announce("removed", code)
    return {"code": code, "removed": True}


@router.put("/settings")
async def lab_settings(body: LabSettings) -> dict[str, Any]:
    async with Session() as s:
        before = await live_set.auto_enabled(s)
        await live_set.set_state(s, live_set.AUTO_KEY, {"enabled": body.auto_add})
        s.add(AuditLogRow(actor="user", action="lab_settings", target="auto_add", before={"auto_add": before},
                          after={"auto_add": body.auto_add}))
        await s.commit()
    return {"auto_add": body.auto_add}


@router.get("/paper")
async def paper() -> list[dict[str, Any]]:
    """Closed paper trades opened by lab strategies, newest first."""
    async with Session() as s:
        rows = (await s.execute(
            select(PositionRow, DecisionRow.strategy_code)
            .join(DecisionRow, DecisionRow.id == PositionRow.decision_id)
            .where(DecisionRow.strategy_code.like("lab:%"))
            .order_by(PositionRow.opened_at.desc()).limit(500))).all()
    return [{"strategy": code, "symbol": p.symbol, "side": p.side, "opened_at": p.opened_at.isoformat(),
             "closed_at": p.closed_at.isoformat() if p.closed_at else None,
             "net_pnl": float(p.realized_pnl - p.fees), "fees": float(p.fees),
             "close_reason": p.close_reason} for p, code in rows]


# ---- lab runs: the `lab` service does the work, the gateway only asks for it ------------------------------


@router.get("/run")
async def run_status() -> dict[str, Any]:
    st = await bus.get_json(lab_run.STATUS) or {"state": "never"}
    alive = bool(await bus.r.exists(lab_run.ALIVE))
    return st | {"available": alive, "requested": bool(await bus.r.exists(lab_run.REQUEST))}


@router.post("/run", status_code=202)
async def run_start() -> dict[str, Any]:
    """Ask for a full lab run: fresh Bybit candles, every strategy, every timeframe test."""
    if not await bus.r.exists(lab_run.ALIVE):
        raise HTTPException(503, "сервис лаборатории не запущен")
    st = await bus.get_json(lab_run.STATUS) or {}
    if st.get("state") == "running" or not await bus.r.set(lab_run.REQUEST, "user", nx=True, ex=600):
        raise HTTPException(409, "прогон уже идёт")
    async with Session() as s:
        s.add(AuditLogRow(actor="user", action="lab_run", target="lab", before={}, after={}))
        await s.commit()
    return {"requested": True}


# ---- night search and the data collected for future strategies --------------------------------------------


def _report(name: str) -> dict[str, Any] | None:
    p = Path(results_path(None)).parent / name
    return json.loads(p.read_text()) if p.exists() else None


@router.get("/search")
async def search() -> dict[str, Any]:
    """The night search (services/lab/search_job.py): what was tried, what held, and whether it runs now."""
    st = await bus.get_json(lab_run.SEARCH_STATUS) or {"state": "never"}
    async with Session() as s:
        live = [c for c in await live_set.entries(s, get_settings()) if c.startswith(lab_search.PREFIX)]
    return {"run": {k: st.get(k) for k in ("state", "progress", "step", "error", "finished_at")} | {
                "available": bool(await bus.r.exists(lab_run.ALIVE)),
                "requested": bool(await bus.r.exists(lab_run.SEARCH_REQUEST))},
            "report": _report("search.json"), "live": live, "trial_risk": lab_search.TRIAL_RISK}


@router.post("/search/run", status_code=202)
async def search_run() -> dict[str, Any]:
    if not await bus.r.exists(lab_run.ALIVE):
        raise HTTPException(503, "сервис лаборатории не запущен")
    st = await bus.get_json(lab_run.SEARCH_STATUS) or {}
    # the lab does one job at a time: during the nightly run the request waits for its end
    if st.get("state") == "running" or not await bus.r.set(lab_run.SEARCH_REQUEST, "user", nx=True, ex=43_200):
        raise HTTPException(409, "поиск уже идёт")
    return {"requested": True}


@router.get("/market-history")
async def market_history() -> dict[str, Any]:
    """Funding and liquidations collected so far (services/lab/history_job.py)."""
    st = await bus.get_json(lab_run.HISTORY_STATUS) or {"state": "never"}
    return {"run": {k: st.get(k) for k in ("state", "error", "finished_at")}, "report": _report("market-history.json")}
