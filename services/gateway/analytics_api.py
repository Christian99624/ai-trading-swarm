"""REST for Stage 5 analytics: performance summary, equity curve and breakdowns."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import Integer, cast, desc, func, literal_column, select
from swarm_core.analytics import compare, costs, weekly
from swarm_core.analytics.metrics import Trade, agent_attribution, by_hour, equity_stats, group, summarize
from swarm_core.bus import streams as S
from swarm_core.db.models import (
    Account,
    BalanceSnapshotRow,
    DecisionRow,
    DecisionStepRow,
    FillRow,
    OrderRow,
    PositionRow,
    StrategyRow,
)
from swarm_core.lab import live_set
from swarm_core.notify import store as notify_store

from services.gateway.deps import Session, api, bus, cfg, default_account

router = APIRouter(prefix=f"{api}/analytics")
Source = Literal["all", "agents", "manual"]
VOTERS = ("market_analyst", "entry", "scalper", "news")
STATS_BUCKET_MIN = 5  # statistics use fine buckets so drawdowns are not smoothed away; the chart uses coarser ones


def _since(days: int) -> datetime | None:
    return datetime.now(UTC) - timedelta(days=days) if days > 0 else None


async def load_trades(acc: UUID, days: int, source: Source, with_votes: bool = False) -> list[Trade]:
    since = _since(days)
    async with Session() as s:
        q = (select(PositionRow, DecisionRow)
             .outerjoin(DecisionRow, DecisionRow.id == PositionRow.decision_id)
             .where(PositionRow.account_id == acc, PositionRow.closed_at.is_not(None)))
        if since:
            q = q.where(PositionRow.closed_at >= since)
        if source == "agents":
            q = q.where(PositionRow.decision_id.is_not(None))
        elif source == "manual":
            q = q.where(PositionRow.decision_id.is_(None))
        rows = (await s.execute(q.order_by(PositionRow.closed_at))).all()
        votes: dict[UUID, dict[str, str]] = {}
        ids = [d.id for _, d in rows if d is not None]
        if with_votes and ids:
            steps = (await s.execute(select(DecisionStepRow.decision_id, DecisionStepRow.agent_code,
                                            DecisionStepRow.stance)
                                     .where(DecisionStepRow.decision_id.in_(ids),
                                            DecisionStepRow.agent_code.in_(VOTERS)))).all()
            for did, code, stance in steps:
                votes.setdefault(did, {})[code] = stance
    return [Trade(venue=p.venue, symbol=p.symbol, side=p.side, opened_at=p.opened_at, closed_at=p.closed_at,
                  pnl=p.realized_pnl - p.fees, fees=p.fees,
                  r=float(d.r_multiple) if d is not None and d.r_multiple is not None else None,
                  strategy=d.strategy_code if d is not None else None,
                  source="agents" if p.decision_id else "manual", close_reason=p.close_reason,
                  votes=votes.get(d.id, {}) if d is not None else {})
            for p, d in rows]


async def _equity_points(acc: UUID, days: int, bucket_minutes: int) -> tuple[list[tuple[datetime, Decimal]],
                                                                               Decimal | None]:
    since = _since(days)
    bucket = func.time_bucket(literal_column(f"INTERVAL '{int(bucket_minutes)} minutes'"), BalanceSnapshotRow.ts)
    async with Session() as s:
        q = (select(bucket.label("b"), func.last(BalanceSnapshotRow.equity, BalanceSnapshotRow.ts))
             .where(BalanceSnapshotRow.account_id == acc).group_by("b").order_by("b"))
        start = None
        if since:
            q = q.where(BalanceSnapshotRow.ts >= since)
            start = await s.scalar(select(BalanceSnapshotRow.equity)
                                   .where(BalanceSnapshotRow.account_id == acc, BalanceSnapshotRow.ts < since)
                                   .order_by(desc(BalanceSnapshotRow.ts)).limit(1))
        if start is None:  # no snapshot before the period: the account itself starts inside it
            start = await s.scalar(select(Account.starting_balance).where(Account.id == acc))
        pts = [(b, Decimal(eq)) for b, eq in (await s.execute(q)).all()]
    return pts, start


async def _account_start(acc: UUID) -> datetime | None:
    async with Session() as s:
        return await s.scalar(select(Account.created_at).where(Account.id == acc))


def _bucket_for(days: int) -> int:
    return 5 if 0 < days <= 1 else 60 if 0 < days <= 14 else 240


@router.get("/summary")
async def summary(days: int = Query(30, ge=0, le=3650), source: Source = "all") -> dict[str, Any]:
    """Headline metrics, equity statistics and the decision funnel for the period (days=0: all time)."""
    acc = await default_account()
    trades = await load_trades(acc, days, source)
    pts, start = await _equity_points(acc, days, STATS_BUCKET_MIN)
    # decisions carry no account: count them from the start of this account, not from older ones
    since = max((t for t in (_since(days), await _account_start(acc)) if t is not None), default=None)
    async with Session() as s:
        dq = select(DecisionRow.status, func.count()).group_by(DecisionRow.status)
        vq = (select(DecisionStepRow.agent_code, func.count()).where(DecisionStepRow.stance == "block")
              .group_by(DecisionStepRow.agent_code))
        if since:
            dq = dq.where(DecisionRow.ts >= since)
            vq = vq.where(DecisionStepRow.created_at >= since)
        funnel = {k: v for k, v in (await s.execute(dq)).all()}
        vetoes = {k: v for k, v in (await s.execute(vq)).all()}
    return {"days": days, "source": source, "summary": summarize(trades),
            "equity": equity_stats(pts, start), "decisions": funnel, "vetoes": vetoes}


@router.get("/equity")
async def equity(days: int = Query(30, ge=0, le=3650)) -> dict[str, Any]:
    acc = await default_account()
    bucket = _bucket_for(days)
    pts, _ = await _equity_points(acc, days, bucket)
    peak = None
    out = []
    for ts, eq in pts:
        peak = eq if peak is None else max(peak, eq)
        out.append({"ts": int(ts.timestamp()), "equity": float(eq),
                    "drawdown_pct": float((peak - eq) / peak) if peak else 0.0})
    return {"bucket_minutes": bucket, "points": out}


@router.get("/by-strategy")
async def by_strategy(days: int = Query(30, ge=0, le=3650), source: Source = "all") -> list[dict[str, Any]]:
    return group(await load_trades(await default_account(), days, source),
                 lambda t: t.strategy or ("manual" if t.source == "manual" else None))


@router.get("/by-instrument")
async def by_instrument(days: int = Query(30, ge=0, le=3650), source: Source = "all") -> list[dict[str, Any]]:
    return group(await load_trades(await default_account(), days, source), lambda t: f"{t.venue}:{t.symbol}")


@router.get("/by-side")
async def by_side(days: int = Query(30, ge=0, le=3650), source: Source = "all") -> list[dict[str, Any]]:
    return group(await load_trades(await default_account(), days, source), lambda t: t.side)


@router.get("/by-exit")
async def by_exit(days: int = Query(30, ge=0, le=3650), source: Source = "all") -> list[dict[str, Any]]:
    return group(await load_trades(await default_account(), days, source), lambda t: t.close_reason)


@router.get("/by-hour")
async def hours(days: int = Query(30, ge=0, le=3650), source: Source = "all") -> list[dict[str, Any]]:
    return by_hour(await load_trades(await default_account(), days, source))


@router.get("/by-agent")
async def by_agent(days: int = Query(30, ge=0, le=3650)) -> list[dict[str, Any]]:
    """Per agent: how its votes on executed trades worked out, plus vetoes, latency and LLM cost."""
    acc = await default_account()
    attr = {r["agent"]: r for r in agent_attribution(await load_trades(acc, days, "agents", with_votes=True))}
    since = _since(days)
    async with Session() as s:
        q = (select(DecisionStepRow.agent_code, func.count(),
                    func.sum(cast(DecisionStepRow.stance == "block", Integer)),
                    func.avg(DecisionStepRow.latency_ms), func.sum(DecisionStepRow.llm_cost_usd),
                    func.sum(cast(DecisionStepRow.error.is_not(None), Integer)))
             .group_by(DecisionStepRow.agent_code))
        if since:
            q = q.where(DecisionStepRow.created_at >= since)
        rows = (await s.execute(q)).all()
    out = []
    for code, runs, blocks, lat, cost, errors in rows:
        a = attr.get(code, {})
        out.append({"agent": code, "runs": runs, "vetoes": int(blocks or 0), "errors": int(errors or 0),
                    "avg_latency_ms": float(lat or 0), "llm_cost_usd": float(cost or 0),
                    "votes_with": a.get("votes_with", 0), "win_rate_with": a.get("win_rate_with"),
                    "pnl_with": a.get("pnl_with", 0.0), "avg_r_with": a.get("avg_r_with"),
                    "votes_against": a.get("votes_against", 0), "right_against": a.get("right_against", 0)})
    return sorted(out, key=lambda r: r["runs"], reverse=True)


def _native_tf(code: str) -> str | None:
    from swarm_core.lab.strategies import REGISTRY
    return REGISTRY[code].timeframe if code in REGISTRY else None


@router.get("/live-vs-lab")
async def live_vs_lab(days: int = Query(0, ge=0, le=3650)) -> dict[str, Any]:
    """«Демо против теста»: per strategy the live PF, win rate and average R next to the lab's out-of-sample run."""
    acc = await default_account()
    trades = await load_trades(acc, days, "agents")
    async with Session() as s:
        lab = await live_set.entries(s, cfg)
        rows = (await s.scalars(select(StrategyRow))).all()
    status: dict[str, dict[str, Any]] = {}
    trading: list[str] = []
    for r in rows:
        if r.code.startswith(compare.LAB_PREFIX):
            e = lab.get(r.code.removeprefix(compare.LAB_PREFIX))
            if e is None:  # removed from trading: shown only if it has trades in the period
                status[r.code] = {"enabled": False, "note": "убрана из торговли"}
                continue
            trading.append(r.code)
        elif r.is_enabled:
            trading.append(r.code)
        status[r.code] = {"enabled": r.is_enabled, "note": r.disabled_reason}
    tfs = {c: e["timeframe"] for c, e in lab.items()}
    out = compare.live_vs_lab(trades, trading, tfs, _native_tf, live_set.load_results, status)
    return {"days": days, "min_trades": compare.monitor.MIN_TRADES, "t_limit": compare.monitor.T_LIMIT,
            "strategies": out}


