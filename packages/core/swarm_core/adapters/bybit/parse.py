"""Pure parsers: Bybit v5 (linear) payloads -> domain models."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from swarm_core.domain.models import (
    Candle,
    DerivativesSnapshot,
    Instrument,
    Liquidation,
    OrderBook,
    Side,
    Trade,
    Venue,
)

V = Venue.BYBIT

# our timeframe -> bybit interval
INTERVALS = {"1m": "1", "3m": "3", "5m": "5", "15m": "15", "30m": "30", "1h": "60", "4h": "240", "1d": "D"}
TF_BY_INTERVAL = {v: k for k, v in INTERVALS.items()}


def ms(t: int | str) -> datetime:
    return datetime.fromtimestamp(int(t) / 1000, tz=UTC)


def kline_rest(symbol: str, timeframe: str, row: list[str]) -> Candle:
    # [startTime, open, high, low, close, volume, turnover]
    return Candle(
        venue=V, symbol=symbol, timeframe=timeframe, ts=ms(row[0]),
        open=Decimal(row[1]), high=Decimal(row[2]), low=Decimal(row[3]), close=Decimal(row[4]),
        volume=Decimal(row[5]), closed=True,
    )


def kline_ws(topic: str, item: dict[str, Any]) -> Candle:
    _, interval, symbol = topic.split(".")
    return Candle(
        venue=V, symbol=symbol, timeframe=TF_BY_INTERVAL[interval], ts=ms(item["start"]),
        open=Decimal(item["open"]), high=Decimal(item["high"]), low=Decimal(item["low"]),
        close=Decimal(item["close"]), volume=Decimal(item["volume"]), closed=bool(item["confirm"]),
    )


def public_trade(item: dict[str, Any]) -> Trade:
    return Trade(
        venue=V, symbol=item["s"], ts=ms(item["T"]), price=Decimal(item["p"]), qty=Decimal(item["v"]),
        side=Side.BUY if item["S"] == "Buy" else Side.SELL, trade_id=str(item["i"]),
    )


def liquidation(item: dict[str, Any]) -> Liquidation:
    # S = side of the liquidated *position*: Buy -> a long was liquidated -> sell order
    return Liquidation(
        venue=V, symbol=item["s"], ts=ms(item["T"]),
        side=Side.SELL if item["S"] == "Buy" else Side.BUY,
        price=Decimal(item["p"]), qty=Decimal(item["v"]),
    )


class LocalBook:
    """Maintains a Bybit order book from snapshot + delta messages."""

    def __init__(self, symbol: str) -> None:
        self.symbol = symbol
        self.bids: dict[Decimal, Decimal] = {}
        self.asks: dict[Decimal, Decimal] = {}
        self.update_id: int | None = None

    def apply(self, msg_type: str, data: dict[str, Any]) -> bool:
        """Returns False when a gap is detected (caller must resubscribe)."""
        u = int(data["u"])
        if msg_type == "snapshot" or u == 1:
            self.bids.clear()
            self.asks.clear()
        elif self.update_id is None:
            return False
        for side, book in (("b", self.bids), ("a", self.asks)):
            for p, q in data.get(side, []):
                price, qty = Decimal(p), Decimal(q)
                if qty == 0:
                    book.pop(price, None)
                else:
                    book[price] = qty
        self.update_id = u
        return True

    def snapshot(self, ts: datetime, depth: int = 50) -> OrderBook:
        # one validation of plain values: a third cheaper than building every level by itself
        return OrderBook.model_validate({
            "venue": V, "symbol": self.symbol, "ts": ts,
            "bids": [{"price": p, "qty": q} for p, q in sorted(self.bids.items(), reverse=True)[:depth]],
            "asks": [{"price": p, "qty": q} for p, q in sorted(self.asks.items())[:depth]],
        })


class TickerState:
    """Bybit tickers stream sends a snapshot then partial deltas; merge them."""

    def __init__(self) -> None:
        self.fields: dict[str, dict[str, str]] = {}

    def apply(self, data: dict[str, Any], ts: int) -> DerivativesSnapshot:
        sym = data["symbol"]
        cur = self.fields.setdefault(sym, {})
        cur.update({k: v for k, v in data.items() if v not in (None, "")})

        def d(key: str) -> Decimal | None:
            return Decimal(cur[key]) if key in cur else None

        return DerivativesSnapshot(
            venue=V, symbol=sym, ts=ms(ts), open_interest=d("openInterest"),
            funding_rate=d("fundingRate"), mark_price=d("markPrice"), index_price=d("indexPrice"),
        )


def instrument(item: dict[str, Any], fee_maker: Decimal, fee_taker: Decimal) -> Instrument:
    return Instrument(
        venue=V, symbol=item["symbol"], tick_size=Decimal(item["priceFilter"]["tickSize"]),
        lot_size=Decimal(item["lotSizeFilter"]["qtyStep"]),
        min_qty=Decimal(item["lotSizeFilter"]["minOrderQty"]),
        fee_maker=fee_maker, fee_taker=fee_taker,
    )
