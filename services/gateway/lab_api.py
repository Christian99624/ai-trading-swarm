"""REST for the Strategy Lab: backtest results (written by `python -m swarm_core.lab backtest`) and the paper
trades of the lab strategies that run live."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from swarm_core.config.settings import get_settings
from swarm_core.db.models import DecisionRow, PositionRow
from swarm_core.lab.runner import TEST_TFS, results_path

from services.gateway.deps import Session, api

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
    return _results(tf) | {"live": {
        "strategies": cfg.lab_strategies, "symbols": cfg.lab_symbols, "mode": cfg.lab_mode,
        "per_strategy": {c: cfg.lab_symbols_for(c) for c in cfg.lab_strategies}}}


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
