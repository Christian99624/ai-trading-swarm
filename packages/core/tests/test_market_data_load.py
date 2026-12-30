"""Quotes stay fresh when the consumer or the database is slow."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from swarm_core.adapters.bybit import client
from swarm_core.adapters.bybit.client import EventQueue
from swarm_core.bus import streams as S
from swarm_core.domain.models import BookLevel, Candle, OrderBook, Side, Trade, Venue

from services.market_data.main import MarketDataService, shares

T0 = datetime(2026, 12, 22, 10, tzinfo=UTC)


def book(sym: str, sec: int) -> OrderBook:
    lv = [BookLevel(price=D(100), qty=D(1))]
    return OrderBook(venue=Venue.BYBIT, symbol=sym, ts=T0 + timedelta(seconds=sec), bids=lv, asks=lv)


def candle(minute: int, close: str, closed: bool = False) -> Candle:
    return Candle(venue=Venue.BYBIT, symbol="BTCUSDT", timeframe="1m", ts=T0 + timedelta(minutes=minute),
                  open=D(1), high=D(9), low=D(1), close=D(close), volume=D(1), closed=closed)


def trade(i: int) -> Trade:
    return Trade(venue=Venue.BYBIT, symbol="BTCUSDT", ts=T0, price=D(1), qty=D(1), side=Side.BUY, trade_id=str(i))


async def drain(q: EventQueue) -> list:
    return [await q.get() for _ in range(q.qsize())]


async def test_a_waiting_quote_is_replaced_by_the_newer_one():
    q = EventQueue()
    for ev in (book("BTCUSDT", 1), trade(1), book("ETHUSDT", 1), book("BTCUSDT", 2), trade(2)):
        q.put(ev)
    out = await drain(q)
    assert [type(e).__name__ for e in out] == ["OrderBook", "Trade", "OrderBook", "Trade"]
    assert out[0].ts == T0 + timedelta(seconds=2)
    q.put(book("BTCUSDT", 3))  # taken events leave nothing behind
    assert (await q.get()).ts == T0 + timedelta(seconds=3) and q.qsize() == 0


async def test_every_final_candle_is_kept():
    q = EventQueue()
    for c in (candle(0, "2"), candle(0, "3", closed=True), candle(1, "4"), candle(1, "5")):
        q.put(c)
    assert [(c.closed, c.close) for c in await drain(q)] == [(True, D(3)), (False, D(5))]


async def test_get_waits_for_an_event():
    q = EventQueue()
    task = asyncio.create_task(q.get())
    await asyncio.sleep(0)
    q.put(trade(7))
    assert (await asyncio.wait_for(task, 1)).trade_id == "7"


class SlowRedis:
    """Pipelines are recorded; each round trip waits until ``open`` is set."""

    def __init__(self):
        self.open, self.sent, self.trips = asyncio.Event(), [], 0

    def pipeline(self, transaction=False):
        outer, cmds = self, []

        class Pipe:
            def set(self, key, value, ex=None):
                cmds.append((key, value))

            def xadd(self, stream, fields, maxlen=0, approximate=True):
                cmds.append((stream, S.loads(fields["data"])))

            async def execute(self):
                outer.trips += 1
                await outer.open.wait()
                outer.sent += cmds

        return Pipe()


def service(monkeypatch) -> tuple[MarketDataService, SlowRedis]:
    m, r = MarketDataService(), SlowRedis()
    monkeypatch.setattr(m.bus, "r", r)
    return m, r


async def test_quotes_do_not_wait_for_redis(monkeypatch):
    m, r = service(monkeypatch)
    m.on_event(book("BTCUSDT", 1))
    stuck = asyncio.create_task(m.out.flush())
    await asyncio.sleep(0)
    assert r.trips == 1 and not r.sent  # Redis hangs
    for i in range(3):  # the feed goes on
        m.on_event(trade(i))
    for sec in (2, 3):
        m.on_event(book("BTCUSDT", sec))
    for close in ("4", "5"):
        m.on_event(candle(0, close))
    r.open.set()
    await stuck
    r.sent.clear()
    await m.out.flush()
    assert r.trips == 2 and len(m.out) == 0
    by = {k: [v for key, v in r.sent if key == k] for k, _ in r.sent}
    assert S.loads(by[S.book_key("bybit", "BTCUSDT")][0])["ts"].endswith("10:00:03Z")
    assert [c["close"] for c in by[S.MD_CANDLES]] == ["5"]  # only the newest
    assert [t["trade_id"] for t in by[S.MD_TRADES]] == ["0", "1", "2"]  # every trade, in order


async def test_a_long_backlog_is_sent_in_parts(monkeypatch):
    m, r = service(monkeypatch)
    r.open.set()
    for i in range(4500):
        m.on_event(trade(i))
    await m.out.flush()
    assert r.trips == 3
    assert [v["trade_id"] for k, v in r.sent if k == S.MD_TRADES] == [str(i) for i in range(4500)]


async def test_a_failed_round_trip_keeps_what_was_not_sent(monkeypatch):
    m, r = service(monkeypatch)
    r.open.set()
    for i in range(4500):
        m.on_event(trade(i))
    ok, r.open = r.open, SimpleNamespace(wait=AsyncMock(side_effect=ConnectionError))
    with pytest.raises(ConnectionError):
        await m.out.flush()
    r.open = ok
    m.on_event(trade(4500))
    await m.out.flush()
    # the failed round trip carried one flow bar and 1999 trades
    assert [v["trade_id"] for k, v in r.sent if k == S.MD_TRADES] == [str(i) for i in range(1999, 4501)]


async def test_a_failed_round_trip_keeps_the_latest_values(monkeypatch):
    m, r = service(monkeypatch)
    ok = r.open

    async def refused():
        m.out.set("price", "2", ex=60)  # newer than the one on its way
        m.out.unset("heartbeat")
        raise ConnectionError

    for key in ("price", "book", "heartbeat"):
        m.out.set(key, "1", ex=60)
    r.open = SimpleNamespace(wait=refused)
    with pytest.raises(ConnectionError):
        await m.out.flush()
    r.open = ok
    r.open.set()
    await m.out.flush()
    assert sorted((k, int(v)) for k, v in r.sent) == [("book", 1), ("price", 2)]


async def test_a_venue_is_retried_when_redis_is_down_too(monkeypatch):
    m, r = service(monkeypatch)
    r.delete = AsyncMock(side_effect=ConnectionError)
    tries = []

    async def fails(name):
        tries.append(name)
        if len(tries) == 2:
            raise asyncio.CancelledError
        raise RuntimeError("down")

    monkeypatch.setattr(m, "_run_venue_once", fails)
    monkeypatch.setattr("services.market_data.main.asyncio.sleep", AsyncMock())
    with pytest.raises(asyncio.CancelledError):
        await m.run_venue("bybit")
    assert len(tries) == 2


async def test_a_waiting_heartbeat_does_not_outlive_its_venue(monkeypatch):
    m, r = service(monkeypatch)
    r.open.set()
    r.delete = AsyncMock()

    async def fails(name):
        m.out.set(S.heartbeat_key(name), "1", ex=30)
        raise RuntimeError("down")

    monkeypatch.setattr(m, "_run_venue_once", fails)
    task = asyncio.create_task(m.run_venue("bybit"))
    while not r.delete.await_count:  # noqa: ASYNC110
        await asyncio.sleep(0)
    task.cancel()
    await m.out.flush()
    assert not r.sent


async def test_quotes_do_not_wait_for_the_database(monkeypatch):
    m, r = service(monkeypatch)
    r.open.set()
    stored = asyncio.Event()

    async def publish(stream, payload, kind="", maxlen=0):
        r.sent.append((stream, S.loads(S.dumps(payload))))

    async def slow_store(candles):
        await stored.wait()

    monkeypatch.setattr(m.bus, "publish", publish)
    monkeypatch.setattr(m, "upsert_candles", slow_store)
    writer = asyncio.create_task(m.writer())
    m.on_event(candle(0, "2"))
    m.on_event(candle(0, "3", closed=True))  # the waiting forming version is dropped
    m.on_event(candle(1, "4"))  # must not overtake the bar before it
    m.on_event(book("BTCUSDT", 1))
    await m.out.flush()
    assert [s for s, _ in r.sent if s.startswith("md.")] == [S.MD_BOOK]
    stored.set()
    while m._closing:  # noqa: ASYNC110
        await asyncio.sleep(0)
    m.on_event(candle(1, "5"))
    await m.out.flush()
    writer.cancel()
    assert [(p["closed"], p["close"]) for s, p in r.sent if s == S.MD_CANDLES] == [(True, "3"), (False, "5")]


async def test_reading_a_backlog_leaves_turns_for_the_others(monkeypatch):
    """Messages that already arrived never make the reader wait, so it has to step aside by itself."""
    class Socket:
        async def send(self, _):
            pass

        def __aiter__(self):
            return self.messages()

        async def messages(self):
            for u in range(1, 4000):
                yield orjson.dumps({"topic": "orderbook.50.BTCUSDT", "type": "delta" if u > 1 else "snapshot", "ts": u,
                                    "data": {"s": "BTCUSDT", "u": u, "b": [[str(100 + u % 50), "1"]] * 50,
                                             "a": [[str(200 + u % 50), "1"]] * 50}})
            done.set()
            await asyncio.sleep(60)

    async def sockets(*_, **__):
        yield Socket()

    done, longest = asyncio.Event(), 0.0
    monkeypatch.setattr(client, "reconnecting", sockets)
    task = asyncio.create_task(client.BybitLinear()._ws(["BTCUSDT"], [], EventQueue(), 0))
    last, turns = time.monotonic(), 0
    while not done.is_set():
        await asyncio.sleep(0)
        turns, now = turns + 1, time.monotonic()
        longest, last = max(longest, now - last), now
    task.cancel()
    assert turns > 3 and longest < 0.5


def test_every_coin_goes_to_exactly_one_process():
    coins = [f"C{i}" for i in range(5)]
    assert shares(coins, 2) == [["C0", "C2", "C4"], ["C1", "C3"]]
    assert shares(coins, 1) == [coins] and shares(coins[:1], 2) == [["C0"]]
