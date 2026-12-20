"""Strategy builder: specs from the dashboard compiled into lab strategies, the mirror rule, checks, no lookahead."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from swarm_core.lab import builder as B
from swarm_core.lab import live
from swarm_core.lab.base import Data
from swarm_core.lab.engine import Costs, simulate
from swarm_core.lab.live_set import blocker, daily_frames
from swarm_core.lab.strategies import REGISTRY

SYMS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]


def candles(n: int = 6000, seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.004, n) + 0.00002 * np.sin(np.arange(n) / 400)))
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + rng.uniform(0, 0.002, n))
    low = np.minimum(o, c) * (1 - rng.uniform(0, 0.002, n))
    idx = pd.date_range("2024-01-01", periods=n, freq="5min", tz="UTC")
    return pd.DataFrame({"open": o, "high": h, "low": low, "close": c, "volume": rng.uniform(1, 5, n),
                         "buy_volume": 1.0}, index=idx)


def op(kind: str, **kw) -> B.Operand:
    return B.Operand(kind=kind, **kw)


def pullback(**kw) -> B.Spec:
    spec = B.Spec(name="Откат к EMA + RSI", timeframe="15m", sides="both", symbols=SYMS, long=[[
        B.Cond(left=op("ema", period=20), op="gt", right=op("ema", period=50)),
        B.Cond(left=op("rsi", period=14), op="was_below", right=op("value", value=40), bars=3),
        B.Cond(left=op("rsi", period=14), op="cross_up", right=op("value", value=40)),
    ]], exit=B.Exit(stop_kind="atr", stop_value=2.0, target_r=2.0, time_stop_bars=96))
    return spec.model_copy(update=kw)


def test_mirror_swaps_ops_bands_and_levels():
    m = B.mirror([[B.Cond(left=op("rsi", period=14), op="cross_up", right=op("value", value=30)),
                   B.Cond(left=op("close"), op="gt", right=op("bb_upper", period=20)),
                   B.Cond(left=op("macd_hist"), op="was_above", right=op("value", value=0.5), bars=2)]])[0]
    assert (m[0].op, m[0].right.value) == ("cross_down", 70)
    assert (m[1].op, m[1].right.kind) == ("lt", "bb_lower")
    assert (m[2].op, m[2].right.value, m[2].bars) == ("was_below", -0.5, 2)


def test_check_rejects_bad_specs():
    B.check(pullback(), SYMS)
    for bad, msg in [(pullback(symbols=["DOGEUSDT"]), "монеты"), (pullback(long=[]), "хотя бы одно условие"),
                     (pullback(risk_pct=3.0), "риск"), (pullback(name=" "), "название"),
                     (pullback(exit=B.Exit(stop_kind="atr", stop_value=50)), "стоп")]:
        with pytest.raises(B.SpecError, match=msg):
            B.check(bad, SYMS)
    two_numbers = pullback(long=[[B.Cond(left=op("value", value=1), op="gt", right=op("value", value=2))]])
    with pytest.raises(B.SpecError, match="два числа"):
        B.check(two_numbers, SYMS)


def test_compiled_strategy_trades_with_stop_and_target_and_is_tradable():
    cls = B.compile_spec("abc123", pullback())
    assert cls.code == "cb_abc123" and cls.sizing == "risk" and blocker(cls) is None
    df = candles()
    strat = cls()
    p = strat.plan(Data(df, "5m"))
    assert p.orders, "the spec should fire on random-walk candles"
    f = strat.frame(Data(df, "5m"))
    c = f["close"].to_numpy()
    for od in p.orders:
        risk = od.side * (c[od.i] - od.sl)
        assert risk > 0 and od.tp == pytest.approx(c[od.i] + od.side * 2.0 * risk)
    assert {od.side for od in p.orders} == {1, -1}
    trades = simulate(f, p, strat.exits, "15m", "BTCUSDT", Costs())
    assert trades and all(t.reason in ("stop_loss", "take_profit", "time_stop", "end") for t in trades)


def test_no_lookahead_signal_on_a_bar_does_not_change_with_later_bars():
    cls = B.compile_spec("nolook", pullback())
    df = candles()
    full = {od.i: od.side for od in cls().plan(Data(df, "5m")).orders}
    cut = df.iloc[: 3000]
    part = {od.i: od.side for od in cls().plan(Data(cut, "5m")).orders}
    last = len(cls().frame(Data(cut, "5m"))) - 2  # the last 15m bin of the cut may still be forming
    assert {i: s for i, s in part.items() if i < last} == {i: s for i, s in full.items() if i < last}


def test_live_evaluate_and_exit_signal_and_trend_filter():
    spec = pullback(trend_filter=True, sides="long",
                    exit=B.Exit(stop_kind="swing", stop_value=10, target_r=None,
                                exit_long=[[B.Cond(left=op("rsi", period=14), op="gt", right=op("value", value=70))]]))
    cls = B.compile_spec("live01", spec)
    assert daily_frames(cls, "15m")
    df = candles(30000)
    p = cls().plan(Data(df, "5m"))
    assert all(od.side == 1 and od.tp is None for od in p.orders)
    assert p.exit_long.any()
    sig = live.evaluate(cls(), df, "5m", df.index[-1] + pd.Timedelta(minutes=5), equity=10_000)
    assert sig.signal.value in ("HOLD", "LONG")


def test_register_puts_the_class_into_the_registry():
    rec = {"spec": pullback().model_dump(), "updated_at": "t1"}
    B.register("reg001", rec)
    assert REGISTRY["cb_reg001"].name == "Откат к EMA + RSI"
    B.register("reg001", {"spec": pullback(name="Другое").model_dump(), "updated_at": "t2"})
    assert REGISTRY["cb_reg001"].name == "Другое"
    del REGISTRY["cb_reg001"]


def test_describe_reads_like_the_form():
    txt = B.describe(pullback())
    assert "EMA 20 выше EMA 50" in txt and "Шорт: зеркально" in txt and "цель 2R" in txt
