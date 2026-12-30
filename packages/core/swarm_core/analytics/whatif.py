"""«Если не трогать»: how a trade the person closed by hand would have ended without them.

The person's first touch of a trade (a close, a partial close or a moved level) is where the two stories part. From
there the whole position is followed over the recorded candles with the stop and target the swarm had set and the
exit rules it really uses: a Strategy Lab trade its own strategy, a wide setup only its stop and target, the rest the
Exit Agent. Exits pay the taker fee and slippage. When one candle touches both levels, the stop counts.

Not covered: funding, and what the swarm did or did not do elsewhere because the position was gone.
Pure functions; services/gateway/whatif_api.py reads the rows and candles and calls them.
"""

from __future__ import annotations

import asyncio
from bisect import bisect_right
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from swarm_core.agents.base import AgentContext
from swarm_core.agents.entry import WIDE_SETUPS
from swarm_core.agents.exit import SLIPPAGE, ExitAgent, _far_target
from swarm_core.domain.models import Instrument
from swarm_core.indicators.ta import Bar
from swarm_core.risk.manual_pause import closed_by_hand

SAME_R = 0.1  # a difference below this share of the trade's risk is called a draw
FEW = 20  # with fewer finished trades than this the totals say little
CONTEXT_BARS = 300
ONE_MOVE = timedelta(hours=3)
SLIP = float(SLIPPAGE)


@dataclass(frozen=True)
class Fill:
    ts: datetime
    side: str
    source: str
    price: float
    qty: float
    fee: float


@dataclass(frozen=True)
class Move:
    """A recorded change of the stop or target."""

    ts: datetime
    actor: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None


@dataclass(frozen=True)
class Candle:
    start: int  # unix seconds
    end: int
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class Case:
    """A trade as it stood right before the person first touched it."""

    long: bool
    entry: float
    qty: float
    first_stop: float
    stop: float
    target: float | None
    opened_at: datetime
    touched_at: datetime
    entry_fee: float
    cuts: tuple[Fill, ...]  # closes by hand, in time order
    moved: bool  # the person also changed the stop or target

    @property
    def risk(self) -> float:
        return abs(self.entry - self.first_stop) * self.qty

    def net(self, price: float, fee: float) -> float:
        """Result of the whole position leaving at `price`."""
        move = price - self.entry if self.long else self.entry - price
        return move * self.qty - self.entry_fee - fee * price * self.qty


@dataclass(frozen=True)
class End:
    status: str  # done | running | no_data
    reason: str | None = None  # stop | target | rule
    text: str = ""
    price: float | None = None
    at: datetime | None = None
    own: bool = False  # seen, not worked out: the part left open ended this way


# (candle end, stop in force) -> None to hold, ("close", why) or ("stop", new level)
Rule = Callable[[int, float], tuple[str, Any] | None]


def _level(d: dict[str, Any] | None, key: str) -> float | None:
    v = (d or {}).get(key)
    return None if v in (None, "", "None") else float(v)


def by_person(m: Move) -> bool:
    keys = ("stop_loss", "take_profit")
    return m.actor.startswith("user") and any(
        _level(m.after, k) is not None and _level(m.after, k) != _level(m.before, k) for k in keys)


def make_case(side: str, entry: float, stop: float, target: float | None, opened_at: datetime,
              fills: Iterable[Fill], moves: Iterable[Move]) -> Case | None:
    """None when no part of the trade was closed by hand. `stop` and `target` are the ones of the entry order."""
    long = side in ("buy", "long")
    fills, moves = sorted(fills, key=lambda f: f.ts), sorted(moves, key=lambda m: m.ts)
    opening = [f for f in fills if (f.side == "buy") == long]
    cuts = [f for f in fills if (f.side == "buy") != long and closed_by_hand(f.source)]
    if not cuts or not opening or entry == stop:
        return None
    mine = [m for m in moves if by_person(m)]
    touched = min([cuts[0].ts] + [m.ts for m in mine])
    now_stop, now_target = stop, target
    for m in moves:
        if m.ts < touched:
            now_stop = _level(m.after, "stop_loss") or now_stop
            now_target = _level(m.after, "take_profit") or now_target
    before = [f for f in opening if f.ts <= touched]
    return Case(long, entry, sum(f.qty for f in before), stop, now_stop, now_target, opened_at, touched,
                sum(f.fee for f in before), tuple(cuts), bool(mine))


