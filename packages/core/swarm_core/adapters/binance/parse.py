"""Pure parsers: Binance USD-M Futures payloads -> domain models."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from swarm_core.domain.models import (
    BookLevel,
    Candle,
    DerivativesSnapshot,
    Instrument,
    Liquidation,
    OrderBook,
    Side,
    Trade,
    Venue,
)

V = Venue.BINANCE


def ms(t: int | str) -> datetime:
    return datetime.fromtimestamp(int(t) / 1000, tz=UTC)


def kline_rest(symbol: str, timeframe: str, row: list[Any]) -> Candle:
    # [openTime, o, h, l, c, v, closeTime, quoteVol, trades, takerBuyBase, takerBuyQuote, _]
    return Candle(
        venue=V, symbol=symbol, timeframe=timeframe, ts=ms(row[0]),
        open=Decimal(row[1]), high=Decimal(row[2]), low=Decimal(row[3]), close=Decimal(row[4]),
        volume=Decimal(row[5]), trades=int(row[8]), buy_volume=Decimal(row[9]), closed=True,
    )


def kline_ws(data: dict[str, Any]) -> Candle:
    k = data["k"]
    return Candle(
        venue=V, symbol=k["s"], timeframe=k["i"], ts=ms(k["t"]),
        open=Decimal(k["o"]), high=Decimal(k["h"]), low=Decimal(k["l"]), close=Decimal(k["c"]),
        volume=Decimal(k["v"]), trades=int(k["n"]), buy_volume=Decimal(k["V"]), closed=bool(k["x"]),
    )


def agg_trade(data: dict[str, Any]) -> Trade:
    # m = buyer is the maker -> the taker sold
    return Trade(
        venue=V, symbol=data["s"], ts=ms(data["T"]), price=Decimal(data["p"]),
        qty=Decimal(data["q"]), side=Side.SELL if data["m"] else Side.BUY, trade_id=str(data["a"]),
    )


def partial_depth(data: dict[str, Any]) -> OrderBook:
    return OrderBook(
        venue=V, symbol=data["s"], ts=ms(data["E"]),
        bids=[BookLevel(price=Decimal(p), qty=Decimal(q)) for p, q in data["b"] if Decimal(q) > 0],
        asks=[BookLevel(price=Decimal(p), qty=Decimal(q)) for p, q in data["a"] if Decimal(q) > 0],
    )


def mark_price(data: dict[str, Any]) -> DerivativesSnapshot:
    return DerivativesSnapshot(
        venue=V, symbol=data["s"], ts=ms(data["E"]), mark_price=Decimal(data["p"]),
        index_price=Decimal(data["i"]), funding_rate=Decimal(data["r"]),
    )


def open_interest(data: dict[str, Any]) -> DerivativesSnapshot:
    return DerivativesSnapshot(
        venue=V, symbol=data["symbol"], ts=ms(data["time"]),
        open_interest=Decimal(data["openInterest"]),
    )


def force_order(data: dict[str, Any]) -> Liquidation:
    o = data["o"]
    return Liquidation(
        venue=V, symbol=o["s"], ts=ms(o["T"]), side=Side(o["S"].lower()),
        price=Decimal(o["ap"]) if Decimal(o["ap"]) > 0 else Decimal(o["p"]),
        qty=Decimal(o["z"]) if Decimal(o["z"]) > 0 else Decimal(o["q"]),
    )


def instrument(sym: dict[str, Any], fee_maker: Decimal, fee_taker: Decimal) -> Instrument:
    filters = {f["filterType"]: f for f in sym["filters"]}
    lot = filters["LOT_SIZE"]
    return Instrument(
        venue=V, symbol=sym["symbol"], tick_size=Decimal(filters["PRICE_FILTER"]["tickSize"]),
        lot_size=Decimal(lot["stepSize"]), min_qty=Decimal(lot["minQty"]),
        fee_maker=fee_maker, fee_taker=fee_taker,
    )


def route(stream: str, data: dict[str, Any]):
    """Dispatch a combined-stream message by its stream name."""
    if "@kline_" in stream:
        return kline_ws(data)
    if stream.endswith("@aggTrade"):
        return agg_trade(data)
    if "@depth" in stream:
        return partial_depth(data)
    if "@markPrice" in stream:
        return mark_price(data)
    if stream.endswith("@forceOrder"):
        return force_order(data)
    return None
