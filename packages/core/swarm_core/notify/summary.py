"""Collect the morning summary from the database: trades closed, equity, open positions, what went wrong."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from swarm_core.db.models import (
    AuditLogRow,
    BalanceSnapshotRow,
    DecisionRow,
    DecisionStepRow,
    OrderRow,
    PositionRow,
    RiskEventRow,
)
from swarm_core.notify import messages as M


def trade_r(net: Decimal, avg_entry: Decimal, qty: Decimal, stop: Decimal | None,
            decision_r: Decimal | None) -> Decimal | None:
    if decision_r is not None:
        return decision_r
    if stop is None or qty == 0:
        return None
    risk = abs(avg_entry - stop) * qty
    return (net / risk).quantize(Decimal("0.01")) if risk else None


async def position_context(s: Any, p: PositionRow) -> tuple[str, Decimal | None, Decimal | None]:
    """(strategy, initial stop, decision R) for a position, from the decision and order that opened it."""
    d = await s.get(DecisionRow, p.decision_id) if p.decision_id else None
    stop = None
    if d is not None and d.client_order_id:
        o = await s.scalar(select(OrderRow).where(OrderRow.client_order_id == d.client_order_id))
        stop = o.stop_loss if o is not None else None
    return (M.strategy_name(d.strategy_code if d else None, p.source), stop or p.stop_loss,
            d.r_multiple if d is not None else None)


def normalize_reason(r: str) -> str:
    return re.sub(r"\d+(?:[.,]\d+)?", "N", r or "?").strip()


async def gather(Session: Any, account_id: UUID | None, since: datetime, until: datetime,
                 alerts: list[str], kill: dict[str, Any]) -> M.SummaryInput:
    async with Session() as s:
        trades: list[M.Trade] = []
        opens: list[dict[str, Any]] = []
        eq0 = eq1 = None
        entries = 0
        if account_id is not None:
            rows = (await s.scalars(select(PositionRow).where(
                PositionRow.account_id == account_id, PositionRow.closed_at >= since,
                PositionRow.closed_at < until))).all()
            for p in rows:
                strat, stop, dr = await position_context(s, p)
                net = (p.realized_pnl or Decimal(0)) - (p.fees or Decimal(0))
                trades.append(M.Trade(p.symbol, p.side, strat, net, trade_r(net, p.avg_entry, p.qty, stop, dr),
                                      p.close_reason, p.closed_at))
            entries = await s.scalar(select(func.count()).select_from(PositionRow).where(
                PositionRow.account_id == account_id, PositionRow.opened_at >= since,
                PositionRow.opened_at < until)) or 0
            for p in (await s.scalars(select(PositionRow).where(
                    PositionRow.account_id == account_id, PositionRow.closed_at.is_(None)))).all():
                strat, _, _ = await position_context(s, p)
                opens.append({"symbol": p.symbol, "side": p.side, "strategy": strat, "entry": float(p.avg_entry),
                              "opened_at": p.opened_at.isoformat()})
            first = await s.scalar(select(BalanceSnapshotRow).where(
                BalanceSnapshotRow.account_id == account_id, BalanceSnapshotRow.ts >= since)
                .order_by(BalanceSnapshotRow.ts).limit(1))
            last = await s.scalar(select(BalanceSnapshotRow).where(
                BalanceSnapshotRow.account_id == account_id, BalanceSnapshotRow.ts < until)
                .order_by(BalanceSnapshotRow.ts.desc()).limit(1))
            if first is not None and last is not None and first.ts < last.ts:
                eq0, eq1 = first.equity, last.equity

        events = (await s.scalars(select(RiskEventRow).where(
            RiskEventRow.ts >= since, RiskEventRow.ts < until))).all()
        rejects = Counter(normalize_reason(str(e.details.get("reason", ""))) for e in events if e.kind == "reject")
        halts = [str(e.details.get("reason", "")) for e in events
                 if e.kind == "kill_switch" and e.details.get("actor") != "user"]
        prot = sum(1 for e in events if e.kind == "protection_failed")

        pauses = [f"{M.strategy_name(a.target)} — {(a.after or {}).get('reason', '')}".rstrip(" —")
                  for a in (await s.scalars(select(AuditLogRow).where(
                      AuditLogRow.action == "lab_strategy_pause", AuditLogRow.ts >= since,
                      AuditLogRow.ts < until))).all()]
        errs = Counter(dict((await s.execute(select(DecisionStepRow.agent_code, func.count()).where(
            DecisionStepRow.error.is_not(None), DecisionStepRow.created_at >= since,
            DecisionStepRow.created_at < until).group_by(DecisionStepRow.agent_code))).all()))

    return M.SummaryInput(since=since, until=until, trades=trades, equity_start=eq0, equity_end=eq1,
                          open_positions=opens, entries=entries, rejects=rejects, agent_errors=errs,
                          pauses=pauses, halts=halts, alerts=alerts, protection_failed=prot,
                          kill_on=bool(kill.get("on")), kill_reason=str(kill.get("reason") or ""))