def simulate(case: Case, candles: Sequence[Candle], rule: Rule | None) -> End:
    """Follow the untouched position from the first full candle after the touch."""
    sign, stop = (1 if case.long else -1), case.stop
    last: Candle | None = None
    for c in candles:
        if c.start < case.touched_at.timestamp():
            continue
        last = c
        at = datetime.fromtimestamp(c.end, UTC)
        worst, best = (c.low, c.high) if case.long else (c.high, c.low)
        if (worst - stop) * sign <= 0:
            px = c.open if (c.open - stop) * sign < 0 else stop  # a gap over the stop fills at the open
            moved = stop != case.first_stop
            return End("done", "stop", "дошла бы до подтянутого стопа" if moved else "дошла бы до стопа",
                       px * (1 - sign * SLIP), at)
        if case.target is not None and (best - case.target) * sign >= 0:
            return End("done", "target", "дошла бы до тейка", case.target, at)
        act = rule(c.end, stop) if rule is not None else None
        if act is None:
            continue
        if act[0] == "close":
            return End("done", "rule", str(act[1]), c.close * (1 - sign * SLIP), at)
        if (float(act[1]) - stop) * sign > 0:
            stop = float(act[1])
    if last is None:
        return End("no_data")
    return End("running", None, "ещё не закрылась бы", last.close, datetime.fromtimestamp(last.end, UTC))


def lab_rule(strategy: Any, base: Any, base_tf: str, case: Case, frames: dict[str, Any] | None = None) -> Rule:
    """The strategy's own exits, asked at the close of each of its bars exactly as the live Exit Agent asks."""
    import pandas as pd

    from swarm_core.lab import live
    from swarm_core.lab.indicators import TF_SECONDS

    step, opened = TF_SECONDS[strategy.timeframe], pd.Timestamp(case.opened_at)

    def rule(end: int, _stop: float) -> tuple[str, Any] | None:
        if end % step:
            return None
        out = live.manage(strategy, base, base_tf, pd.Timestamp(end, unit="s", tz="UTC"), 1 if case.long else -1,
                          case.entry, opened, frames=frames)
        return ("close", out["reason"]) if out["action"] == "close" else None
    return rule


def exit_agent_rule(case: Case, strategy: str, instrument: Instrument | None, m5: Sequence[Bar],
                    h1: Sequence[Bar]) -> Rule | None:
    """The Exit Agent on every closed 5m candle. None for wide setups: they only have a stop and a target."""
    managed = {"side": "buy" if case.long else "sell", "entry": str(case.entry), "initial_stop": str(case.first_stop),
               "take_profit": case.target, "strategy": strategy, "opened_at": case.opened_at.isoformat()}
    if strategy in WIDE_SETUPS and _far_target(managed, case.entry, abs(case.entry - case.first_stop)):
        return None
    if instrument is None:
        raise LookupError("нет данных об инструменте")
    agent = ExitAgent.__new__(ExitAgent)
    ends5, ends1 = [b.ts + 300 for b in m5], [b.ts + 3600 for b in h1]

    def rule(end: int, stop: float) -> tuple[str, Any] | None:
        if end % 300:
            return None
        i, j = bisect_right(ends5, end), bisect_right(ends1, end)
        ctx = AgentContext(venue=instrument.venue, symbol=instrument.symbol, timeframe="5m",
                           now=datetime.fromtimestamp(end, UTC), instrument=instrument,
                           bars={"5m": list(m5[max(0, i - CONTEXT_BARS):i]),
                                 "1h": list(h1[max(0, j - CONTEXT_BARS):j])},
                           managed=managed | {"stop_loss": str(stop)})
        o = asyncio.run(agent.evaluate(ctx))  # called in a worker thread; the agent itself never waits
        if o.data["action"] == "close":
            return "close", o.rationale
        if o.data["action"] == "move_stop":
            return "stop", o.data["stop_loss"]
        return None
    return rule


