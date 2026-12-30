"""REST for «Если не трогать»: trades the person closed by hand next to how they would have ended on their own."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pandas as pd
import structlog
from fastapi import APIRouter, Query
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from swarm_core.adapters.binance.client import BinanceFutures
from swarm_core.adapters.bybit.client import BybitLinear
from swarm_core.analytics import whatif as W
from swarm_core.db.models import AuditLogRow, CandleRow, DecisionRow, FillRow, OrderRow, PositionRow, SystemState
from swarm_core.domain.models import TIMEFRAMES, Instrument
from swarm_core.indicators.ta import Bar
from swarm_core.lab import live, live_set
from swarm_core.lab.data import resample
from swarm_core.lab.strategies import REGISTRY
from swarm_core.risk.manual_pause import PAUSE

from services.gateway.deps import Session, api, bus, cfg, default_account

log = structlog.get_logger("gateway")
router = APIRouter(prefix=f"{api}/analytics")
ADAPTERS: dict[str, type[BinanceFutures] | type[BybitLinear]] = {"binance": BinanceFutures, "bybit": BybitLinear}
KEY = "whatif:1:"  # raise the number when the rules of the comparison change: finished rows are stored for good
FRESH_S = 300  # a trade that would still be open is worked out again after this long
DAYS_5M = 20
OWN_EXITS = {"stop_loss": "stop", "take_profit": "target", "agent_exit": "rule"}  # the rest ended without the person
_running: dict[UUID, tuple[float, dict[str, Any]]] = {}
_lock = asyncio.Lock()  # one calculation at a time, whoever asks


async def _candles(s: Any, venue: str, symbol: str, tf: str, start: datetime, end: datetime) -> list[CandleRow]:
    return list((await s.scalars(select(CandleRow).where(
        CandleRow.venue == venue, CandleRow.symbol == symbol, CandleRow.timeframe == tf,
        CandleRow.ts >= start, CandleRow.ts <= end - timedelta(seconds=TIMEFRAMES[tf])).order_by(CandleRow.ts))).all())


def _plain(rows: list[CandleRow], tf: str) -> list[W.Candle]:
    out = []
    for r in rows:
        t = int(r.ts.timestamp())
        out.append(W.Candle(t, t + TIMEFRAMES[tf], float(r.open), float(r.high), float(r.low), float(r.close)))
    return out


def _bars(rows: list[Any]) -> list[Bar]:
    return [Bar(ts=int(r.ts.timestamp()), open=float(r.open), high=float(r.high), low=float(r.low),
                close=float(r.close), volume=float(r.volume),
                buy_volume=float(r.buy_volume) if r.buy_volume is not None else None) for r in rows]


async def _history(venue: str, symbol: str, tf: str, start: datetime) -> Any:
    """Candles from the venue: the database keeps too short a history for the strategies' indicators."""
    adapter = ADAPTERS[venue]()
    try:
        df = live.bars_to_frame(_bars(await adapter.candles(symbol, tf, start)))
    finally:
        await adapter.http.aclose()
    return live.fill_gaps(df, pd.Timedelta(seconds=TIMEFRAMES[tf]))[0]


async def _instrument(venue: str, symbol: str) -> Instrument | None:
    raw = await bus.get_json(f"md:instrument:{venue}:{symbol}")
    return Instrument.model_validate(raw) if raw else None


async def _lab_rule(code: str, tf: str | None, p: PositionRow, case: W.Case) -> W.Rule | None:
    if code not in REGISTRY:
        raise LookupError(f"стратегии {code} больше нет")
    strat = REGISTRY[code]()
    strat.timeframe = tf or strat.timeframe
    base_tf = live_set.base_tf(strat.timeframe)
    days = DAYS_5M if base_tf == "5m" else live_set.history_days(REGISTRY[code], strat.timeframe, cfg.lab_history_days)
    base = await _history(p.venue, p.symbol, base_tf, case.touched_at - timedelta(days=days))
    frames = {}
    if live_set.daily_frames(REGISTRY[code], strat.timeframe):
        h1 = await _history(p.venue, p.symbol, "1h", case.touched_at - timedelta(days=live_set.TREND_DAYS))
        frames["1d"] = resample(h1, "1d")
    return W.lab_rule(strat, base, base_tf, case, frames)


