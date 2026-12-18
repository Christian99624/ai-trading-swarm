"""Bar-level backtester for lab plans.

Fill model (pessimistic, no lookahead):
- signals are evaluated on a closed bar; market orders fill at the next bar's open plus slippage;
- stop orders fill at the trigger (or the open if the bar gaps through it) plus slippage;
- limit orders fill at the limit price when the bar trades through it, without slippage (maker fee);
- inside a bar the stop loss is checked before the take profit; a stop gapped through fills at the open;
- on the entry bar of a stop/limit order only the stop loss can trigger (the target needs a later bar),
  because the bar's high and low cannot be ordered in time;
- exit signals close at the next bar's open; time stops and end-of-session exits close at the bar close.

Costs: taker fee on market/stop fills and on stop-loss and signal exits, maker fee on limit fills, ROI and
take-profit exits; slippage on every taker fill. Defaults follow Binance USD-M: 0.05% / 0.02%.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd

from swarm_core.lab.base import ExitRules, Order, Plan
from swarm_core.lab.indicators import TF_SECONDS


@dataclass(frozen=True)
class Costs:
    taker: float = 0.0005
    maker: float = 0.0002
    slippage: float = 0.0002  # fraction of price on taker fills

    @staticmethod
    def zero() -> Costs:
        return Costs(0.0, 0.0, 0.0)


@dataclass(slots=True)  # a 3m test holds hundreds of thousands of these
class TradeRec:
    symbol: str
    side: int
    signal_time: pd.Timestamp
    entry_time: pd.Timestamp
    exit_time: pd.Timestamp
    entry: float  # fill price incl. slippage
    exit: float
    stop: float | None  # initial stop loss (absolute)
    target: float | None
    reason: str
    fee_rate_in: float
    fee_rate_out: float
    bars: int
    tag: str = ""

    @property
    def gross_per_unit(self) -> float:
        return self.side * (self.exit - self.entry)

    @property
    def net_per_unit(self) -> float:
        return self.gross_per_unit - self.fee_rate_in * self.entry - self.fee_rate_out * self.exit

    @property
    def risk_per_unit(self) -> float | None:
        return abs(self.entry - self.stop) if self.stop is not None and self.stop != self.entry else None

    @property
    def planned_rr(self) -> float | None:
        r = self.risk_per_unit
        return abs(self.target - self.entry) / r if r and self.target is not None else None

    def as_dict(self) -> dict:
        d = asdict(self)
        for k in ("signal_time", "entry_time", "exit_time"):
            d[k] = d[k].isoformat()
        return d


def roi_threshold(roi: dict[int, float], minutes: float) -> float | None:
    """freqtrade minimal_roi: the entry with the largest key <= minutes in trade."""
    best_k = -1
    val = None
    for k, v in roi.items():
        k = int(k)
        if k <= minutes and k > best_k:
            best_k, val = k, v
    return val


def simulate(df: pd.DataFrame, plan: Plan, exits: ExitRules, tf: str, symbol: str = "",
             costs: Costs | None = None, start: pd.Timestamp | None = None,
             times: dict[int, pd.Timestamp] | None = None) -> list[TradeRec]:
    """`times`: pass the same dict to two runs over the same candles to share the timestamps of their trades."""
    costs = costs or Costs()
    times = {} if times is None else times

    def at(i: int) -> pd.Timestamp:  # one object per bar: timestamps are most of the memory of a long 3m test
        if i not in times:
            times[i] = idx[i]
        return times[i]

    o = df["open"].to_numpy(float)
    h = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    idx = df.index
    n = len(df)
    bar_min = TF_SECONDS[tf] / 60
    first = int(idx.searchsorted(start)) if start is not None else 0
    orders = sorted((od for od in plan.orders if od.i >= first - 1), key=lambda od: od.i)
    exl, exs, flat = plan.exit_long, plan.exit_short, plan.flat
    exlp = plan.exit_long_if_profit
    exsp = plan.exit_short_if_profit
    enl = plan.entry_long
    ens = plan.entry_short
    trades: list[TradeRec] = []
    per_group: dict[str, int] = {}
    k = 0  # next order
    i = 0
    while k < len(orders):
        od: Order = orders[k]
        k += 1
        i0 = od.i + 1
        if i0 >= n or i0 < i:  # an order raised while a trade was open is skipped (one position at a time)
            continue
        if od.group is not None and plan.max_per_group and per_group.get(od.group, 0) >= plan.max_per_group:
            continue
        # ---- fill
        fill_i = None
        fill = 0.0
        fee_in = costs.taker
        if od.kind == "market":
            fill_i, fill = i0, o[i0] * (1 + od.side * costs.slippage)
        else:
            for j in range(i0, min(n, i0 + od.ttl)):
                p = od.price
                if od.kind == "stop":
                    if od.side > 0 and h[j] >= p:
                        fill_i, fill = j, max(p, o[j]) * (1 + costs.slippage)
                    elif od.side < 0 and low[j] <= p:
                        fill_i, fill = j, min(p, o[j]) * (1 - costs.slippage)
                else:  # limit
                    if od.side > 0 and low[j] <= p:
                        fill_i, fill, fee_in = j, min(p, o[j]), costs.maker
                    elif od.side < 0 and h[j] >= p:
                        fill_i, fill, fee_in = j, max(p, o[j]), costs.maker
                if fill_i is not None:
                    break
                if flat[j]:
                    break
        if fill_i is None:
            continue
        side = od.side
        ref = c[od.i] if od.kind == "market" else od.price
        shift = (fill - ref) if (od.kind == "market" and od.relative) else 0.0
        stop = od.sl + shift if od.sl is not None else None
        if stop is None and exits.stoploss is not None:
            stop = fill * (1 - side * exits.stoploss)
        target = od.tp + shift if od.tp is not None else None
        init_stop = stop
        cur_stop = stop
        peak = fill  # best price since entry (for trailing)
        exit_px = None
        reason = ""
        j = fill_i
        fee_out = costs.taker
        while j < n:
            same_bar = j == fill_i
            # 1. stop loss (gap through -> open)
            if cur_stop is not None:
                if side > 0 and low[j] <= cur_stop:
                    exit_px = (min(cur_stop, o[j]) if not same_bar or od.kind == "market" else cur_stop)
                    exit_px *= 1 - costs.slippage
                    reason = "stop_loss" if cur_stop == init_stop else "trailing_stop"
                elif side < 0 and h[j] >= cur_stop:
                    exit_px = (max(cur_stop, o[j]) if not same_bar or od.kind == "market" else cur_stop)
                    exit_px *= 1 + costs.slippage
                    reason = "stop_loss" if cur_stop == init_stop else "trailing_stop"
            if exit_px is not None:
                break
            entered_this_bar_by_order = same_bar and od.kind != "market"
            if od.dyn_tp and plan.tp_line is not None and j > 0:
                line = plan.tp_line[j - 1]
                target = float(line) if line == line else target
            # 2. take profit (limit)
            if target is not None and not entered_this_bar_by_order:
                if side > 0 and h[j] >= target:
                    exit_px, reason, fee_out = max(target, o[j]) if not same_bar else target, "take_profit", costs.maker
                elif side < 0 and low[j] <= target:
                    exit_px, reason, fee_out = min(target, o[j]) if not same_bar else target, "take_profit", costs.maker
                if exit_px is not None:
                    break
            # 3. ROI table (freqtrade): minutes since entry measured at this bar's open
            if exits.roi and not entered_this_bar_by_order:
                mins = (j - fill_i) * bar_min
                thr = roi_threshold(exits.roi, mins)
                skip = exits.ignore_roi_if_entry_signal and (
                    (side > 0 and enl is not None and enl[j]) or (side < 0 and ens is not None and ens[j]))
                if thr is not None and not skip:
                    roi_px = fill * (1 + side * thr)
                    if side > 0 and h[j] >= roi_px:
                        exit_px, reason, fee_out = max(roi_px, o[j]) if j > fill_i else roi_px, "roi", costs.maker
                    elif side < 0 and low[j] <= roi_px:
                        exit_px, reason, fee_out = min(roi_px, o[j]) if j > fill_i else roi_px, "roi", costs.maker
                    if exit_px is not None:
                        break
            # 4. bar-close rules
            held = j - fill_i + 1
            if flat[j]:
                exit_px, reason = c[j] * (1 - side * costs.slippage), "session_close"
                break
            if exits.time_stop_bars and held >= exits.time_stop_bars:
                exit_px, reason = c[j] * (1 - side * costs.slippage), "time_stop"
                break
            # 5. exit signals -> next open
            if held > exits.exit_min_bars and j + 1 < n:
                sig = exl[j] if side > 0 else exs[j]
                in_profit = side * (c[j] - fill) > 0
                if sig and (not exits.exit_profit_only or in_profit):
                    exit_px, reason = o[j + 1] * (1 - side * costs.slippage), "exit_signal"
                    j += 1
                    break
                sigp = (exlp if side > 0 else exsp)
                if sigp is not None and sigp[j] and in_profit:
                    exit_px, reason = o[j + 1] * (1 - side * costs.slippage), "exit_signal"
                    j += 1
                    break
            # 6. trailing stop update from this closed bar (used from the next bar on)
            tr = exits.trailing
            if tr is not None and cur_stop is not None:
                peak = max(peak, h[j]) if side > 0 else min(peak, low[j])
                profit = side * (peak / fill - 1)
                dist = None
                if tr.positive is not None and profit > tr.offset:
                    dist = tr.positive
                elif not tr.only_offset_is_reached and exits.stoploss is not None:
                    dist = exits.stoploss
                if dist is not None:
                    new = peak * (1 - side * dist)
                    if (side > 0 and new > cur_stop) or (side < 0 and new < cur_stop):
                        cur_stop = new
            j += 1
        if exit_px is None:  # data ended: close at the last close
            j = n - 1
            exit_px, reason = c[j], "end_of_data"
        if od.group is not None:
            per_group[od.group] = per_group.get(od.group, 0) + 1
        trades.append(TradeRec(symbol=symbol, side=side, signal_time=at(od.i), entry_time=at(int(fill_i)),
                               exit_time=at(int(min(j, n - 1))), entry=float(fill), exit=float(exit_px),
                               stop=float(init_stop) if init_stop is not None else None,
                               target=float(target) if target is not None else None, reason=reason,
                               fee_rate_in=fee_in, fee_rate_out=fee_out, bars=int(j - fill_i + 1), tag=od.tag))
        # first bar a new order may fill on: an exit at the open of bar j frees bar j itself
        i = j if reason == "exit_signal" else j + 1
    return trades
