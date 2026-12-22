"""Weekly trading report: the best and worst strategies, coins and entry hours of one calendar week.

A week runs from Monday 00:00 to the next Monday 00:00 in the person's time zone (the one the morning summary
uses). A trade belongs to the week it closed in; its hour is the hour it was opened. The report is computed from
the positions table every time it is asked for, so a past week can be opened at any moment.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, time, timedelta, tzinfo
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select

from swarm_core.analytics.metrics import Trade, summarize
from swarm_core.db.models import BalanceSnapshotRow, DecisionRow, PositionRow

ZERO = Decimal(0)
RED_WEEKS = 4  # how far back a losing streak of a strategy is followed
FEES_NOTE = 0.3  # fees above this share of the gross profit are worth a remark
MIN_ALL_LOST = 3  # a group that lost every trade is worth a remark from this many trades


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def last_finished(now: datetime, tz: tzinfo) -> date:
    """Monday of the last week that is over."""
    return monday(now.astimezone(tz).date()) - timedelta(days=7)


def bounds(week: date, tz: tzinfo) -> tuple[datetime, datetime]:
    """Local midnights, so a week with a clock change is an hour longer or shorter, as it should be."""
    start = monday(week)
    return datetime.combine(start, time(), tz), datetime.combine(start + timedelta(days=7), time(), tz)


def strategy_of(t: Trade) -> str:
    return (t.strategy or "manual").removeprefix("lab:")


def coin_of(t: Trade) -> str:
    return t.symbol.removesuffix("USDT")


def _rows(trades: Iterable[Trade], key: Callable[[Trade], Any]) -> list[dict[str, Any]]:
    """One row per group, best net result first."""
    by: dict[Any, list[Trade]] = defaultdict(list)
    for t in trades:
        by[key(t)].append(t)
    out = []
    for k, ts in by.items():
        rs = [t.r for t in ts if t.r is not None]
        out.append({"key": k, "trades": len(ts), "wins": sum(t.pnl > 0 for t in ts),
                    "net": float(sum((t.pnl for t in ts), ZERO)), "avg_r": sum(rs) / len(rs) if rs else None})
    return sorted(out, key=lambda r: (-r["net"], str(r["key"])))


def _ends(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Best is shown only if it made money and worst only if it lost some."""
    return {"best": rows[0] if rows and rows[0]["net"] > 0 else None,
            "worst": rows[-1] if rows and rows[-1]["net"] < 0 else None}


def _trade(t: Trade) -> dict[str, Any]:
    return {"symbol": t.symbol, "venue": t.venue, "side": "long" if t.side in ("buy", "long") else "short",
            "strategy": strategy_of(t), "net": float(t.pnl), "r": t.r, "opened_at": t.opened_at.isoformat(),
            "closed_at": t.closed_at.isoformat(), "reason": t.close_reason}


def _red_weeks(history: Sequence[Trade], start: date, tz: tzinfo) -> dict[str, int]:
    """Per strategy: how many weeks in a row, counting back from `start`, ended with a loss."""
    net: dict[tuple[str, date], Decimal] = defaultdict(lambda: ZERO)
    for t in history:
        net[strategy_of(t), monday(t.closed_at.astimezone(tz).date())] += t.pnl
    out = {}
    for name in {k for k, _ in net}:
        n = 0
        while n < RED_WEEKS and net.get((name, start - timedelta(days=7 * n)), ZERO) < 0:
            n += 1
        out[name] = n
    return out


def _money(v: float) -> str:
    s = f"{abs(v):,.2f}".replace(",", " ")
    return ("+" if v > 0 else "−" if v < 0 else "") + s


def _notes(strategies: Sequence[dict[str, Any]], coins: Sequence[dict[str, Any]], stats: dict[str, Any]) -> list[str]:
    out = []
    for r in reversed(strategies):  # worst first
        if r["red_weeks"] >= 2:
            more = "и больше " if r["red_weeks"] == RED_WEEKS else ""
            weeks = f"{r['red_weeks']} недели {more}подряд"
            out.append(f"{r['key']} в минусе {weeks}, за эту {_money(r['net'])} USDT")
        elif r["trades"] >= MIN_ALL_LOST and r["wins"] == 0:
            out.append(f"{r['key']}: ни одной прибыльной сделки из {r['trades']}, {_money(r['net'])} USDT")
    for r in reversed(coins):
        if r["trades"] >= MIN_ALL_LOST and r["wins"] == 0:
            out.append(f"{r['key']}: ни одной прибыльной сделки из {r['trades']}, {_money(r['net'])} USDT")
    before_fees = stats["net_pnl"] + stats["fees"]
    if before_fees > 0 and stats["fees"] >= before_fees:
        out.append(f"Комиссии съели всю прибыль: до них было {_money(before_fees)}, "
                   f"с ними {_money(stats['net_pnl'])} USDT")
    elif before_fees > 0 and stats["fees"] / before_fees >= FEES_NOTE:
        out.append(f"Комиссии забрали {stats['fees'] / before_fees * 100:.0f}% результата: "
                   f"{stats['fees']:,.2f} USDT".replace(",", " "))
    return out


