"""Night search: the grid, who gets to the exam, the correction for tries, and finds as tradable strategies."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from swarm_core.lab import funding as F
from swarm_core.lab import live_set
from swarm_core.lab import runner as R
from swarm_core.lab import search as Q


def candles(days: int = 500, seed: int = 1, start: str = "2023-03-01") -> pd.DataFrame:
    n = days * 48
    r = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(r.normal(0, 0.006, n)))
    o = np.r_[c[0], c[:-1]]
    w = np.abs(r.normal(0, 0.003, n))
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) * (1 + w), "low": np.minimum(o, c) * (1 - w), "close": c,
                         "volume": r.uniform(1, 3, n), "buy_volume": 1.0},
                        index=pd.date_range(start, periods=n, freq="30min", tz="UTC"))


def test_grid_is_stable_and_only_funding_variants_cannot_trade_yet():
    cells = Q.cells()
    assert list(cells) == list(Q.cells())  # the search goes on where it stopped
    cs = [c for v in cells.values() for c in v]
    assert len({c.id for c in cs}) == len(cs)
    for c in cs:
        assert Q.Candidate.from_dict(c.as_dict()) == c
    for v in cells.values():
        cls = Q.compile_candidate(v[-1])
        assert cls.code == v[-1].code, v[-1]
        why = live_set.blocker(cls)  # the agents have no funding history yet
        assert ("фандинга" in (why or "")) if v[-1].family in F.FAMILIES else why is None, v[-1]


def test_neighbours_differ_by_one_step():
    c = Q.Candidate.of("js_turtle", "1d", {"stop_k": 1.0, "target_r": None, "trend": False})
    ns = [n.p for n in Q.neighbours(c)]
    assert {n["stop_k"] for n in ns} == {0.75, 1.0, 1.5} and len(ns) == 4  # stop both ways, target, filter


def test_exam_goes_to_the_best_with_good_neighbours():
    cs = Q.cells()["js_turtle:1d"]
    good = {"trades": 100, "net_pnl": 500.0, "profit_factor": 1.4, "sharpe": 1.0, "max_drawdown": 0.1}
    bad = good | {"net_pnl": -500.0, "profit_factor": 0.8, "sharpe": -1.0}
    assert len(Q.pick(cs, {c.id: good | {"trades": 100 + i} for i, c in enumerate(cs)})) == Q.EXAMS_PER_CELL
    assert len(Q.pick(cs, {c.id: good for c in cs})) == 1  # the same trades under two names are one try
    lone = {c.id: bad for c in cs} | {cs[5].id: good | {"sharpe": 3.0}}
    assert Q.pick(cs, lone) == []  # one good setting among losing ones is luck


def test_base_variant_scales_stop_and_target():
    d = Q.coin_data(candles())
    from swarm_core.lab.strategies import REGISTRY
    base = REGISTRY["js_dual_thrust"]()
    c = Q.Candidate.of("js_dual_thrust", "4h", {"stop_k": 1.5, "target_r": 3.0, "trend": False})
    a, b = base.plan(d).orders, Q.compile_candidate(c)().plan(d).orders
    close = d.get("4h")["close"].to_numpy()
    assert a and len(a) == len(b)
    checked = 0
    for x, y in zip(a, b, strict=True):
        if x.sl != x.sl:
            continue
        ref = close[x.i]
        assert abs(ref - y.sl) == pytest.approx(1.5 * abs(ref - x.sl))
        assert y.side * (y.tp - ref) == pytest.approx(3 * abs(ref - y.sl))
        checked += 1
    assert checked


@pytest.mark.parametrize("cell", ["js_turtle:4h", "donchian:1h", "supertrend:1h", "cross:1h", "squeeze:30m"])
def test_choice_does_not_see_the_exam_years(cell):
    """Trades closed before the cut are the same whether or not the later candles exist."""
    cut = pd.Timestamp("2024-01-01", tz="UTC")
    full = {"X": Q.coin_data(candles())}
    part = {"X": Q.upto(full["X"], cut)}
    assert all(f.index[-1] < cut for f in part["X"]._f.values())
    c = next(c for c in Q.cells()[cell] if c.p["trend"])
    a = [t for t in Q.trades_of(Q.compile_candidate(c), full) if t.exit_time < cut - pd.Timedelta(days=1)]
    b = [t for t in Q.trades_of(Q.compile_candidate(c), part) if t.exit_time < cut - pd.Timedelta(days=1)]
    assert a and a == b


def row(sharpe_day: float, basic: str = "PASS", coins: float = 0.8, top: float = 0.2) -> dict:
    r = np.random.default_rng(3).normal(0, 0.01, 1000)
    r = (r - r.mean()) / r.std() * 0.01 + sharpe_day * 0.01
    return {"verdict_basic": basic, "verdict_reasons_basic": ["просадка"] if basic == "REJECT" else [],
            "validation": {"walk_forward": {"positive_share": 0.8}, "cost_stress_net_pnl": 10.0},
            "search": {"daily": {"returns": r.tolist()}, "breadth": {"coins_positive": coins, "top_coin": top}}}


def test_more_tries_raise_the_bar():
    r = row(0.12)
    assert Q.judge(r, 1, 1)["search"]["level"] == "passed" and r["verdict"] == "PASS"
    Q.judge(r, 400, 60)  # the same results after many more tries
    assert r["search"]["level"] == "candidate" and r["verdict"] == "WATCH"
    assert "460 попыток" in r["verdict_reasons"][0]


@pytest.mark.parametrize("kw", [{"basic": "REJECT"}, {"coins": 0.3}, {"top": 0.7}])
def test_one_failed_check_is_enough(kw):
    r = Q.judge(row(0.3, **kw), 1, 1)
    assert r["search"]["level"] == "failed" and r["verdict"] == "REJECT" and r["verdict_reasons"]


def test_exam_row_and_fresh_trades(monkeypatch):
    monkeypatch.setattr(R, "END", pd.Timestamp("2024-07-10", tz="UTC"))
    coins = {s: Q.coin_data(candles(seed=i)) for i, s in enumerate(("A", "B"))}
    c = Q.cells()["supertrend:1h"][0]
    r = Q.exam(c, coins, {"sharpe": 1.0}, 1.0, "2024-06-01T00:00:00+00:00")
    found = pd.Timestamp("2024-06-01", tz="UTC")
    after = [t for t in Q.trades_of(Q.compile_candidate(c), coins) if t.entry_time >= found]
    assert after and r["search"]["fresh"]["trades"] == len(after)
    assert r["code"] == c.code and set(r["per_symbol"]) == {"A", "B"}
    assert pd.Timestamp(r["search"]["daily"]["start"]) == R.OOS_START
    Q.judge(r, 1, 1)
    same = {"code": "x", "name": "X", "equity": r["equity"]}
    assert Q.twin(r, [same])["corr"] == pytest.approx(1.0)


def rates(days: int = 500, seed: int = 5, start: str = "2023-03-01") -> pd.Series:
    n = days * 3
    x = np.convolve(np.random.default_rng(seed).normal(0, 1e-4, n + 20), np.ones(21) / 4, "valid")
    return pd.Series(1e-4 + x, index=pd.date_range(start, periods=n, freq="8h", tz="UTC"))


@pytest.mark.parametrize("family", list(F.FAMILIES))
def test_funding_rules_do_not_see_the_future(family):
    cut = pd.Timestamp("2024-01-01", tz="UTC")
    full = {"X": Q.coin_data(candles(), funding=rates())}
    part = {"X": Q.upto(full["X"], cut)}
    assert part["X"].funding.index[-1] < cut
    cls = Q.compile_candidate(Q.cells()[f"{family}:4h"][0])
    a, b = ([t for t in Q.trades_of(cls, d) if t.exit_time < cut - pd.Timedelta(days=1)] for d in (full, part))
    assert a and a == b


def test_a_rate_counts_only_after_the_lag_and_not_when_stale():
    t = pd.date_range("2024-01-01", periods=12, freq="4h", tz="UTC")
    z = F.on_bars(pd.Series([7.0], index=[t[1]]), pd.DataFrame(index=t), "4h")  # settled at 04:00, known from 06:00
    assert np.isnan(z[0]) and z[1] == 7.0  # the bar 00:00-04:00 closes at the settlement and must not know it
    assert z[7] == 7.0 and np.isnan(z[8:]).all()  # 26 h after 06:00 the next rates still did not arrive


def test_four_hour_settlements_weigh_the_same_as_eight_hour_ones():
    r8 = rates(200)
    r4 = pd.Series(np.repeat(r8.to_numpy() / 2, 2),
                   index=pd.date_range(r8.index[0] - pd.Timedelta(hours=4), periods=2 * len(r8), freq="4h"))
    a, b = F.crowding(r8, 3).dropna(), F.crowding(r4, 3)
    assert len(a) and np.corrcoef(a, b.reindex(a.index))[0, 1] > 0.99


@pytest.mark.parametrize("funding", [None, rates().iloc[:0]])
def test_without_rates_there_are_no_orders(funding):
    for family in F.FAMILIES:
        cls = Q.compile_candidate(Q.cells()[f"{family}:4h"][0])
        d = Q.coin_data(candles(), funding=funding)
        assert cls().plan(d).orders == []
