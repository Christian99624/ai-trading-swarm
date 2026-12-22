"""Trading performance metrics. Pure functions over closed trades and equity points.

Money is Decimal at the edges; ratios are floats because they are statistics, not balances.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

ZERO = Decimal(0)
MIN_DAYS_FOR_RATIOS = 7  # Sharpe/Sortino over fewer daily returns is noise


@dataclass(frozen=True)
class Trade:
    """One closed position. `pnl` is net of fees."""

    venue: str
    symbol: str
    side: str
    opened_at: datetime
    closed_at: datetime
    pnl: Decimal
    fees: Decimal = ZERO
    r: float | None = None  # R multiple, known for agent trades
    strategy: str | None = None
    source: str = "manual"
    close_reason: str | None = None
    votes: dict[str, str] = field(default_factory=dict)  # agent -> stance at the decision (agent trades)

    @property
    def duration_s(self) -> float:
        return (self.closed_at - self.opened_at).total_seconds()


def _f(x: Decimal | float | None) -> float | None:
    return None if x is None else float(x)


def summarize(trades: Sequence[Trade]) -> dict[str, Any]:
    """Win rate, profit factor, expectancy, payoff, R statistics and streaks."""
    n = len(trades)
    wins = [t for t in trades if t.pnl > 0]
    losses = [t for t in trades if t.pnl < 0]
    gross_win = sum((t.pnl for t in wins), ZERO)
    gross_loss = -sum((t.pnl for t in losses), ZERO)
    net = sum((t.pnl for t in trades), ZERO)
    rs = [t.r for t in trades if t.r is not None]
    streak = worst_streak = 0
    for t in sorted(trades, key=lambda t: t.closed_at):
        streak = streak + 1 if t.pnl < 0 else 0
        worst_streak = max(worst_streak, streak)
    avg_win = gross_win / len(wins) if wins else ZERO
    avg_loss = gross_loss / len(losses) if losses else ZERO
    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": len(wins) / n if n else None,
        "net_pnl": float(net),
        "gross_profit": float(gross_win),
        "gross_loss": float(gross_loss),
        "fees": float(sum((t.fees for t in trades), ZERO)),
        "profit_factor": float(gross_win / gross_loss) if gross_loss > 0 else (None if not wins else math.inf),
        "avg_win": float(avg_win),
        "avg_loss": float(avg_loss),
        "payoff": float(avg_win / avg_loss) if avg_loss > 0 and wins else None,
        "expectancy": float(net / n) if n else None,
        "avg_r": sum(rs) / len(rs) if rs else None,
        "total_r": sum(rs) if rs else None,
        "best": float(max(t.pnl for t in trades)) if n else None,
        "worst": float(min(t.pnl for t in trades)) if n else None,
        "avg_duration_s": sum(t.duration_s for t in trades) / n if n else None,
        "max_loss_streak": worst_streak,
    }


def group(trades: Iterable[Trade], key: Callable[[Trade], str | None]) -> list[dict[str, Any]]:
    """Summary per group, biggest net PnL first. Trades with a None key go to '—'."""
    buckets: dict[str, list[Trade]] = defaultdict(list)
    for t in trades:
        buckets[key(t) or "—"].append(t)
    out = [{"key": k, **summarize(v)} for k, v in buckets.items()]
    return sorted(out, key=lambda r: r["net_pnl"], reverse=True)


def by_hour(trades: Iterable[Trade]) -> list[dict[str, Any]]:
    """Summary per UTC hour of entry, all 24 hours present."""
    buckets: dict[int, list[Trade]] = defaultdict(list)
    for t in trades:
        buckets[t.opened_at.hour].append(t)
    return [{"hour": h, **summarize(buckets.get(h, []))} for h in range(24)]


def equity_stats(points: Sequence[tuple[datetime, Decimal]], start_equity: Decimal | None = None) -> dict[str, Any]:
    """Return, max and current drawdown, daily Sharpe and Sortino (annualised over 365 days)."""
    if not points:
        return {"start": _f(start_equity), "end": _f(start_equity), "return_pct": None, "max_drawdown_pct": 0.0,
                "current_drawdown_pct": 0.0, "sharpe": None, "sortino": None, "days": 0}
    pts = sorted(points, key=lambda p: p[0])
    start = start_equity if start_equity is not None else pts[0][1]
    peak, max_dd = start, 0.0
    for _, eq in pts:
        peak = max(peak, eq)
        if peak > 0:
            max_dd = max(max_dd, float((peak - eq) / peak))
    end = pts[-1][1]
    cur_dd = float((peak - end) / peak) if peak > 0 else 0.0
    # last equity of each UTC day -> daily returns
    daily: dict[Any, Decimal] = {}
    for ts, eq in pts:
        daily[ts.date()] = eq
    closes = [start, *daily.values()]
    rets = [float(b / a - 1) for a, b in zip(closes, closes[1:], strict=False) if a > 0]
    sharpe = sortino = None
    if len(rets) >= MIN_DAYS_FOR_RATIOS:
        mean = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1))
        down = [min(r, 0.0) for r in rets]
        dsd = math.sqrt(sum(d * d for d in down) / len(down))
        sharpe = mean / sd * math.sqrt(365) if sd > 0 else None
        sortino = mean / dsd * math.sqrt(365) if dsd > 0 else None
    return {
        "start": float(start), "end": float(end),
        "return_pct": float(end / start - 1) if start > 0 else None,
        "max_drawdown_pct": max_dd, "current_drawdown_pct": cur_dd,
        "sharpe": sharpe, "sortino": sortino, "days": len(daily),
    }


def agent_attribution(trades: Iterable[Trade]) -> list[dict[str, Any]]:
    """How each voting agent's calls worked out on executed agent trades.

    An agent that voted with the trade side gets credit for its result; an agent that voted against it
    and was overruled is counted as 'against', where a losing trade means the agent was right.
    """
    stats: dict[str, dict[str, Any]] = defaultdict(lambda: {"with": [], "against": []})
    for t in trades:
        for agent, stance in t.votes.items():
            if stance not in ("long", "short"):
                continue
            stats[agent]["with" if stance == t.side else "against"].append(t)
    out = []
    for agent, s in stats.items():
        w, a = s["with"], s["against"]
        rs = [t.r for t in w if t.r is not None]
        out.append({
            "agent": agent,
            "votes_with": len(w),
            "win_rate_with": sum(t.pnl > 0 for t in w) / len(w) if w else None,
            "pnl_with": float(sum((t.pnl for t in w), ZERO)),
            "avg_r_with": sum(rs) / len(rs) if rs else None,
            "votes_against": len(a),
            "right_against": sum(t.pnl < 0 for t in a),
        })
    return sorted(out, key=lambda r: r["votes_with"], reverse=True)
