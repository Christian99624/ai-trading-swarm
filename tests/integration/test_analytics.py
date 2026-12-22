"""Stage 5: analytics endpoints over a real ledger (one manual round trip) plus a seeded agent trade."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import select
from swarm_core.db.models import BalanceSnapshotRow, DecisionRow, DecisionStepRow, PositionRow

from tests.integration.conftest import RUNNING, set_market

pytestmark = pytest.mark.integration


async def _closed_manual_trade(bus, client):
    r = await client.post("/api/v1/orders", json={"venue": "binance", "symbol": "BTCUSDT", "side": "buy",
                                                  "qty": "0.01", "stop_loss": "99000"})
    assert r.json()["status"] == "filled", r.text
    await set_market(bus, bid=D("100510"), ask=D("100530"))
    for _ in range(30):
        r = await client.post("/api/v1/positions/binance/BTCUSDT/close")
        if r.status_code == 200:
            break
        await asyncio.sleep(0.1)
    for _ in range(50):
        async with RUNNING["exe"].Session() as s:
            if await s.scalar(select(PositionRow).where(PositionRow.closed_at.is_not(None))):
                return
        await asyncio.sleep(0.1)
    raise AssertionError("manual position did not close")


async def test_analytics_endpoints(stack):
    bus, client, exe = stack
    await _closed_manual_trade(bus, client)
    now = datetime.now(UTC)
    async with exe.Session() as s:
        did = uuid.uuid4()
        s.add(DecisionRow(id=did, venue="binance", symbol="ETHUSDT", timeframe="5m", trigger_type="candle_close",
                          status="executed", final_side="short", strategy_code="funding_reversal",
                          closed_at=now, realized_pnl=D("-40"), r_multiple=D("-1")))
        await s.flush()
        for i, (code, stance) in enumerate([("market_analyst", "neutral"), ("entry", "short"),
                                            ("scalper", "long"), ("news", "block")]):
            s.add(DecisionStepRow(decision_id=did, agent_code=code, step_order=i, stance=stance,
                                  confidence=D("0.5"), rationale="t", latency_ms=5))
        s.add(PositionRow(account_id=exe.account_id, venue="binance", symbol="ETHUSDT", side="short",
                          qty=D("1"), avg_entry=D("2000"), realized_pnl=D("-39"), fees=D("1"),
                          opened_at=now - timedelta(hours=2), closed_at=now, exit_price=D("2039"),
                          close_reason="stop_loss", source="agents", decision_id=did))
        for i, eq in enumerate(["10000", "10100", "9999"]):
            s.add(BalanceSnapshotRow(account_id=exe.account_id, ts=now - timedelta(minutes=30 - 10 * i),
                                     balance=D(eq), equity=D(eq), unrealized_pnl=D(0), realized_pnl_total=D(0),
                                     fees_total=D(0), gross_exposure=D(0)))
        await s.commit()

    r = (await client.get("/api/v1/analytics/summary?days=7")).json()
    sm = r["summary"]
    assert sm["trades"] == 2 and sm["wins"] == 1 and sm["losses"] == 1
    assert sm["avg_r"] == -1.0  # only the agent trade has an R
    assert r["equity"]["max_drawdown_pct"] > 0.009 and r["decisions"] == {"executed": 1}
    assert r["vetoes"] == {"news": 1}

    agents = (await client.get("/api/v1/analytics/summary?days=7&source=agents")).json()["summary"]
    assert agents["trades"] == 1 and agents["net_pnl"] == -40

    strat = {x["key"]: x for x in (await client.get("/api/v1/analytics/by-strategy?days=7")).json()}
    assert strat["funding_reversal"]["trades"] == 1 and strat["manual"]["trades"] == 1
    inst = {x["key"] for x in (await client.get("/api/v1/analytics/by-instrument?days=7")).json()}
    assert inst == {"binance:BTCUSDT", "binance:ETHUSDT"}
    exits = {x["key"] for x in (await client.get("/api/v1/analytics/by-exit?days=7")).json()}
    assert "stop_loss" in exits
    assert len((await client.get("/api/v1/analytics/by-hour?days=7")).json()) == 24

    ag = {x["agent"]: x for x in (await client.get("/api/v1/analytics/by-agent?days=7")).json()}
    assert ag["entry"]["votes_with"] == 1 and ag["entry"]["win_rate_with"] == 0
    assert ag["scalper"]["votes_against"] == 1 and ag["scalper"]["right_against"] == 1
    assert ag["news"]["vetoes"] == 1

    eq = (await client.get("/api/v1/analytics/equity?days=1")).json()
    assert eq["bucket_minutes"] == 5 and len(eq["points"]) >= 3
    assert eq["points"][-1]["drawdown_pct"] > 0