def build(history: Sequence[Trade], week: date, tz: tzinfo,
          equity: tuple[Decimal | None, Decimal | None] = (None, None), now: datetime | None = None) -> dict[str, Any]:
    """The report for the week of `week`. `history` also holds the weeks before it, for the comparison."""
    first = monday(week)
    start, end = bounds(first, tz)
    prev_start, _ = bounds(first - timedelta(days=7), tz)
    trades = [t for t in history if start <= t.closed_at < end]
    prev = [t for t in history if prev_start <= t.closed_at < start]
    st = summarize(trades)
    pf = st["profit_factor"]

    red = _red_weeks([t for t in history if t.closed_at < end], first, tz)
    prev_net = {r["key"]: r["net"] for r in _rows(prev, strategy_of)}
    strategies = [{**r, "prev_net": prev_net.get(r["key"]), "red_weeks": red.get(r["key"], 0)}
                  for r in _rows(trades, strategy_of)]
    coins = _rows(trades, coin_of)
    hours = _rows(trades, lambda t: t.opened_at.astimezone(tz).hour)
    by_day = {r["key"]: r for r in _rows(trades, lambda t: t.closed_at.astimezone(tz).date())}
    days = []
    for i in range(7):
        d = first + timedelta(days=i)
        r = by_day.get(d)
        days.append({"date": d.isoformat(), "net": r["net"] if r else 0.0, "trades": r["trades"] if r else 0})
    ranked = sorted(trades, key=lambda t: t.pnl)
    eq0, eq1 = equity
    change = float(eq1 - eq0) if eq0 is not None and eq1 is not None else None
    return {
        "week": first.isoformat(), "last_day": (first + timedelta(days=6)).isoformat(),
        "label": f"{first:%d.%m}–{first + timedelta(days=6):%d.%m}",
        "in_progress": now is not None and now < end,
        "net": st["net_pnl"], "trades": st["trades"], "wins": st["wins"], "win_rate": st["win_rate"],
        "profit_factor": pf if pf is not None and pf != float("inf") else None, "avg_r": st["avg_r"],
        "fees": st["fees"],
        "prev": {"net": float(sum((t.pnl for t in prev), ZERO)), "trades": len(prev)} if prev else None,
        "equity_start": float(eq0) if eq0 is not None else None, "equity_end": float(eq1) if eq1 is not None else None,
        "equity_change": change, "equity_change_pct": change / float(eq0) if change is not None and eq0 else None,
        "strategies": strategies, "coins": coins, "hours": hours, "days": days,
        "top": {"strategy": _ends(strategies), "coin": _ends(coins), "hour": _ends(hours)},
        "best_trade": _trade(ranked[-1]) if ranked and ranked[-1].pnl > 0 else None,
        "worst_trade": _trade(ranked[0]) if ranked and ranked[0].pnl < 0 else None,
        "notes": _notes(strategies, coins, st),
    }


async def report(Session: Any, account_id: UUID, week: date, tz: tzinfo, now: datetime) -> dict[str, Any]:
    first = monday(week)
    start, end = bounds(first, tz)
    since, _ = bounds(first - timedelta(days=7 * (RED_WEEKS - 1)), tz)
    async with Session() as s:
        rows = (await s.execute(
            select(PositionRow, DecisionRow).outerjoin(DecisionRow, DecisionRow.id == PositionRow.decision_id)
            .where(PositionRow.account_id == account_id, PositionRow.closed_at >= since, PositionRow.closed_at < end)
            .order_by(PositionRow.closed_at))).all()
        snaps = select(BalanceSnapshotRow.equity).where(BalanceSnapshotRow.account_id == account_id)
        eq0 = await s.scalar(snaps.where(BalanceSnapshotRow.ts < start).order_by(BalanceSnapshotRow.ts.desc()).limit(1))
        if eq0 is None:  # the account was opened during this week
            eq0 = await s.scalar(snaps.where(BalanceSnapshotRow.ts >= start, BalanceSnapshotRow.ts < end)
                                 .order_by(BalanceSnapshotRow.ts).limit(1))
        eq1 = await s.scalar(snaps.where(BalanceSnapshotRow.ts >= start, BalanceSnapshotRow.ts < end)
                             .order_by(BalanceSnapshotRow.ts.desc()).limit(1))
        oldest = await s.scalar(select(func.min(PositionRow.closed_at)).where(PositionRow.account_id == account_id))
    trades = [Trade(venue=p.venue, symbol=p.symbol, side=p.side, opened_at=p.opened_at, closed_at=p.closed_at,
                    pnl=(p.realized_pnl or ZERO) - (p.fees or ZERO), fees=p.fees or ZERO,
                    r=float(d.r_multiple) if d is not None and d.r_multiple is not None else None,
                    strategy=d.strategy_code if d is not None else None, close_reason=p.close_reason)
              for p, d in rows]
    out = build(trades, first, tz, (eq0, eq1), now)
    out["first_week"] = monday(oldest.astimezone(tz).date()).isoformat() if oldest else None
    return out