@router.get("/daily")
async def daily(days: int = Query(30, ge=0, le=3650), tz: str = "UTC") -> dict[str, Any]:
    """Equity, day change and drawdown per calendar day in `tz`, with realized PnL per strategy each day."""
    try:
        zone = ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise HTTPException(400, f"неизвестный часовой пояс: {tz}") from e
    acc = await default_account()
    pts, start = await _equity_points(acc, days, 15)
    trades = await load_trades(acc, days, "all")
    return {"tz": tz, **compare.daily(pts, start, trades, zone)}


@router.get("/weekly")
async def weekly_report(week: date | None = None) -> dict[str, Any]:
    """Best and worst strategies, coins and entry hours of the calendar week that `week` falls in.
    Without `week`: the last finished one. Weeks and hours are in the time zone of the morning summary."""
    tz = (await notify_store.prefs(Session)).get("tz") or "Europe/Amsterdam"
    zone, now = ZoneInfo(tz), datetime.now(UTC)
    first = weekly.monday(week) if week else weekly.last_finished(now, zone)
    if first > now.astimezone(zone).date():
        raise HTTPException(400, "эта неделя ещё не началась")
    return {"tz": tz, **await weekly.report(Session, await default_account(), first, zone, now)}


COPIES = {"prop": "hyro:closed", "hyperliquid": "hl:closed"}  # journals of services/prop_hyro and services/hyperliquid