async def _compute(p: PositionRow, d: DecisionRow, order: OrderRow, case: W.Case, lab_tf: str | None,
                   now: datetime) -> dict[str, Any]:
    async with Session() as s:
        warm = case.touched_at - timedelta(seconds=300 * W.CONTEXT_BARS)
        m1 = await _candles(s, p.venue, p.symbol, "1m", case.touched_at - timedelta(hours=1),
                            min(now, case.touched_at + W.FINE))
        m5 = await _candles(s, p.venue, p.symbol, "5m", min(p.opened_at, warm), now)
        h1 = await _candles(s, p.venue, p.symbol, "1h", case.touched_at - timedelta(hours=W.CONTEXT_BARS), now)
    candles = W.join(_plain(m1, "1m"), _plain(m5, "5m"), case.touched_at)
    inst = await _instrument(p.venue, p.symbol)
    fee = float(inst.fee_taker) if inst else 0.00055
    code = d.strategy_code or ""

    rest = OWN_EXITS.get((p.close_reason or "").rstrip("?"))
    if p.closed_at is not None and rest and not case.moved:  # only a part was cut: the rest shows the real end
        end = W.End("done", rest, "остаток закрылся сам", W.num(p.exit_price), p.closed_at, own=True)
    else:
        try:
            if code.startswith(live_set.PREFIX):
                rule = await _lab_rule(code.removeprefix(live_set.PREFIX), lab_tf, p, case)
            else:
                rule = W.exit_agent_rule(case, code, inst, _bars(m5), _bars(h1))
            end = await asyncio.to_thread(W.simulate, case, candles, rule)
        except Exception as e:  # one trade without data must not hide the others
            log.warning("whatif_failed", position=str(p.id), error=str(e))
            end = W.End("no_data")
    if end.at is not None and not end.own and not W.covered(candles, case.touched_at, end.at):
        end = W.End("no_data")

    net = float(p.realized_pnl - p.fees)
    if p.closed_at is None and end.price is not None:  # what is left of it, as if sold at the last price
        left, sign = float(p.qty), 1 if case.long else -1
        net += (end.price - float(p.avg_entry)) * sign * left - fee * end.price * left
    shown = max(end.at or p.closed_at or now, p.closed_at or case.touched_at)
    return W.compare(case, end, net, fee) | {
        "id": str(p.id), "venue": p.venue, "symbol": p.symbol, "side": "buy" if case.long else "sell",
        "strategy": code.removeprefix(live_set.PREFIX), "entry": case.entry, "opened_at": p.opened_at.isoformat(),
        "closed_at": p.closed_at.isoformat() if p.closed_at else None,
        "path": W.path(case, candles, shown)}


def _reopened(p: PositionRow, rows: list[PositionRow]) -> dict[str, Any] | None:
    """The swarm's next trade on the same coin within the pause that a close by hand starts today."""
    if p.closed_at is None:
        return None
    n = next((q for q in rows if q.symbol == p.symbol and q.venue == p.venue and q.decision_id is not None
              and p.closed_at < q.opened_at <= p.closed_at + PAUSE), None)
    if n is None or n.closed_at is None:
        return None
    return {"opened_at": n.opened_at.isoformat(), "net": float(n.realized_pnl - n.fees)}


@router.get("/hands-off")
async def hands_off(days: int = Query(0, ge=0, le=3650)) -> dict[str, Any]:
    """Every swarm trade closed by hand, in whole or in part: the actual result and the one without the person."""
    acc, now = await default_account(), datetime.now(UTC)
    async with _lock:
        async with Session() as s:
            pairs = (await s.execute(
                select(PositionRow, DecisionRow, OrderRow).join(DecisionRow, DecisionRow.id == PositionRow.decision_id)
                .join(OrderRow, OrderRow.client_order_id == DecisionRow.client_order_id)
                .where(PositionRow.account_id == acc).order_by(PositionRow.opened_at))).all()
            by_hand = (await s.execute(select(FillRow, OrderRow).join(OrderRow, FillRow.order_id == OrderRow.id).where(
                OrderRow.account_id == acc).order_by(FillRow.ts))).all()
            moves = (await s.scalars(select(AuditLogRow).where(
                AuditLogRow.action == "position_protect").order_by(AuditLogRow.ts))).all()
            stored = {r.key.removeprefix(KEY): r.value for r in (await s.scalars(select(SystemState).where(
                SystemState.key.startswith(KEY, autoescape=True)))).all()}
            tfs = {c: e["timeframe"] for c, e in (await live_set.entries(s, cfg)).items()}
        positions = [p for p, _, _ in pairs]
        since = now - timedelta(days=days) if days else None
        out = []
        for p, d, o in pairs:
            if since is not None and (p.closed_at or now) < since or o.stop_loss is None:
                continue
            row = stored.get(str(p.id))
            seen = _running.get(p.id)
            if row is None and seen and time.monotonic() - seen[0] < FRESH_S:
                row = seen[1]
            if row is None:
                case = W.make_case(
                    p.side, float(p.avg_entry), float(o.stop_loss), W.num(o.take_profit), p.opened_at,
                    [W.Fill(f.ts, fo.side, fo.source, float(f.price), float(f.qty), float(f.fee)) for f, fo in by_hand
                     if fo.venue == p.venue and fo.symbol == p.symbol
                     and p.opened_at <= f.ts <= (p.closed_at or now)],
                    [W.Move(m.ts, m.actor, m.before, m.after) for m in moves if m.target == str(p.id)])
                if case is None:
                    continue
                tf = tfs.get((d.strategy_code or "").removeprefix(live_set.PREFIX))
                row = await _compute(p, d, o, case, tf, now)
                if row["alt"]["status"] == "done" and p.closed_at is not None:
                    async with Session() as s:
                        await s.execute(insert(SystemState).values(key=f"{KEY}{p.id}", value=row)
                                        .on_conflict_do_nothing())
                        await s.commit()
                    _running.pop(p.id, None)
                else:
                    _running[p.id] = (time.monotonic(), row)
            out.append(row | {"reopened": _reopened(p, positions)})
    out.reverse()
    return {"days": days, "rows": out, **W.totals(out),
            "reopened_net": sum(r["reopened"]["net"] for r in out if r["reopened"])}
