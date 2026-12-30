"""Bybit v5 linear-perpetual market-data adapter (public endpoints, no API key needed)."""

from __future__ import annotations

import asyncio
import time
from collections import deque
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
from swarm_core.domain.models import TIMEFRAMES, Candle, DerivativesSnapshot, Instrument, OrderBook, Venue

log = structlog.get_logger(__name__)

REST = "https://api.bybit.com"
WS_LINEAR = "wss://stream.bybit.com/v5/public/linear"
KLINE_LIMIT = 1000
SYMBOLS_PER_WS = 5
BOOK_EMIT_S = 0.25  # Bybit pushes orderbook.50 every 20 ms; the platform needs a fresh book, not every delta
TICKER_EMIT_S = 1.0
SLICE_S = 0.02  # messages that already arrived are read without a pause: longer than this in a row, others get a turn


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

    async def _get(self, path: str, params: dict) -> list:
        """GET a V5 endpoint and return result.list; retries rate limits / transient errors with backoff."""
        delay = 1.0
        for attempt in range(6):
            r = await self.http.get(path, params=params)
            if r.status_code in (403, 429) or r.status_code >= 500:
                err = f"HTTP {r.status_code}"
            else:
                r.raise_for_status()
                body = r.json()
                if body.get("retCode") == 0:
                    return (body.get("result") or {}).get("list") or []
                err = f"retCode {body.get('retCode')}: {body.get('retMsg')}"
            if attempt == 5:
                raise RuntimeError(f"Bybit {path} {params.get('symbol', '')}: {err}")
            log.warning("bybit_rest_retry", path=path, symbol=params.get("symbol"), error=err, wait_s=delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 20)
        return []

    async def instruments(self, symbols: list[str]) -> list[Instrument]:
        out = []
        for s in symbols:
            items = await self._get("/v5/market/instruments-info", {"category": "linear", "symbol": s.upper()})
            out += [parse.instrument(i, self.fee_maker, self.fee_taker) for i in items]
        return out

    async def candles(
        self, symbol: str, timeframe: str, start: datetime, end: datetime | None = None
    ) -> list[Candle]:
        step = TIMEFRAMES[timeframe] * 1000
        cursor = int(start.timestamp() * 1000) // step * step  # off the bar grid, a bar is lost at every page edge
        end_ms = int((end or datetime.now(UTC)).timestamp() * 1000)
        out: dict[int, Candle] = {}
        while cursor < end_ms:
            batch_end = min(end_ms, cursor + step * (KLINE_LIMIT - 1))
            rows = await self._get("/v5/market/kline", {
                "category": "linear", "symbol": symbol, "interval": parse.INTERVALS[timeframe],
                "start": cursor, "end": batch_end, "limit": KLINE_LIMIT,
            })
            for row in rows:  # newest first
                out[int(row[0])] = parse.kline_rest(symbol, timeframe, row)
            cursor = batch_end + step
        now_ms = datetime.now(UTC).timestamp() * 1000
        return [out[k] for k in sorted(out) if k + step <= now_ms]

    async def stream(self, symbols: list[str], timeframes: list[str]) -> AsyncIterator[MarketEvent]:
        """One WebSocket per `SYMBOLS_PER_WS` symbols, all feeding one queue, so a slow consumer never stops the
        sockets from being read (Bybit drops a connection whose reader falls behind: close code 1006)."""
        syms = [s.upper() for s in symbols]
        queue = EventQueue()
        groups = [syms[i:i + SYMBOLS_PER_WS] for i in range(0, len(syms), SYMBOLS_PER_WS)]
        tasks = [asyncio.create_task(self._ws(g, timeframes, queue, n)) for n, g in enumerate(groups)]
        tasks.append(asyncio.create_task(_report_backlog(queue, "bybit")))
        try:
            while True:
                yield await queue.get()
        finally:
            for t in tasks:
                t.cancel()

    async def _ws(self, syms: list[str], timeframes: list[str], queue: EventQueue, n: int) -> None:
        args = [f"orderbook.{self.depth}.{s}" for s in syms]
        args += [f"publicTrade.{s}" for s in syms]
        args += [f"tickers.{s}" for s in syms]
        args += [f"allLiquidation.{s}" for s in syms]
        args += [f"kline.{parse.INTERVALS[tf]}.{s}" for s in syms for tf in timeframes]
        async for ws in reconnecting(WS_LINEAR, name=f"bybit{n}"):
            state = _State(syms)
            # Bybit caps args per request; subscribe in chunks of 10
            for i in range(0, len(args), 10):
                await ws.send(orjson.dumps({"op": "subscribe", "args": args[i : i + 10]}).decode())
            pinger = asyncio.create_task(_ping(ws))
            turn = Turn()
            try:
                async for raw in ws:
                    await turn.share()
                    msg = orjson.loads(raw)
                    topic = msg.get("topic")
                    if not topic:
                        if msg.get("success") is False:
                            log.error("bybit.subscribe_failed", msg=msg)
                        continue
                    try:
                        for ev in _route(msg, topic, state):
                            queue.put(ev)
                    except _Resync:
                        log.warning("bybit.book_gap", topic=topic)
                        break  # reconnect -> fresh snapshots
                    except (KeyError, ValueError) as e:
                        log.warning("bybit.parse_error", topic=topic, error=str(e))
            except websockets.ConnectionClosed as e:
                log.warning("bybit.ws_closed", group=n, code=e.code)
            finally:
                pinger.cancel()

    async def positioning(self, symbol: str, limit: int = 3) -> list[dict]:
        """Bybit account long/short ratio (buyRatio / sellRatio of accounts) per 5m period."""
        out = []
        for item in await self._get("/v5/market/account-ratio", {"category": "linear", "symbol": symbol,
                                                                  "period": "5min", "limit": limit}):
            buy, sell = Decimal(item["buyRatio"]), Decimal(item["sellRatio"])
            out.append({"ts": datetime.fromtimestamp(int(item["timestamp"]) / 1000, UTC),
                        "ls_account": (buy / sell).quantize(Decimal("1E-8")) if sell > 0 else None})
        return sorted(out, key=lambda r: r["ts"])

    async def funding_history(self, symbol: str, end: datetime | None = None, limit: int = 200
                              ) -> list[tuple[datetime, float]]:
        """Settled funding rates, the newest first, up to and including `end`."""
        q: dict = {"category": "linear", "symbol": symbol, "limit": limit}
        if end is not None:
            q["endTime"] = int(end.timestamp() * 1000)
        return [(parse.ms(r["fundingRateTimestamp"]), float(r["fundingRate"]))
                for r in await self._get("/v5/market/funding/history", q)]

    async def aclose(self) -> None:
        await self.http.aclose()


