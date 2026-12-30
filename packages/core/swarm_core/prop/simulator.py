"""Would the swarm have passed the prop challenge? A replay of its trades under the HyroTrader rules.

The Lab's backtest gives the trades of every strategy that trades now. They pass one common account with the swarm's
own limits (open positions, one position per coin, positions on one side), as live. Then a challenge is started on
**every day** of the period, and each start copies the trades through the same guard the live prop service uses
(`swarm_core.prop.hyro`): safety margin above the floor, risk cap per trade, volume caps, closing everything near a
floor. All starts are stepped together over 15-minute bars, open positions valued at the worst price of each bar.

Signals often come at the same moment and the account has room for only some of them. Which ones it takes changes the
result a lot (from 7% to 42% passed on the history of 2024-2026), so the replay is repeated over several random orders:
the report gives the average and the lowest and highest order.

Two-Step rules (hyrotrader.com FAQ, checked 22.12.2026):

* Targets: +10%, then +5% on a fresh balance. Profit counts when the trade is closed.
* A UTC day counts for at most 40% of the phase target; the rest stays in the account but not in the target.
* Minimum 4 trading days per phase: days with a closed trade of at least 5% of the initial balance whose price moved
  at least 1% either way.
* Daily and max drawdown on equity, open positions included. No time limit, but 30 days without a trade fail.

What it cannot show: slippage worse than the cost model, HyroTrader's manual review, the days between the phases.
"""

from __future__ import annotations

import heapq
import random
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import pandas as pd

from swarm_core.lab.engine import Costs, TradeRec
from swarm_core.lab.indicators import TF_SECONDS
from swarm_core.prop.hyro import GUARD_STEPS, ROUND_TRIP_FEE, Rules

BAR = pd.Timedelta(minutes=15)
BARS_PER_DAY = 96
DAY = pd.Timedelta(days=1)
ORDERS = 9  # random orders of simultaneous signals
COSTS = Costs(taker=0.00055, maker=0.0002, slippage=0.0002)  # Bybit USDT perpetuals, no VIP level
MIN_ORDER_USDT = 5.0  # Bybit's smallest order value
HORIZONS = (30, 60, 90, 180, 365)
RUNNING, PASSED, DAILY, MAX, STOPPED, INACTIVE = range(6)
OUTCOME = {RUNNING: "running", PASSED: "passed", DAILY: "daily", MAX: "max", STOPPED: "stopped", INACTIVE: "inactive"}


@dataclass(frozen=True)
class Challenge:
    targets: tuple[float, ...] = (0.10, 0.05)
    min_days: int = 4
    day_cap: float = 0.40  # share of the phase target one day can bring
    qualify_notional: float = 0.05  # of the initial balance
    qualify_move: float = 0.01  # of the trade's value, before fees
    inactivity_days: int = 30
    target_guard: bool = False  # «Защита цели» of the live service: smaller trades close to the target
    own_risk: float | None = None  # share of the prop equity lost at the stop; None: the main account's share


TWO_STEP = Challenge()


@dataclass(frozen=True)
class BookLimits:
    """The main account's own limits: a trade it would refuse never reaches the prop account."""

    max_open: int = 8  # Risk Engine max_open_positions
    max_same_side: int = 6  # Portfolio Agent
    same_side_gap_s: int = 3600  # Portfolio Agent: pause between entries on one side
    max_leverage: float = 3.0  # value of one position / equity


@dataclass(slots=True)
class SimTrade:
    code: str
    symbol: str
    side: int
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    entry: float
    exit: float
    stop: float
    target: float | None
    fee_in: float
    fee_out: float
    risk: float  # share of the account lost at the stop, costs included
    slot: int = -1


# ---- trades ------------------------------------------------------------------------------------------


def _touch(frame: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp, price: float, below: bool) -> pd.Timestamp:
    """First base candle in [start, end) that reaches `price` from the given side; `start` when none does."""
    w = frame.iloc[frame.index.searchsorted(start):frame.index.searchsorted(end)]
    hit = (w["low"].to_numpy() <= price) if below else (w["high"].to_numpy() >= price)
    k = int(hit.argmax()) if len(hit) else 0
    return w.index[k] if len(hit) and hit[k] else start


