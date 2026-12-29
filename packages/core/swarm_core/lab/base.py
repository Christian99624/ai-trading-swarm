"""Strategy module interface.

A lab strategy turns candles into a `Plan`: entry orders (side, order type, price, stop loss, take profit)
plus exit rules (exit signals, ROI table, trailing stop, time stop, forced flat). The same plan drives the
backtester and the live paper adapter, so a strategy cannot behave differently in research and in trading.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from swarm_core.lab.data import resample


class Signal(StrEnum):
    LONG = "LONG"
    SHORT = "SHORT"
    HOLD = "HOLD"


@dataclass(frozen=True)
class Trailing:
    """freqtrade trailing stop. `positive`: trail distance once profit exceeds `offset` (ratios)."""

    positive: float | None = None
    offset: float = 0.0
    only_offset_is_reached: bool = False


@dataclass
class ExitRules:
    stoploss: float | None = None  # fraction of entry, e.g. 0.10 = 10% adverse move (freqtrade style)
    roi: dict[int, float] | None = None  # minutes in trade -> minimal profit ratio (freqtrade minimal_roi)
    trailing: Trailing | None = None
    exit_profit_only: bool = False  # exit signals act only while the trade is in profit
    ignore_roi_if_entry_signal: bool = False
    time_stop_bars: int | None = None  # close at the bar close after N bars in the trade
    exit_min_bars: int = 0  # exit signals ignored during the first N bars


@dataclass
class Order:
    i: int  # bar index whose close produced the order; it can fill from bar i+1
    side: int  # +1 long, -1 short
    kind: str = "market"  # market (next open) | stop | limit
    price: float | None = None  # trigger / limit price for stop and limit orders
    sl: float | None = None  # absolute stop loss
    tp: float | None = None  # absolute take profit
    ttl: int = 1  # bars a stop/limit order stays working
    relative: bool = True  # market orders: shift sl/tp by (fill - signal close) so distances are kept
    tag: str = ""
    group: str | None = None  # e.g. the trading day, for Plan.max_per_group
    dyn_tp: bool = False  # target follows Plan.tp_line (value of the previous closed bar)


@dataclass
class Plan:
    orders: list[Order]
    exit_long: np.ndarray  # bool per bar: close longs at the next open
    exit_short: np.ndarray
    flat: np.ndarray  # bool per bar: close any position at this bar's close (end of session)
    entry_long: np.ndarray | None = None  # raw entry signals, for ignore_roi_if_entry_signal
    entry_short: np.ndarray | None = None
    exit_long_if_profit: np.ndarray | None = None  # exits that apply only while in profit
    exit_short_if_profit: np.ndarray | None = None
    tp_line: np.ndarray | None = None  # moving target, e.g. session VWAP
    max_per_group: int | None = None  # at most N trades per Order.group
    extra: dict[str, Any] = field(default_factory=dict)


class Data:
    """Candles for one symbol at several timeframes, all cut to the same window."""

    def __init__(self, base: pd.DataFrame, base_tf: str = "5m", frames: dict[str, pd.DataFrame] | None = None):
        self.base_tf = base_tf
        self._f: dict[str, pd.DataFrame] = {base_tf: base, **(frames or {})}
        self.funding: pd.Series | None = None  # settled rates by settlement time, for strategies that need them

    def get(self, tf: str) -> pd.DataFrame:
        if tf not in self._f:
            self._f[tf] = resample(self._f[self.base_tf], tf)
        return self._f[tf]


def no_bars(n: int) -> np.ndarray:
    return np.zeros(n, dtype=bool)


def orders_from_signals(df: pd.DataFrame, long: np.ndarray, short: np.ndarray | None = None,
                        sl: Callable[[int, int], float | None] | None = None,
                        tp: Callable[[int, int], float | None] | None = None, tag: str = "") -> list[Order]:
    """Market orders at the next open for every bar with an entry signal."""
    out: list[Order] = []
    long = np.nan_to_num(np.asarray(long, dtype=float)).astype(bool)
    short = no_bars(len(df)) if short is None else np.nan_to_num(np.asarray(short, dtype=float)).astype(bool)
    for i in np.flatnonzero(long | short):
        side = 1 if long[i] else -1
        out.append(Order(i=int(i), side=side, sl=sl(i, side) if sl else None, tp=tp(i, side) if tp else None,
                         tag=tag))
    return out


class LabStrategy:
    code: ClassVar[str]
    name: ClassVar[str]
    source: ClassVar[str]  # repository and path of the original
    license: ClassVar[str]
    timeframe: ClassVar[str]
    market: ClassVar[str] = "crypto"  # crypto: as published; adapted: written for CME futures, ported
    sides: ClassVar[str] = "long"  # long | both
    warmup: ClassVar[int] = 300  # bars of history the plan needs
    exits: ClassVar[ExitRules] = ExitRules()
    sizing: ClassVar[str] = "risk"  # risk: 1% of equity to the stop; notional: full allocation (no stop)
    summary: ClassVar[str] = ""  # original entry/exit logic, in Russian, for the dashboard
    original: ClassVar[dict[str, str]] = {}  # entry, exit, sl_tp, sizing, data as found in the source
    deviations: ClassVar[list[str]] = []  # every place this port differs from the original
    variant_of: ClassVar[str | None] = None  # improved variants point at the original's code
    improvement: ClassVar[str] = ""  # what the variant changes, in Russian

    def plan(self, data: Data) -> Plan:
        raise NotImplementedError

    live_limits: ClassVar[bool] = False  # True: `pending` gives the resting orders, so it can trade live
    # True: live, a market entry becomes a limit at the signal close for the next bar (maker fee instead of
    # taker; backtested on 2024-26: same trades, 0-6% unfilled, higher PF for every strategy that sets it)
    limit_entry: ClassVar[bool] = False
    needs_funding: ClassVar[bool] = False  # reads Data.funding

    def pending(self, data: Data) -> list[Order]:
        """Stop/limit orders that would rest during the bar after the last closed one (live trading of strategies
        whose plan only knows an order once the next bar has touched it). Default: none."""
        return []

    def frame(self, data: Data) -> pd.DataFrame:
        return data.get(self.timeframe)

    def meta(self) -> dict[str, Any]:
        e = self.exits
        return {
            "code": self.code, "name": self.name, "source": self.source, "license": self.license,
            "timeframe": self.timeframe, "market": self.market, "sides": self.sides, "sizing": self.sizing,
            "summary": self.summary, "original": self.original, "deviations": self.deviations,
            "variant_of": self.variant_of, "improvement": self.improvement,
            "exits": {"stoploss": e.stoploss, "roi": e.roi, "trailing": e.trailing.__dict__ if e.trailing else None,
                      "exit_profit_only": e.exit_profit_only, "time_stop_bars": e.time_stop_bars},
        }
