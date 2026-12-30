"""Agents service end-to-end on real Postgres + Redis with risk and execution running.

Agent opinions are fixed by stub agents (the market itself is covered by unit tests); everything
after the opinions is the real path: decision trace -> Semi-Auto proposal -> user confirm via API ->
Risk Engine -> paper fill -> Exit Agent ownership -> close -> result booked for strategy stats.
"""

from __future__ import annotations

import asyncio
from decimal import Decimal as D

import pytest
from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Levels, Stance
from swarm_core.bus import streams as S
from swarm_core.domain.models import OrderRequest, Side
from swarm_core.risk.manual_pause import MAIN, pause_key, pause_reason

pytestmark = pytest.mark.integration


class Stub(BaseAgent):
    def __init__(self, code: str, stance: Stance, conf: float = 0.8, **kw) -> None:
        self.code, self.name, self.role = code, code, "stub"
        self.stance, self.conf, self.kw = stance, conf, kw

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        return self.opinion(self.stance, self.conf, f"stub {self.code}", **self.kw)


def stubs(news: Stance = Stance.NEUTRAL) -> dict[str, BaseAgent]:
    lv = Levels(entry=D("100010"), stop_loss=D("98010"), take_profit=D("104010"))
    agents = [Stub("market_analyst", Stance.LONG), Stub("entry", Stance.LONG, levels=lv, strategy="breakout"),
              Stub("scalper", Stance.LONG, 0.5), Stub("news", news, 1.0), Stub("hedge", Stance.INFO, 1.0,
              data={"size_mult": 1.0}), Stub("strategy", Stance.INFO, 1.0, data={"size_mult": 1.0}),
              Stub("risk_manager", Stance.INFO, 1.0, data={"qty": "0.05"})]
    return {a.code: a for a in agents}


async def wait_for(fn, tries: int = 60):
    for _ in range(tries):
        v = await fn()
        if v:
            return v
        await asyncio.sleep(0.1)
    return None


@pytest.fixture
async def agents_svc(stack):
    bus, client, exe = stack
    from services.agents.main import AgentsService
    svc = AgentsService()
    await svc.bootstrap()
    task = asyncio.create_task(svc.consume())
    yield svc, bus, client
    task.cancel()


async def test_semi_auto_proposal_confirm_and_close(agents_svc):
    svc, bus, client = agents_svc
    r = await client.put("/api/v1/agents/settings", json={"approval": "manual"})
    assert r.json()["approval"] == "manual"
    svc.agents = stubs()

    await svc.decide("BTCUSDT", {"test": True})
    props = (await client.get("/api/v1/proposals")).json()
    assert len(props) == 1 and props[0]["side"] == "buy" and D(props[0]["qty"]) == D("0.05")
    dec = (await client.get(f"/api/v1/decisions/{props[0]['decision_id']}")).json()
    assert dec["status"] == "proposed" and [s["agent"] for s in dec["steps"]][:2] == ["market_analyst", "entry"]
    assert len(dec["messages"]) == 7

    assert (await client.post(f"/api/v1/proposals/{props[0]['id']}/confirm")).status_code == 200
    managed = await wait_for(lambda: bus.get_json(S.managed_key("binance", "BTCUSDT")))
    assert managed and D(managed["entry"]) == D("100010") and managed["strategy"] == "breakout"

    async def executed():  # the status is written just after the managed key
        d = (await client.get(f"/api/v1/decisions/{props[0]['decision_id']}")).json()
        return d if d["status"] == "executed" else None
    dec = await wait_for(executed)
    assert dec and dec["order"]["status"] == "filled"

    # while the position is open the symbol belongs to the Exit Agent: no new decision
    await svc.decide("BTCUSDT", {"test": 2})
    assert len((await client.get("/api/v1/decisions")).json()) == 1

    closed = await client.post("/api/v1/positions/binance/BTCUSDT/close")
    assert closed.json()["status"] == "filled"
    await svc.manage_positions()
    dec = (await client.get(f"/api/v1/decisions/{props[0]['decision_id']}")).json()
    assert dec["status"] == "closed" and dec["r_multiple"] is not None and D(dec["r_multiple"]) < 0  # fees + spread
    assert await bus.get_json(S.managed_key("binance", "BTCUSDT")) is None
    strat = {s["code"]: s for s in (await client.get("/api/v1/strategies")).json()}
    assert strat["breakout"]["trades"] == 1
    marks = (await client.get("/api/v1/agents/markers", params={"venue": "binance", "symbol": "BTCUSDT"})).json()
    assert [m["kind"] for m in marks] == ["entry", "exit"]


