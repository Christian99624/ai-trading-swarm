"""REST for «Счета»: every main-account trade next to its copies on the prop and on Hyperliquid."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import desc, or_, select
from swarm_core.accounts.copies import copy_of
from swarm_core.bus import streams as S
from swarm_core.db.models import DecisionRow, PositionRow

from services.gateway.deps import Session, _d, api, bus, default_account

router = APIRouter(prefix=f"{api}/accounts")


async def _book(prefix: str) -> dict[str, Any] | None:
    """What a copying account did, from its service's Redis keys. None: the account is not connected."""
    if not (await bus.get_json(f"{prefix}:status") or {}).get("enabled"):
        return None

    async def rows(key: str) -> list[dict[str, Any]]:
        return [S.loads(v) for v in await bus.r.lrange(f"{prefix}:{key}", 0, 499)]

    since = await bus.r.get(f"{prefix}:since")
    return {"opened": [S.loads(v) for v in (await bus.r.hgetall(f"{prefix}:open_trades")).values()],
            "closed": await rows("closed"), "skips": await rows("skips"), "actions": await rows("actions"),
            "since": datetime.fromisoformat(since.decode()) if since else None}


@router.get("/copies")
async def copies(hours: int = Query(24, ge=1, le=24 * 30), limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
    """Open main trades and those closed in the last ``hours``, newest first, each with `hyro` and `hl`:
    the copy there, or the reason there is none (null: account not connected)."""
    acc, now = await default_account(), datetime.now(UTC)
    async with Session() as s:
        rows = (await s.execute(
            select(PositionRow, DecisionRow.strategy_code)
            .outerjoin(DecisionRow, DecisionRow.id == PositionRow.decision_id)
            .where(PositionRow.account_id == acc,
                   or_(PositionRow.closed_at.is_(None), PositionRow.closed_at >= now - timedelta(hours=hours)))
            .order_by(PositionRow.closed_at.is_not(None), desc(PositionRow.opened_at)).limit(limit))).all()
    books = {"hyro": await _book("hyro"), "hl": await _book("hl")}
    return {"trades": [
        {"id": str(p.id), "symbol": p.symbol, "venue": p.venue, "side": p.side, "strategy": strategy or p.source,
         "opened_at": p.opened_at.isoformat(), "closed_at": p.closed_at.isoformat() if p.closed_at else None,
         "net_pnl": _d(p.realized_pnl - p.fees) if p.closed_at else None}
        | {k: copy_of(str(p.id), p.symbol, p.opened_at, now, **b) if b else None for k, b in books.items()}
        for p, strategy in rows]}
