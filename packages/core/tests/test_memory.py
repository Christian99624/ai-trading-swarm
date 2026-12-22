from datetime import UTC, datetime
from decimal import Decimal as D

from swarm_core.agents.base import AgentContext, AgentOpinion, Levels, Stance
from swarm_core.agents.memory import recall, similarity, size_effect, snapshot
from swarm_core.agents.strategy import StrategyAgent
from swarm_core.indicators.ta import MarketState, Regime

NOW = datetime(2026, 12, 16, 14, 30, tzinfo=UTC)


def st(regime, adx=30, rank=0.5):
    return MarketState(close=100, ema_fast=100, ema_slow=100, atr=1, atr_pct=0.01, atr_pct_rank=rank,
                       atr_vs_median=1, adx=adx, regime=regime, levels=[])


def entry(side=Stance.LONG, strategy="trend_pullback"):
    return AgentOpinion(agent="entry", stance=side, confidence=0.6, rationale="t", strategy=strategy,
                        levels=Levels(entry=D("100"), stop_loss=D("98"), take_profit=D("104")))


def ctx(btc, **kw):
    c = AgentContext(venue="binance", symbol="BTCUSDT", timeframe="5m", now=NOW, instrument=btc, bars={},
                     equity=D("10000"), derivatives={"funding_rate": "0.0001", "funding_avg": 0.0002}, **kw)
    c.states = {"1h": st(Regime.TREND_UP, adx=32), "15m": st(Regime.TREND_UP)}
    c.opinions = {"market_analyst": AgentOpinion(agent="market_analyst", stance=Stance.LONG, confidence=0.7,
                                                 rationale="t"),
                  "scalper": AgentOpinion(agent="scalper", stance=Stance.SHORT, confidence=0.3, rationale="t")}
    return c


def test_snapshot_features(btc):
    c = ctx(btc)
    f = snapshot(c, entry())
    assert f["regime_1h"] == "trend_up" and f["side"] == "long" and f["strategy"] == "trend_pullback"
    assert f["analyst"] == 1 and f["scalper"] == -1 and f["session"] == "newyork"
    assert f["funding_bp"] == 2.0 and f["funding_with_bp"] == -2.0  # longs pay: against the long
    assert f["rr"] == 2.0


def test_similarity_and_recall(btc):
    base = snapshot(ctx(btc), entry())
    assert similarity(base, base) == 1.0
    other = base | {"regime_1h": "range", "regime_15m": "range", "analyst": 0, "scalper": 1, "adx_1h": 12}
    assert similarity(base, other) < 0.6
    past = [(base | {"adx_1h": 30 + i}, -1.0) for i in range(6)]
    past += [(other, 2.0)] * 5 + [(base | {"side": "short"}, 3.0)] * 3
    rc = recall(base, past)
    assert rc.cases == 6 and rc.avg_r == -1.0 and rc.win_rate == 0  # other side and dissimilar cases ignored
    assert size_effect(rc) == (0.5, False)
    rc8 = recall(base, [(base, -0.8)] * 9)
    assert size_effect(rc8) == (0.0, True)
    assert size_effect(recall(base, [(base, 1.0)] * 3)) == (1.0, False)  # too few cases to act on
    assert size_effect(recall(base, [(base, 1.0)] * 6))[0] == 1.3


async def test_strategy_agent_uses_memory(btc):
    c = ctx(btc)
    c.opinions["entry"] = entry()
    c.strategy_stats = {"trend_pullback": {"enabled": True, "trades": 0, "avg_r": 0.0}}
    o = await StrategyAgent().run(c)
    assert o.stance is Stance.INFO and "похожих прошлых сделок нет" in o.rationale
    assert o.data["features"]["regime_1h"] == "trend_up"  # stored for future recall
    c.memory = [(o.data["features"], -0.9)] * 9
    o2 = await StrategyAgent().run(c)
    assert o2.stance is Stance.BLOCK and "память" in o2.rationale
    c.memory = [(o.data["features"], 1.2)] * 6
    o3 = await StrategyAgent().run(c)
    assert o3.stance is Stance.INFO and o3.data["size_mult"] == 1.3 and "+1.20R" in o3.rationale