async def test_coin_closed_by_hand_waits_4h(agents_svc):
    svc, bus, client = agents_svc
    await client.put("/api/v1/agents/settings", json={"approval": "auto"})
    svc.agents = stubs()
    key = S.managed_key("binance", "BTCUSDT")

    async def open_trade():
        await svc.decide("BTCUSDT", {})
        assert await wait_for(lambda: bus.get_json(key))

    # the swarm's own exit starts no pause
    await open_trade()
    pos = (await client.get("/api/v1/positions")).json()[0]
    await bus.publish(S.ORDER_REQUESTS, OrderRequest(
        account_id=(await bus.r.get(S.DEFAULT_ACCOUNT)).decode(), venue="binance", symbol="BTCUSDT", side=Side.SELL,
        qty=D(pos["qty"]), reduce_only=True, source="agent:exit"), kind="order")

    async def flat():
        return (await client.get("/api/v1/positions")).json() == []
    assert await wait_for(flat)
    await svc.manage_positions()
    assert await pause_reason(bus, MAIN, "BTCUSDT") is None

    # closed by hand: no new trade, and the journal says why
    await open_trade()
    assert (await client.post("/api/v1/positions/binance/BTCUSDT/close")).json()["status"] == "filled"
    await svc.manage_positions()
    await svc.decide("BTCUSDT", {})
    d = (await client.get("/api/v1/decisions")).json()[0]
    assert d["status"] == "no_trade" and "закрыли вручную" in d["summary"]
    assert await bus.r.ttl(pause_key(MAIN, "BTCUSDT")) > 4 * 3600 - 60

    # the person's own order goes through, and closing it does not start the pause again
    ttl = await bus.r.ttl(pause_key(MAIN, "BTCUSDT"))
    own = await client.post("/api/v1/orders", json={"venue": "binance", "symbol": "BTCUSDT", "side": "buy",
                                                     "qty": "0.01", "stop_loss": "98010"})
    assert own.json()["status"] == "filled", own.text
    await client.post("/api/v1/positions/binance/BTCUSDT/close")
    assert await bus.r.ttl(pause_key(MAIN, "BTCUSDT")) <= ttl

    await bus.r.delete(pause_key(MAIN, "BTCUSDT"))  # 4 h later
    await open_trade()


async def test_early_take_closes_half_once_and_r_counts_the_whole_trade(agents_svc):
    svc, bus, client = agents_svc
    await client.put("/api/v1/agents/settings", json={"approval": "auto"})
    svc.agents = stubs()

    class At2R(Stub):
        async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
            due = not ctx.managed["early_done"]
            return self.opinion(Stance.INFO, 1, "2R", data={"action": "reduce", "part": "0.5"} if due else {})
    svc.agents["exit"] = At2R("exit", Stance.INFO)
    svc.cfg = svc.cfg.model_copy(update={"early_take_part": D("0.5")})
    await svc.decide("BTCUSDT", {"test": True})
    key = S.managed_key("binance", "BTCUSDT")
    m = await wait_for(lambda: bus.get_json(key))
    assert m["early_take"] == {"r": "2", "part": "0.5"}

    async def qty():
        rows = (await client.get("/api/v1/positions")).json()
        return next((D(p["qty"]) for p in rows if p["symbol"] == "BTCUSDT"), None)

    async def halved():
        return await qty() == D("0.025")
    assert await qty() == D("0.05")
    before = await bus.r.xlen(S.ORDER_REQUESTS)
    await asyncio.gather(svc.exit_step(key, m), svc.exit_step(key, m))  # candle and housekeeping passes at once
    assert await bus.r.xlen(S.ORDER_REQUESTS) == before + 1
    assert await wait_for(halved)
    m = await bus.get_json(key)
    from datetime import UTC, datetime, timedelta

    from services.agents.main import early_done
    later = datetime.now(UTC) + timedelta(hours=1)
    assert early_done(m, D("0.025"), later)  # done for good
    assert early_done(m, D("0.05"), datetime.now(UTC)) and not early_done(m, D("0.05"), later)  # lost order: again

    await client.post("/api/v1/positions/binance/BTCUSDT/close")
    await svc.manage_positions()
    dec = (await client.get(f"/api/v1/decisions/{m['decision_id']}")).json()
    assert dec["status"] == "closed"
    assert D(dec["r_multiple"]) == (D(dec["realized_pnl"]) / (D("2000") * D("0.05"))).quantize(D("0.0001"))


async def test_early_take_of_the_whole_trade_moves_the_target(agents_svc):
    svc, bus, client = agents_svc
    await client.put("/api/v1/agents/settings", json={"approval": "manual"})
    svc.agents = stubs()
    svc.cfg = svc.cfg.model_copy(update={"early_take_part": D(1), "early_take_r": D("1.5"),
                                         "early_take_scope": "setups"})
    await svc.decide("BTCUSDT", {"test": True})
    assert D((await client.get("/api/v1/proposals")).json()[0]["take_profit"]) == D("103010")