def compare(case: Case, end: End, actual_net: float, fee: float) -> dict[str, Any]:
    """Actual result next to the untouched one. `diff` > 0: the person's closing helped."""
    out: dict[str, Any] = {
        "touched_at": case.touched_at.isoformat(), "moved_levels": case.moved, "risk": case.risk,
        "cuts": [{"ts": f.ts.isoformat(), "price": f.price, "share": min(1.0, f.qty / case.qty)} for f in case.cuts],
        "actual": {"net": actual_net, "r": actual_net / case.risk},
        "alt": {"status": end.status, "reason": end.reason, "text": end.text, "price": end.price,
                "at": end.at.isoformat() if end.at else None, "own": end.own, "net": None, "r": None, "stop": case.stop,
                "target": case.target},
        "diff": None, "diff_r": None, "verdict": None}
    if end.price is not None:
        net = case.net(end.price, fee)
        diff = actual_net - net
        out["alt"] |= {"net": net, "r": net / case.risk}
        out["diff"], out["diff_r"] = diff, diff / case.risk
        out["verdict"] = "same" if abs(diff) < SAME_R * case.risk else "helped" if diff > 0 else "hurt"
    return out


def totals(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Only finished comparisons are summed; the running ones can still turn over."""
    done = [r for r in rows if r["alt"]["status"] == "done"]
    running = [r for r in rows if r["alt"]["status"] == "running"]

    def side(rs: list[dict[str, Any]]) -> dict[str, Any]:
        return {"trades": len(rs), **{v: sum(r["verdict"] == v for r in rs) for v in ("helped", "hurt", "same")},
                "actual": sum(r["actual"]["net"] for r in rs), "alt": sum(r["alt"]["net"] for r in rs),
                "diff": sum(r["diff"] for r in rs), "actual_r": sum(r["actual"]["r"] for r in rs),
                "alt_r": sum(r["alt"]["r"] for r in rs), "diff_r": sum(r["diff_r"] for r in rs)}
    return {"done": side(done), "running": side(running), "few": len(done) < FEW, "enough": FEW,
            "together": together(done)}


def together(done: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The largest group of same-side trades that one market move would have ended: really one case, not many."""
    best: list[tuple[datetime, str]] = []
    for side in ("buy", "sell"):
        ends = sorted((datetime.fromisoformat(r["alt"]["at"]), side) for r in done if r.get("side") == side)
        for i in range(len(ends)):
            group = [e for e in ends[i:] if e[0] - ends[i][0] <= ONE_MOVE]
            best = max(best, group, key=len)
    if len(best) < 3:
        return None
    return {"trades": len(best), "side": best[0][1], "from": best[0][0].isoformat(), "to": best[-1][0].isoformat()}


def path(case: Case, candles: Sequence[Candle], until: datetime, points: int = 140) -> list[list[float]]:
    """Closing prices from the entry to `until`, thinned out for a small chart; the last one is always kept."""
    inside = [c for c in candles if c.end > case.opened_at.timestamp() and c.end <= until.timestamp()]
    step = max(1, -(-len(inside) // points))
    picked = inside[::-1][::step][::-1]
    return [[c.end, c.close] for c in picked]


FINE = timedelta(days=3)  # 1m candles this long after the touch, 5m ones later


def join(m1: Iterable[Candle], m5: Iterable[Candle], touched: datetime) -> list[Candle]:
    """1m candles around the touch, 5m before and after, without overlaps; 5m also fills holes in the 1m ones."""
    lo, hi = touched.timestamp() - 3600, (touched + FINE).timestamp()
    fine = sorted((c for c in m1 if lo <= c.start < hi), key=lambda c: c.start)
    have = {c.start // 300 for c in fine}
    out = fine + [c for c in m5 if c.start // 300 not in have]
    return sorted(out, key=lambda c: c.start)


def covered(candles: Sequence[Candle], since: datetime, until: datetime) -> bool:
    """At least 95% of the time is there and no hole is longer than an hour."""
    inside = [c for c in candles if c.end > since.timestamp() and c.start < until.timestamp()]
    if not inside:
        return False
    total = until.timestamp() - since.timestamp()
    edges = [since.timestamp()] + [c.end for c in inside]
    starts = [c.start for c in inside] + [until.timestamp()]
    holes = [max(0.0, s - e) for e, s in zip(edges, starts, strict=True)]
    return max(holes) <= 3600 and sum(holes) <= max(600.0, 0.05 * total)


def num(v: Decimal | float | None) -> float | None:
    return None if v is None else float(v)
