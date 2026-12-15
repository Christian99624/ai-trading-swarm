from datetime import timedelta
from decimal import Decimal as D
from uuid import uuid4

import pytest
from swarm_core.domain.models import OrderType, Side, Trade, Venue
from swarm_core.paper.matching import (
    PaperRejected,
    RestingOrder,
    execute_on_arrival,
    match_resting,
    vwap,
)


def test_market_buy_walks_book_and_pays_taker_fee(btc, book, now):
    fills, rest = execute_on_arrival(
        side=Side.BUY, order_type=OrderType.MARKET, qty=D("0.8"), limit_price=None,
        book=book, instrument=btc, now=now,
    )
    assert rest == 0
    assert [(f.price, f.qty) for f in fills] == [(D("100010"), D("0.5")), (D("100020"), D("0.3"))]
    assert fills[0].fee == D("100010") * D("0.5") * D("0.0005")
    assert fills[1].slippage_bps == D("1.00")  # 10 / 100010 * 1e4 ~ 0.9999
    assert vwap(fills) == (D("100010") * D("0.5") + D("100020") * D("0.3")) / D("0.8")


def test_market_order_thin_book_leaves_remainder(btc, book, now):
    fills, rest = execute_on_arrival(
        side=Side.SELL, order_type=OrderType.MARKET, qty=D("2"), limit_price=None,
        book=book, instrument=btc, now=now,
    )
    assert rest == D("0.5")
    assert sum(f.qty for f in fills) == D("1.5")


def test_marketable_limit_stops_at_limit(btc, book, now):
    fills, rest = execute_on_arrival(
        side=Side.BUY, order_type=OrderType.LIMIT, qty=D("1"), limit_price=D("100015"),
        book=book, instrument=btc, now=now,
    )
    assert sum(f.qty for f in fills) == D("0.5")
    assert rest == D("0.5")


def test_rejects_without_book_or_stale_book(btc, book, now):
    with pytest.raises(PaperRejected):
        execute_on_arrival(side=Side.BUY, order_type=OrderType.MARKET, qty=D("1"),
                           limit_price=None, book=None, instrument=btc, now=now)
    with pytest.raises(PaperRejected, match="stale"):
        execute_on_arrival(side=Side.BUY, order_type=OrderType.MARKET, qty=D("1"),
                           limit_price=None, book=book, instrument=btc,
                           now=now + timedelta(seconds=30))


def test_resting_limit_fills_only_when_trade_prints_through(btc, now):
    order = RestingOrder(order_id=uuid4(), side=Side.BUY, price=D("99900"), remaining=D("1"))
    touch = Trade(venue=Venue.BINANCE, symbol="BTCUSDT", ts=now, price=D("99900"),
                  qty=D("5"), side=Side.SELL, trade_id="1")
    assert match_resting(order, touch, btc) is None
    through = touch.model_copy(update={"price": D("99899.9"), "qty": D("0.4"), "trade_id": "2"})
    fill = match_resting(order, through, btc)
    assert fill is not None and fill.qty == D("0.4") and fill.liquidity == "maker"
    assert fill.price == D("99900")
    assert order.remaining == D("0.6")
