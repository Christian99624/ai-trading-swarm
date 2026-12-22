"""Replay and notes over real rows: an agent trade whose stop was trailed before it was hit, and a manual one."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import delete
from swarm_core.db.models import (
    AgentMessageRow,
    AuditLogRow,
    CandleRow,
    DecisionRow,
    DecisionStepRow,
    OrderRow,
    PositionRow,
)

pytestmark = pytest.mark.integration
OPEN = datetime(2026, 12, 20, 10, 0, 20, tzinfo=UTC)
CLOSE = OPEN + timedelta(minutes=60)


async def _seed(s, account_id) -> tuple[uuid.UUID, uuid.UUID]:
    did, pid, manual = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    coid = f"t-{did.hex[:12]}"
    s.add(DecisionRow(id=did, ts=OPEN - timedelta(seconds=5), venue="binance", symbol="ETHUSDT", timeframe="5m",
                      trigger_type="candle_close", status="closed", final_side="long", strategy_code="breakout",
                      summary="Пробой уровня", client_order_id=coid, closed_at=CLOSE, r_multiple=D("0.4")))
    await s.flush()
    s.add(DecisionStepRow(decision_id=did, agent_code="entry", step_order=0, stance="long", confidence=D("0.7"),
                          rationale="закрытие выше уровня", latency_ms=1, output={"levels": {"entry": "2000"}}))
    s.add(DecisionStepRow(decision_id=did, agent_code="news", step_order=1, stance="short", confidence=D("0.2"),
                          rationale="негатив", latency_ms=1))
    s.add(OrderRow(client_order_id=coid, account_id=account_id, venue="binance", symbol="ETHUSDT", side="buy",
                   type="market", qty=D(1), requested_qty=D(1), stop_loss=D(1980), take_profit=D(2100),
                   status="filled", avg_price=D(2000), source="agent:orchestrator", decision_id=did))
    s.add(PositionRow(id=pid, account_id=account_id, venue="binance", symbol="ETHUSDT", side="buy", qty=D(1),
                      avg_entry=D(2000), stop_loss=D(2010), take_profit=D(2100), realized_pnl=D(10), fees=D(2),
                      opened_at=OPEN, closed_at=CLOSE, exit_price=D(2010), close_reason="stop_loss",
                      source="agent:orchestrator", decision_id=did))
    s.add(AuditLogRow(ts=OPEN + timedelta(minutes=30), actor="agent:exit", action="position_protect", target=str(pid),
                      before={"stop_loss": "1980"}, after={"stop_loss": "2010"}))
    s.add(AgentMessageRow(ts=OPEN + timedelta(minutes=30), decision_id=did, from_agent="exit", to_agent="execution",
                          kind="move_stop", content={"stop_loss": "2010", "rationale": "трейлинг-стоп"}))
    s.add(PositionRow(id=manual, account_id=account_id, venue="binance", symbol="NOCANDLES", side="sell", qty=D(1),
                      avg_entry=D(10), stop_loss=D(9), realized_pnl=D(1), fees=D(0), opened_at=OPEN, closed_at=CLOSE,
                      exit_price=D(9), close_reason="manual", source="manual"))
    s.add(AuditLogRow(ts=OPEN + timedelta(minutes=5), actor="user", action="position_protect", target=str(manual),
                      before={"stop_loss": "11", "take_profit": "None"},
                      after={"stop_loss": "9", "take_profit": "None"}))
    await s.execute(delete(CandleRow).where(CandleRow.symbol == "ETHUSDT"))
    first = OPEN.replace(second=0) - timedelta(minutes=60)
    for i in range(180):
        px = D(2050) if i == 90 else D(2000)
        s.add(CandleRow(venue="binance", symbol="ETHUSDT", timeframe="1m", ts=first + timedelta(minutes=i),
                        open=D(2000), high=px, low=D(1995), close=D(2000), volume=D(1)))
    await s.commit()
    return pid, manual


async def test_replay_and_notes(stack):
    _, client, exe = stack
    async with exe.Session() as s:
        pid, manual = await _seed(s, exe.account_id)

    r = (await client.get(f"/api/v1/trades/{pid}/replay")).json()
    assert r["tf"] == "1m" and r["covered"] and len(r["candles"]) == 60 + 61 + 40
    assert [e["kind"] for e in r["events"]] == ["signal", "entry", "stop", "exit"]
    assert r["events"][2]["text"] == "трейлинг-стоп"
    assert r["trade"]["first_stop"] == "1980" and r["trade"]["r"] == "0.4" and r["trade"]["net_pnl"] == "8"
    assert r["entry"]["for"][0]["agent"] == "entry" and r["entry"]["against"][0]["agent"] == "news"
    assert r["exit"]["name"] == "Стоп" and "безубыток" in r["exit"]["text"]
    assert r["excursion"]["best"] == {"price": 2050, "usdt": 50, "r": 2.5}
    assert r["excursion"]["worst"]["price"] == 1995

    m = (await client.get(f"/api/v1/trades/{manual}/replay")).json()
    assert m["candles"] == [] and not m["covered"] and m["excursion"] is None
    assert m["trade"]["first_stop"] == "11" and m["trade"]["strategy"] is None
    assert [e["kind"] for e in m["events"]] == ["entry", "stop", "exit"]
    assert (await client.get(f"/api/v1/trades/{pid}/replay?tf=3m")).status_code == 400
    assert (await client.get(f"/api/v1/trades/{uuid.uuid4()}/replay")).status_code == 404

    url = f"/api/v1/trades/{pid}/note"
    r = await client.put(url, json={"note": " рано вышел ", "tags": ["#FOMO", "fomo"]})
    assert r.json()["note"] == "рано вышел" and r.json()["tags"] == ["FOMO"]
    assert (await client.put(url, json={"tags": ["x" * 40]})).status_code == 400
    assert (await client.put(f"/api/v1/trades/{uuid.uuid4()}/note", json={"note": "x"})).status_code == 404
    assert list((await client.get("/api/v1/trades/notes")).json()["notes"]) == [str(pid)]
    await client.put(url, json={"note": "", "tags": []})
    assert (await client.get("/api/v1/trades/notes")).json()["notes"] == {}
    row = next(t for t in (await client.get("/api/v1/trades")).json() if t["id"] == str(pid))
    assert row["decision_id"]
