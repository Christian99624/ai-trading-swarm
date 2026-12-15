"""Technical indicators on closed candles. Pure functions, floats for speed.

Money stays Decimal elsewhere; indicators are analytics, so float precision is fine.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum


@dataclass(frozen=True)
class Bar:
    ts: int  # unix seconds
    open: float
    high: float
    low: float
    close: float
    volume: float
    buy_volume: float | None = None


def ema(values: Sequence[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < n:
        return out
    k = 2 / (n + 1)
    prev = sum(values[:n]) / n
    out[n - 1] = prev
    for i in range(n, len(values)):
        prev = values[i] * k + prev * (1 - k)
        out[i] = prev
    return out


def true_range(bars: Sequence[Bar]) -> list[float]:
    tr = []
    for i, b in enumerate(bars):
        if i == 0:
            tr.append(b.high - b.low)
        else:
            pc = bars[i - 1].close
            tr.append(max(b.high - b.low, abs(b.high - pc), abs(b.low - pc)))
    return tr


def _wilder(values: Sequence[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    if len(values) < n:
        return out
    prev = sum(values[:n]) / n
    out[n - 1] = prev
    for i in range(n, len(values)):
        prev = (prev * (n - 1) + values[i]) / n
        out[i] = prev
    return out


def atr(bars: Sequence[Bar], n: int = 14) -> list[float | None]:
    return _wilder(true_range(bars), n)


def adx(bars: Sequence[Bar], n: int = 14) -> list[float | None]:
    """Average Directional Index (Wilder)."""
    if len(bars) < 2 * n + 1:
        return [None] * len(bars)
    plus_dm, minus_dm = [0.0], [0.0]
    for i in range(1, len(bars)):
        up = bars[i].high - bars[i - 1].high
        down = bars[i - 1].low - bars[i].low
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
    tr = true_range(bars)
    atr_w = _wilder(tr, n)
    pdm_w = _wilder(plus_dm, n)
    mdm_w = _wilder(minus_dm, n)
    dx: list[float] = []
    idx: list[int] = []
    for i in range(len(bars)):
        a, p, m = atr_w[i], pdm_w[i], mdm_w[i]
        if a is None or p is None or m is None or a == 0:
            continue
        pdi, mdi = 100 * p / a, 100 * m / a
        s = pdi + mdi
        dx.append(0.0 if s == 0 else 100 * abs(pdi - mdi) / s)
        idx.append(i)
    smoothed = _wilder(dx, n)
    out: list[float | None] = [None] * len(bars)
    for j, i in enumerate(idx):
        out[i] = smoothed[j]
    return out


@dataclass(frozen=True)
class Level:
    price: float
    kind: str  # support | resistance
    touches: int


def swing_levels(bars: Sequence[Bar], k: int = 3, merge_frac: float = 0.25, max_levels: int = 6) -> list[Level]:
    """Pivot highs/lows (k bars each side), merged when closer than merge_frac*ATR."""
    if len(bars) < 2 * k + 15:
        return []
    a = atr(bars)[-1] or 0.0
    tol = a * merge_frac
    pivots: list[tuple[float, str]] = []
    for i in range(k, len(bars) - k):
        window = bars[i - k : i + k + 1]
        if bars[i].high == max(b.high for b in window):
            pivots.append((bars[i].high, "resistance"))
        if bars[i].low == min(b.low for b in window):
            pivots.append((bars[i].low, "support"))
    clusters: list[list[float]] = []
    for p, _ in sorted(pivots):
        if clusters and abs(p - clusters[-1][-1]) <= tol:
            clusters[-1].append(p)
        else:
            clusters.append([p])
    last = bars[-1].close
    levels = [
        Level(price=sum(c) / len(c), kind="support" if sum(c) / len(c) < last else "resistance", touches=len(c))
        for c in clusters
    ]
    levels.sort(key=lambda lv: (-lv.touches, abs(lv.price - last)))
    return sorted(levels[:max_levels], key=lambda lv: lv.price)


class Regime(StrEnum):
    TREND_UP = "trend_up"
    TREND_DOWN = "trend_down"
    RANGE = "range"
    HIGH_VOL = "high_volatility"
    UNDEFINED = "undefined"


@dataclass(frozen=True)
class MarketState:
    close: float
    ema_fast: float
    ema_slow: float
    atr: float
    atr_pct: float
    atr_pct_rank: float  # 0..1 percentile of current ATR% within the window
    atr_vs_median: float  # current ATR% / median ATR% over the window
    adx: float
    regime: Regime
    levels: list[Level]


def market_state(bars: Sequence[Bar], fast: int = 21, slow: int = 55) -> MarketState | None:
    if len(bars) < max(slow, 40) + 5:
        return None
    closes = [b.close for b in bars]
    ef, es = ema(closes, fast)[-1], ema(closes, slow)[-1]
    atrs = atr(bars)
    a = atrs[-1]
    ad = adx(bars)[-1]
    if ef is None or es is None or a is None or ad is None:
        return None
    pct = [x / c for x, c in zip(atrs, closes, strict=True) if x is not None]
    cur = a / closes[-1]
    rank = sum(1 for p in pct if p <= cur) / len(pct)
    median = sorted(pct)[len(pct) // 2]
    vs_median = cur / median if median else 1.0
    if vs_median >= 1.8:
        regime = Regime.HIGH_VOL
    elif ad >= 25 and ef > es:
        regime = Regime.TREND_UP
    elif ad >= 25 and ef < es:
        regime = Regime.TREND_DOWN
    elif ad < 20:
        regime = Regime.RANGE
    else:
        regime = Regime.UNDEFINED
    return MarketState(close=closes[-1], ema_fast=ef, ema_slow=es, atr=a, atr_pct=cur, atr_pct_rank=rank,
                       atr_vs_median=vs_median, adx=ad, regime=regime, levels=swing_levels(bars))


def correlation(a: Sequence[float], b: Sequence[float]) -> float | None:
    """Pearson correlation of two equally long return series."""
    n = min(len(a), len(b))
    if n < 10:
        return None
    a, b = a[-n:], b[-n:]
    ma, mb = sum(a) / n, sum(b) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b, strict=True))
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va == 0 or vb == 0:
        return None
    return cov / (va * vb) ** 0.5


def returns(closes: Sequence[float]) -> list[float]:
    return [closes[i] / closes[i - 1] - 1 for i in range(1, len(closes))]
