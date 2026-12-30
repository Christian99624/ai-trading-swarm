"""«Ручные закрытия» on real Postgres + Redis: the endpoint, the stored result, a trade that is still running."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import func, select
from swarm_core.db.models import (
    AuditLogRow,
    CandleRow,
    DecisionRow,
    FillRow,
    OrderRow,
    PositionRow,
    SystemState,
)

pytestmark = pytest.mark.integration
URL = "/api/v1/analytics/hands-off"


async def trade(s, acc, symbol, t, fills, close_reason, exit_price, pnl, strategy="trend_pullback"):
    """A short from 100, 4 units, stop 110, target 50; `fills` are (minutes, source, price, qty)."""
    did, pid, coid = uuid.uuid4(), uuid.uuid4(), f"c-{symbol}"
    s.add(DecisionRow(id=did, venue="binance", symbol=symbol, timeframe="5m", trigger_type="candle_close",
                      status="closed", strategy_code=strategy, client_order_id=coid, ts=t))
    closed = t + timedelta(minutes=fills[-1][0]) if close_reason else None
    s.add(PositionRow(id=pid, account_id=acc, venue="binance", symbol=symbol, side="sell", qty=D(1),
                      avg_entry=D(100), realized_pnl=D(pnl), fees=D(1), opened_at=t, closed_at=closed,
                      exit_price=exit_price, close_reason=close_reason, source="agents", decision_id=did))
    for n, (minute, source, price, qty) in enumerate([(0, "orchestrator", 100, 4), *fills]):
        first = n == 0
        o = OrderRow(id=uuid.uuid4(), client_order_id=coid if first else f"{coid}-{n}", account_id=acc,
                     venue="binance", symbol=symbol, side="sell" if first else "buy", type="market", qty=D(qty),
                     requested_qty=D(qty), stop_loss=D(110) if first else None, take_profit=D(50) if first else None,
                     reduce_only=not first, status="filled", source=source)
        s.add(o)
        await s.flush()
        s.add(FillRow(order_id=o.id, ts=t + timedelta(minutes=minute), price=D(price), qty=D(qty), fee=D("0.1"),
                      fee_currency="USDT", liquidity="taker", slippage_bps=D(0)))
    return pid


def bars(symbol, t, prices):
    return [CandleRow(venue="binance", symbol=symbol, timeframe="1m", ts=t + timedelta(minutes=i), open=D(p), high=D(p),
                      low=D(p), close=D(p), volume=D(1)) for i, p in enumerate(prices)]


async def test_hands_off_endpoint(stack):
    bus, client, exe = stack
    assert (await client.get(URL)).json()["rows"] == []
    t = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(minutes=40)
    async with exe.Session() as s:
        acc = exe.account_id
        whole = await trade(s, acc, "AUSDT", t, [(10, "manual:close", 95, 4)], "manual", D(95), 20)
        s.add_all(bars("AUSDT", t, [98] * 20 + [111] * 20))  # would have hit the stop
        await trade(s, acc, "BUSDT", t, [(10, "manual:close", 95, 4)], "manual", D(95), 20)
        s.add_all(bars("BUSDT", t, [90] * 40))  # would still run, further in profit
        await trade(s, acc, "CUSDT", t, [(5, "manual:close_25%", 95, 1), (30, "system:take_profit", 50, 3)],
                    "take_profit", D(50), 155)
        s.add_all(bars("CUSDT", t, [95] * 40))
        await trade(s, acc, "DUSDT", t, [(10, "system:stop_loss", 110, 4)], "stop_loss", D(110), -40)
        await trade(s, acc, "EUSDT", t, [(10, "manual:close", 95, 4)], "manual", D(95), 20)  # no candles
        s.add(AuditLogRow(actor="user", action="position_protect", target=str(whole), ts=t + timedelta(minutes=2),
                          before={"stop_loss": "110"}, after={"stop_loss": "112"}))
        await s.commit()

    d = (await client.get(URL)).json()
    rows = {r["symbol"]: r for r in d["rows"]}
    assert set(rows) == {"AUSDT", "BUSDT", "CUSDT", "EUSDT"}  # DUSDT was never touched
    a, b, c = rows["AUSDT"], rows["BUSDT"], rows["CUSDT"]
    assert (a["alt"]["reason"], a["verdict"], a["moved_levels"], a["alt"]["stop"]) == ("stop", "helped", True, 110)
    assert a["actual"]["net"] == 19 and a["alt"]["net"] < -40
    assert (b["alt"]["status"], b["verdict"]) == ("running", "hurt")
    assert c["alt"]["own"] and c["verdict"] == "hurt"  # the quarter closed at 95 would have left at 50 too
    assert rows["EUSDT"]["alt"]["status"] == "no_data" and rows["EUSDT"]["diff"] is None
    assert (d["done"]["trades"], d["done"]["helped"], d["done"]["hurt"], d["running"]["trades"]) == (2, 1, 1, 1)

    async with exe.Session() as s:  # only the finished ones are stored
        assert await s.scalar(select(func.count()).where(SystemState.key.startswith("whatif:"))) == 2
    assert (await client.get(URL)).json()["done"] == d["done"]
