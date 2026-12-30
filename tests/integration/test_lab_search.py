"""The lab service runs the night search and collects funding and liquidations; finds trade only on the user's «+»."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy import delete
from swarm_core.config.settings import get_settings
from swarm_core.db.models import FlowBarRow, LiquidationRow, StrategyRow, SystemState
from swarm_core.lab import live_set, run_state
from swarm_core.lab import market_history as H
from swarm_core.lab import search as Q
from swarm_core.lab.strategies import REGISTRY

from services.lab import search_job

NOOP = ["-c", "print('@{\"progress\": 50}')"]


@pytest.fixture
async def service(stack, tmp_path, monkeypatch):
    from services.lab import main as M
    monkeypatch.setattr(M, "POLL_S", 0.05)
    monkeypatch.setattr(M.os, "getloadavg", lambda: (0.0, 0.0, 0.0))
    monkeypatch.setenv("LAB_RESULTS_DIR", str(tmp_path))
    svc = M.LabService(job=NOOP, load=lambda tf: None)
    svc.history_job = NOOP
    tasks = []

    def start():
        tasks.append(asyncio.create_task(svc.run()))
    yield svc, start, stack[0], stack[1], tmp_path
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def until(f, n=150):
    for _ in range(n):
        if r := await f():
            return r
        await asyncio.sleep(0.05)
    raise AssertionError("timeout")


async def test_button_searches_and_a_find_trades_only_after_plus(service):
    svc, start, bus, client, out = service
    assert (await client.post("/api/v1/lab/search/run")).status_code == 503
    c = Q.cells()["js_turtle:1d"][0]
    REGISTRY.pop(c.code, None)
    row = {"search": {**c.as_dict(), "id": c.id, "found_at": "2026-12-23T03:00:00+00:00", "ever_found": True}}
    msg = json.dumps(search_job.result({"finished": True, "tried": 24}, {"rows": {c.id: row}}))  # what the job prints
    svc.search_job = ["-c", f"import sys; assert 'budget_s' in sys.stdin.read(); print('@' + {msg!r})"]
    start()
    await until(lambda: bus.r.exists(run_state.ALIVE))
    assert (await client.post("/api/v1/lab/search/run")).status_code == 202

    async def done():
        r = (await client.get("/api/v1/lab/search")).json()
        return r if r["run"]["state"] == "ok" else None
    r = await until(done)
    assert r["report"] is None and r["live"] == [] and svc.search_left == 0  # finished: no more slices tonight

    per = {"BTCUSDT": {"out_of_sample": {"trades": 40, "net_pnl": 5.0}}}
    doc = {"generated_at": "2", "strategies": [{"code": c.code, "verdict": "PASS", "per_symbol": per, "timeframe": "1d",
                                                "out_of_sample": {"sharpe": 3.0}}]}
    async with svc.Session() as s:  # a PASS find is not added by itself
        await live_set.set_state(s, live_set.SEEN_KEY, {"native": "1"})
        assert await live_set.auto_add(s, get_settings(), lambda tf: doc if tf is None else None) == []
        await s.commit()
    (out / "results.json").write_text(json.dumps(doc))
    REGISTRY.pop(c.code, None)  # a gateway that has not read the finds yet
    e = await client.post("/api/v1/lab/live", json={"code": c.code})
    assert e.status_code == 201, e.text
    assert e.json()["timeframe"] == "1d"
    async with svc.Session() as s:
        row = await s.get(StrategyRow, "lab:" + c.code)
        assert row.params["trial"] is True and row.name == Q.title(c)  # the common 30-trade trial, no fixed share
        assert "risk_mult" not in row.params and "hl_risk_mult" not in row.params
        REGISTRY.pop(c.code)
        assert c.code in await live_set.entries(s, get_settings())  # another process compiles it from the database
    assert (await client.get("/api/v1/lab/search")).json()["live"] == [c.code]


async def test_history_is_collected_beside_the_queue(service, monkeypatch):
    from services.lab import main as M
    svc, start, bus, client, _ = service
    monkeypatch.setattr(M, "HISTORY_FIRST_S", 0)
    assert (await client.get("/api/v1/lab/market-history")).json()["run"]["state"] == "never"
    svc.history_job = ["-c", "import time; time.sleep(3)"]
    svc.search_job = ["-c", "print('@{\"finished\": true}')"]
    start()

    async def state(path):
        return (await client.get(f"/api/v1/lab/{path}")).json()["run"]["state"]
    await until(lambda: _is(state("market-history"), "running"))
    await until(lambda: bus.r.exists(run_state.ALIVE))
    await client.post("/api/v1/lab/search/run")
    await until(lambda: _is(state("search"), "ok"))
    assert await state("market-history") == "running"  # the search did not wait for it
    await until(lambda: _is(state("market-history"), "ok"))


async def _is(x, want):
    return await x == want


async def test_failed_slice_ends_the_night_and_is_reported(service):
    svc, start, bus, client, _ = service
    svc.search_job = ["-c", "print('boom'); raise SystemExit(2)"]
    svc.plan_search()
    await svc.search_slice()
    st = await bus.get_json(run_state.SEARCH_STATUS)
    assert st["state"] == "error" and "boom" in st["error"] and svc.search_left == 0


async def test_busy_server_postpones_the_search(service, monkeypatch):
    from services.lab import main as M
    svc, _, bus, *_ = service
    svc.search_job = ["-c", "raise SystemExit(2)"]
    monkeypatch.setattr(M.os, "getloadavg", lambda: (99.0, 999.0, 99.0))
    svc.plan_search()
    await svc.search_slice()
    assert await bus.get_json(run_state.SEARCH_STATUS) is None and svc.search_left > 0
    svc.search_until = datetime.now(UTC)
    await svc.search_slice()
    assert svc.search_left == 0


async def test_liquidations_from_the_database(service, tmp_path):
    svc, *_ = service
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    t0 = now - timedelta(hours=2)
    async with svc.Session() as s:
        await s.execute(delete(FlowBarRow).where(FlowBarRow.symbol == "XUSDT"))
        for m in range(120):
            if not 60 <= m < 80:  # the feed was down for 20 minutes
                s.add(FlowBarRow(venue="bybit", symbol="XUSDT", ts=t0 + timedelta(minutes=m), buy_volume=D(1),
                                 sell_volume=D(1), delta=D(0), cvd=D(0)))
        for m, side, qty, venue in ((1, "sell", 2, "bybit"), (2, "sell", 1, "bybit"), (3, "buy", 5, "bybit"),
                                    (3, "buy", 50, "binance")):
            s.add(LiquidationRow(ts=t0 + timedelta(minutes=m), venue=venue, symbol="XUSDT", side=side, price=D(100),
                                 qty=D(qty)))
        await s.commit()
        q = await H.update_liquidations(s, "XUSDT", now, tmp_path)
        assert len(q) == 24
        a = q.iloc[0]
        assert (a.long_usd, a.short_usd, a.long_n, a.short_n, a.max_usd, a.covered) == (300, 500, 2, 1, 500, 5)
        assert (q["covered"] < H.COVERED_MIN).sum() == 4
        s.add(LiquidationRow(ts=now + timedelta(minutes=1), venue="bybit", symbol="XUSDT", side="buy", price=D(10),
                             qty=D(1)))
        await s.commit()
        q = await H.update_liquidations(s, "XUSDT", now + timedelta(minutes=5), tmp_path)
        assert q.index.is_unique and len(q) == 25 and q.iloc[0].long_usd == 300 and q.iloc[-1].short_usd == 10
        await s.execute(delete(FlowBarRow).where(FlowBarRow.symbol == "XUSDT"))
        await s.execute(delete(SystemState).where(SystemState.key.like("search:%")))
        await s.commit()