async def test_veto_and_reject(agents_svc):
    svc, bus, client = agents_svc
    await client.put("/api/v1/agents/settings", json={"approval": "manual"})
    svc.agents = stubs(news=Stance.BLOCK)
    await svc.decide("BTCUSDT", {})
    decs = (await client.get("/api/v1/decisions")).json()
    assert decs[0]["status"] == "no_trade" and "news" in decs[0]["summary"]

    svc.agents = stubs()
    await svc.decide("BTCUSDT", {})
    p = (await client.get("/api/v1/proposals")).json()[0]
    await client.post(f"/api/v1/proposals/{p['id']}/reject", json={"reason": "not now"})
    got = await wait_for(lambda: _status(client, p["decision_id"], "rejected"))
    assert got
    assert (await client.post(f"/api/v1/proposals/{p['id']}/confirm")).status_code == 409


async def test_auto_mode_submits_and_risk_can_reject(agents_svc):
    svc, bus, client = agents_svc
    await client.put("/api/v1/agents/settings", json={"approval": "auto"})
    svc.agents = stubs()
    await bus.r.delete(S.heartbeat_key("binance"))  # exchange connection lost
    await svc.decide("BTCUSDT", {})
    d = (await client.get("/api/v1/decisions")).json()[0]
    got = await wait_for(lambda: _status(client, d["id"], "rejected"))
    assert got and "broker connection" in got["summary"]


async def test_kill_switch_stops_new_decisions(agents_svc):
    svc, bus, client = agents_svc
    svc.agents = stubs()
    await client.post("/api/v1/risk/kill-switch", json={"reason": "test"})
    await svc.decide("BTCUSDT", {})
    assert (await client.get("/api/v1/decisions")).json() == []
    await client.post("/api/v1/risk/resume")
    await svc.decide("BTCUSDT", {})
    assert len((await client.get("/api/v1/decisions")).json()) == 1


async def _status(client, decision_id: str, status: str):
    d = (await client.get(f"/api/v1/decisions/{decision_id}")).json()
    return d if d["status"] == status else None


async def test_agents_api_lists_and_guards(agents_svc):
    svc, bus, client = agents_svc
    agents = (await client.get("/api/v1/agents")).json()
    assert agents[0]["code"] == "orchestrator" and len(agents) == 12
    assert (await client.patch("/api/v1/agents/risk_manager", json={"enabled": False})).status_code == 400
    assert (await client.patch("/api/v1/agents/scalper", json={"llm_enabled": True})).status_code == 400
    assert (await client.patch("/api/v1/agents/news", json={"enabled": False})).json()["enabled"] is False
    st = (await client.get("/api/v1/agents/settings")).json()
    assert st["llm"]["configured"] is False and st["venue"] == "binance"


async def test_memory_cases_and_cross_venue_data(stack):
    """Closed agent trades come back as (features, R) for recall; funding and liquidations span venues."""
    import uuid
    from datetime import UTC, datetime

    from swarm_core.db.models import DecisionRow, DecisionStepRow, LiquidationRow

    from services.agents.main import AgentsService

    bus, client, exe = stack
    svc = AgentsService()
    svc.cfg.venues = ["binance", "bybit"]
    now = datetime.now(UTC)
    async with svc.Session() as s:
        for r, feats in ((D("1.5"), {"strategy": "breakout", "side": "long"}), (None, {"strategy": "x"})):
            did = uuid.uuid4()
            s.add(DecisionRow(id=did, venue="binance", symbol="BTCUSDT", timeframe="5m", trigger_type="t",
                              status="executed", strategy_code="breakout", r_multiple=r,
                              closed_at=now if r is not None else None))
            await s.flush()
            s.add(DecisionStepRow(decision_id=did, agent_code="strategy", step_order=5, stance="info",
                                  confidence=D(1), rationale="t", latency_ms=1,
                                  output={"data": {"features": feats}}))
        for venue, side, usd in (("binance", "sell", "600000"), ("bybit", "sell", "700000")):
            s.add(LiquidationRow(venue=venue, symbol="BTCUSDT", ts=now, side=side, price=D(1), qty=D(usd)))
        await s.commit()
        cases = await svc.memory_cases(s)
    assert cases == [({"strategy": "breakout", "side": "long"}, 1.5)]  # open trades are not memories yet

    await bus.set_json(S.mark_key("bybit", "BTCUSDT"), {"funding_rate": "0.0009"})
    await bus.set_json(S.mark_key("binance", "BTCUSDT"), {"funding_rate": "0.0001", "mark_price": "100000"})
    d = await svc.derivatives("BTCUSDT")
    assert d["mark_price"] == "100000" and d["funding_by_venue"] == {"binance": 0.0001, "bybit": 0.0009}
    assert abs(d["funding_avg"] - 0.0005) < 1e-12
    ctx = await svc.context("BTCUSDT", datetime.now(UTC))
    assert ctx.liquidations["sell"] == D("1300000") and len(ctx.memory) == 1