def to_sim(t: TradeRec, code: str, tf: str, frame: pd.DataFrame, risk: float) -> SimTrade | None:
    """A Lab trade with the moment of its exit. The Lab stamps an exit with its bar's open, which on a 6h strategy
    can be hours early; the base candles tell when the stop or target was really reached."""
    if t.stop is None or t.stop == t.entry:
        return None  # the prop account takes no trade without a stop-loss
    step = pd.Timedelta(seconds=TF_SECONDS[tf])
    a, b = t.exit_time, t.exit_time + step
    if t.reason in ("stop_loss", "trailing_stop"):
        level = t.stop if t.reason == "stop_loss" else t.exit * (1 + t.side * (COSTS.slippage + 1e-6))
        out = _touch(frame, max(a, t.entry_time), b, level, below=t.side > 0)
    elif t.reason in ("take_profit", "roi"):
        out = _touch(frame, max(a, t.entry_time), b, t.exit, below=t.side < 0)
    elif t.reason in ("time_stop", "session_close", "end_of_data"):
        out = b - pd.Timedelta(minutes=5)
    else:  # an exit signal closes at the bar's open
        out = a
    return SimTrade(code, t.symbol, t.side, t.entry_time, max(out, t.entry_time), t.entry, t.exit, t.stop, t.target,
                    t.fee_rate_in, t.fee_rate_out, risk)


def main_book(trades: list[SimTrade], limits: BookLimits, order: int | None = None) -> list[SimTrade]:
    """The trades the swarm's one account would have taken, each with the position slot it holds. `order`: seed of a
    random order of simultaneous signals; None: by coin name."""
    def tie(t: SimTrade) -> tuple[float, str, str]:
        return (0.0 if order is None else random.Random(f"{order}|{t.symbol}|{t.code}|{t.entry_time}").random(),
                t.symbol, t.code)

    taken: list[SimTrade] = []
    open_: list[tuple[pd.Timestamp, int, SimTrade]] = []
    free = list(range(limits.max_open))
    last: dict[int, pd.Timestamp] = {}
    gap = pd.Timedelta(seconds=limits.same_side_gap_s)
    # on the same candle a Lab strategy goes before the agents' own setups, as in the live pipeline
    for n, t in enumerate(sorted(trades, key=lambda t: (t.entry_time, t.code.startswith("ag_"), *tie(t)))):
        while open_ and open_[0][0] <= t.entry_time:
            heapq.heappush(free, heapq.heappop(open_)[2].slot)
        held = [x[2] for x in open_]
        if (not free or any(x.symbol == t.symbol for x in held)
                or sum(x.side == t.side for x in held) >= limits.max_same_side
                or (t.side in last and t.entry_time - last[t.side] < gap)):
            continue
        last[t.side] = t.entry_time
        t = replace(t, slot=heapq.heappop(free))  # a copy: every order has its own slots
        heapq.heappush(open_, (t.exit_time, n, t))
        taken.append(t)
    return taken


# ---- market ------------------------------------------------------------------------------------------


@dataclass
class Market:
    """15m bars of every coin on one grid; coins without a candle keep their last close."""

    start: pd.Timestamp
    n: int
    col: dict[str, int]
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    turnover: np.ndarray  # USDT over the last 24 h, known at the bar's open


