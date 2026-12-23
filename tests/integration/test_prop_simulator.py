"""The challenge simulator end to end: the lab service runs it on request, the gateway serves the report."""

from __future__ import annotations

import asyncio
import pickle

import numpy as np
import pandas as pd
import pytest
from swarm_core.config.settings import get_settings
from swarm_core.lab import live_set, run_state
from swarm_core.lab.engine import TradeRec


def candles(seed):
    idx = pd.date_range("2023-06-01", "2024-09-01", freq="5min", tz="UTC", inclusive="left")
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.0015, len(idx))))
    open_ = np.r_[100.0, close[:-1]]
    return pd.DataFrame({"open": open_, "high": np.maximum(open_, close) * 1.0005,
                         "low": np.minimum(open_, close) * 0.9995, "close": close, "volume": 1e6,
                         "buy_volume": 5e5}, index=idx)


def setup_trade(day, exit_):
    t = pd.Timestamp(day, tz="UTC") + pd.Timedelta(hours=14)
    return TradeRec("BTCUSDT", 1, t - pd.Timedelta(minutes=5), t, t + pd.Timedelta(hours=1), 100.0, exit_, 98.0,
                    104.0, "take_profit", 0.0005, 0.0002, 12)


@pytest.fixture
async def lab(stack, tmp_path, monkeypatch):
    from services.lab import main as M
    from services.lab import prop_job
    monkeypatch.setenv("LAB_SOURCE", "bybit")
    monkeypatch.setenv("LAB_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LAB_RESULTS_DIR", str(tmp_path / "results"))
    for k, s in enumerate(("BTCUSDT", "ETHUSDT")):
        candles(k).to_pickle(tmp_path / f"bybit-{s}-5m.pkl")
    (tmp_path / "results").mkdir()
    # a Saturday breakout is skipped by the Session Agent's rule, a Tuesday afternoon one is not
    recs = [setup_trade("2024-03-05", 104.0), setup_trade("2024-03-09", 104.0)]
    (tmp_path / "results" / prop_job.AGENT_TRADES).write_bytes(pickle.dumps({"ag_breakout": recs}))
    monkeypatch.setattr(M, "POLL_S", 0.05)
    svc = M.LabService(load=lambda tf: None)
    async with svc.Session() as s:
        await live_set.seed(s, get_settings())
        await s.commit()
    yield svc, stack[0], stack[1]


async def test_request_runs_the_simulator_and_the_report_is_served(lab):
    from services.agents.main import AgentsService
    await AgentsService().bootstrap()  # registers the agents' setups
    svc, bus, client = lab
    r = (await client.get("/api/v1/prop/simulator")).json()
    assert r["report"] is None and r["run"]["state"] == "never" and r["run"]["available"] is False
    assert (await client.post("/api/v1/prop/simulator/run")).status_code == 503
    task = asyncio.create_task(svc.run())
    try:
        for _ in range(100):
            if await bus.r.exists(run_state.ALIVE):
                break
            await asyncio.sleep(0.05)
        assert (await client.post("/api/v1/prop/simulator/run")).status_code == 202
        for _ in range(900):
            r = (await client.get("/api/v1/prop/simulator")).json()
            if r["run"]["state"] in ("ok", "error"):
                break
            await asyncio.sleep(0.1)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert r["run"]["state"] == "ok", r["run"]
    rep = r["report"]
    assert rep["source"] == "bybit" and rep["rules"]["initial"] == 5000 and rep["rules"]["targets"] == [0.10, 0.05]
    assert [v["size"] for v in rep["variants"]] == [0.5, 1.0, 1.5, 2.0]
    v = rep["variants"][1]
    assert v["passed"] + v["failed"] + v["unfinished"] == v["starts"] > 0
    assert rep["orders"] == len(v["spread"]) == 9
    used = {s["code"]: s for s in rep["strategies"]}
    assert {"js_donchian_stop", "js_dual_thrust", "ag_breakout"} <= set(used)
    assert used["ag_breakout"]["risk"] == pytest.approx(0.001) and used["ag_breakout"]["trades"] <= 1
    assert "ag_liquidation_fade" in {x["code"] for x in rep["excluded"]}


def test_setup_trades_follow_the_live_filters():
    from services.lab.prop_job import setup_trades
    fr = {"BTCUSDT": candles(0)}
    recs = [setup_trade("2024-03-05", 104.0), setup_trade("2024-03-09", 104.0), setup_trade("2023-12-05", 104.0)]
    assert [t.entry_time.day for t in setup_trades("ag_breakout", recs, fr, 0.001, 0.25)] == [5]
    assert len(setup_trades("ag_session_breakout", recs, fr, 0.001, None)) == 2  # no weekend rule for this one
    assert setup_trades("ag_breakout", recs, fr, 0.001, 0.01) == []  # costs above the cap


def test_challenge_comes_from_the_profile_settings():
    from services.lab.prop_job import challenge_of, challenge_rules, sim_challenge
    cfg = get_settings()
    c = challenge_of(cfg, {"phase": "2", "initial": "10000", "target_pct": "0.06", "risk_pct": "0.5",
                           "target_guard": False})
    assert float(challenge_rules(cfg, c).initial) == 10000
    s = sim_challenge(c)
    assert s.targets == (0.10, 0.06) and s.own_risk == 0.005 and s.target_guard is False and s.min_days == 4
    assert sim_challenge(challenge_of(cfg, None)).target_guard is True
    with pytest.raises(ValueError, match="Two-Step"):
        challenge_of(cfg, {"program": "one_step"})


async def test_ml_filtered_strategy_is_left_out_and_said_so():
    from services.lab.prop_job import collect
    e = {"code": "sa_msb_ob_cf", "timeframe": "5m", "symbols": ["BTCUSDT"], "risk_mult": 0.25}
    trades, used, left = collect({"entries": [e], "setups": ["trend_pullback"], "risk": 0.01}, get_settings(),
                                 {"BTCUSDT": candles(0)}, {})
    assert not trades and not used
    assert [x["code"] for x in left] == ["sa_msb_ob_cf", "ag_trend_pullback"]
