"""EXECUTION_MODE=bybit_demo: gateway -> risk -> exchange execution against a fake Bybit demo API.

Needs Postgres + Redis like the other integration tests. The fake stands in for api-demo.bybit.com and keeps
positions, stops, orders and closed-pnl records the way the V5 endpoints report them.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal as D

import httpx
import pytest
from sqlalchemy import select
from swarm_core.bus import streams as S
from swarm_core.db.models import DecisionRow, FillRow, OrderRow, PositionRow
from swarm_core.risk.manual_pause import MAIN, pause_reason

from tests.integration.conftest import TEST_DB, _reachable

pytestmark = pytest.mark.integration
BID, ASK = D("99990"), D("100010")


class FakeBybit:
    def __init__(self) -> None:
        self.equity = D("143791.88")
        self.pos: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self.closed: list[dict] = []
        self.execs: list[dict] = []
        self.stops: list[tuple] = []
        self.fill_price = ASK
        self.fail_send = False

    async def wallet(self):
        return {"equity": self.equity, "available": self.equity, "wallet": self.equity, "upnl": D(0),
                "account_equity": self.equity}

    async def positions(self):
        return [{"symbol": s, "side": p["side"], "size": str(p["size"]), "avgPrice": str(p["avg"]),
                 "markPrice": "100000", "unrealisedPnl": "0", "positionValue": "0",
                 "stopLoss": str(p.get("sl") or ""), "takeProfit": str(p.get("tp") or "")}
                for s, p in self.pos.items() if p["size"] > 0]

    async def set_leverage(self, *a):
        pass

    async def market(self, sym, side, qty, reduce_only, link, stop_loss=None, take_profit=None):
        if self.fail_send:
            self.fail_send = False
            self._fill(sym, side, qty, reduce_only, link, stop_loss, take_profit)
            raise httpx.ReadTimeout("lost reply")
        return self._fill(sym, side, qty, reduce_only, link, stop_loss, take_profit)

    def _fill(self, sym, side, qty, reduce_only, link, stop_loss, take_profit):
        price = self.fill_price
        p = self.pos.get(sym)
        if p and p["size"] > 0 and p["side"] != side:  # reduce
            p["size"] -= qty
        else:
            self.pos[sym] = {"side": side, "size": (p["size"] if p else D(0)) + qty, "avg": price}
        if stop_loss is not None or take_profit is not None:
            self.pos[sym]["sl"], self.pos[sym]["tp"] = stop_loss, take_profit
            self.stops.append((sym, stop_loss, take_profit))
        self.orders[link] = {"orderStatus": "Filled", "cumExecQty": str(qty), "avgPrice": str(price),
                             "cumExecFee": str(qty * price * D("0.00055"))}
        return "oid"

    async def order(self, sym, link):
        return self.orders.get(link)

    async def trading_stop(self, sym, sl, tp):
        self.stops.append((sym, sl, tp))
        self.pos[sym]["sl"], self.pos[sym]["tp"] = sl, tp

    async def closed_pnl(self, sym, limit=10):
        return [c for c in self.closed if c["symbol"] == sym][:limit]

    async def executions(self, sym, start_ms=None, limit=100):
        return [e for e in self.execs if e["symbol"] == sym]

    def hit_stop(self, sym, price, listed=True):
        p = self.pos.pop(sym)
        ex = {"symbol": sym, "side": "Sell" if p["side"] == "Buy" else "Buy", "execType": "Trade",
              "orderLinkId": "", "stopOrderType": "StopLoss", "execPrice": str(price), "execQty": str(p["size"]),
              "execFee": str(p["size"] * price * D("0.00055")), "execTime": str(int(time.time() * 1000))}
        if listed:
            self.execs.insert(0, ex)
        else:
            self.unlisted = ex
        self.closed.insert(0, {"symbol": sym, "avgExitPrice": str(price), "cumExitValue": str(p["size"] * price),
                               "updatedTime": str(int(time.time() * 1000))})


@pytest.fixture
async def demo_stack(monkeypatch):
    if not await _reachable():
        pytest.skip("redis/postgres not running")
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    monkeypatch.setenv("EXECUTION_MODE", "bybit_demo")
    monkeypatch.setenv("BYBIT_DEMO_API_KEY", "k")
    monkeypatch.setenv("BYBIT_DEMO_API_SECRET", "s")
    monkeypatch.setenv("VENUES", '["bybit"]')
    from swarm_core.config.settings import get_settings
    get_settings.cache_clear()
    eng = create_async_engine(TEST_DB)
    async with eng.begin() as c:
        await c.execute(text("TRUNCATE fills, orders, positions, risk_checks, risk_events, audit_log, "
                             "balance_snapshots, system_state, risk_limits, accounts CASCADE"))
    from swarm_core.bus.streams import Bus
    bus = Bus(get_settings().redis_url)
    await bus.r.flushdb()
    now = datetime.now(UTC).isoformat()
    await bus.set_json("md:instrument:bybit:BTCUSDT", {
        "venue": "bybit", "symbol": "BTCUSDT", "asset_class": "crypto_perp", "tick_size": "0.1",
        "lot_size": "0.001", "min_qty": "0.001", "fee_maker": "0.0002", "fee_taker": "0.00055"})
    await bus.set_json(S.book_key("bybit", "BTCUSDT"), {"venue": "bybit", "symbol": "BTCUSDT", "ts": now,
                       "bids": [{"price": str(BID), "qty": "50"}], "asks": [{"price": str(ASK), "qty": "50"}]})
    await bus.set_json(S.mark_key("bybit", "BTCUSDT"), {"venue": "bybit", "symbol": "BTCUSDT", "ts": now,
                                                         "mark_price": "100000"})
    await bus.r.set(S.heartbeat_key("bybit"), str(time.time()))

    from services.execution.exchange import ExchangeExecutionService
    from services.risk.main import RiskService
    exe, risk = ExchangeExecutionService(), RiskService()
    fake = FakeBybit()
    exe.ex = fake
    tasks = [asyncio.create_task(exe.run()), asyncio.create_task(risk.run())]
    for _ in range(50):
        if await bus.r.get(S.DEFAULT_ACCOUNT):
            break
        await asyncio.sleep(0.1)
    from services.gateway import deps
    from services.gateway.main import app
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    yield bus, client, exe, fake, eng
    for t in tasks:
        t.cancel()
    await client.aclose()
    await bus.close()
    await eng.dispose()
    get_settings.cache_clear()
    del deps


async def test_demo_lifecycle(demo_stack):
    bus, client, exe, fake, eng = demo_stack
    pf = (await client.get("/api/v1/portfolio/summary")).json()
    assert pf["mode"] == "demo" and D(pf["equity"]) == D("143791.88")

    r = await client.post("/api/v1/orders", json={"venue": "bybit", "symbol": "BTCUSDT", "side": "buy",
                                                   "qty": "5", "stop_loss": "98000", "take_profit": "104000"})
    ev = r.json()
    assert ev["status"] == "filled", ev
    # 1% of 143.8k = 1437.9 risk / (100010 - 98000) per BTC -> ~0.715 BTC, sized on the demo balance
    qty = D(ev["filled_qty"])
    assert D("0.70") < qty < D("0.72")
    assert fake.pos["BTCUSDT"]["size"] == qty and fake.stops[-1] == ("BTCUSDT", D("98000.0"), D("104000.0"))

    # Exit agent trails the stop in the DB -> pushed to Bybit by the loop
    from sqlalchemy.ext.asyncio import async_sessionmaker
    Session = async_sessionmaker(eng)
    async with Session() as s:
        row = await s.scalar(select(PositionRow).where(PositionRow.closed_at.is_(None)))
        row.stop_loss = D("99000")
        await s.commit()
    for _ in range(30):
        if fake.stops[-1][1] == D("99000.0"):
            break
        await asyncio.sleep(0.2)
    assert fake.stops[-1][1] == D("99000.0")

    # Bybit's own stop closes the position -> booked as a stop_loss close with the real exit price
    fake.hit_stop("BTCUSDT", D("98995"))
    for _ in range(30):
        async with Session() as s:
            row = await s.scalar(select(PositionRow).order_by(PositionRow.opened_at.desc()))
        if row.closed_at is not None:
            break
        await asyncio.sleep(0.2)
    assert row.closed_at is not None and row.close_reason == "stop_loss" and row.exit_price == D("98995")
    assert row.realized_pnl == (D("98995") - ASK) * qty
    async with Session() as s:
        n_fills = len((await s.scalars(select(FillRow))).all())
        orders = (await s.scalars(select(OrderRow))).all()
    assert n_fills == 2 and {o.source for o in orders} == {"manual", "system:stop_loss"}
    pf = (await client.get("/api/v1/portfolio/summary")).json()
    assert pf["positions"] == {} and pf["consecutive_losses"] == 1


async def test_demo_rejects_other_venue_and_limit(demo_stack):
    bus, client, exe, fake, eng = demo_stack
    from swarm_core.domain.models import OrderRequest, OrderType, Side
    acc = (await bus.r.get(S.DEFAULT_ACCOUNT)).decode()
    seen = []
    exe._event = lambda coid, status, reason, **kw: seen.append((status, reason)) or asyncio.sleep(0)
    await exe.execute(OrderRequest(account_id=acc, venue="binance", symbol="BTCUSDT", side=Side.BUY, qty=D("1")),
                      D("1"), D("1"))
    await exe.execute(OrderRequest(account_id=acc, venue="bybit", symbol="BTCUSDT", side=Side.BUY, qty=D("1"),
                                   type=OrderType.LIMIT, price=D("1")), D("1"), D("1"))
    assert [s for s, _ in seen] == ["rejected", "rejected"] and fake.orders == {}


async def test_order_filled_during_restart_is_recovered_and_protected(demo_stack):
    bus, client, exe, fake, eng = demo_stack
    import uuid

    from sqlalchemy.ext.asyncio import async_sessionmaker
    Session = async_sessionmaker(eng)
    coid = "ats-crashed-order-000000000001"
    async with Session() as s:
        s.add(OrderRow(id=uuid.uuid4(), client_order_id=coid, account_id=exe.account_id, venue="bybit",
                       symbol="BTCUSDT", side="sell", type="market", qty=D("0.5"), requested_qty=D("0.5"),
                       stop_loss=D("102000"), take_profit=D("97000"), reduce_only=False, status="new",
                       source="agent:entry"))
        await s.commit()
    fake._fill("BTCUSDT", "Sell", D("0.5"), False, coid, None, None)  # Bybit filled it, we crashed before booking
    await exe.recover_inflight()
    async with Session() as s:
        o = await s.scalar(select(OrderRow).where(OrderRow.client_order_id == coid))
        p = await s.scalar(select(PositionRow).where(PositionRow.closed_at.is_(None)))
    assert o.status == "filled" and p.side == "sell" and p.qty == D("0.5")
    assert fake.stops[-1] == ("BTCUSDT", D("102000.0"), D("97000.0"))


async def test_lost_reply_still_books_and_protects(demo_stack):
    bus, client, exe, fake, eng = demo_stack
    fake.fail_send = True
    r = await client.post("/api/v1/orders", json={"venue": "bybit", "symbol": "BTCUSDT", "side": "buy",
                                                   "qty": "0.1", "stop_loss": "98000"})
    assert r.json()["status"] == "filled", r.json()
    assert fake.pos["BTCUSDT"]["sl"] == D("98000.0")


async def test_single_stale_snapshot_does_not_close(demo_stack):
    bus, client, exe, fake, eng = demo_stack
    r = await client.post("/api/v1/orders", json={"venue": "bybit", "symbol": "BTCUSDT", "side": "buy",
                                                   "qty": "0.1", "stop_loss": "98000"})
    assert r.json()["status"] == "filled"
    saved = exe.ex_pos
    exe.ex_pos = {}  # one stale read without the position
    await exe.reconcile(exe.order_seq)
    exe.ex_pos = saved
    await exe.reconcile(exe.order_seq)
    from sqlalchemy.ext.asyncio import async_sessionmaker
    async with async_sessionmaker(eng)() as s:
        p = await s.scalar(select(PositionRow).where(PositionRow.closed_at.is_(None)))
    assert p is not None and exe.mismatch == {}


async def test_exchange_close_waits_for_execution_listing(demo_stack):
    bus, client, exe, fake, eng = demo_stack
    r = await client.post("/api/v1/orders", json={"venue": "bybit", "symbol": "BTCUSDT", "side": "sell",
                                                   "qty": "0.1", "stop_loss": "102000"})
    assert r.json()["status"] == "filled"
    fake.hit_stop("BTCUSDT", D("102050"), listed=False)
    from sqlalchemy.ext.asyncio import async_sessionmaker
    Session = async_sessionmaker(eng)
    await asyncio.sleep(2.5)  # several loops: mismatch seen, execution not listed yet -> nothing booked
    async with Session() as s:
        p = await s.scalar(select(PositionRow))
    assert p.closed_at is None
    fake.execs.insert(0, fake.unlisted)
    for _ in range(30):
        async with Session() as s:
            p = await s.scalar(select(PositionRow))
        if p.closed_at is not None:
            break
        await asyncio.sleep(0.2)
    assert p.exit_price == D("102050") and p.close_reason == "stop_loss"


@pytest.mark.parametrize(("kind", "paused"), [("", True), ("StopLoss", False)])
async def test_swarm_trade_closed_in_the_bybit_app_pauses_the_coin(demo_stack, kind, paused):
    bus, client, exe, fake, eng = demo_stack
    r = await client.post("/api/v1/orders", json={"venue": "bybit", "symbol": "BTCUSDT", "side": "buy",
                                                   "qty": "0.1", "stop_loss": "98000"})
    assert r.json()["status"] == "filled"
    from sqlalchemy.ext.asyncio import async_sessionmaker
    Session = async_sessionmaker(eng)
    async with Session() as s:  # as if a strategy had opened it
        d = DecisionRow(id=uuid.uuid4(), venue="bybit", symbol="BTCUSDT", timeframe="5m", trigger_type="t",
                        status="executed", strategy_code="breakout")
        s.add(d)
        await s.flush()
        (await s.scalar(select(PositionRow))).decision_id = d.id
        await s.commit()
    fake.hit_stop("BTCUSDT", D("100500"))
    fake.execs[0]["stopOrderType"] = kind
    for _ in range(40):
        async with Session() as s:
            p = await s.scalar(select(PositionRow))
        if p.closed_at is not None:
            break
        await asyncio.sleep(0.2)
    assert p.close_reason == ("stop_loss" if kind else "exchange")
    assert bool(await pause_reason(bus, MAIN, "BTCUSDT")) is paused
