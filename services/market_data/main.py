"""Market Data Engine: venue connectors -> normalization -> TimescaleDB + Redis bus.

Run: python -m services.market_data.main
"""

from __future__ import annotations

import asyncio
import multiprocessing
import time
from collections.abc import Awaitable
from datetime import UTC, datetime, timedelta
from functools import partial

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from swarm_core import stall
from swarm_core.adapters.base import MarketDataAdapter
from swarm_core.adapters.binance.client import BinanceFutures
from swarm_core.adapters.bybit.client import BybitLinear
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.models import (
    CandleRow,
    DerivativesMetricRow,
    FlowBarRow,
    InstrumentRow,
    LiquidationRow,
    PositioningRow,
)
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.domain.models import (
    TIMEFRAMES,
    Candle,
    DerivativesSnapshot,
    Liquidation,
    OrderBook,
    Trade,
)
from swarm_core.indicators.flow import FlowAggregator, FlowBar
from swarm_core.log import setup_logging

from services.market_data.outbox import Outbox

log = structlog.get_logger("market_data")
YIELD_EVERY = 200  # events in a row before the sockets get their turn
POSITIONING_EVERY_S = 300
POSITIONING_PAUSE_S = 0.5  # between symbols: the venues' data endpoints have their own, lower rate limits
POSITIONING_BACKFILL = 500  # 5m periods (~41 h) on the first round

ADAPTERS: dict[str, type[MarketDataAdapter]] = {"binance": BinanceFutures, "bybit": BybitLinear}


def candle_values(c: Candle) -> dict:
    return dict(venue=c.venue.value, symbol=c.symbol, timeframe=c.timeframe, ts=c.ts, open=c.open,
                high=c.high, low=c.low, close=c.close, volume=c.volume, buy_volume=c.buy_volume,
                trades=c.trades)


Write = partial[Awaitable[None]]  # one database write, ready to run


