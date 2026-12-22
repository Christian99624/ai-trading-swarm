"""REST for looking back at trades: candle-by-candle replay with reasons, and the owner's notes and tags."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from swarm_core.analytics import notes
from swarm_core.analytics import replay as R
from swarm_core.db.models import (
    AgentMessageRow,
    AuditLogRow,
    CandleRow,
    DecisionRow,
    DecisionStepRow,
    FillRow,
    OrderRow,
    PositionRow,
)
from swarm_core.domain.models import TIMEFRAMES
from swarm_core.notify.messages import price as fmt
from swarm_core.notify.summary import position_context, trade_r

from services.gateway.deps import Session, _d, api, cfg

router = APIRouter(prefix=f"{api}/trades")
MIN_COVERAGE = 0.9  # share of a trade's bars that must be in the database


class NoteIn(BaseModel):
    note: str = Field("", max_length=notes.MAX_NOTE)
    tags: list[str] = Field(default_factory=list, max_length=50)


@router.get("/notes")
async def trade_notes() -> dict[str, Any]:
    async with Session() as s:
        return {"notes": await notes.all_notes(s), "presets": notes.PRESETS}


@router.put("/{position_id}/note")
async def put_note(position_id: UUID, body: NoteIn) -> dict[str, Any]:
    try:
        tags = notes.clean_tags(body.tags)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    async with Session() as s:
        if await s.get(PositionRow, position_id) is None:
            raise HTTPException(404, "нет такой сделки")
        value = await notes.save(s, position_id, body.note, tags)
        await s.commit()
    return value or {"note": "", "tags": [], "updated_at": None}


def _inside(p: PositionRow, tf: str, end: datetime) -> list[Any]:
    """Candles of the trade's coin that lie wholly between the entry and `end`."""
    return [CandleRow.venue == p.venue, CandleRow.symbol == p.symbol, CandleRow.timeframe == tf,
            CandleRow.ts >= p.opened_at, CandleRow.ts <= end - timedelta(seconds=TIMEFRAMES[tf])]


