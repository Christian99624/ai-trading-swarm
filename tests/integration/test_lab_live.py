"""Adding lab strategies to trading from the dashboard, and the agents picking them up without a restart."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from swarm_core.bus import streams as S
from swarm_core.config.settings import get_settings
from swarm_core.db.models import AuditLogRow
from swarm_core.indicators.ta import Bar
from swarm_core.lab import live_set
from swarm_core.lab.strategies import REGISTRY

SEEDED = {"js_donchian_stop", "js_turtle_trend", "js_dual_thrust"}


@pytest.fixture
async def svc(stack):
    from services.agents.main import AgentsService
    s = AgentsService()
    await s.bootstrap()
    return s, stack[0], stack[1]


async def test_seed_keeps_what_trades_and_survives_restart(svc):
    s, _, client = svc
    live = (await client.get("/api/v1/lab/live")).json()
    assert {e["code"] for e in live["strategies"]} == SEEDED and live["auto_add"] is True
    assert (await client.delete("/api/v1/lab/live/js_dual_thrust")).status_code == 200
    await s.bootstrap()  # a restart must not bring the removed one back
    assert set(await s.lab_set()) == SEEDED - {"js_dual_thrust"}
    codes = {r["code"] for r in (await client.get("/api/v1/strategies")).json()}
    assert "lab:js_dual_thrust" not in codes and "trend_pullback" in codes


async def test_add_toggle_symbols_remove(svc):
    s, bus, client = svc
    r = await client.post("/api/v1/lab/live", json={"code": "ft_binhv45"})
    assert r.status_code == 201, r.text
    syms = r.json()["symbols"]
    res = live_set.load_results(None)
    per = next(x for x in res["strategies"] if x["code"] == "ft_binhv45")["per_symbol"]
    assert syms and all(per[x]["out_of_sample"]["net_pnl"] > 0 for x in syms)
    assert (await s.lab_set())["ft_binhv45"]["symbols"] == syms
    row = next(x for x in (await client.get("/api/v1/strategies")).json() if x["code"] == "lab:ft_binhv45")
    assert row["source"] == "lab" and row["verdict"] == "WATCH" and row["symbols"] == syms and row["enabled"]
    assert (await client.post("/api/v1/lab/live", json={"code": "ft_binhv45"})).status_code == 409

    assert (await client.patch("/api/v1/lab/live/ft_binhv45", json={"symbols": ["SOLUSDT"]})).status_code == 200
    assert (await s.lab_set())["ft_binhv45"]["symbols"] == ["SOLUSDT"]
    for bad in ([], ["DOGEUSDT"]):
        assert (await client.patch("/api/v1/lab/live/ft_binhv45", json={"symbols": bad})).status_code == 409

    await client.patch("/api/v1/strategies/lab:ft_binhv45", json={"enabled": False})
    assert "ft_binhv45" not in await s.lab_set()
    await client.delete("/api/v1/lab/live/ft_binhv45")
    assert (await client.delete("/api/v1/lab/live/ft_binhv45")).status_code == 404
    # adding again starts enabled, even after it was switched off
    assert (await client.post("/api/v1/lab/live", json={"code": "ft_binhv45"})).status_code == 201
    assert "ft_binhv45" in await s.lab_set()
    async with s.Session() as db:
        acts = (await db.scalars(select(AuditLogRow.action).where(AuditLogRow.target == "lab:ft_binhv45"))).all()
    assert sorted(acts) == ["lab_strategy_add", "lab_strategy_add", "lab_strategy_remove", "lab_strategy_symbols",
                            "strategy_update"]
    kinds = [f[b"kind"] for _, f in await bus.r.xrange(S.AGENT_ACTIONS)]
    assert kinds.count(b"lab_set") == 4


async def test_add_on_the_timeframe_it_passed(svc):
    s, _, client = svc
    r = await client.post("/api/v1/lab/live", json={"code": "ft_adxsma", "timeframe": "4h"})
    assert r.status_code == 201, r.text
    assert (await s.lab_set())["ft_adxsma"]["timeframe"] == "4h"
    row = next(x for x in (await client.get("/api/v1/strategies")).json() if x["code"] == "lab:ft_adxsma")
    assert row["verdict"] == "PASS" and row["timeframe"] == "4h"


@pytest.mark.parametrize(("body", "status"), [
    ({"code": "js_donchian"}, 409),  # no stop
    ({"code": "ft_supertrend"}, 409),  # trailing stop
    ({"code": "sa_orb"}, 409),  # pending orders
    ({"code": "ft_binhv45", "timeframe": "3m"}, 409),
    ({"code": "nope"}, 404),
    ({"code": "ft_binhv45", "timeframe": "7m"}, 404),
])
async def test_strategies_that_cannot_trade_as_tested_are_refused(svc, body, status):
    _, _, client = svc
    assert (await client.post("/api/v1/lab/live", json=body)).status_code == status


async def test_auto_add_only_new_pass_results(svc):
    s, _, client = svc
    cfg = get_settings()

    def doc(gen, *rows):
        per = {"BTCUSDT": {"out_of_sample": {"trades": 40, "net_pnl": 5.0}}}
        return lambda tf: None if tf else {"generated_at": gen, "strategies": [
            {"code": c, "verdict": v, "per_symbol": per} for c, v in rows]}

    async def run(load):
        async with s.Session() as db:
            out = await live_set.auto_add(db, cfg, load)
            await db.commit()
        return [e["code"] for e in out]

    async with s.Session() as db:  # nothing seen yet
        assert await live_set.get_state(db, live_set.SEEN_KEY) is None
    assert await run(doc("1", ("ft_cluc", "PASS"))) == []  # the first look changes nothing
    assert await run(doc("1", ("ft_cluc", "PASS"))) == []
    new = doc("2", ("ft_cluc", "PASS"), ("js_magen", "WATCH"), ("js_donchian", "PASS"), ("js_turtle_trend", "PASS"))
    assert await run(new) == ["ft_cluc"]
    await client.delete("/api/v1/lab/live/ft_cluc")
    assert await run(doc("3", ("ft_cluc", "PASS"))) == []  # the user took it out
    assert (await client.put("/api/v1/lab/settings", json={"auto_add": False})).json() == {"auto_add": False}
    assert await run(doc("4", ("js_magen", "PASS"))) == []
    assert (await client.get("/api/v1/lab/live")).json()["auto_add"] is False


async def test_agents_evaluate_an_added_5m_strategy(svc, monkeypatch):
    """The strategy added a moment ago is asked for a signal on 5m candles; the newest bar comes from the database."""
    s, _, client = svc
    from services.agents import main as M
    now = datetime.now(UTC).replace(second=2, microsecond=0)
    now -= timedelta(minutes=now.minute % 5)
    last = int(now.timestamp()) // 300 * 300 - 300
    calls = []

    class Adapter:
        async def candles(self, symbol, tf, start):
            calls.append(tf)
            return [SimpleNamespace(ts=datetime.fromtimestamp(last - 300 * i, UTC), open=100, high=101, low=99, close=100,
                                    volume=1, buy_volume=None) for i in range(600, 0, -1)]  # without the newest bar

    s._lab_adapter = Adapter()
    bars = [Bar(ts=last - 300 * i, open=100, high=101, low=99, close=100, volume=1) for i in range(299, -1, -1)]
    seen = []

    def fake(strat, base, base_tf, at, equity, risk):
        seen.append((strat.code, strat.timeframe, base_tf, int(base.index[-1].timestamp())))
        return M.lab_live.LiveSignal(strat.code, M.lab_live.Signal.LONG, base.index[-1].isoformat(), 100.0, 90.0, 120.0)

    monkeypatch.setattr(M.lab_live, "evaluate", fake)
    assert await s.lab_signals("DOGEUSDT", now, 1000, 0.01, 100.0, bars) == []
    await client.post("/api/v1/lab/live", json={"code": "ft_binhv45", "symbols": ["BTCUSDT"]})
    out = await s.lab_signals("BTCUSDT", now, 1000, 0.01, 100.0, bars)
    assert "ft_binhv45" in [o["strategy"] for o in out]
    assert ("ft_binhv45", "5m", "5m", last) in seen
    calls.clear()
    assert await s.lab_history_5m("BTCUSDT", now, bars) is not None and calls == []  # history is kept
    gap = [Bar(ts=b.ts + 7200, open=1, high=1, low=1, close=1, volume=1) for b in bars[-3:]]
    await s.lab_history_5m("BTCUSDT", now + timedelta(hours=2), gap)
    assert calls == ["5m"]  # a hole in the series: asked again


async def test_hour_history_asks_only_for_new_hours(svc, monkeypatch):
    import pandas as pd

    s = svc[0]
    now = datetime(2026, 12, 17, 10, 0, 5, tzinfo=UTC)
    asked, skip = [], set()

    async def fetch(symbol, tf, start):
        asked.append(pd.Timestamp(start))
        idx = pd.date_range(pd.Timestamp(start).ceil("h"), pd.Timestamp(clock[0]).floor("h"), freq="h",
                            inclusive="left")
        idx = idx[~idx.isin(list(skip))]
        return pd.DataFrame({c: 1.0 for c in ("open", "high", "low", "close", "volume", "buy_volume")}, index=idx)

    clock = [now]
    monkeypatch.setattr(s, "lab_fetch", fetch)
    s._lab_hist.clear()
    full = await s.lab_history("XRPUSDT", now)
    assert len(asked) == 1 and len(full) >= s.cfg.lab_history_days * 24 - 1
    clock[0] = now + timedelta(hours=1)
    df = await s.lab_history("XRPUSDT", clock[0])
    assert asked[1] == full.index[-2] and df.index[-1] == full.index[-1] + pd.Timedelta(hours=1)
    assert (df.index[1:] - df.index[:-1] == pd.Timedelta(hours=1)).all() and len(df) == len(full)
    skip.add(full.index[100])  # an old hole in the venue's history does not force a full reload every hour
    clock[0] = now + timedelta(hours=2)
    s._lab_hist["XRPUSDT"] = (s._lab_hist["XRPUSDT"][0], df.drop(full.index[100]), s._lab_hist["XRPUSDT"][2])
    await s.lab_history("XRPUSDT", clock[0])
    assert len(asked) == 3
    clock[0] = now + timedelta(hours=4)
    skip.update(s._lab_hist["XRPUSDT"][1].index[-2:])  # the venue lost the bars where old and new meet
    await s.lab_history("XRPUSDT", clock[0])
    assert len(asked) == 5 and asked[4] < asked[0] + pd.Timedelta(days=1)  # everything again


async def test_rejected_strategy_trades_and_one_without_stop_trades_with_its_stop_variant(svc):
    s, _, client = svc
    res = live_set.load_results(None)
    rejected = next(x["code"] for x in res["strategies"] if x["verdict"] == "REJECT" and x["code"].startswith("ft_")
                    and live_set.blocker(REGISTRY[x["code"]]) is None)
    r = await client.post("/api/v1/lab/live", json={"code": rejected})
    assert r.status_code == 201, r.text
    assert rejected in await s.lab_set()

    assert live_set.blocker(REGISTRY["js_rsi2"]) and live_set.add_blocker(REGISTRY["js_rsi2"]) is None
    assert live_set.stop_twin("js_rsi2") == "js_rsi2_stop"
    r = await client.post("/api/v1/lab/live", json={"code": "js_rsi2"})
    assert r.status_code == 201, r.text
    assert r.json()["code"] == "js_rsi2_stop" and r.json()["instead_of"] == "js_rsi2"
    live = await s.lab_set()
    assert "js_rsi2_stop" in live and "js_rsi2" not in live
    blocked = (await client.get("/api/v1/lab/results")).json()["live"]["blocked"]
    assert "js_rsi2" not in blocked and "ft_supertrend" in blocked  # trailing stop: still not tradable


async def test_new_strategy_starts_on_trial_and_the_owner_can_lift_it(svc):
    _, _, client = svc
    async def risk(code):
        return next(r["risk"] for r in (await client.get("/api/v1/strategies")).json() if r["code"] == code)

    added = await client.post("/api/v1/lab/live", json={"code": "ft_binhv45", "symbols": ["BTCUSDT"]})
    assert added.status_code == 201
    r = await risk("lab:ft_binhv45")
    assert (r["status"], r["share"], r["n"], r["need"]) == ("trial", 0.25, 0, 30)
    assert (await client.put("/api/v1/lab/live/ft_binhv45/risk", json={"full": True})).status_code == 200
    r = await risk("lab:ft_binhv45")
    assert (r["status"], r["share"]) == ("owner", 1.0)
    await client.put("/api/v1/lab/live/ft_binhv45/risk", json={"full": False})
    assert (await risk("lab:ft_binhv45"))["status"] == "trial"
    assert (await client.put("/api/v1/lab/live/nope/risk", json={"full": True})).status_code == 409
