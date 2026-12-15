"""Paper-trading matching engine.

Fills are computed against the *real* order book and trade tape received from the venue.
Nothing here generates prices: if there is no book, a market order is rejected.

Rules
-----
* Market orders walk the opposite side of the book level by level (taker fee).
* A limit order that is marketable on arrival fills as taker up to its limit price;
  the rest of it rests on the book.
* A resting limit order fills as maker only when a real trade prints *strictly through*
  its price (conservative: touching the price is not enough because our queue position
  is unknown). Fill size is capped by the printed trade size.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_DOWN, Decimal
from uuid import UUID

from swarm_core.domain.models import (
    BookLevel,
    Instrument,
    OrderBook,
    OrderType,
    Side,
    Trade,
)


class PaperRejected(Exception):
    pass


@dataclass(frozen=True)
class SimFill:
    price: Decimal
    qty: Decimal
    fee: Decimal
    liquidity: str  # maker | taker
    slippage_bps: Decimal
    ts: datetime


@dataclass
class RestingOrder:
    order_id: UUID
    side: Side
    price: Decimal
    remaining: Decimal
    fills: list[SimFill] = field(default_factory=list)


def round_qty(qty: Decimal, instrument: Instrument) -> Decimal:
    steps = (qty / instrument.lot_size).to_integral_value(rounding=ROUND_DOWN)
    return steps * instrument.lot_size


def _walk(
    levels: list[BookLevel],
    side: Side,
    qty: Decimal,
    limit: Decimal | None,
) -> list[tuple[Decimal, Decimal]]:
    """Consume ``qty`` from ``levels`` (best first). Returns [(price, qty), ...]."""
    out: list[tuple[Decimal, Decimal]] = []
    left = qty
    for lvl in levels:
        if left <= 0:
            break
        if limit is not None:
            if side is Side.BUY and lvl.price > limit:
                break
            if side is Side.SELL and lvl.price < limit:
                break
        take = min(left, lvl.qty)
        if take > 0:
            out.append((lvl.price, take))
            left -= take
    return out


def _slippage_bps(side: Side, price: Decimal, reference: Decimal) -> Decimal:
    if reference == 0:
        return Decimal(0)
    diff = (price - reference) if side is Side.BUY else (reference - price)
    return (diff / reference * Decimal(10_000)).quantize(Decimal("0.01"))


def execute_on_arrival(
    *,
    side: Side,
    order_type: OrderType,
    qty: Decimal,
    limit_price: Decimal | None,
    book: OrderBook | None,
    instrument: Instrument,
    now: datetime,
    max_book_age_s: float = 5.0,
) -> tuple[list[SimFill], Decimal]:
    """Execute the marketable part of a new order.

    Returns (fills, remaining_qty). For market orders an unfilled remainder means the
    visible book was too thin and the remainder is canceled by the caller.
    """
    if book is None:
        raise PaperRejected("no live order book for instrument")
    age = (now - book.ts).total_seconds()
    if age > max_book_age_s:
        raise PaperRejected(f"order book is stale ({age:.1f}s old)")
    if order_type is OrderType.LIMIT and limit_price is None:
        raise PaperRejected("limit order without price")

    levels = book.asks if side is Side.BUY else book.bids
    if not levels:
        raise PaperRejected("empty book side")
    reference = levels[0].price
    limit = limit_price if order_type is OrderType.LIMIT else None

    fills: list[SimFill] = []
    for price, q in _walk(levels, side, qty, limit):
        fee = price * q * instrument.fee_taker
        fills.append(
            SimFill(
                price=price,
                qty=q,
                fee=fee,
                liquidity="taker",
                slippage_bps=_slippage_bps(side, price, reference),
                ts=now,
            )
        )
    filled = sum((f.qty for f in fills), Decimal(0))
    return fills, qty - filled


def match_resting(order: RestingOrder, trade: Trade, instrument: Instrument) -> SimFill | None:
    """Try to fill a resting limit order against one real trade print."""
    if order.remaining <= 0:
        return None
    crossed = (order.side is Side.BUY and trade.price < order.price) or (
        order.side is Side.SELL and trade.price > order.price
    )
    if not crossed:
        return None
    q = min(order.remaining, trade.qty)
    fill = SimFill(
        price=order.price,
        qty=q,
        fee=order.price * q * instrument.fee_maker,
        liquidity="maker",
        slippage_bps=Decimal(0),
        ts=trade.ts,
    )
    order.remaining -= q
    order.fills.append(fill)
    return fill


def vwap(fills: list[SimFill]) -> Decimal | None:
    total = sum((f.qty for f in fills), Decimal(0))
    if total == 0:
        return None
    return sum((f.price * f.qty for f in fills), Decimal(0)) / total
