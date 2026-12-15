from datetime import UTC, datetime
from decimal import Decimal as D

from swarm_core.domain.models import Side, Trade, Venue
from swarm_core.indicators.flow import FlowAggregator


def tr(sec: int, side: Side, qty: str) -> Trade:
    return Trade(venue=Venue.BINANCE, symbol="BTCUSDT", ts=datetime(2026, 1, 1, 0, 0, tzinfo=UTC).replace(
        minute=sec // 60, second=sec % 60), price=D("1"), qty=D(qty), side=side, trade_id=str(sec))


def test_delta_and_cvd_roll_over_minutes():
    agg = FlowAggregator("binance", "BTCUSDT")
    assert agg.add(tr(1, Side.BUY, "2")) is None
    assert agg.add(tr(30, Side.SELL, "0.5")) is None
    bar = agg.add(tr(61, Side.SELL, "3"))
    assert bar is not None and bar.delta == D("1.5") and bar.cvd == D("1.5")
    bar2 = agg.add(tr(125, Side.BUY, "1"))
    assert bar2.delta == D("-3") and bar2.cvd == D("-1.5")
    assert agg.current.cvd == D("-0.5")
    assert agg.add(tr(10, Side.BUY, "100")) is None  # late trade ignored