async def _range(s: Any, p: PositionRow, end: datetime, tfs: list[str]) -> tuple[bool, Decimal | None, Decimal | None]:
    """(known, high, low) while the trade was open, from the finest timeframe without holes."""
    for tf in tfs:
        step = TIMEFRAMES[tf]
        first = -(-p.opened_at.timestamp() // step)
        expected = max(0, int(end.timestamp() // step - first))
        if tf != tfs[0] and expected < 10:
            break  # on coarse bars the entry and exit bars, left out here, would be most of the trade
        n, hi, lo = (await s.execute(select(func.count(), func.max(CandleRow.high), func.min(CandleRow.low))
                                     .where(*_inside(p, tf, end)))).one()
        if n >= expected * MIN_COVERAGE:
            return True, hi, lo
    return False, None, None


async def _candles(s: Any, p: PositionRow, end: datetime, tf: str,
                   signal: datetime | None) -> tuple[list[CandleRow], bool]:
    """Bars from before the entry to after the exit, and whether the trade itself is covered."""
    step = TIMEFRAMES[tf]
    inside = R.bars_in(tf, p.opened_at, end)
    start = p.opened_at - timedelta(seconds=step * R.context_bars(tf, p.opened_at, end, signal))
    rows = list((await s.scalars(select(CandleRow).where(
        CandleRow.venue == p.venue, CandleRow.symbol == p.symbol, CandleRow.timeframe == tf,
        CandleRow.ts >= start, CandleRow.ts <= end + timedelta(seconds=step * R.AFTER_BARS))
        .order_by(CandleRow.ts))).all())
    since = p.opened_at.timestamp() // step * step
    got = sum(1 for r in rows if since <= r.ts.timestamp() <= end.timestamp())
    # an open trade's newest bar may not be stored yet
    return rows, got >= (inside - (p.closed_at is None)) * MIN_COVERAGE and got > 0


@router.get("/{position_id}/replay")
async def trade_replay(position_id: UUID, tf: str | None = None) -> dict[str, Any]:
    async with Session() as s:
        p = await s.get(PositionRow, position_id)
        if p is None:
            raise HTTPException(404, "нет такой сделки")
        end = p.closed_at or datetime.now(UTC)
        tfs = R.timeframes_for(p.opened_at, end, cfg.timeframes)
        if tf is not None and tf not in tfs:
            raise HTTPException(400, "для этой сделки такой таймфрейм не подходит")
        d = await s.get(DecisionRow, p.decision_id) if p.decision_id else None
        chosen, bars, covered = tf or tfs[-1], [], False
        for t in [tf] if tf else R.auto_order(p.opened_at, end, tfs):
            rows, ok = await _candles(s, p, end, t, d.ts if d is not None else None)
            if ok or len(rows) > len(bars):
                chosen, bars, covered = t, rows, ok
            if ok:
                break

        strategy, first_stop, dr = await position_context(s, p)
        order = await s.scalar(select(OrderRow).where(OrderRow.client_order_id == d.client_order_id)) \
            if d is not None and d.client_order_id else None
        steps = (await s.scalars(select(DecisionStepRow).where(DecisionStepRow.decision_id == d.id)
                                 .order_by(DecisionStepRow.step_order))).all() if d is not None else []
        said = (await s.scalars(select(AgentMessageRow).where(
            AgentMessageRow.decision_id == d.id, AgentMessageRow.from_agent == "exit")
            .order_by(AgentMessageRow.ts))).all() if d is not None else []
        moves = (await s.scalars(select(AuditLogRow).where(
            AuditLogRow.action == "position_protect", AuditLogRow.target == str(p.id))
            .order_by(AuditLogRow.ts))).all()
        fills = (await s.execute(select(FillRow, OrderRow).join(OrderRow, FillRow.order_id == OrderRow.id).where(
            OrderRow.account_id == p.account_id, OrderRow.venue == p.venue, OrderRow.symbol == p.symbol,
            FillRow.ts > p.opened_at, FillRow.ts < end).order_by(FillRow.ts))).all()
        known, hi, lo = await _range(s, p, end, tfs)

    levels = R.level_events([(m.ts, m.actor, m.before, m.after) for m in moves],
                            [(m.ts, m.content.get("stop_loss"), m.content.get("rationale") or "")
                             for m in said if m.kind == "move_stop"])
    if order is not None:
        first_target = order.take_profit
    else:  # a manual trade: its first levels are what the first move replaced
        first_stop = R.first_level(p.stop_loss, "stop_loss", [m.before for m in moves])
        first_target = R.first_level(p.take_profit, "take_profit", [m.before for m in moves])

    entry_price = order.avg_price if order is not None and order.avg_price is not None else p.avg_entry
    events = [R.Event(p.opened_at, "entry", f"Вход {'LONG' if R.is_long(p.side) else 'SHORT'} по {fmt(entry_price)}",
                      strategy if d is not None else "открыта вручную", entry_price)]
    if d is not None and d.ts <= p.opened_at:
        events.append(R.Event(d.ts, "signal", "Сигнал роя", d.summary or ""))
    events += levels + R.fill_events([(f.ts, o.side, f.price, f.qty) for f, o in fills], p.side)
    exit_info = None
    if p.closed_at is not None:
        words = next((m.content.get("rationale") for m in reversed(said) if m.kind == "close"), None)
        name, why = R.exit_reason(p.side, p.close_reason, p.avg_entry, p.exit_price, p.stop_loss, first_stop,
                                  p.take_profit, words)
        exit_info = {"name": name, "text": why}
        events.append(R.Event(p.closed_at, "exit", f"Выход по {fmt(p.exit_price)} · {name}", why, p.exit_price))
    events.sort(key=lambda e: e.ts)  # stable: a signal and its entry in the same instant keep their order

    net = p.realized_pnl - p.fees
    r = trade_r(net, p.avg_entry, p.qty, first_stop, dr) if p.closed_at is not None else None
    return {
        "trade": {
            "id": str(p.id), "venue": p.venue, "symbol": p.symbol, "side": "buy" if R.is_long(p.side) else "sell",
            "qty": _d(p.qty), "avg_entry": _d(p.avg_entry), "exit_price": _d(p.exit_price),
            "opened_at": p.opened_at.isoformat(), "closed_at": p.closed_at.isoformat() if p.closed_at else None,
            "strategy": strategy if d is not None else None, "decision_id": str(d.id) if d is not None else None,
            "net_pnl": _d(net) if p.closed_at else None, "fees": _d(p.fees), "r": _d(r),
            "first_stop": _d(first_stop), "first_target": _d(first_target),
            "stop_loss": _d(p.stop_loss), "take_profit": _d(p.take_profit),
        },
        "tf": chosen, "tfs": tfs, "bar_s": TIMEFRAMES[chosen], "covered": covered,
        "candles": [{"time": int(c.ts.timestamp()), "open": float(c.open), "high": float(c.high), "low": float(c.low),
                     "close": float(c.close), "volume": float(c.volume)} for c in bars],
        "events": [{"ts": e.ts.isoformat(), "kind": e.kind, "title": e.title, "text": e.text, "price": _d(e.price)}
                   for e in events],
        "entry": {
            "summary": d.summary if d is not None else None,
            **R.entry_reasons([{"agent": st.agent_code, "stance": st.stance, "confidence": float(st.confidence),
                                "rationale": st.rationale, "levels": bool((st.output or {}).get("levels"))}
                               for st in steps], p.side),
        },
        "exit": exit_info,
        "excursion": R.excursion(p.side, p.avg_entry, p.exit_price, p.qty, first_stop, hi, lo) if known else None,
    }
