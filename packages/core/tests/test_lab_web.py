"""The fifteen published strategies of lab/strategies/web.py: usable stops, the same signals live as in the test, and
the rules that are easy to get wrong."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from swarm_core.lab import live, live_set
from swarm_core.lab.base import Data
from swarm_core.lab.indicators import TF_SECONDS
from swarm_core.lab.strategies import web

T0 = pd.Timestamp("2022-01-01", tz="UTC")


@pytest.fixture(scope="module")
def h1() -> pd.DataFrame:
    """Four years of hourly candles that alternate between trends and ranges."""
    rng = np.random.default_rng(11)
    n = 4 * 365 * 24
    drift = 0.0006 * np.sin(np.arange(n) / 24 / 45 * 2 * np.pi)
    c = 100 * np.exp(np.cumsum(drift + rng.standard_t(4, n) * 0.004))
    o = np.r_[c[0], c[:-1]]
    span = np.abs(rng.normal(0, 0.003, n)) * c
    return pd.DataFrame({"open": o, "high": np.maximum(o, c) + span, "low": np.minimum(o, c) - span, "close": c,
                         "volume": 1.0, "buy_volume": 0.5}, index=pd.date_range(T0, periods=n, freq="1h"))


def test_fifteen_strategies_can_trade_live():
    assert len(web.STRATEGIES) == 15 == len({s.code for s in web.STRATEGIES})
    assert {s.code: live_set.blocker(s) for s in web.STRATEGIES if live_set.blocker(s)} == {}


@pytest.mark.parametrize("cls", web.STRATEGIES, ids=lambda c: c.code)
def test_live_signal_matches_the_backtest(cls, h1):
    """On the history the agents load, not on the whole series: a strategy with a longer memory would drift."""
    s = cls()
    data = Data(h1, "1h")
    plan, df = s.plan(data), s.frame(data)
    step = pd.Timedelta(seconds=TF_SECONDS[s.timeframe])
    days = live_set.history_days(cls, s.timeframe, 150)
    orders = {o.i: o for o in plan.orders if o.i >= 700 * 86400 // TF_SECONDS[s.timeframe]}
    assert orders
    close = df["close"].to_numpy()
    assert all(o.side * (close[o.i] - o.sl) > 0 and o.sl > 0 for o in orders.values())
    quiet = [i for i in range(len(df) - 200, len(df), 25) if i not in orders]
    for i in [*list(orders)[:: max(1, len(orders) // 6)], *quiet]:
        now = df.index[i] + step
        window = h1[(h1.index >= now - pd.Timedelta(days=days)) & (h1.index < now)]
        sig, want = live.evaluate(s, window, "1h", now), orders.get(i)
        assert sig.signal.value == ("HOLD" if want is None else "LONG" if want.side > 0 else "SHORT"), now
        if want is not None:
            assert sig.stop_loss == pytest.approx(want.sl, rel=1e-3)


def daily(rows: list[tuple[float, float, float, float]]) -> Data:
    o, h, low, c = zip(*rows, strict=True)
    return Data(pd.DataFrame({"open": o, "high": h, "low": low, "close": c, "volume": 1.0, "buy_volume": 0.5},
                             index=pd.date_range(T0, periods=len(rows), freq="1D")), "1d")


def test_turtle_soup_buys_the_reclaimed_low_only_when_the_old_low_is_old_enough():
    flat = [(100.0, 101.0, 99.0, 100.0)] * 30
    old = [*flat[:15], (100.0, 101.0, 95.0, 100.0), *flat[:10]]  # the 20-day low is 11 days old
    s = web.WebTurtleSoup()
    same_day = s.plan(daily([*old, (100, 100, 94, 96)])).orders
    assert [(o.i, o.side, o.sl) for o in same_day] == [(26, 1, 94.0)]
    next_day = s.plan(daily([*old, (100, 100, 94, 94.5), (94.5, 97, 93, 96)])).orders
    assert [(o.i, o.side, o.sl) for o in next_day] == [(27, 1, 93.0)]
    fresh = [*flat[:23], (100.0, 101.0, 95.0, 100.0), *flat[:2]]  # only 3 days old
    assert s.plan(daily([*fresh, (100, 100, 94, 96)])).orders == []


def test_night_buys_at_21_and_leaves_at_23(h1):
    s = web.WebNight()
    p = s.plan(Data(h1, "1h"))
    assert {h1.index[o.i].hour for o in p.orders} == {20}  # that candle closes at 21:00
    assert set(h1.index[p.flat].hour) == {22}


@pytest.mark.parametrize("cls", [web.WebVolBreakout, web.WebNR7])
def test_day_breakouts_enter_once_a_day_and_never_on_the_last_candle(cls, h1):
    p = cls().plan(Data(h1, "1h"))
    keys = [(h1.index[o.i].normalize(), o.side) for o in p.orders]
    assert keys and len(keys) == len(set(keys))
    assert 23 not in {h1.index[o.i].hour for o in p.orders}


def test_ratcheting_stop_breaks_and_starts_again():
    c = np.array([10.0, 12, 14, 12.5, 12.6, 11.0])
    a = np.ones(6)
    assert list(np.flatnonzero(web._broken(c, a, 1.0, 1))) == [3, 5]
    assert list(np.flatnonzero(web._broken(-c, a, 1.0, -1))) == [3, 5]
