import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from swarm_core.analytics.metrics import Trade, agent_attribution, by_hour, equity_stats, group, summarize

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)


def tr(pnl, *, r=None, strategy="breakout", side="long", symbol="BTCUSDT", hours=1, at=0, votes=None):
    o = T0 + timedelta(hours=at)
    return Trade(venue="binance", symbol=symbol, side=side, opened_at=o, closed_at=o + timedelta(hours=hours),
                 pnl=D(str(pnl)), fees=D("1"), r=r, strategy=strategy, votes=votes or {})


def test_summary_core_metrics():
    ts = [tr(100, r=2.0, at=0), tr(-50, r=-1.0, at=1), tr(-50, r=-1.0, at=2), tr(200, r=3.0, at=3)]
    s = summarize(ts)
    assert s["trades"] == 4 and s["wins"] == 2 and s["win_rate"] == 0.5
    assert s["net_pnl"] == 200 and s["profit_factor"] == 3.0
    assert s["avg_win"] == 150 and s["avg_loss"] == 50 and s["payoff"] == 3.0
    assert s["expectancy"] == 50 and s["avg_r"] == 0.75 and s["total_r"] == 3.0
    assert s["max_loss_streak"] == 2 and s["fees"] == 4
    assert s["avg_duration_s"] == 3600


def test_summary_empty_and_all_wins():
    e = summarize([])
    assert e["trades"] == 0 and e["win_rate"] is None and e["profit_factor"] is None
    assert summarize([tr(10)])["profit_factor"] == math.inf


def test_group_and_hours():
    ts = [tr(10, strategy="a"), tr(-5, strategy="b"), tr(20, strategy="a"), tr(1, strategy=None)]
    g = {r["key"]: r for r in group(ts, lambda t: t.strategy)}
    assert g["a"]["trades"] == 2 and g["a"]["net_pnl"] == 30 and g["—"]["trades"] == 1
    assert [r["key"] for r in group(ts, lambda t: t.strategy)][0] == "a"
    h = by_hour([tr(10, at=0), tr(-5, at=24)])
    assert len(h) == 24 and h[10]["trades"] == 2 and h[11]["trades"] == 0


def test_equity_stats_drawdown_and_sharpe():
    pts = [(T0 + timedelta(days=i), D(str(v))) for i, v in enumerate([10000, 10200, 9690, 9900, 10300])]
    e = equity_stats(pts)
    assert math.isclose(e["max_drawdown_pct"], 0.05)  # 10200 -> 9690
    assert math.isclose(e["return_pct"], 0.03)
    assert e["current_drawdown_pct"] == 0 and e["days"] == 5
    assert e["sharpe"] is None  # too few days for a meaningful ratio
    week = [(T0 + timedelta(days=i), D(str(10000 + 50 * i + (80 if i % 3 == 0 else 0)))) for i in range(10)]
    w = equity_stats(week)
    assert w["sharpe"] is not None and w["sharpe"] > 0 and w["sortino"] is not None
    assert equity_stats([])["return_pct"] is None


def test_equity_stats_uses_start_before_period():
    pts = [(T0, D("9500")), (T0 + timedelta(hours=1), D("9600"))]
    e = equity_stats(pts, start_equity=D("10000"))
    assert math.isclose(e["max_drawdown_pct"], 0.05) and math.isclose(e["return_pct"], -0.04)


def test_agent_attribution():
    ts = [tr(100, r=2.0, side="long", votes={"market_analyst": "long", "scalper": "short", "news": "neutral"}),
          tr(-50, r=-1.0, side="long", votes={"market_analyst": "long", "scalper": "short"})]
    a = {r["agent"]: r for r in agent_attribution(ts)}
    assert a["market_analyst"]["votes_with"] == 2 and a["market_analyst"]["win_rate_with"] == 0.5
    assert a["market_analyst"]["avg_r_with"] == 0.5
    assert a["scalper"]["votes_against"] == 2 and a["scalper"]["right_against"] == 1
    assert "news" not in a
