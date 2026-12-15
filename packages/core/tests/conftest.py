from datetime import UTC, datetime
from decimal import Decimal as D

import pytest
from swarm_core.domain.models import BookLevel, Instrument, OrderBook, Venue


@pytest.fixture
def btc() -> Instrument:
    return Instrument(
        venue=Venue.BINANCE,
        symbol="BTCUSDT",
        tick_size=D("0.1"),
        lot_size=D("0.001"),
        min_qty=D("0.001"),
        fee_maker=D("0.0002"),
        fee_taker=D("0.0005"),
    )


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


@pytest.fixture
def book(now) -> OrderBook:
    return OrderBook(
        venue=Venue.BINANCE,
        symbol="BTCUSDT",
        ts=now,
        bids=[BookLevel(price=D("99990"), qty=D("0.5")), BookLevel(price=D("99980"), qty=D("1"))],
        asks=[BookLevel(price=D("100010"), qty=D("0.5")), BookLevel(price=D("100020"), qty=D("1"))],
    )
