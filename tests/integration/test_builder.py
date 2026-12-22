"""Strategy builder end to end: save a strategy from rule blocks, test it in the lab, put it into trading where
the agents pick it up, edit rules only out of trading, delete."""

from __future__ import annotations

import json
import shutil

import pytest
from swarm_core.lab import builder as B
from swarm_core.lab import run_state
from swarm_core.lab.runner import RESULTS_PATH
from swarm_core.lab.strategies import REGISTRY

from packages.core.tests.test_lab_builder import candles, pullback


@pytest.fixture
async def env(stack, tmp_path, monkeypatch):
    from services.agents.main import AgentsService

    shutil.copy(RESULTS_PATH, tmp_path / "results.json")
    monkeypatch.setenv("LAB_RESULTS_DIR", str(tmp_path))
    bus, client, _ = stack
    await bus.r.set(run_state.ALIVE, "1")
    s = AgentsService()
    await s.bootstrap()
    yield s, bus, client, tmp_path
    for code in [c for c in REGISTRY if c.startswith(B.PREFIX)]:
        del REGISTRY[code]


def spec(**kw) -> dict:
    return json.loads(pullback(**({"symbols": ["BTCUSDT", "ETHUSDT"]} | kw)).model_dump_json())


async def fake_lab_test(bus, tmp_path, sid: str, record: dict) -> dict:
    """What the lab service does for a queued test, on synthetic candles instead of the history."""
    from services.lab.builder_job import evaluate, merge

    raw = await bus.r.rpop(run_state.BUILDER_QUEUE)
    req = json.loads(raw)
    assert req["id"] == sid and req["n_trials"] >= 1
    sp = B.Spec.model_validate(record["spec"])
    frames = {s: candles(40000, seed=i) for i, s in enumerate(sp.symbols)}
    import pandas as pd
    from swarm_core.lab import runner as R
    old = (R.START, R.OOS_START, R.END)
    R.START, R.OOS_START, R.END = (pd.Timestamp("2024-01-01", tz="UTC"), pd.Timestamp("2024-03-01", tz="UTC"),
                                   pd.Timestamp("2024-05-20", tz="UTC"))
    try:
        row = evaluate(sid, sp, req["n_trials"], frames, record["updated_at"])
    finally:
        R.START, R.OOS_START, R.END = old
    merge(row, tmp_path)
    return row


async def test_builder_flow(env):
    agents, bus, client, tmp = env
    meta = (await client.get("/api/v1/builder/meta")).json()
    assert {"ema", "rsi", "donchian_high"} <= {i["kind"] for i in meta["indicators"]} and meta["templates"]

    bad = await client.post("/api/v1/builder", json={"spec": spec(symbols=["DOGEUSDT"])})
    assert bad.status_code == 422 and "монеты" in bad.json()["detail"]
    r = await client.post("/api/v1/builder", json={"spec": spec()})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["result"] is None and "EMA 20 выше EMA 50" in r.json()["summary"]

    # not tested yet: cannot trade
    assert (await client.post(f"/api/v1/builder/{sid}/live", json={})).status_code == 409

    t = await client.post(f"/api/v1/builder/{sid}/test")
    assert t.status_code == 202 and t.json()["state"] == "queued"
    assert (await client.post(f"/api/v1/builder/{sid}/test")).status_code == 409  # already queued
    rec = (await client.get(f"/api/v1/builder/{sid}")).json()
    row = await fake_lab_test(bus, tmp, sid, {"spec": rec["spec"], "updated_at": rec["updated_at"]})
    await bus.r.delete(run_state.BUILDER_STATUS + sid)

    view = (await client.get(f"/api/v1/builder/{sid}")).json()
    assert view["result_fresh"] and view["result"]["verdict"] == row["verdict"] and view["result"]["equity"]
    lab = (await client.get("/api/v1/lab/results")).json()
    assert B.code_of(sid) in {x["code"] for x in lab["strategies"]}

    if row["verdict"] == "REJECT":  # random candles: force a tradable verdict for the rest of the flow
        doc = json.loads((tmp / "results.json").read_text())
        for x in doc["strategies"]:
            if x["code"] == B.code_of(sid):
                x["verdict"] = "WATCH"
        (tmp / "results.json").write_text(json.dumps(doc))

    live = await client.post(f"/api/v1/builder/{sid}/live", json={})
    assert live.status_code == 201, live.text
    assert live.json()["risk_mult"] == 0.25 and live.json()["symbols"] == ["BTCUSDT", "ETHUSDT"]
    assert B.code_of(sid) in await agents.lab_set()
    strategies = (await client.get("/api/v1/strategies")).json()
    assert any(x["code"] == f"lab:{B.code_of(sid)}" for x in strategies)

    # rules change only out of trading, and a change makes the test stale
    assert (await client.put(f"/api/v1/builder/{sid}", json={"spec": spec(name="Другая")})).status_code == 409
    assert (await client.delete(f"/api/v1/builder/{sid}/live")).status_code == 200
    up = await client.put(f"/api/v1/builder/{sid}", json={"spec": spec(name="Другая")})
    assert up.status_code == 200 and up.json()["name"] == "Другая" and not up.json()["result_fresh"]
    assert (await client.post(f"/api/v1/builder/{sid}/live", json={})).status_code == 409

    # delete: out of the list and the lab report, the registry keeps the class for the history
    gone = await client.delete(f"/api/v1/builder/{sid}")
    assert gone.status_code == 200
    assert sid not in {x["id"] for x in (await client.get("/api/v1/builder")).json()}
    assert B.code_of(sid) not in {x["code"] for x in (await client.get("/api/v1/lab/results")).json()["strategies"]}
    assert (await client.get(f"/api/v1/builder/{sid}")).status_code == 404


async def test_delete_takes_a_live_strategy_out_of_trading(env):
    agents, bus, client, tmp = env
    sid = (await client.post("/api/v1/builder", json={"spec": spec()})).json()["id"]
    await client.post(f"/api/v1/builder/{sid}/test")
    rec = (await client.get(f"/api/v1/builder/{sid}")).json()
    await fake_lab_test(bus, tmp, sid, {"spec": rec["spec"], "updated_at": rec["updated_at"]})
    doc = json.loads((tmp / "results.json").read_text())
    for x in doc["strategies"]:
        if x["code"] == B.code_of(sid):
            x["verdict"] = "PASS"
    (tmp / "results.json").write_text(json.dumps(doc))
    assert (await client.post(f"/api/v1/builder/{sid}/live", json={"symbols": ["ETHUSDT"]})).status_code == 201
    assert (await agents.lab_set())[B.code_of(sid)]["symbols"] == ["ETHUSDT"]
    r = await client.delete(f"/api/v1/builder/{sid}")
    assert r.json()["was_live"] is True
    assert B.code_of(sid) not in await agents.lab_set()


async def test_draft_without_claude_says_so(env):
    _, _, client, _ = env
    r = await client.post("/api/v1/builder/draft", json={"text": "покупай пробой Donchian 20 на часовике"})
    assert r.status_code == 503 and "ANTHROPIC_API_KEY" in r.json()["detail"]
