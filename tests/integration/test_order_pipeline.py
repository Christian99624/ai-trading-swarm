"""End-to-end: gateway -> risk -> execution -> portfolio, on real Postgres + Redis.

Requires running Postgres (TimescaleDB) and Redis, e.g. `make infra`. Market state is
injected into Redis exactly as the market-data service would write it, so the test is
deterministic and does not depend on exchange connectivity.
"""

from __future__ import annotations

import asyncio
import os
import time
from datetime import UTC, datetime
from decimal import Decimal as D

import httpx
import pytest

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql+asyncpg://swarm:swarm@localhost:5432/swarm_test")
TEST_REDIS = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
os.environ.update(DATABASE_URL=TEST_DB, REDIS_URL=TEST_REDIS, RISK_TOKEN_SECRET="test-secret",
                  PAPER_LATENCY_MS="0", VENUES='["binance"]')

from swarm_core.bus import streams as S  # noqa: E402
from swarm_core.bus.streams import Bus  # noqa: E402
from swarm_core.config.settings import get_settings  # noqa: E402

get_settings.cache_clear()

pytestmark = pytest.mark.integration

ASK, BID = D("100010"), D("99990")


async def _reachable() -> bool:
    try:
        b = Bus(TEST_REDIS)
        await b.r.ping()
        await b.close()
        return True
    except Exception:
        return False


@pytest.fixture
async def stack():
    if not await _reachable():
        pytest.skip("redis/postgres not running")
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    eng = create_async_engine(TEST_DB)
    async with eng.begin() as c:
        await c.execute(text("TRUNCATE fills, orders, positions, risk_checks, risk_events, audit_log, "
                             "balance_snapshots, system_state, risk_limits, accounts CASCADE"))
    await eng.dispose()
    bus = Bus(TEST_REDIS)
    await bus.r.flushdb()
    await bus.set_json("md:instrument:binance:BTCUSDT", {
        "venue": "binance", "symbol": "BTCUSDT", "asset_class": "crypto_perp", "tick_size": "0.1",
        "lot_size": "0.001", "min_qty": "0.001", "fee_maker": "0.0002", "fee_taker": "0.0005"})
    await set_market(bus)

    from services.execution.main import ExecutionService
    from services.risk.main import RiskService

    exe, risk = ExecutionService(), RiskService()
    tasks = [asyncio.create_task(exe.run()), asyncio.create_task(risk.run())]
    for _ in range(50):
        if await bus.r.get(S.DEFAULT_ACCOUNT):
            break
        await asyncio.sleep(0.1)

    from services.gateway.main import app
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    yield bus, client, exe
    for t in tasks:
        t.cancel()
    await client.aclose()
    await bus.close()


async def set_market(bus: Bus, bid: D = BID, ask: D = ASK) -> None:
    now = datetime.now(UTC).isoformat()
    await bus.set_json(S.book_key("binance", "BTCUSDT"), {
        "venue": "binance", "symbol": "BTCUSDT", "ts": now,
        "bids": [{"price": str(bid), "qty": "2"}], "asks": [{"price": str(ask), "qty": "2"}]})
    await bus.set_json(S.mark_key("binance", "BTCUSDT"), {
        "venue": "binance", "symbol": "BTCUSDT", "ts": now, "mark_price": str((bid + ask) / 2)})
    await bus.r.set(S.heartbeat_key("binance"), str(time.time()))


async def order(client, **kw):
    body = {"venue": "binance", "symbol": "BTCUSDT", "side": "buy", "qty": "0.02"} | kw
    r = await client.post("/api/v1/orders", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def test_full_lifecycle(stack):
    bus, client, exe = stack

    rej = await order(client)  # no stop loss
    assert rej["status"] == "rejected" and "stop" in rej["reason"]

    big = await order(client, qty="1", stop_loss="98010")  # 1% risk -> 100 / 2000 = 0.05
    assert big["status"] == "filled"
    pf = (await client.get("/api/v1/portfolio/summary")).json()
    assert D(pf["positions"]["binance:BTCUSDT"]["qty"]) == D("0.05")

    ks = await client.post("/api/v1/risk/kill-switch", json={"reason": "test"})
    assert ks.json()["on"] is True
    blocked = await order(client, qty="0.01", stop_loss="98010")
    assert blocked["status"] == "rejected" and "kill" in blocked["reason"]
    await client.post("/api/v1/risk/resume")

    await set_market(bus)
    closed = await client.post("/api/v1/positions/binance/BTCUSDT/close")
    assert closed.json()["status"] == "filled"
    trades = (await client.get("/api/v1/trades")).json()
    assert len(trades) == 1
    # bought 0.05 @ ask, sold @ bid: -20 * 0.05 = -1, fees 0.0005 * notional both ways
    assert D(trades[0]["realized_pnl"]) == (BID - ASK) * D("0.05")
    fees = (ASK + BID) * D("0.05") * D("0.0005")
    assert D(trades[0]["fees"]) == fees
    pf = (await client.get("/api/v1/portfolio/summary")).json()
    assert D(pf["balance"]) == D("10000") + (BID - ASK) * D("0.05") - fees
    assert pf["open_positions"] == 0


async def test_stop_loss_triggers_on_real_trade_print(stack):
    bus, client, exe = stack
    r = await order(client, qty="0.01", stop_loss="99000")
    assert r["status"] == "filled"
    await set_market(bus, bid=D("98900"), ask=D("98920"))
    await bus.publish(S.MD_TRADES, {"venue": "binance", "symbol": "BTCUSDT", "ts": datetime.now(UTC).isoformat(),
                                    "price": "98950", "qty": "0.5", "side": "sell", "trade_id": "x1"}, kind="trade")
    for _ in range(40):
        trades = (await client.get("/api/v1/trades")).json()
        if trades:
            break
        await asyncio.sleep(0.1)
    assert trades and trades[0]["close_reason"] == "stop_loss"
    assert D(trades[0]["exit_price"]) == D("98900")


async def test_duplicate_approval_is_not_executed_twice(stack):
    bus, client, exe = stack
    r = await order(client, qty="0.01", stop_loss="99000")
    assert r["status"] == "filled"
    # replay the same approved message
    last = await bus.r.xrevrange(S.ORDER_APPROVED, count=1)
    data = S.loads(last[0][1][b"data"])
    await exe.handle_approved(data)
    pf = (await client.get("/api/v1/portfolio/summary")).json()
    assert D(pf["positions"]["binance:BTCUSDT"]["qty"]) == D("0.01")


async def test_forged_token_rejected(stack):
    bus, client, exe = stack
    from swarm_core.domain.models import OrderRequest, Side
    acc = (await bus.r.get(S.DEFAULT_ACCOUNT)).decode()
    o = OrderRequest(account_id=acc, venue="binance", symbol="BTCUSDT", side=Side.BUY, qty=D("0.01"))
    await exe.handle_approved({"order": o.model_dump(mode="json"), "approved_qty": "0.01",
                               "requested_qty": "0.01", "token": "9999999999.deadbeef"})
    pf = (await client.get("/api/v1/portfolio/summary")).json()
    assert pf["open_positions"] == 0
