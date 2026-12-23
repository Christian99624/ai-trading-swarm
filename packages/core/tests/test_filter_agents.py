import json
from datetime import UTC, datetime
from decimal import Decimal as D

import numpy as np
import pandas as pd
import pytest
from swarm_core.agents import filters as F
from swarm_core.agents.base import AgentContext, AgentOpinion, Levels, Stance
from swarm_core.agents.engine import PIPELINE, consensus
from swarm_core.agents.portfolio import MAX_SAME_SIDE, PortfolioAgent
from swarm_core.agents.positioning import POS_MIN, PositioningAgent, latest, positioning_z
from swarm_core.agents.registry import build_agents
from swarm_core.agents.session import SessionAgent

LV = Levels(entry=D("100"), stop_loss=D("98"), take_profit=D("104"))
DOC = {"rules": {"positioning.crowd": {"x": "block"}, "portfolio.btc_against": {"ag_breakout": "half", "w": "block"},
                 "portfolio.btc_day": {"y": "block", "w": "half"}, "session.weekend": {"ag_breakout": "half"}},
       "session_blocks": {"x": {"blocks": [3], "action": "block"}}, "block_hours": 4,
       "params": {"crowd_z": 2.0, "oi_z": 2.5}}


@pytest.fixture
def rules(tmp_path, monkeypatch):
    p = tmp_path / "filters.json"
    p.write_text(json.dumps(DOC))
    monkeypatch.setattr(F, "load", lambda path=p: json.loads(p.read_text()))


def ctx(btc, now, strategy="breakout", side=Stance.LONG, symbol="ETHUSDT", **kw):
    c = AgentContext(venue="bybit", symbol=symbol, timeframe="5m", now=now, instrument=btc, bars={}, **kw)
    c.opinions["entry"] = AgentOpinion(agent="entry", stance=side, confidence=0.6, rationale="t", levels=LV,
                                       strategy=strategy)
    return c


def test_pipeline_and_registry_have_the_new_agents():
    assert PIPELINE.index("positioning") < PIPELINE.index("hedge") < PIPELINE.index("risk_manager")
    assert {"positioning", "session", "portfolio"} <= set(build_agents(None))


def test_strategy_key():
    assert F.strategy_key("lab:sa_msb_ob_cf") == "sa_msb_ob_cf" and F.strategy_key("breakout") == "ag_breakout"


def test_positioning_z_flags_the_last_extreme():
    idx = pd.date_range("2026-12-18", periods=POS_MIN + 50, freq="15min", tz="UTC")
    ls = pd.Series(1.0 + 0.01 * np.sin(np.arange(len(idx))), index=idx)
    ls.iloc[-1] = 1.3
    out = latest(positioning_z(ls))
    assert out["crowd_z"] > 5 and out["rows"] == len(idx)
    short = latest(positioning_z(ls.iloc[:POS_MIN - 10]))
    assert short["crowd_z"] is None  # less than a day of history


async def test_positioning_blocks_only_where_checked(btc, now, rules):
    crowded = {"crowd_z": 2.6, "top_z": 0.1, "oi_z": 0.0, "rows": 900}
    op = await PositioningAgent().run(ctx(btc, now, strategy="lab:x", positioning=crowded))
    assert op.stance is Stance.BLOCK and op.data["size_mult"] == 0
    op = await PositioningAgent().run(ctx(btc, now, strategy="breakout", positioning=crowded))
    assert op.stance is Stance.INFO and op.data["size_mult"] == 1 and "только отчёт" in op.rationale
    op = await PositioningAgent().run(ctx(btc, now, strategy="lab:x", side=Stance.SHORT, positioning=crowded))
    assert op.data["size_mult"] == 1  # shorts go against the crowded longs


async def test_positioning_without_history(btc, now, rules):
    op = await PositioningAgent().run(ctx(btc, now, positioning=None))
    assert op.stance is Stance.INFO and "мало истории" in op.rationale


async def test_session_blocks_and_weekend(btc, rules):
    tue_13 = datetime(2026, 12, 15, 13, 5, tzinfo=UTC)
    op = await SessionAgent().run(ctx(btc, tue_13, strategy="lab:x"))
    assert op.stance is Stance.BLOCK  # block 3 = 12-16 UTC
    op = await SessionAgent().run(ctx(btc, datetime(2026, 12, 15, 9, 0, tzinfo=UTC), strategy="lab:x"))
    assert op.data["size_mult"] == 1
    sat = datetime(2026, 12, 19, 9, 0, tzinfo=UTC)
    op = await SessionAgent().run(ctx(btc, sat, strategy="breakout"))
    assert op.stance is Stance.INFO and op.data["size_mult"] == 0.5


async def test_portfolio_btc_and_book_limit(btc, now, rules):
    down = {"day_close": 90.0, "day_sma100": 100.0, "h4_close": 90.0, "h4_ema55": 100.0}
    op = await PortfolioAgent().run(ctx(btc, now, btc_trend=down))
    assert op.data["size_mult"] == 0.5 and "против биткоина" in op.rationale
    op = await PortfolioAgent().run(ctx(btc, now, symbol="BTCUSDT", btc_trend=down))
    assert op.data["size_mult"] == 1
    longs = [{"key": f"bybit:C{i}USDT", "qty": "1"} for i in range(MAX_SAME_SIDE)]
    assert MAX_SAME_SIDE == 6
    op = await PortfolioAgent().run(ctx(btc, now, positions=longs))
    assert op.stance is Stance.BLOCK
    op = await PortfolioAgent().run(ctx(btc, now, side=Stance.SHORT, positions=longs))
    assert op.stance is Stance.INFO


