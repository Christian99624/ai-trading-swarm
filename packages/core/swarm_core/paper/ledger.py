"""Account ledger for paper trading: net positions (one-way mode), balance, PnL, fees.

Linear USDT-margined contracts: PnL = (exit - entry) * qty * sign.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from swarm_core.domain.models import Side


@dataclass
class PositionState:
    symbol_key: str  # venue:symbol
    qty: Decimal = Decimal(0)  # signed: >0 long, <0 short
    avg_entry: Decimal = Decimal(0)
    realized_pnl: Decimal = Decimal(0)
    fees: Decimal = Decimal(0)

    @property
    def side(self) -> Side | None:
        if self.qty > 0:
            return Side.BUY
        if self.qty < 0:
            return Side.SELL
        return None

    def unrealized(self, mark: Decimal) -> Decimal:
        if self.qty == 0:
            return Decimal(0)
        return (mark - self.avg_entry) * self.qty

    def notional(self, mark: Decimal) -> Decimal:
        return abs(self.qty) * mark


@dataclass
class FillResult:
    realized_pnl: Decimal
    closed_qty: Decimal
    opened_qty: Decimal
    position_closed: bool


@dataclass
class Ledger:
    starting_balance: Decimal
    balance: Decimal = Decimal(0)  # cash: start + realized pnl - fees
    positions: dict[str, PositionState] = field(default_factory=dict)
    total_fees: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if self.balance == 0:
            self.balance = self.starting_balance

    def position(self, key: str) -> PositionState:
        if key not in self.positions:
            self.positions[key] = PositionState(symbol_key=key)
        return self.positions[key]

    def apply_fill(
        self, key: str, side: Side, qty: Decimal, price: Decimal, fee: Decimal
    ) -> FillResult:
        pos = self.position(key)
        signed = qty * side.sign
        realized = Decimal(0)
        closed = Decimal(0)
        opened = Decimal(0)

        if pos.qty == 0 or (pos.qty > 0) == (signed > 0):
            # opening or adding in the same direction
            new_qty = pos.qty + signed
            pos.avg_entry = (pos.avg_entry * abs(pos.qty) + price * qty) / abs(new_qty)
            pos.qty = new_qty
            opened = qty
        else:
            # reducing, closing or flipping
            closed = min(qty, abs(pos.qty))
            direction = Decimal(1) if pos.qty > 0 else Decimal(-1)
            realized = (price - pos.avg_entry) * closed * direction
            pos.qty += closed * side.sign
            remainder = qty - closed
            if pos.qty == 0:
                pos.avg_entry = Decimal(0)
            if remainder > 0:
                pos.qty = remainder * side.sign
                pos.avg_entry = price
                opened = remainder

        pos.realized_pnl += realized
        pos.fees += fee
        self.total_fees += fee
        self.balance += realized - fee
        return FillResult(
            realized_pnl=realized,
            closed_qty=closed,
            opened_qty=opened,
            position_closed=closed > 0 and pos.qty == 0,
        )

    def equity(self, marks: dict[str, Decimal]) -> Decimal:
        upnl = sum(
            (p.unrealized(marks[k]) for k, p in self.positions.items() if p.qty and k in marks),
            Decimal(0),
        )
        return self.balance + upnl

    def gross_exposure(self, marks: dict[str, Decimal]) -> Decimal:
        return sum(
            (p.notional(marks[k]) for k, p in self.positions.items() if p.qty and k in marks),
            Decimal(0),
        )

    def open_position_count(self) -> int:
        return sum(1 for p in self.positions.values() if p.qty != 0)