def market(frames: dict[str, pd.DataFrame], start: pd.Timestamp, end: pd.Timestamp) -> Market:
    start, end = start.floor("D"), end.floor("D")
    grid = pd.date_range(start, end, freq=BAR, inclusive="left")
    warm = pd.date_range(start - DAY, end, freq=BAR, inclusive="left")
    cols: dict[str, list[np.ndarray]] = {k: [] for k in ("open", "high", "low", "close", "turnover")}
    for f in frames.values():
        f = f[(f.index >= start - DAY) & (f.index < end)]
        value = (f["close"] * f["volume"]).resample(BAR).sum().reindex(warm, fill_value=0.0)
        cols["turnover"].append(value.rolling(BARS_PER_DAY).sum().shift(1).reindex(grid).fillna(0.0).to_numpy())
        b = f.resample(BAR).agg({"open": "first", "high": "max", "low": "min", "close": "last"}).reindex(warm)
        close = b["close"].ffill()
        for k in ("open", "high", "low"):
            cols[k].append(b[k].fillna(close).reindex(grid).to_numpy(float))
        cols["close"].append(close.reindex(grid).to_numpy(float))
    a = {k: np.nan_to_num(np.column_stack(v)) for k, v in cols.items()}  # 0 before a coin's listing: nothing trades
    return Market(start, len(grid), {s: i for i, s in enumerate(frames)}, a["open"], a["high"], a["low"], a["close"],
                  a["turnover"])


# ---- the challenges ----------------------------------------------------------------------------------


@dataclass
class Result:
    starts: pd.DatetimeIndex
    outcome: np.ndarray  # codes above
    days: np.ndarray  # calendar days from the start to the outcome (or to the end of the data)
    phase: np.ndarray  # phase the start ended in, 0-based
    phase1_days: np.ndarray  # days to the first target, 0 when it was not reached
    curve: np.ndarray = field(repr=False)  # equity at the end of each day / initial, [day, start]; NaN outside


