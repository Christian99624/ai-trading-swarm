"""End-to-end: gateway -> risk -> execution -> portfolio, on real Postgres + Redis.

Requires running Postgres (TimescaleDB) and Redis, e.g. `make infra`. Market state is
injected into Redis exactly as the market-data service would write it, so the test is
deterministic and does not depend on exchange connectivity.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal as D

import pytest
from swarm_core.bus import streams as S

from tests.integration.conftest import ASK, BID, set_market

pytestmark = pytest.mark.integration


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
