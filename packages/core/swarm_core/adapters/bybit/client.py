"""Bybit v5 linear-perpetual market-data adapter (public endpoints, no API key needed)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from decimal import Decimal

import httpx
import orjson
import structlog
import websockets

from swarm_core.adapters.base import MarketDataAdapter, MarketEvent
from swarm_core.adapters.bybit import parse
from swarm_core.adapters.ws import reconnecting
from swarm_core.domain.models import TIMEFRAMES, Candle, Instrument, Venue

log = structlog.get_logger(__name__)

REST = "https://api.bybit.com"
WS_LINEAR = "wss://stream.bybit.com/v5/public/linear"
KLINE_LIMIT = 1000


class BybitLinear(MarketDataAdapter):
    venue = Venue.BYBIT

    def __init__(
        self,
        fee_maker: Decimal = Decimal("0.0002"),
        fee_taker: Decimal = Decimal("0.00055"),
        depth: int = 50,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.fee_maker, self.fee_taker = fee_maker, fee_taker
        self.depth = depth
        self.http = http or httpx.AsyncClient(base_url=REST, timeout=10)

    async def instruments(self, symbols: list[str]) -> list[Instrument]:
        out = []
        for s in symbols:
            r = await self.http.get(
                "/v5/market/instruments-info", params={"category": "linear", "symbol": s.upper()}
            )
            r.raise_for_status()
            out += [parse.instrument(i, self.fee_maker, self.fee_taker) for i in r.json()["result"]["list"]]
        return out

    async def candles(
        self, symbol: str, timeframe: str, start: datetime, end: datetime | None = None
    ) -> list[Candle]:
        step = TIMEFRAMES[timeframe] * 1000
        cursor = int(start.timestamp() * 1000)
        end_ms = int((end or datetime.now(UTC)).timestamp() * 1000)
        out: dict[int, Candle] = {}
        while cursor < end_ms:
            batch_end = min(end_ms, cursor + step * (KLINE_LIMIT - 1))
            r = await self.http.get(
                "/v5/market/kline",
                params={
                    "category": "linear", "symbol": symbol, "interval": parse.INTERVALS[timeframe],
                    "start": cursor, "end": batch_end, "limit": KLINE_LIMIT,
                },
            )
            r.raise_for_status()
            for row in r.json()["result"]["list"]:  # newest first
                out[int(row[0])] = parse.kline_rest(symbol, timeframe, row)
            cursor = batch_end + step
        now_ms = datetime.now(UTC).timestamp() * 1000
        return [out[k] for k in sorted(out) if k + step <= now_ms]

    async def stream(self, symbols: list[str], timeframes: list[str]) -> AsyncIterator[MarketEvent]:
        syms = [s.upper() for s in symbols]
        args = [f"orderbook.{self.depth}.{s}" for s in syms]
        args += [f"publicTrade.{s}" for s in syms]
        args += [f"tickers.{s}" for s in syms]
        args += [f"allLiquidation.{s}" for s in syms]
        args += [f"kline.{parse.INTERVALS[tf]}.{s}" for s in syms for tf in timeframes]

        async for ws in reconnecting(WS_LINEAR, name="bybit"):
            books = {s: parse.LocalBook(s) for s in syms}
            tickers = parse.TickerState()
            # Bybit caps args per request; subscribe in chunks of 10
            for i in range(0, len(args), 10):
                await ws.send(orjson.dumps({"op": "subscribe", "args": args[i : i + 10]}).decode())
            pinger = asyncio.create_task(_ping(ws))
            try:
                async for raw in ws:
                    msg = orjson.loads(raw)
                    topic = msg.get("topic")
                    if not topic:
                        if msg.get("success") is False:
                            log.error("bybit.subscribe_failed", msg=msg)
                        continue
                    try:
                        for ev in _route(msg, topic, books, tickers):
                            yield ev
                    except _Resync:
                        log.warning("bybit.book_gap", topic=topic)
                        break  # reconnect -> fresh snapshots
                    except (KeyError, ValueError) as e:
                        log.warning("bybit.parse_error", topic=topic, error=str(e))
            except websockets.ConnectionClosed as e:
                log.warning("bybit.ws_closed", code=e.code)
            finally:
                pinger.cancel()

    async def aclose(self) -> None:
        await self.http.aclose()


class _Resync(Exception):
    pass


async def _ping(ws) -> None:
    while True:
        await asyncio.sleep(20)
        await ws.send('{"op":"ping"}')


def _route(msg, topic: str, books, tickers):
    data, ts = msg["data"], int(msg["ts"])
    kind = topic.split(".", 1)[0]
    if kind == "orderbook":
        book = books[data["s"]]
        if not book.apply(msg["type"], data):
            raise _Resync
        yield book.snapshot(parse.ms(int(msg.get("cts", ts))))
    elif kind == "publicTrade":
        for item in data:
            yield parse.public_trade(item)
    elif kind == "tickers":
        yield tickers.apply(data, ts)
    elif kind == "allLiquidation":
        for item in data:
            yield parse.liquidation(item)
    elif kind == "kline":
        for item in data:
            yield parse.kline_ws(topic, item)