@router.get("/costs")
async def trading_costs(days: int = Query(30, ge=0, le=3650)) -> dict[str, Any]:
    """«Издержки»: fees per account and strategy over the closed trades, with slippage at the lab's assumption."""
    acc, since = await default_account(), _since(days)
    journals = {k: [t for t in map(S.loads, await bus.r.lrange(key, 0, -1))
                    if since is None or datetime.fromisoformat(t["closed_at"]) >= since] for k, key in COPIES.items()}
    copied = {UUID(t["decision_id"]) for ts in journals.values() for t in ts if t.get("decision_id")}
    async with Session() as s:
        q = select(PositionRow).where(PositionRow.account_id == acc, PositionRow.closed_at.is_not(None))
        rows = (await s.scalars(q.where(PositionRow.closed_at >= since) if since else q)).all()
        ids = copied | {p.decision_id for p in rows if p.decision_id}
        known = {d: (code, stop) for d, code, stop in (await s.execute(
            select(DecisionRow.id, DecisionRow.strategy_code, OrderRow.stop_loss)
            .outerjoin(OrderRow, OrderRow.client_order_id == DecisionRow.client_order_id)
            .where(DecisionRow.id.in_(ids)))).all()}
        fills: dict[tuple[str, str], list[Any]] = {}
        if rows:
            for f in (await s.execute(
                    select(OrderRow.venue, OrderRow.symbol, OrderRow.side, OrderRow.type, FillRow.ts, FillRow.price,
                           FillRow.qty).join(OrderRow, OrderRow.id == FillRow.order_id)
                    .where(OrderRow.account_id == acc, FillRow.ts >= min(p.opened_at for p in rows)))).all():
                fills.setdefault((f.venue, f.symbol), []).append(f)

    def info(did: UUID | str | None) -> tuple[str, float | None]:
        code, stop = known.get(UUID(str(did)), (None, None)) if did else (None, None)
        return (code or "manual").removeprefix(compare.LAB_PREFIX), float(stop) if stop is not None else None

    main = []
    for p in rows:
        code, stop = info(p.decision_id)
        own = [f for f in fills.get((p.venue, p.symbol), []) if p.opened_at <= f.ts <= p.closed_at]
        size = float(sum(f.qty for f in own if f.side == p.side))
        main.append(costs.CostTrade(
            strategy=code, gross=float(p.realized_pnl), fees=float(p.fees),
            turnover=float(sum(f.price * f.qty for f in own)),
            taken=float(sum(f.price * f.qty for f in own if f.type != "limit")),
            risk=abs(float(p.avg_entry) - stop) * size or None if stop else None))
    out = {"demo": costs.report(main)}
    for k, ts in journals.items():
        got = [costs.from_copy(k, t, *info(t.get("decision_id"))) for t in ts]
        out[k] = costs.report(t for t in got if t) | {"no_result": sum(t is None for t in got)}
    return {"days": days, "slippage_pct": costs.SLIPPAGE * 100, "accounts": out}
