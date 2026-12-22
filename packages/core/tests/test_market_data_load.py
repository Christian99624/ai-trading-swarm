"""Quotes stay fresh when the consumer or the database is slow."""

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from swarm_core.adapters.bybit.client import EventQueue
from swarm_core.bus import streams as S
from swarm_core.domain.models import BookLevel, Candle, OrderBook, Side, Trade, Venue

from services.market_data.main import MarketDataService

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


async def test_quotes_do_not_wait_for_the_database(monkeypatch):
    m = MarketDataService()
    sent: list = []
    stored = asyncio.Event()

    async def publish(stream, payload, kind="", maxlen=0):
        sent.append((stream, payload))

    async def set_json(key, value, ex=None):
        pass

    async def slow_store(candles):
        await stored.wait()

    monkeypatch.setattr(m.bus, "publish", publish)
    monkeypatch.setattr(m.bus, "set_json", set_json)
    monkeypatch.setattr(m, "upsert_candles", slow_store)
    writer = asyncio.create_task(m.writer())
    await m.on_event(candle(0, "3", closed=True))
    await m.on_event(candle(1, "4"))  # must not overtake the bar before it
    await asyncio.wait_for(m.on_event(book("BTCUSDT", 1)), 1)
    assert [s for s, _ in sent] == [S.MD_BOOK]
    stored.set()
    while m._closing:  # noqa: ASYNC110
        await asyncio.sleep(0)
    await m.on_event(candle(1, "5"))
    writer.cancel()
    assert [(p.closed, p.close) for s, p in sent if s == S.MD_CANDLES] == [(True, D(3)), (False, D(5))]
