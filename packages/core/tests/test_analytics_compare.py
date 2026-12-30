from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

from swarm_core.analytics.compare import daily, gaps, lab_ref, live_vs_lab
from swarm_core.analytics.metrics import Trade

T0 = datetime(2026, 12, 1, 10, tzinfo=UTC)


def tr(pnl, r=None, strategy="breakout", at=0.0, source="agents"):
    c = T0 + timedelta(hours=at)
    return Trade(venue="bybit", symbol="BTCUSDT", side="long", opened_at=c - timedelta(hours=1), closed_at=c,
                 pnl=D(str(pnl)), r=r, strategy=strategy, source=source)


NATIVE = {"js_dual_thrust": "4h", "ft_binhv45": "5m"}.get


def lab_doc(tf):
    oos = {None: {"js_dual_thrust": 0.3, "ag_breakout": -0.2}, "15m": {"ft_binhv45": 0.1}}.get(tf, {})
    return {"strategies": [{"code": c, "timeframe": "x", "verdict": "WATCH",
                            "out_of_sample": {"trades": 100, "win_rate": 0.4, "profit_factor": 1.3, "avg_r": r}}
                           for c, r in oos.items()]}


def test_lab_ref_maps_agents_and_timeframe_tests():
    tfs = {"js_dual_thrust": "4h", "ft_binhv45": "15m"}
    assert lab_ref("breakout", tfs, NATIVE) == ("ag_breakout", None)
    assert lab_ref("lab:js_dual_thrust", tfs, NATIVE) == ("js_dual_thrust", None)
    assert lab_ref("lab:ft_binhv45", tfs, NATIVE) == ("ft_binhv45", "15m")


def test_live_vs_lab_rows_gaps_and_waiting():
    trades = [tr(100, 2.0), tr(-50, -1.0, at=1), tr(30, 0.5, "lab:ft_binhv45", at=2)]
    rows = {r["strategy"]: r for r in live_vs_lab(trades, ["lab:js_dual_thrust", "breakout"],
                                                   {"js_dual_thrust": "4h", "ft_binhv45": "15m"}, NATIVE, lab_doc,
                                                   {"breakout": {"enabled": True, "note": None}})}
    b = rows["breakout"]
    assert b["live"]["trades"] == 2 and b["live"]["profit_factor"] == 2.0 and b["live"]["avg_r"] == 0.5
    assert b["lab"]["code"] == "ag_breakout" and b["lab"]["avg_r"] == -0.2
    assert abs(b["gap"]["avg_r"] - 0.7) < 1e-9 and abs(b["gap"]["win_rate"] - 0.1) < 1e-9
    assert b["enabled"] is True and b["check"]["below_test"] is False
    assert rows["lab:ft_binhv45"]["lab"]["timeframe"] == "15m"
    w = rows["lab:js_dual_thrust"]
    assert w["live"]["trades"] == 0 and w["lab"]["avg_r"] == 0.3 and w["gap"]["avg_r"] is None


def test_live_vs_lab_flags_strategy_clearly_below_test():
    trades = [tr(-50, -1.0, at=i) for i in range(24)] + [tr(20, 0.4, at=24 + i) for i in range(8)]
    (row,) = live_vs_lab(trades, [], {}, NATIVE, lab_doc)
    assert row["check"]["n"] == 32 and row["check"]["below_test"] is True


def test_gaps_cap_infinite_pf():
    assert gaps({"profit_factor": float("inf"), "win_rate": 1.0, "avg_r": None},
                {"profit_factor": 999.0, "win_rate": 0.5, "avg_r": 0.1})["profit_factor"] == 0.0


def test_daily_equity_drawdown_and_strategy_split():
    pts = [(T0, D(10000)), (T0 + timedelta(hours=5), D(10200)), (T0 + timedelta(days=1), D(9900)),
           (T0 + timedelta(days=1, hours=3), D(10050)), (T0 + timedelta(days=3), D(10300))]
    trades = [tr(150, 1.5, at=2), tr(-300, -1.0, "lab:x", at=24), tr(10, None, None, at=25, source="manual")]
    d = daily(pts, D(10000), trades, UTC)
    days = d["days"]
    assert [x["date"] for x in days] == ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
    assert days[0]["equity"] == 10200 and days[0]["change"] == 200
    assert abs(days[1]["max_drawdown_pct"] - 300 / 10200) < 1e-9
    assert abs(days[1]["drawdown_pct"] - 150 / 10200) < 1e-9 and days[1]["change"] == -150
    assert days[2]["equity"] == 10050 and days[2]["change"] == 0  # gap day carries the last equity
    assert days[3]["drawdown_pct"] == 0
    assert days[0]["by_strategy"]["breakout"]["pnl"] == 150
    assert days[1]["by_strategy"]["lab:x"]["pnl"] == -300 and days[1]["by_strategy"]["manual"]["trades"] == 1
    assert days[3]["cumulative"] == {"breakout": 150, "lab:x": -300, "manual": 10}
    assert d["worst_day"]["date"] == "2026-12-02" and abs(d["max_drawdown_pct"] - 300 / 10200) < 1e-9
    assert [s["strategy"] for s in d["strategies"]] == ["breakout", "manual", "lab:x"]


def test_daily_uses_local_day():
    late = T0.replace(hour=23, minute=30)
    d = daily([(late, D(10000))], None, [], ZoneInfo("Europe/Amsterdam"))
    assert d["days"][0]["date"] == "2026-12-02"
    assert daily([], None, [], UTC)["days"] == []
