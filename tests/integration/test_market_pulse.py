"""Side-rail market figures and the lifetime of a manual limit order, on real Postgres + Redis."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import delete
from swarm_core.bus import streams as S
from swarm_core.db.models import DerivativesMetricRow, LiquidationRow

from services.gateway import main as gw

pytestmark = pytest.mark.integration


async def test_pulse(stack):
    bus, client, exe = stack
    now = datetime.now(UTC)
    url = "/api/v1/market/pulse?venue=binance&symbol=BTCUSDT"
    async with exe.Session() as s:
        await s.execute(delete(DerivativesMetricRow))
        await s.commit()
    empty = (await client.get(url)).json()
    assert empty["oi_change_1h"] is None and empty["funding_rate"] is None and empty["liq_long_1h"] == 0

    def oi(minutes, v):
        return DerivativesMetricRow(venue="binance", symbol="BTCUSDT", ts=now - timedelta(minutes=minutes),
                                    open_interest=D(v))

    def liq(minutes, side, symbol="BTCUSDT"):
        return LiquidationRow(ts=now - timedelta(minutes=minutes), venue="binance", symbol=symbol, side=side,
                              price=D(100000), qty=D("0.5"))

    async with exe.Session() as s:
        s.add_all([oi(1, "1020"), oi(61, "1000"), oi(65, "900"), liq(5, "sell"), liq(10, "sell"), liq(5, "buy"),
                   liq(70, "buy"), liq(5, "sell", "ETHUSDT")])
        await s.commit()
    await bus.set_json(S.mark_key("binance", "BTCUSDT"), {"funding_rate": "0.0001", "mark_price": "100000"})
    r = (await client.get(url)).json()
    assert r["funding_rate"] == "0.0001" and r["oi_change_1h"] == pytest.approx(0.02)
    assert (r["liq_long_1h"], r["liq_short_1h"]) == (100000, 50000)


async def test_manual_limit_lifetime(stack, monkeypatch):
    bus, client, _ = stack
    monkeypatch.setattr(gw.cfg, "execution_mode", "bybit_demo")
    before = await bus.r.xlen(S.ORDER_REQUESTS)
    r = await client.post("/api/v1/orders", json={
        "venue": "binance", "symbol": "BTCUSDT", "side": "buy", "qty": "0.001", "type": "limit", "price": "99800",
        "stop_loss": "98800", "valid_minutes": 60})
    assert r.status_code == 200, r.text
    assert await bus.r.xlen(S.ORDER_REQUESTS) == before + 1
    [(_, fields)] = await bus.r.xrevrange(S.ORDER_REQUESTS, count=1)
    sent = S.loads(fields[b"data"])
    left = datetime.fromisoformat(sent["expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=59) < left <= timedelta(minutes=60)
    rows = (await client.get("/api/v1/orders")).json()
    row = next(o for o in rows if o["client_order_id"] == sent["client_order_id"])
    assert datetime.fromisoformat(row["valid_until"]) == datetime.fromisoformat(sent["expires_at"])
    bad = {"venue": "binance", "symbol": "BTCUSDT", "side": "buy", "qty": "0.001", "valid_minutes": 0}
    assert (await client.post("/api/v1/orders", json=bad)).status_code == 422


def test_big_trades():
    assert gw.is_big_trade("BTCUSDT", "100000", "0.5") and not gw.is_big_trade("BTCUSDT", "100000", "0.2")
    assert gw.is_big_trade("SOLUSDT", "100", "100") and not gw.is_big_trade("SOLUSDT", "100", "99")
