"""The weekly report: gateway endpoint and the Monday push, on real Postgres + Redis."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from swarm_core.db.models import BalanceSnapshotRow, DecisionRow, PositionRow
from swarm_core.notify import push

pytestmark = pytest.mark.integration


async def test_weekly_endpoint_and_monday_push(stack, monkeypatch):
    bus, client, exe = stack
    assert (await client.get("/api/v1/analytics/weekly")).json()["trades"] == 0  # nothing traded yet

    async with exe.Session() as s:
        for sym, strat, day, pnl in (("ETHUSDT", "breakout", 8, "-39"), ("ETHUSDT", "breakout", 15, "-29"),
                                     ("BTCUSDT", "lab:msb", 16, "81")):
            t = datetime(2026, 6, day, 10, tzinfo=UTC)  # Mondays: 8, 15 and 22 June
            did = uuid.uuid4()
            s.add(DecisionRow(id=did, venue="binance", symbol=sym, timeframe="5m", trigger_type="candle_close",
                              status="executed", final_side="long", strategy_code=strat, closed_at=t,
                              realized_pnl=D(pnl), r_multiple=D("1")))
            s.add(PositionRow(account_id=exe.account_id, venue="binance", symbol=sym, side="buy", qty=D("1"),
                              avg_entry=D("2000"), realized_pnl=D(pnl), fees=D("1"), opened_at=t - timedelta(hours=2),
                              closed_at=t, exit_price=D("2039"), close_reason="stop_loss", source="agents",
                              decision_id=did))
        for day, eq in ((14, "10000"), (17, "10050")):
            s.add(BalanceSnapshotRow(account_id=exe.account_id, ts=datetime(2026, 6, day, 12, tzinfo=UTC),
                                     balance=D(eq), equity=D(eq), unrealized_pnl=D(0), realized_pnl_total=D(0),
                                     fees_total=D(0), gross_exposure=D(0)))
        await s.commit()

    r = (await client.get("/api/v1/analytics/weekly?week=2026-06-18")).json()
    assert (r["week"], r["first_week"], r["tz"]) == ("2026-06-15", "2026-06-08", "Europe/Amsterdam")
    assert (r["net"], r["trades"], r["equity_change"]) == (50.0, 2, 50.0)
    assert r["top"]["strategy"]["best"]["key"] == "msb" and r["top"]["strategy"]["worst"]["red_weeks"] == 2
    assert r["top"]["hour"]["best"]["key"] == 10  # opened 08:00 UTC, summer time
    assert (await client.get("/api/v1/analytics/weekly?week=2100-01-01")).status_code == 400

    sent = []

    async def fake_send(subs, payload, pem, ttl=0):
        sent.append(payload)
        return len(subs), []

    monkeypatch.setattr(push, "send", fake_send)
    await client.post("/api/v1/notify/subscribe", json={
        "endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "BPk", "auth": "xyz"}})
    from services.notifier.main import Notifier

    n = Notifier()
    await n.check_weekly(datetime(2026, 6, 22, 5, 59, tzinfo=UTC))  # 07:59 in Amsterdam
    await n.check_weekly(datetime(2026, 6, 23, 9, tzinfo=UTC))  # Tuesday
    assert sent == []
    await n.check_weekly(datetime(2026, 6, 22, 9, tzinfo=UTC))  # late on Monday still counts
    await n.check_weekly(datetime(2026, 6, 22, 10, tzinfo=UTC))
    assert [p["title"] for p in sent] == ["Неделя 15.06–21.06: +50.00 USDT"]
    assert sent[0]["url"] == "/?week=2026-06-15"
    assert (await client.put("/api/v1/notify/prefs", json={"weekly": False})).json()["weekly"] is False
    await n.check_weekly(datetime(2026, 6, 15, 9, tzinfo=UTC))
    assert len(sent) == 1  # switched off: only in the feed
    assert (await client.get("/api/v1/notify/history")).json()[0]["category"] == "weekly"
    await n.bus.close()