async def test_portfolio_keeps_entries_on_one_side_an_hour_apart(btc, now, rules):
    """22.12.2026: four altcoin shorts opened within ten minutes, all stopped out."""
    def case(**kw):
        return PortfolioAgent().run(ctx(btc, now, strategy="lab:z", side=Stance.SHORT, **kw))

    op = await case(last_entry_s={"short": 600.0})
    assert op.stance is Stance.BLOCK and "10 мин назад" in op.rationale and op.data["size_mult"] == 0
    assert (await case(last_entry_s={"short": 3600.0})).stance is Stance.INFO
    assert (await case(last_entry_s={"long": 60.0})).stance is Stance.INFO
    sent = {"key": "bybit:AVAXUSDT", "qty": "-1", "inflight": True}
    assert (await case(positions=[sent])).stance is Stance.BLOCK  # the fill has not reached the portfolio yet
    assert (await case(positions=[sent | {"qty": "1"}])).stance is Stance.INFO
    assert (await case(positions=[{"key": "bybit:AVAXUSDT", "qty": "-1"}])).stance is Stance.INFO  # an old one


async def test_portfolio_btc_daily_trend_alone(btc, now, rules):
    """The stricter rule looks at the daily trend only, whatever the 4h says, and covers BTC itself."""
    down = {"day_close": 90.0, "day_sma100": 100.0, "h4_close": 110.0, "h4_ema55": 100.0}
    for symbol in ("ETHUSDT", "BTCUSDT"):
        op = await PortfolioAgent().run(ctx(btc, now, strategy="lab:y", symbol=symbol, btc_trend=down))
        assert op.stance is Stance.BLOCK and "дневного тренда" in op.rationale
        op = await PortfolioAgent().run(ctx(btc, now, strategy="lab:y", side=Stance.SHORT, symbol=symbol,
                                            btc_trend=down))
        assert op.stance is Stance.INFO and op.data["size_mult"] == 1
    assert (await PortfolioAgent().run(ctx(btc, now, strategy="lab:z", btc_trend=down))).data["size_mult"] == 1
    assert (await PortfolioAgent().run(ctx(btc, now, strategy="lab:y", btc_trend=None))).data["size_mult"] == 1


async def test_portfolio_stricter_btc_rule_wins(btc, now, rules):
    both = {"day_close": 90.0, "day_sma100": 100.0, "h4_close": 90.0, "h4_ema55": 100.0}
    op = await PortfolioAgent().run(ctx(btc, now, strategy="lab:w", btc_trend=both))
    assert op.stance is Stance.BLOCK and op.data["size_mult"] == 0
    op = await PortfolioAgent().run(ctx(btc, now, strategy="lab:w", btc_trend=both | {"h4_close": 110.0}))
    assert op.stance is Stance.INFO and op.data["size_mult"] == 0.5


def test_btc_day_rule_matches_the_live_agent():
    from swarm_core.ml.agent_filters import btc_day_rule

    df = pd.DataFrame({"symbol": ["BTCUSDT", "ETHUSDT", "ETHUSDT", "ETHUSDT"], "side": [1, -1, 1, 1],
                       "btc_day": [-1, -1, 1, np.nan]})
    assert btc_day_rule(df).tolist() == [True, False, False, False]


def test_consensus_applies_filter_multipliers():
    def o(agent, stance, conf=1.0, **kw):
        return AgentOpinion(agent=agent, stance=stance, confidence=conf, rationale="t", **kw)

    ops = [o("market_analyst", Stance.LONG, 0.8), o("entry", Stance.LONG, 0.6, levels=LV, strategy="breakout"),
           o("scalper", Stance.LONG, 0.5), o("positioning", Stance.INFO, data={"size_mult": 0.5}),
           o("session", Stance.INFO, data={"size_mult": 1.0}), o("portfolio", Stance.INFO, data={"size_mult": 0.5}),
           o("risk_manager", Stance.INFO, data={"qty": "0.040"})]
    d = consensus(ops, D("0.001"))
    assert d.status == "proposed" and d.qty == D("0.010")


def test_simulator_filters_lab_strategies_like_the_live_agents():
    from types import SimpleNamespace

    from services.lab.prop_job import filter_mult

    F.load.cache_clear()
    n = 24 * 130  # 130 days of a steady fall: BTC's daily close stays under its SMA100
    idx = pd.date_range("2024-01-01", periods=n, freq="h", tz="UTC")
    c = np.linspace(200, 100, n)
    btc = pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0}, index=idx)
    t = idx[-10]
    recs = [SimpleNamespace(symbol="ETHUSDT", side=s, signal_time=t, entry_time=t) for s in (1, -1)]
    assert filter_mult("ft_adxsma", recs, "4h", {"BTCUSDT": btc}) == [0.0, 1.0]
    assert filter_mult("js_dual_thrust", recs, "4h", {"BTCUSDT": btc}) == [1.0, 1.0]  # no rule kept for it
    assert filter_mult("ft_adxsma", [], "4h", {}) == []


def test_shipped_filters_file_is_valid():
    F.load.cache_clear()
    doc = F.load()
    assert "rules" in doc and "session_blocks" in doc
    for rule, per in doc["rules"].items():
        assert rule.split(".")[0] in ("positioning", "session", "portfolio")
        assert set(per.values()) <= {"block", "half"}
