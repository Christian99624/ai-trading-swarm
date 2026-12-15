"""Order-flow aggregation from the live trade tape: per-minute delta and cumulative CVD."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from swarm_core.domain.models import Side, Trade


@dataclass
class FlowBar:
    venue: str
    symbol: str
    ts: datetime  # minute start
    buy_volume: Decimal = Decimal(0)
    sell_volume: Decimal = Decimal(0)
    cvd: Decimal = Decimal(0)  # cumulative delta at bar close (session-relative)

    @property
    def delta(self) -> Decimal:
        return self.buy_volume - self.sell_volume


class FlowAggregator:
    """Feed trades in time order; returns the finished bar whenever a minute rolls over.

    CVD is cumulative since the aggregator started (the venue does not provide a canonical
    origin); consumers compare its slope, not its absolute level.
    """

    def __init__(self, venue: str, symbol: str) -> None:
        self.venue, self.symbol = venue, symbol
        self.current: FlowBar | None = None
        self._cvd_closed = Decimal(0)

    def add(self, t: Trade) -> FlowBar | None:
        minute = t.ts.replace(second=0, microsecond=0)
        finished: FlowBar | None = None
        if self.current is None:
            self.current = FlowBar(self.venue, self.symbol, minute)
        elif minute > self.current.ts:
            finished = self.current
            self._cvd_closed += finished.delta
            finished.cvd = self._cvd_closed
            self.current = FlowBar(self.venue, self.symbol, minute)
        elif minute < self.current.ts:
            return None  # late trade for an already closed bar: ignore
        if t.side is Side.BUY:
            self.current.buy_volume += t.qty
        else:
            self.current.sell_volume += t.qty
        self.current.cvd = self._cvd_closed + self.current.delta
        return finished
