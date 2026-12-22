"""Stage 4: the system under failure. Real Postgres + Redis, services in-process."""

from __future__ import annotations

import asyncio
import time
from decimal import Decimal as D

import pytest
from swarm_core.bus import streams as S

from tests.integration.conftest import RUNNING, set_market

pytestmark = pytest.mark.integration


async def order(client, **kw):
    body = {"venue": "binance", "symbol": "BTCUSDT", "side": "buy", "qty": "0.01", "stop_loss": "99000"} | kw
    r = await client.post("/api/v1/orders", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def test_database_down_fails_closed(stack):
    """Risk Engine cannot reach Postgres: the order is rejected, never approved or silently lost."""
    bus, client, exe = stack
    risk = RUNNING["risk"]
    real = risk.Session

    class Down:
        def __call__(self):
            raise ConnectionRefusedError("postgres unavailable")

    risk.Session = Down()
    try:
        r = await order(client)
        assert r["status"] == "rejected" and "risk engine error" in r["reason"]
    finally:
        risk.Session = real
    pf = (await client.get("/api/v1/portfolio/summary")).json()
    assert pf["open_positions"] == 0
    assert (await order(client))["status"] == "filled"  # recovers once the database is back


async def test_exchange_disconnect_blocks_entries_allows_exit(stack):
    bus, client, exe = stack
    assert (await order(client))["status"] == "filled"
    await bus.r.set(S.heartbeat_key("binance"), str(time.time() - 60))
    r = await order(client)
    assert r["status"] == "rejected" and "broker connection" in r["reason"]
    # alert raised for the venue holding a position
    events = []
    for _ in range(30):
        events = (await client.get("/api/v1/risk/status")).json()["events"]
        if any(e["kind"] == "feed_stale" for e in events):
            break
        await asyncio.sleep(0.1)
    assert any(e["kind"] == "feed_stale" for e in events)


async def test_feed_silent_too_long_engages_kill_switch(stack):
    bus, client, exe = stack
    assert (await order(client))["status"] == "filled"
    await bus.r.set(S.heartbeat_key("binance"), str(time.time() - 400))
    ks = None
    for _ in range(30):
        ks = (await client.get("/api/v1/risk/status")).json()["kill_switch"]
        if ks["on"]:
            break
        await asyncio.sleep(0.1)
    assert ks["on"] and "no market data" in ks["reason"]
    await set_market(bus)
    await client.post("/api/v1/risk/resume")


async def test_order_rate_limit(stack):
    bus, client, exe = stack
    lim = (await client.get("/api/v1/risk/limits")).json()
    r = await client.put("/api/v1/risk/limits", json=lim | {"max_orders_per_minute": 2, "max_open_positions": 10})
    assert r.status_code == 200, r.text
    assert (await order(client))["status"] == "filled"
    assert (await order(client))["status"] == "filled"
    third = await order(client)
    assert third["status"] == "rejected" and third["reason"] == "order rate limit"
    close = await client.post("/api/v1/positions/binance/BTCUSDT/close")  # exits are never rate limited
    assert close.json()["status"] == "filled"


async def test_wide_spread_rejects_market_entry(stack):
    bus, client, exe = stack
    await set_market(bus, bid=D("99000"), ask=D("101000"))  # 200 bps
    r = await order(client, stop_loss="97000")
    assert r["status"] == "rejected" and "spread" in r["reason"]


async def test_execution_restart_keeps_positions_and_stops(stack):
    bus, client, exe = stack
    assert (await order(client, qty="0.02"))["status"] == "filled"
    from services.execution.main import ExecutionService
    fresh = ExecutionService()
    await fresh.bootstrap()
    assert fresh.ledger.position("binance:BTCUSDT").qty == D("0.02")
    assert fresh.ledger.balance == exe.ledger.balance
    # the restored service still enforces the stop on a real trade print
    await set_market(bus, bid=D("98900"), ask=D("98920"))
    from datetime import UTC, datetime

    from swarm_core.domain.models import Trade
    await fresh.on_trade(Trade(venue="binance", symbol="BTCUSDT", ts=datetime.now(UTC), price=D("98950"),
                               qty=D("1"), side="sell", trade_id="t1"))
    assert fresh.ledger.position("binance:BTCUSDT").qty == 0


async def test_kill_switch_restored_after_risk_restart(stack):
    bus, client, exe = stack
    await client.post("/api/v1/risk/kill-switch", json={"reason": "before restart"})
    await bus.r.delete(S.KILL_SWITCH)  # Redis lost its state (e.g. restarted without persistence)
    from swarm_core.risk.state import get_kill_switch, restore_kill_switch

    from services.risk.main import RiskService
    await restore_kill_switch(bus, RiskService().Session)
    assert (await get_kill_switch(bus))["on"] is True
    await client.post("/api/v1/risk/resume")


async def test_risk_overview_gauges(stack):
    bus, client, exe = stack
    assert (await order(client, qty="0.02"))["status"] == "filled"
    for _ in range(30):  # exposure is marked to market by the portfolio loop (1s)
        o = (await client.get("/api/v1/risk/overview")).json()
        g = {x["name"]: x for x in o["gauges"]}
        if D(g["gross_exposure"]["value"]) > 0:
            break
        await asyncio.sleep(0.1)
    assert g["open_positions"]["value"] == "1" and g["order_rate"]["value"] == "1"
    assert D(g["gross_exposure"]["value"]) == D("0.2") and g["daily_loss"]["kills"] is True
    assert o["feeds"][0]["venue"] == "binance" and o["feeds"][0]["age_s"] < 5
