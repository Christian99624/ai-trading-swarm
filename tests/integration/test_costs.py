"""«Издержки»: fees per account and strategy from the positions and the two copy journals."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from swarm_core.bus import streams as S
from swarm_core.db.models import DecisionRow, FillRow, OrderRow, PositionRow

pytestmark = pytest.mark.integration


async def test_costs_by_account_and_strategy(stack):
    bus, client, exe = stack
    empty = (await client.get("/api/v1/analytics/costs?days=0")).json()["accounts"]
    assert [empty[k]["trades"] for k in ("demo", "prop", "hyperliquid")] == [0, 0, 0]

    end = datetime.now(UTC) - timedelta(hours=1)
    did, start = uuid.uuid4(), end - timedelta(hours=2)
    async with exe.Session() as s:
        s.add(DecisionRow(id=did, venue="binance", symbol="ETHUSDT", timeframe="4h", trigger_type="candle_close",
                          status="executed", final_side="long", strategy_code="lab:msb", client_order_id="in"))
        s.add(PositionRow(account_id=exe.account_id, venue="binance", symbol="ETHUSDT", side="buy", qty=D(1),
                          avg_entry=D(100), realized_pnl=D(-10), fees=D("0.2"), opened_at=start, closed_at=end,
                          exit_price=D(95), close_reason="stop_loss", source="agents", decision_id=did))
        # limit entry of 2, then half by market and half by the stop
        for coid, side, typ, qty, px, ts in (("in", "buy", "limit", 2, 100, start),
                                             ("cut", "sell", "market", 1, 95, end - timedelta(hours=1)),
                                             ("out", "sell", "market", 1, 95, end),
                                             ("next", "buy", "market", 9, 95, end + timedelta(minutes=5))):
            o = OrderRow(id=uuid.uuid4(), client_order_id=coid, account_id=exe.account_id, venue="binance",
                         symbol="ETHUSDT", side=side, type=typ, qty=D(qty), requested_qty=D(qty), status="filled",
                         stop_loss=D(95) if coid == "in" else None, source="agents")
            s.add(o)
            await s.flush()
            s.add(FillRow(order_id=o.id, ts=ts, price=D(px), qty=D(qty), fee=D(0), fee_currency="USDT",
                          liquidity="taker", slippage_bps=D(0)))
        await s.commit()
    copy = {"symbol": "ETHUSDT", "side": "buy", "qty": "1", "entry": "100", "exit_price": "95", "pnl": "-5.2",
            "decision_id": str(did), "closed_at": end.isoformat()}
    old = copy | {"closed_at": (end - timedelta(days=60)).isoformat()}
    await bus.r.rpush("hl:closed", S.dumps(copy), S.dumps(old))
    await bus.r.rpush("hyro:closed", S.dumps(copy | {"pnl": None, "exit_price": None}))

    r = (await client.get("/api/v1/analytics/costs?days=30")).json()["accounts"]
    d = r["demo"]
    assert (d["trades"], d["gross"], d["fees"], d["net"], d["turnover"]) == (1, -10.0, 0.2, -10.2, 390.0)
    assert d["strategies"][0]["strategy"] == "msb" and round(d["fee_r"], 4) == 0.02  # 0.2 of 2 x 5 risked
    assert round(d["slippage_est"], 4) == 0.038  # the limit entry does not slip
    assert r["hyperliquid"]["trades"] == 1 and round(r["hyperliquid"]["fees"], 5) == 0.08775
    assert r["prop"]["trades"] == 0 and r["prop"]["no_result"] == 1
    assert (await client.get("/api/v1/analytics/costs?days=0")).json()["accounts"]["hyperliquid"]["trades"] == 2
