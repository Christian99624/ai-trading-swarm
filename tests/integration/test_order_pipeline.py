"""End-to-end: gateway -> risk -> execution -> portfolio, on real Postgres + Redis.

Requires running Postgres (TimescaleDB) and Redis, e.g. `make infra`. Market state is
injected into Redis exactly as the market-data service would write it, so the test is
deterministic and does not depend on exchange connectivity.
"""

from __future__ import annotations

import asyncio
import json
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


async def test_move_stop_and_take(stack):
    """Dragging SL/TP on the chart = PATCH /positions/{id}; each must stay on its side of the mark."""
    bus, client, exe = stack
    filled = await order(client, qty="0.02", stop_loss="98010")
    assert filled["status"] == "filled"
    pos = (await client.get("/api/v1/positions")).json()[0]
    pid = pos["id"]

    ok = await client.patch(f"/api/v1/positions/{pid}", json={"stop_loss": "99000", "take_profit": "104000"})
    assert ok.status_code == 200, ok.text
    assert D(ok.json()["stop_loss"]) == D("99000") and D(ok.json()["take_profit"]) == D("104000")

    # mark is 100000: a long stop above it or a long take below it is refused, the levels stay
    assert (await client.patch(f"/api/v1/positions/{pid}", json={"stop_loss": "100500"})).status_code == 400
    assert (await client.patch(f"/api/v1/positions/{pid}", json={"take_profit": "99500"})).status_code == 400
    pos = (await client.get("/api/v1/positions")).json()[0]
    assert D(pos["stop_loss"]) == D("99000") and D(pos["take_profit"]) == D("104000")


async def test_partial_close_and_auto_breakeven(stack):
    """25/50/75% buttons close a lot-rounded share; auto-breakeven moves the stop once the mark reaches the trigger."""
    bus, client, exe = stack
    assert (await order(client, qty="0.04", stop_loss="98010"))["status"] == "filled"
    pos = (await client.get("/api/v1/positions")).json()[0]
    half = await client.post("/api/v1/positions/binance/BTCUSDT/close?fraction=0.5")
    assert half.json()["status"] == "filled", half.text
    for _ in range(30):
        pos = (await client.get("/api/v1/positions")).json()[0]
        if D(pos["qty"]) == D("0.02"):
            break
        await asyncio.sleep(0.1)
    assert D(pos["qty"]) == D("0.02")
    # followers (prop, Hyperliquid) learn it was by hand, not the swarm's exit
    mark = json.loads(await bus.r.hget(S.MANUAL_EXITS, "binance:BTCUSDT"))
    assert mark["fraction"] == "0.5" and mark["source"] == "manual:close_50%"
    # a share below min_qty (or leaving less than it) is refused
    assert (await client.post("/api/v1/positions/binance/BTCUSDT/close?fraction=0.01")).status_code == 400

    # trigger below breakeven is refused; a valid one is stored and shown on the position
    low = await client.put(f"/api/v1/positions/{pos['id']}/auto-breakeven", json={"trigger": "100000"})
    assert low.status_code == 400
    ok = await client.put(f"/api/v1/positions/{pos['id']}/auto-breakeven", json={"trigger": "100500"})
    assert ok.status_code == 200, ok.text
    be = D(ok.json()["stop"])
    assert be > D(pos["avg_entry"])
    assert (await client.get("/api/v1/positions")).json()[0]["auto_breakeven"]["trigger"] == "100500"

    await set_market(bus, bid=D("100600"), ask=D("100620"))  # mark 100610 >= trigger
    for _ in range(50):
        pos = (await client.get("/api/v1/positions")).json()[0]
        if pos["stop_loss"] and D(pos["stop_loss"]) == be:
            break
        await asyncio.sleep(0.1)
    assert D(pos["stop_loss"]) == be
    assert pos["auto_breakeven"] is None  # applied once, then removed