class EventQueue:
    """Events for one consumer. A book, a ticker or a forming candle that still waits is replaced by the newer one
    (it keeps its place), so a busy consumer gets the latest price instead of working through old ones.
    Trades, liquidations and each bar's final candle are all kept."""

    def __init__(self) -> None:
        self._order: deque[object] = deque()
        self._latest: dict[object, MarketEvent] = {}
        self._ready = asyncio.Event()

    @staticmethod
    def _key(ev: MarketEvent) -> object:
        if isinstance(ev, OrderBook | DerivativesSnapshot):
            return type(ev), ev.symbol
        if isinstance(ev, Candle):
            return Candle, ev.symbol, ev.timeframe, ev.ts
        return object()

    def put(self, ev: MarketEvent) -> None:
        key = self._key(ev)
        if key not in self._latest:
            self._order.append(key)
        self._latest[key] = ev
        self._ready.set()

    async def get(self) -> MarketEvent:
        while not self._order:
            self._ready.clear()
            await self._ready.wait()
        return self._latest.pop(self._order.popleft())

    def qsize(self) -> int:
        return len(self._order)


class Turn:
    """Gives the event loop to the others once a run of work has lasted SLICE_S.

    Awaiting something that is already there never leaves the task. After a short hold-up one socket read brings
    thousands of messages, and working through them in one go stopped the service for 2 to 5 s (30.12.2026)."""

    def __init__(self) -> None:
        self.began = time.monotonic()

    async def share(self) -> None:
        if time.monotonic() - self.began >= SLICE_S:
            await asyncio.sleep(0)
            self.began = time.monotonic()


class _Resync(Exception):
    pass


async def _ping(ws) -> None:
    while True:
        await asyncio.sleep(20)
        await ws.send('{"op":"ping"}')


class _State:
    """Per-connection books and tickers. Deltas are applied as they come; the full book and the ticker are only
    emitted every BOOK_EMIT_S / TICKER_EMIT_S per symbol (the rest of the platform reads the latest one)."""

    def __init__(self, syms: list[str]) -> None:
        self.books = {s: parse.LocalBook(s) for s in syms}
        self.tickers = parse.TickerState()
        self.book_at: dict[str, float] = {}
        self.ticker_at: dict[str, float] = {}

    @staticmethod
    def due(store: dict[str, float], key: str, every: float) -> bool:
        now = time.monotonic()
        if now - store.get(key, -1e9) >= every:
            store[key] = now
            return True
        return False


def _route(msg, topic: str, st: _State):
    data, ts = msg["data"], int(msg["ts"])
    kind = topic.split(".", 1)[0]
    if kind == "orderbook":
        book = st.books[data["s"]]
        if not book.apply(msg["type"], data):
            raise _Resync
        if st.due(st.book_at, data["s"], BOOK_EMIT_S) or msg["type"] == "snapshot":
            yield book.snapshot(parse.ms(int(msg.get("cts", ts))))
    elif kind == "publicTrade":
        for item in data:
            yield parse.public_trade(item)
    elif kind == "tickers":
        snap = st.tickers.apply(data, ts)
        if st.due(st.ticker_at, data["symbol"], TICKER_EMIT_S):
            yield snap
    elif kind == "allLiquidation":
        for item in data:
            yield parse.liquidation(item)
    elif kind == "kline":
        for item in data:
            yield parse.kline_ws(topic, item)


async def _report_backlog(queue: EventQueue, name: str) -> None:
    while True:
        await asyncio.sleep(60)
        if queue.qsize() > 1000:
            log.warning(f"{name}.backlog", events=queue.qsize())
