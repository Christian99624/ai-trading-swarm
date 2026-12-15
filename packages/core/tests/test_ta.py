import math

from swarm_core.indicators.ta import (
    Bar,
    Regime,
    adx,
    atr,
    correlation,
    ema,
    market_state,
    returns,
    swing_levels,
)


def bars_from(closes, spread=1.0):
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i else c
        out.append(Bar(ts=i * 60, open=o, high=max(o, c) + spread, low=min(o, c) - spread, close=c, volume=1))
    return out


def test_ema_seed_and_step():
    e = ema([1, 2, 3, 4, 5], 3)
    assert e[:2] == [None, None] and e[2] == 2
    assert math.isclose(e[3], 4 * 0.5 + 2 * 0.5) and math.isclose(e[4], 5 * 0.5 + 3 * 0.5)


def test_atr_constant_range():
    b = [Bar(ts=i, open=10, high=11, low=9, close=10, volume=1) for i in range(30)]
    assert math.isclose(atr(b, 14)[-1], 2.0)


def test_adx_high_in_steady_trend_low_in_chop():
    up = bars_from([100 + i for i in range(80)], spread=0.3)
    assert adx(up)[-1] > 40
    chop = bars_from([100 + 2 * math.sin(i / 1.5) for i in range(120)], spread=0.3)
    assert adx(chop)[-1] < 20


def test_regime_detection():
    up = bars_from([100 * (1.002 ** i) for i in range(150)], spread=0.2)
    assert market_state(up).regime is Regime.TREND_UP
    down = bars_from([100 * (0.998 ** i) for i in range(150)], spread=0.2)
    assert market_state(down).regime is Regime.TREND_DOWN
    chop = bars_from([100 + math.sin(i / 2) for i in range(150)], spread=0.2)
    assert market_state(chop).regime in (Regime.RANGE, Regime.UNDEFINED)


def test_swing_levels_find_repeated_extremes():
    closes = [100 + 5 * math.sin(i / 4) for i in range(120)]
    lv = swing_levels(bars_from(closes, spread=0.1))
    prices = [x.price for x in lv]
    assert any(abs(p - 105.1) < 1 for p in prices) and any(abs(p - 94.9) < 1 for p in prices)


def test_correlation():
    a = returns([100 + i + (i % 3) for i in range(50)])
    assert correlation(a, a) > 0.999
    assert correlation(a, [-x for x in a]) < -0.999
