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
from swarm_core.lab.runner import RESULTS_PATH

from services.gateway.deps import Session, api

router = APIRouter(prefix=f"{api}/lab")
_cache: dict[str, Any] = {}


def _results() -> dict[str, Any]:
    p = Path(RESULTS_PATH)
    if not p.exists():
        raise HTTPException(404, "нет результатов: запустите `uv run python -m swarm_core.lab backtest`")
    mtime = p.stat().st_mtime
    if _cache.get("mtime") != mtime:
        _cache.update(mtime=mtime, doc=json.loads(p.read_text()))
    return _cache["doc"]


@router.get("/results")
async def results() -> dict[str, Any]:
    """Every strategy with in-sample / out-of-sample metrics, verdict, equity curve and the portfolios."""
    cfg = get_settings()
    return _results() | {"live": {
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
