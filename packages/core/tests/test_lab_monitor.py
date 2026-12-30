"""Automatic pause of live lab strategies that trade clearly worse than in the lab."""

from datetime import UTC, datetime
from decimal import Decimal

from swarm_core.db.models import StrategyRow
from swarm_core.lab import live_set, quality
from swarm_core.lab import monitor as M


def test_verdict_needs_enough_trades_and_a_clear_shortfall():
    assert not M.verdict([-1.0] * (M.MIN_TRADES - 1), 0.3)["pause"]  # too few trades
    bad = [-1.0] * 24 + [1.5] * 8  # 32 trades, mean -0.375R
    v = M.verdict(bad, 0.3)
    assert v["pause"] and v["t"] < -M.T_LIMIT and "демо" in v["reason"]
    assert not M.verdict(bad, None)["pause"]  # nothing to compare with
    # a normal losing streak of a 2R strategy with 40% wins: mean below zero but within the test's spread
    streak = [-1.0] * 21 + [2.0] * 10
    assert not M.verdict(streak, 0.2)["pause"]
    # nothing but stops has no spread of its own; the test's spread tells how much that means
    stops = [-1.0] * 27 + [4.0, 4.0, 5.0, 5.0]
    assert M.verdict(stops, 0.4, 0.5)["pause"] and not M.verdict(stops, 0.4, 3.0)["pause"]
    assert not M.verdict([0.5] * 20, 0.8)["pause"]  # worse than the test but still making money


def test_the_report_of_the_run_the_strategy_trades_from():
    def avg(code, tf):
        return (quality.test_stats(quality.report_of(code, tf, docs.get)) or {}).get("avg_r")

    docs = {None: {"strategies": [{"code": "js_dual_thrust", "out_of_sample": {"avg_r": 0.41}}]},
            "1h": {"strategies": [{"code": "js_dual_thrust", "out_of_sample": {"avg_r": 0.12}}]}}
    assert avg("js_dual_thrust", "4h") == 0.41  # its own timeframe: the main run
    assert avg("js_dual_thrust", "1h") == 0.12
    assert avg("ft_binhv45", "5m") is None


class FakeSession:
    def __init__(self, row, rs):
        self.row, self.rs, self.added = row, rs, []

    async def get(self, *a, **k):
        return self.row

    async def execute(self, q):
        rs = [(r, None, None, None, None) for r in self.rs]

        class R:
            def all(self):
                return rs
        return R()

    def add(self, x):
        self.added.append(x)


async def test_check_pauses_a_failing_strategy_once(monkeypatch):
    row = StrategyRow(code="lab:js_dual_thrust", name="x", is_enabled=True,
                      params={"live": True, "added_at": "2026-12-01T00:00:00+00:00"})

    async def entries(s, cfg):
        return {"js_dual_thrust": {"code": "js_dual_thrust", "enabled": row.is_enabled, "timeframe": "4h"}}

    monkeypatch.setattr(live_set, "entries", entries)
    docs = {None: {"strategies": [{"code": "js_dual_thrust", "out_of_sample": {"avg_r": 0.4}}]}}
    s = FakeSession(row, [Decimal("-1")] * 26 + [Decimal("1.2")] * 5)
    now = datetime(2026, 12, 20, tzinfo=UTC)
    out = await M.check(s, None, docs.get, now)
    assert [p["code"] for p in out] == ["js_dual_thrust"]
    assert row.is_enabled is False and row.disabled_reason.startswith("автопауза")
    assert row.params["paused_at"] == now.isoformat() and s.added  # audit record
    assert await M.check(s, None, docs.get, now) == []  # paused: not looked at again