def simulate(trades: list[SimTrade], mk: Market, rules: Rules, ch: Challenge = TWO_STEP, size: float = 1.0,
             max_leverage: float = 3.0, slots: int = 5, lots: dict[str, float] | None = None) -> Result:
    """Start a challenge on every day of the market. `trades`: from main_book. `size`: HYRO_SIZE_MULT."""
    init = float(rules.initial)
    nd = mk.n // BARS_PER_DAY
    n = nd
    starts = pd.date_range(mk.start, periods=nd, freq="D")
    daily_lim, max_floor = float(rules.daily_pct) * init, init * (1 - float(rules.max_pct))
    safety, flat = float(rules.safety) * init, float(rules.flatten) * init
    cap_risk, cap_value = float(rules.risk_cap) * init, float(rules.max_notional)
    low_value, low_turn = float(rules.lowcap_pct) * init, float(rules.lowcap_turnover)
    trailing = rules.daily_mode == "trailing"
    targets = np.array(ch.targets) * init
    lots = lots or {}

    status = np.full(n, RUNNING)
    phase = np.zeros(n, dtype=int)
    begin = np.arange(n)  # first day of the current phase
    end_day = np.full(n, nd - 1)
    phase1 = np.zeros(n, dtype=int)
    bal = np.full(n, init)
    qty = np.zeros((n, slots))
    credited = np.zeros(n)  # profit of finished days that counts towards the target
    today = np.zeros(n)  # closed result of today
    good_days = np.zeros(n, dtype=int)
    good_today = np.zeros(n, dtype=bool)
    last_trade = np.arange(n)
    day_ref = np.full(n, init)  # equity the daily limit is counted from: today's peak, or the start in swing mode
    halted = np.zeros(n, dtype=bool)  # by our guard, until the next day
    curve = np.full((nd, n), np.nan)

    # what each slot of the main account holds
    side, entry, stop = np.zeros(slots), np.zeros(slots), np.zeros(slots)
    best = np.full(slots, np.nan)  # target price, NaN without one
    coin = np.zeros(slots, dtype=int)
    held: list[SimTrade | None] = [None] * slots
    entries: dict[int, list[SimTrade]] = {}
    exits: dict[int, list[SimTrade]] = {}

    def bar_of(t: pd.Timestamp) -> int:
        return int((t - mk.start) // BAR)

    for t in trades:
        if 0 <= bar_of(t.entry_time) < mk.n:
            entries.setdefault(bar_of(t.entry_time), []).append(t)
            exits.setdefault(bar_of(t.exit_time), []).append(t)

    def live() -> np.ndarray:
        return (status == RUNNING) & (begin <= day)

    def equity(prices: np.ndarray) -> np.ndarray:
        return bal + qty @ (side * (prices - entry))

    def finish(mask: np.ndarray, code: int) -> None:
        status[mask] = code
        end_day[mask] = day
        qty[mask] = 0.0

    def guard_mult(eq: np.ndarray) -> np.ndarray:
        """Size left by «Защита цели» (hyro.target_guard_mult). Target and days done together end the phase here."""
        if not ch.target_guard:
            return np.ones(n)
        goal = targets[np.minimum(phase, len(targets) - 1)]
        done = (credited + np.minimum(today + eq - bal, ch.day_cap * goal)) / goal
        mult = np.ones(n)
        for step, m in sorted(GUARD_STEPS):
            mult[done >= float(step)] = float(m)
        return mult

    def close(t: SimTrade) -> None:
        s = t.slot
        q = qty[:, s]
        had = q > 0
        if had.any():
            bal[:] += q * (t.side * (t.exit - t.entry) - t.fee_out * t.exit)
            today[:] += q * (t.side * (t.exit - t.entry) - t.fee_out * t.exit - t.fee_in * t.entry)
            if abs(t.exit / t.entry - 1) >= ch.qualify_move:
                good_today[:] |= q * t.entry >= ch.qualify_notional * init
            last_trade[had] = day
            qty[:, s] = 0.0
        side[s], held[s] = 0.0, None

    def check_floor(worst: np.ndarray, at_open: np.ndarray, on: np.ndarray) -> None:
        """Our guard closes everything `flatten` above a floor; a gap through the floor is a failed challenge."""
        daily = day_ref - daily_lim
        floor = np.maximum(daily, max_floor)
        hit = on & (worst <= floor + flat)
        if not hit.any():
            return
        hit &= qty.sum(axis=1) > 0
        if not hit.any():
            return
        value = qty @ entry
        cost = value * (COSTS.taker + COSTS.slippage)
        after = np.minimum(floor + flat, at_open) - cost
        paid = qty @ (entry * np.array([h.fee_in if h else 0.0 for h in held]))
        change = after - bal
        # days with a forced close are not counted as trading days: rare, and it errs on the strict side
        bal[hit] += change[hit]
        today[hit] += change[hit] - paid[hit]
        last_trade[hit] = day
        qty[hit] = 0.0
        halted[hit] = True
        dead = hit & (bal <= floor)
        by_max = max_floor >= daily
        finish(dead & by_max, MAX)
        finish(dead & ~by_max, DAILY)
        # near the max-drawdown floor the live guard stops for good: no room is left for another trade
        finish(hit & ~dead & (bal <= max_floor + flat), STOPPED)

    def check_target(prices: np.ndarray) -> None:
        goal = targets[np.minimum(phase, len(targets) - 1)]
        open_loss = np.minimum(0.0, equity(prices) - bal)  # positions still open are closed to end the phase
        counted = credited + np.minimum(today, ch.day_cap * goal) + open_loss
        ok = live() & (counted >= goal) & (good_days + good_today >= ch.min_days)
        if not ok.any():
            return
        final = ok & (phase == len(targets) - 1)
        finish(final, PASSED)
        nxt = ok & ~final
        phase1[nxt & (phase == 0)] = day - np.flatnonzero(nxt & (phase == 0)) + 1
        phase[nxt] += 1
        begin[nxt] = day + 1  # the next phase starts on a fresh balance the next day
        bal[nxt], credited[nxt], today[nxt], good_days[nxt] = init, 0.0, 0.0, 0
        qty[nxt], good_today[nxt], halted[nxt] = 0.0, False, False
        last_trade[nxt] = day + 1

    day = 0
    prev = mk.close[0]
    for i in range(mk.n):
        if i % BARS_PER_DAY == 0:
            day = i // BARS_PER_DAY
            goal = targets[np.minimum(phase, len(targets) - 1)]
            credited += np.minimum(today, ch.day_cap * goal)
            good_days += good_today
            today[:], good_today[:], halted[:] = 0.0, False, False
            idle = live() & (day - last_trade > ch.inactivity_days)
            # no room above the max-drawdown floor: it was our guard that kept the account from trading
            stuck = bal <= max_floor + safety + 0.002 * init
            finish(idle & stuck, STOPPED)
            finish(idle & ~stuck, INACTIVE)
            day_ref = equity(prev[coin])
        if not entries.get(i) and not exits.get(i) and not any(held):
            if i % BARS_PER_DAY == BARS_PER_DAY - 1:
                curve[day] = np.where(live(), bal / init, np.nan)
            prev = mk.close[i]
            continue

        # 1. open positions at the bar's worst prices, never worse than their stop (a gap shows in the exit price)
        if any(held):
            hi, lo = mk.high[i, coin], mk.low[i, coin]
            worst = np.where(side > 0, np.maximum(lo, stop), np.minimum(hi, stop))
            check_floor(equity(worst), equity(mk.open[i, coin]), live())
            if trailing:
                top = np.where(side > 0, np.fmin(hi, best), np.fmax(lo, best))
                np.maximum(day_ref, equity(top), out=day_ref)
        # 2. exits, 3. entries
        for t in exits.get(i, ()):
            if held[t.slot] is t:
                close(t)
        if exits.get(i):  # a stop filled far below its price can take the account through a floor by itself
            eq, daily = equity(prev[coin]), day_ref - daily_lim
            finish(live() & (eq <= max_floor), MAX)
            finish(live() & (eq <= daily), DAILY)
        for t in entries.get(i, ()):
            s = t.slot
            now = prev[coin]
            eq = equity(now)
            floor = np.maximum(day_ref - daily_lim, max_floor)
            open_risk = qty @ np.maximum(0.0, side * (now - stop))
            room = eq - floor - safety - open_risk
            dist = abs(t.entry - t.stop)
            c = mk.col[t.symbol]
            if ch.own_risk is None:
                want = size * min(t.risk * init / (dist + 2 * t.entry * (COSTS.taker + COSTS.slippage)),
                                  max_leverage * init / t.entry)
            else:
                want = size * ch.own_risk * eq / (dist + t.entry * float(ROUND_TRIP_FEE))
            want = want * guard_mult(eq)
            q = np.minimum(want, cap_risk / dist)
            q = np.minimum(q, room / dist)
            q = np.minimum(q, (cap_value - qty @ now) / t.entry)
            if mk.turnover[i, c] < low_turn:
                small = np.array([h is not None and mk.turnover[i, mk.col[h.symbol]] < low_turn for h in held])
                q = np.minimum(q, (low_value - qty @ (now * small)) / t.entry)
            lot = lots.get(t.symbol)
            if lot:
                q = np.floor(np.maximum(q, 0.0) / lot + 1e-9) * lot
            q = np.where(live() & ~halted & (q * t.entry >= MIN_ORDER_USDT), q, 0.0)
            qty[:, s] = q
            bal -= q * t.entry * t.fee_in
            side[s], entry[s], stop[s], coin[s], held[s] = t.side, t.entry, t.stop, c, t
            best[s] = np.nan if t.target is None else t.target
            prev = prev.copy()
            prev[c] = t.entry
            last_trade[q > 0] = day
            if bar_of(t.exit_time) <= i:
                close(t)
        check_target(mk.close[i, coin])
        prev = mk.close[i]
        if i % BARS_PER_DAY == BARS_PER_DAY - 1:
            curve[day] = np.where(live(), equity(prev[coin]) / init, np.nan)

    days = end_day - np.arange(n) + 1
    return Result(starts, status, days, phase, phase1, curve)


# ---- report ------------------------------------------------------------------------------------------


def pool(runs: list[Result]) -> Result:
    """Several replays of the same days as one result, so that every share becomes the average over them."""
    return Result(runs[0].starts.append([r.starts for r in runs[1:]]),
                  *(np.concatenate([getattr(r, k) for r in runs]) for k in ("outcome", "days", "phase", "phase1_days")),
                  np.concatenate([r.curve for r in runs], axis=1))


def _full(res: Result, horizon: int) -> np.ndarray:
    """Starts with `horizon` days of history after them."""
    return np.asarray(res.starts + horizon * DAY <= res.starts.max() + DAY)


def _pct(x: np.ndarray, q: float) -> int | None:
    return int(np.percentile(x, q)) if len(x) else None


def summarize(res: Result, horizon: int = HORIZONS[-1]) -> dict[str, Any]:
    """Shares over the starts that had `horizon` days of history after them, so that recent starts, which had no
    time to finish, do not distort the figures."""
    full = _full(res, horizon)
    out, days = res.outcome[full], res.days[full]
    done = days <= horizon
    passed = (out == PASSED) & done
    failed = (out != PASSED) & (out != RUNNING) & done
    n = int(full.sum())
    pd_days = days[passed]
    return {
        "starts": n, "horizon": horizon,
        "passed": int(passed.sum()), "failed": int(failed.sum()), "unfinished": n - int((passed | failed).sum()),
        "reasons": {OUTCOME[c]: int(((out == c) & failed).sum()) for c in (DAILY, MAX, STOPPED, INACTIVE)},
        "failed_phase1": int((failed & (res.phase[full] == 0)).sum()),
        "days": {"p25": _pct(pd_days, 25), "median": _pct(pd_days, 50), "p75": _pct(pd_days, 75)},
        "phase1_median": _pct(res.phase1_days[full][passed], 50),
        "by_day": [{"days": h, "passed": int((passed & (days <= h)).sum()), "failed": int((failed & (days <= h)).sum())}
                   for h in HORIZONS if h <= horizon],
    }


def by_month(res: Result, horizon: int = HORIZONS[-1]) -> list[dict[str, Any]]:
    """Outcomes by the month the challenge was started in. A start without a full horizon and without an outcome is
    `open`: it is still running at the end of the history."""
    rows: dict[str, dict[str, Any]] = {}
    for d, o, n, full in zip(res.starts, res.outcome, res.days, _full(res, horizon), strict=True):
        r = rows.setdefault(f"{d:%Y-%m}", {"month": f"{d:%Y-%m}", "passed": 0, "failed": 0, "slow": 0, "open": 0})
        if o != RUNNING and n <= horizon:
            r["passed" if o == PASSED else "failed"] += 1
        else:
            r["slow" if full else "open"] += 1
    return list(rows.values())


def report(trades: list[SimTrade], frames: dict[str, pd.DataFrame], rules: Rules, start: pd.Timestamp,
           end: pd.Timestamp, *, book: BookLimits | None = None, current: float = 1.0, ch: Challenge = TWO_STEP,
           sizes: tuple[float, ...] = (0.5, 1.0, 1.5, 2.0), lots: dict[str, float] | None = None,
           orders: int = ORDERS, say: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    """`current`: the size multiplier the prop service runs with now; the monthly figures are for it. Counts add up all
    `orders`; `spread` of a variant is the share of starts passed in each order, from the lowest to the highest."""
    sizes = tuple(sorted({*sizes, current}))
    book = book or BookLimits()
    trades = [t for t in trades if start <= t.entry_time < end]
    books = [main_book(trades, book, k) for k in range(orders)]
    mk = market(frames, start, end)
    horizon = max((h for h in HORIZONS if h <= mk.n // BARS_PER_DAY // 2), default=HORIZONS[0])
    variants, months = [], []
    for k, size in enumerate(sizes):
        runs = []
        for j, taken in enumerate(books):
            runs.append(simulate(taken, mk, rules, ch, size, book.max_leverage, book.max_open, lots))
            if say:
                say(k * orders + j + 1, len(sizes) * orders)
        each = [summarize(r, horizon) for r in runs]
        res = pool(runs)
        variants.append({"size": size, **summarize(res, horizon),
                         "spread": sorted(e["passed"] / e["starts"] if e["starts"] else 0.0 for e in each)})
        if size == current:
            months = by_month(res, horizon)
    per: dict[str, int] = {}
    for t in (t for taken in books for t in taken):
        per[t.code] = per.get(t.code, 0) + 1
    return {"start": start.isoformat(), "end": end.isoformat(), "orders": orders,
            "trades": round(sum(map(len, books)) / orders),
            "trades_by_strategy": {c: round(n / orders) for c, n in per.items()},
            "variants": variants, "months": months}
