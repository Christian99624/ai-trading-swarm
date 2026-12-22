"""How large a copied trade may be on a user's account (pure logic).

The user picks the share of equity one trade may lose at its stop-loss and the share the account may lose in a day
(UTC). A trade is opened only if, with every swarm position stopped out, equity stays above the day's floor.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

D = Decimal

LEVERAGE = 5
MAX_TRADE_X = D(2)  # one position's notional ≤ this × equity
MAX_TOTAL_X = D(3)  # all swarm positions' notional ≤ this × equity
MARGIN_SHARE = D("0.9")  # of the available balance
ROUND_TRIP_FEE = D("0.0011")  # two taker fees
MAX_LATE = D("0.25")  # the price may have run this share of the stop distance away from the main entry


@dataclass(frozen=True)
class Instrument:
    lot: Decimal
    min_qty: Decimal
    max_qty: Decimal
    min_value: Decimal
    tick: Decimal


@dataclass(frozen=True)
class Room:
    equity: Decimal
    available: Decimal
    day_start: Decimal
    daily_loss_pct: Decimal
    open_risk: Decimal  # loss if every swarm position is stopped out now
    gross: Decimal  # notional of the swarm's positions

    @property
    def left(self) -> Decimal:
        return self.equity - self.day_start * (1 - self.daily_loss_pct / 100) - self.open_risk


def floor_lot(q: Decimal, lot: Decimal) -> Decimal:
    return (q / lot).to_integral_value(rounding=ROUND_DOWN) * lot


def size(room: Room, risk_pct: Decimal, long: bool, entry: Decimal, stop: Decimal | None, take: Decimal | None,
         price: Decimal, inst: Instrument) -> tuple[Decimal, str]:
    """(quantity, "") or (0, why the trade is skipped)."""
    sign = 1 if long else -1
    if not stop or price <= 0 or (entry - stop) * sign <= 0:
        return D(0), "у сделки нет стоп-лосса"
    if (price - stop) * sign <= 0:
        return D(0), "цена уже прошла стоп-лосс"
    if take and (take - price) * sign <= 0:
        return D(0), "цена уже дошла до цели"
    planned = abs(entry - stop)
    if (price - entry) * sign > planned * MAX_LATE:
        return D(0), "цена ушла слишком далеко от входа роя"
    if room.left <= 0:
        return D(0), "дневной лимит потерь"
    loss = max(planned, abs(price - stop)) + price * ROUND_TRIP_FEE
    q, why = min(
        (room.equity * risk_pct / 100 / loss, ""),
        (room.left / loss, "дневной лимит потерь"),
        (room.equity * MAX_TRADE_X / price, ""),
        ((room.equity * MAX_TOTAL_X - room.gross) / price, "достигнут общий объём позиций"),
        (room.available * MARGIN_SHARE * LEVERAGE / price, "не хватает свободных средств"),
        (inst.max_qty, ""), key=lambda c: c[0])
    q = floor_lot(max(q, D(0)), inst.lot)
    if q <= 0 or q < inst.min_qty or q * price < inst.min_value:
        return D(0), why or "объём меньше минимального на Bybit"
    return q, ""