class MarketDataService:
    def __init__(self, symbols: list[str] | None = None) -> None:
        self.cfg = get_settings()
        self.symbols = symbols or self.cfg.symbols  # this process's share of the coins
        self.bus = Bus(self.cfg.redis_url)
        self.engine = make_engine(self.cfg.database_url)
        self.Session = make_sessionmaker(self.engine)
        self.flows: dict[str, FlowAggregator] = {}
        self._last_pub: dict[str, float] = {}
        self._last_deriv_save: dict[str, float] = {}
        self._writes: asyncio.Queue[Write] = asyncio.Queue()  # done in order by `writer`, beside the live quotes
        self._closing: dict[tuple[str, str], datetime] = {}  # closed bars still waiting to be stored
        self.out = Outbox(self.bus)

    def _throttle(self, key: str, every_s: float, store: dict[str, float] | None = None) -> bool:
        store = self._last_pub if store is None else store
        now = time.monotonic()
        if now - store.get(key, 0) >= every_s:
            store[key] = now
            return True
        return False

    async def upsert_candles(self, candles: list[Candle]) -> None:
        if not candles:
            return
        async with self.Session() as s:
            for i in range(0, len(candles), 2000):
                chunk = [candle_values(c) for c in candles[i : i + 2000]]
                stmt = insert(CandleRow).values(chunk)
                stmt = stmt.on_conflict_do_update(
                    index_elements=["venue", "symbol", "timeframe", "ts"],
                    set_={k: stmt.excluded[k] for k in
                          ("open", "high", "low", "close", "volume", "buy_volume", "trades")},
                )
                await s.execute(stmt)
            await s.commit()

    async def bootstrap(self, name: str, adapter: MarketDataAdapter, backfill: bool = True) -> None:
        insts = await adapter.instruments(self.symbols)
        async with self.Session() as s:
            for i in insts:
                stmt = insert(InstrumentRow).values(
                    venue=i.venue.value, symbol=i.symbol, asset_class=i.asset_class.value,
                    tick_size=i.tick_size, lot_size=i.lot_size, min_qty=i.min_qty,
                    fee_maker=i.fee_maker, fee_taker=i.fee_taker,
                ).on_conflict_do_update(
                    index_elements=["venue", "symbol"],
                    set_=dict(tick_size=i.tick_size, lot_size=i.lot_size, min_qty=i.min_qty,
                              fee_maker=i.fee_maker, fee_taker=i.fee_taker, updated_at=datetime.now(UTC)),
                )
                await s.execute(stmt)
            await s.commit()
        for i in insts:
            await self.bus.set_json(f"md:instrument:{i.venue.value}:{i.symbol}", i)
        log.info("instruments_loaded", venue=name, count=len(insts))
        if backfill:
            await self.backfill(name, adapter, [i.symbol for i in insts])

    async def backfill(self, name: str, adapter: MarketDataAdapter, symbols: list[str]) -> None:
        """REST history of the last days. Runs beside the live stream, which never waits for it."""
        start = datetime.now(UTC) - timedelta(days=self.cfg.backfill_days)
        async with self.Session() as s:
            rows = (await s.execute(
                select(CandleRow.symbol, CandleRow.timeframe, func.max(CandleRow.ts))
                .where(CandleRow.venue == name, CandleRow.ts >= start)
                .group_by(CandleRow.symbol, CandleRow.timeframe))).all()
        have = {(sym, tf): ts for sym, tf, ts in rows}
        for sym in symbols:
            for tf in self.cfg.timeframes:
                last = have.get((sym, tf))
                # only what is missing since the last stored bar (a couple of bars back, in case it was forming)
                since = max(start, last - timedelta(seconds=2 * TIMEFRAMES[tf])) if last else start
                try:
                    candles = await adapter.candles(sym, tf, since)
                    await self.upsert_candles(candles)
                    log.info("backfill", venue=name, symbol=sym, tf=tf, n=len(candles))
                except Exception as e:  # keep going: one bad symbol must not stop the feed
                    log.error("backfill_failed", venue=name, symbol=sym, tf=tf, error=str(e))

    async def poll_positioning(self, name: str, adapter: MarketDataAdapter, symbols: list[str]) -> None:
        """Long/short and taker ratios every 5 minutes; the first round fetches the last POSITIONING_BACKFILL
        periods so a restart leaves no hole. Inputs for the ML filter (docs/ml-rl-plan.md)."""
        limit = POSITIONING_BACKFILL
        while True:
            n = 0
            for sym in symbols:
                try:
                    rows = await adapter.positioning(sym, limit)
                except Exception as e:  # REST hiccup: the next round fetches a few periods back
                    log.warning("positioning_failed", venue=name, symbol=sym, error=str(e)[:200])
                    continue
                if rows:
                    async with self.Session() as s:
                        await s.execute(insert(PositioningRow).values(
                            [dict(venue=name, symbol=sym, ts=r["ts"], ls_account=r.get("ls_account"),
                              ls_top_position=r.get("ls_top_position"), taker_buy_sell=r.get("taker_buy_sell"))
                             for r in rows]).on_conflict_do_nothing())
                        await s.commit()
                    n += len(rows)
                await asyncio.sleep(POSITIONING_PAUSE_S)
            log.info("positioning", venue=name, rows=n, periods=limit)
            limit = 3
            await asyncio.sleep(POSITIONING_EVERY_S)

    def on_event(self, ev) -> None:
        """Never waits: Redis gets the result through the outbox, the database through `writer`."""
        if isinstance(ev, OrderBook):
            key = S.book_key(ev.venue.value, ev.symbol)
            self.out.set(key, ev, ex=60)
            if self._throttle(f"book:{ev.venue}:{ev.symbol}", self.cfg.book_snapshot_interval_s):
                self.out.latest(key, S.MD_BOOK, ev, "book", 5000)
        elif isinstance(ev, Trade):
            self.out.append(S.MD_TRADES, ev, "trade", 200_000)
            key = f"{ev.venue.value}:{ev.symbol}"
            agg = self.flows.setdefault(key, FlowAggregator(ev.venue.value, ev.symbol))
            finished = agg.add(ev)
            if finished:
                self.out.drop(f"flow:{key}")  # the finished bar comes from `writer`
                self._writes.put_nowait(partial(self.save_flow, finished))
            if agg.current and self._throttle(f"flow:{key}", 1.0):
                self.out.latest(f"flow:{key}", S.MD_FLOW, self._flow_dict(agg.current, closed=False), "flow", 50_000)
        elif isinstance(ev, Candle):
            slot = f"candle:{ev.symbol}:{ev.timeframe}"
            if ev.closed:
                self._closing[ev.symbol, ev.timeframe] = ev.ts
                self.out.drop(slot)  # its forming version must not arrive after the final one
                self._writes.put_nowait(partial(self.save_candle, ev))
            elif (ev.symbol, ev.timeframe) not in self._closing:  # never ahead of the bar before it
                self.out.latest(slot, S.MD_CANDLES, ev, "candle", 20_000)
        elif isinstance(ev, DerivativesSnapshot):
            key = f"{ev.venue.value}:{ev.symbol}"
            if ev.mark_price is not None and self._throttle(f"mark:{key}", 1.0):
                self.out.set(S.mark_key(ev.venue.value, ev.symbol), ev, ex=120)
            if self._throttle(key, 60, self._last_deriv_save):
                self._writes.put_nowait(partial(self.save_derivatives, ev))
            if self._throttle(f"deriv:{key}", 1.0):
                self.out.latest(f"deriv:{key}", S.MD_DERIVS, ev, "derivatives", 5000)
        elif isinstance(ev, Liquidation):
            self._writes.put_nowait(partial(self.save_liquidation, ev))

    async def save_candle(self, c: Candle) -> None:
        """A closed bar is announced only once it is stored: the agents read the history back from the database."""
        try:
            await self.upsert_candles([c])
            await self.bus.publish(S.MD_CANDLES, c, kind="candle", maxlen=20_000)
        finally:
            if self._closing.get((c.symbol, c.timeframe)) == c.ts:
                del self._closing[c.symbol, c.timeframe]

    async def save_derivatives(self, ev: DerivativesSnapshot) -> None:
        async with self.Session() as s:
            await s.execute(insert(DerivativesMetricRow).values(
                venue=ev.venue.value, symbol=ev.symbol, ts=ev.ts, open_interest=ev.open_interest,
                funding_rate=ev.funding_rate, mark_price=ev.mark_price, index_price=ev.index_price,
            ).on_conflict_do_nothing())
            await s.commit()

    async def save_liquidation(self, ev: Liquidation) -> None:
        async with self.Session() as s:
            s.add(LiquidationRow(ts=ev.ts, venue=ev.venue.value, symbol=ev.symbol,
                                 side=ev.side.value, price=ev.price, qty=ev.qty))
            await s.commit()
        await self.bus.publish(S.MD_LIQ, ev, kind="liquidation", maxlen=10_000)

    async def writer(self) -> None:
        """Database writes in the order they came, so that quotes never wait for the disk."""
        while True:
            write = await self._writes.get()
            try:
                await write()
            except Exception as e:
                log.error("write_failed", kind=write.func.__name__, error=str(e)[:200])
            if self._writes.qsize() > 500 and self._throttle("writes_backlog", 60):
                log.warning("writes.backlog", waiting=self._writes.qsize())

    @staticmethod
    def _flow_dict(b: FlowBar, closed: bool) -> dict:
        return dict(venue=b.venue, symbol=b.symbol, ts=b.ts.isoformat(), buy_volume=b.buy_volume,
                    sell_volume=b.sell_volume, delta=b.delta, cvd=b.cvd, closed=closed)

    async def save_flow(self, b: FlowBar) -> None:
        async with self.Session() as s:
            await s.execute(insert(FlowBarRow).values(
                venue=b.venue, symbol=b.symbol, ts=b.ts, buy_volume=b.buy_volume,
                sell_volume=b.sell_volume, delta=b.delta, cvd=b.cvd).on_conflict_do_nothing())
            await s.commit()
        await self.bus.publish(S.MD_FLOW, self._flow_dict(b, closed=True), kind="flow")

    async def run_venue(self, name: str) -> None:
        """Keep one venue alive; a failing venue never takes the others down."""
        delay = 5
        while True:
            try:
                await self._run_venue_once(name)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.error("venue_down", venue=name, error=str(e)[:300], retry_in_s=delay)
                self.out.unset(S.heartbeat_key(name))  # a waiting one would bring it back
                try:
                    await self.bus.r.delete(S.heartbeat_key(name))
                except Exception as gone:  # Redis is down too: the heartbeat expires by itself
                    log.error("heartbeat_delete_failed", venue=name, error=str(gone)[:200])
                await asyncio.sleep(delay)
                delay = min(delay * 2, 300)

    async def _run_venue_once(self, name: str) -> None:
        adapter = ADAPTERS[name]()
        await self.bootstrap(name, adapter, backfill=False)
        filler = asyncio.create_task(self.backfill(name, adapter, self.symbols))
        poller = asyncio.create_task(self.poll_positioning(name, adapter, self.symbols))
        try:
            await self._stream(name, adapter)
        finally:
            filler.cancel()
            poller.cancel()

    async def _stream(self, name: str, adapter: MarketDataAdapter) -> None:
        last_hb, n = 0.0, 0
        async for ev in adapter.stream(self.symbols, self.cfg.timeframes):
            try:
                self.on_event(ev)
            except Exception as e:
                log.error("event_failed", venue=name, kind=type(ev).__name__, error=str(e))
            now = time.time()
            if now - last_hb >= 1:
                last_hb = now
                self.out.set(S.heartbeat_key(name), str(now), ex=30)
            n += 1
            if n % YIELD_EVERY == 0:
                await asyncio.sleep(0)

    async def run(self, venues: list[str] | None = None) -> None:
        await asyncio.gather(self.out.run(), self.writer(),
                             *(self.run_venue(v) for v in venues or self.cfg.venues))


def run_venue(venue: str, symbols: list[str]) -> None:
    setup_logging("market_data")
    stall.run(MarketDataService(symbols).run([venue]))


def shares(symbols: list[str], n: int) -> list[list[str]]:
    """The coins dealt out over n processes in turn, so that the busy ones at the front of the list are spread."""
    return [part for i in range(max(n, 1)) if (part := symbols[i::max(n, 1)])]


def main() -> None:
    """Several processes per venue, each with its own coins, CPU core and event loop: on a lively evening one process
    used a whole core and could not keep up with 26 coins."""
    cfg = get_settings()
    jobs = {f"md-{v}-{i}": (v, part) for v in cfg.venues
            for i, part in enumerate(shares(cfg.symbols, cfg.market_data_processes))}
    if len(jobs) == 1:
        run_venue(*next(iter(jobs.values())))
        return
    procs = {k: multiprocessing.Process(target=run_venue, args=a, name=k, daemon=True) for k, a in jobs.items()}
    for p in procs.values():
        p.start()
    while True:  # a dead process takes the container down; Docker restarts it
        time.sleep(5)
        for k, p in procs.items():
            if not p.is_alive():
                raise SystemExit(f"market data process {k} exited with {p.exitcode}")


if __name__ == "__main__":
    main()
