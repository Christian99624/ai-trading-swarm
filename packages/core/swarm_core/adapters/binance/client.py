"""Binance USD-M Futures market-data adapter (public endpoints, no API key needed).

WebSocket routing follows Binance's split endpoints: order-book streams on ``/public``,
klines, trades, mark price and liquidations on ``/market``.
"""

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
from swarm_core.adapters.binance import parse
from swarm_core.adapters.ws import reconnecting
from swarm_core.domain.models import TIMEFRAMES, Candle, Instrument, Venue

log = structlog.get_logger(__name__)

REST = "https://fapi.binance.com"
WS_PUBLIC = "wss://fstream.binance.com/public/stream"
WS_MARKET = "wss://fstream.binance.com/market/stream"
KLINE_LIMIT = 1500


class BinanceFutures(MarketDataAdapter):
    venue = Venue.BINANCE

    def __init__(
        self,
        fee_maker: Decimal = Decimal("0.0002"),
        fee_taker: Decimal = Decimal("0.0005"),
        depth_levels: int = 20,
        oi_poll_s: float = 30.0,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.fee_maker, self.fee_taker = fee_maker, fee_taker
        self.depth_levels = depth_levels
        self.oi_poll_s = oi_poll_s
        self.http = http or httpx.AsyncClient(base_url=REST, timeout=10)

    async def instruments(self, symbols: list[str]) -> list[Instrument]:
        r = await self.http.get("/fapi/v1/exchangeInfo")
        r.raise_for_status()
        wanted = {s.upper() for s in symbols}
        return [
            parse.instrument(s, self.fee_maker, self.fee_taker)
            for s in r.json()["symbols"]
            if s["symbol"] in wanted
        ]

    async def candles(
        self, symbol: str, timeframe: str, start: datetime, end: datetime | None = None
    ) -> list[Candle]:
        out: list[Candle] = []
        cursor = int(start.timestamp() * 1000)
        end_ms = int(end.timestamp() * 1000) if end else None
        step = TIMEFRAMES[timeframe] * 1000
        while True:
            params: dict[str, str | int] = {
                "symbol": symbol, "interval": timeframe, "startTime": cursor, "limit": KLINE_LIMIT,
            }
            if end_ms:
                params["endTime"] = end_ms
            r = await self.http.get("/fapi/v1/klines", params=params)
            r.raise_for_status()
            rows = r.json()
            if not rows:
                break
            out.extend(parse.kline_rest(symbol, timeframe, row) for row in rows)
            cursor = int(rows[-1][0]) + step
            if len(rows) < KLINE_LIMIT or (end_ms and cursor > end_ms):
                break
        # drop the still-forming candle
        now_ms = datetime.now().timestamp() * 1000
        return [c for c in out if c.ts.timestamp() * 1000 + step <= now_ms]

    def _urls(self, symbols: list[str], timeframes: list[str]) -> tuple[str, str]:
        syms = [s.lower() for s in symbols]
        public = [f"{s}@depth{self.depth_levels}@500ms" for s in syms]  # a fresh book, not every 100 ms
        market = [f"{s}@aggTrade" for s in syms]
        market += [f"{s}@markPrice@1s" for s in syms]
        market += [f"{s}@forceOrder" for s in syms]
        market += [f"{s}@kline_{tf}" for s in syms for tf in timeframes]
        return (
            f"{WS_PUBLIC}?streams={'/'.join(public)}",
            f"{WS_MARKET}?streams={'/'.join(market)}",
        )

    async def _ws(self, url: str, queue: asyncio.Queue[MarketEvent]) -> None:
        async for ws in reconnecting(url, name="binance"):
            try:
                async for raw in ws:
                    msg = orjson.loads(raw)
                    stream, data = msg.get("stream"), msg.get("data")
                    if not stream or data is None:
                        continue
                    try:
                        ev = parse.route(stream, data)
                    except (KeyError, ValueError) as e:
                        log.warning("binance.parse_error", stream=stream, error=str(e))
                        continue
                    if ev is not None:
                        queue.put_nowait(ev)  # never block the socket reader: a stalled reader gets dropped
            except websockets.ConnectionClosed as e:
                log.warning("binance.ws_closed", url=url[:60], code=e.code)

    async def _poll_oi(self, symbols: list[str], queue: asyncio.Queue[MarketEvent]) -> None:
        while True:
            for s in symbols:
                try:
                    r = await self.http.get("/fapi/v1/openInterest", params={"symbol": s})
                    r.raise_for_status()
                    queue.put_nowait(parse.open_interest(r.json()))
                except httpx.HTTPError as e:
                    log.warning("binance.oi_error", symbol=s, error=str(e))
            await asyncio.sleep(self.oi_poll_s)

    async def stream(self, symbols: list[str], timeframes: list[str]) -> AsyncIterator[MarketEvent]:
        queue: asyncio.Queue[MarketEvent] = asyncio.Queue()
        public, market = self._urls(symbols, timeframes)
        tasks = [
            asyncio.create_task(self._ws(public, queue)),
            asyncio.create_task(self._ws(market, queue)),
            asyncio.create_task(self._poll_oi([s.upper() for s in symbols], queue)),
        ]
        try:
            while True:
                yield await queue.get()
        finally:
            for t in tasks:
                t.cancel()

    async def positioning(self, symbol: str, limit: int = 3) -> list[dict]:
        """Binance futures data endpoints (5m periods, last 30 days available)."""
        rows: dict[int, dict] = {}
        for path, key, field in (("/futures/data/globalLongShortAccountRatio", "longShortRatio", "ls_account"),
                                 ("/futures/data/topLongShortPositionRatio", "longShortRatio", "ls_top_position"),
                                 ("/futures/data/takerlongshortRatio", "buySellRatio", "taker_buy_sell")):
            r = await self.http.get(path, params={"symbol": symbol, "period": "5m", "limit": limit})
            r.raise_for_status()
            for item in r.json():
                ts = int(item["timestamp"])
                rows.setdefault(ts, {"ts": datetime.fromtimestamp(ts / 1000, UTC)})[field] = Decimal(str(item[key]))
        return [rows[k] for k in sorted(rows)]

    async def aclose(self) -> None:
        await self.http.aclose()
