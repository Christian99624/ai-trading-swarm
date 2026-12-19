"""Live (paper) adapter: the same plan that was backtested, evaluated on the latest closed bars.

`evaluate` answers LONG / SHORT / HOLD for the strategy's last closed bar with entry, stop, target and the
1%-risk position size; `manage` says whether an open position should be held or closed under the strategy's
own exit rules (exit signal, ROI, time stop, session close). Stops and targets themselves live on the
paper exchange as protective orders.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

from swarm_core.indicators.ta import ema
from swarm_core.lab.base import Data, LabStrategy, Signal
from swarm_core.lab.engine import roi_threshold
from swarm_core.lab.indicators import TF_SECONDS

MAX_DRIFT_R = 0.25  # the backtest fills at the next open; after a pause the price may be far from it
RUNNER_R = 10.0  # target placed for strategies that exit by rule, not by a take profit


@dataclass
class LiveSignal:
    strategy: str
    signal: Signal
    bar_time: str | None = None  # open time of the strategy bar that produced it
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    target_is_runner: bool = False  # True: the strategy exits by rule, the target only caps the trade
    qty: float | None = None
    reason: str = ""
    order_kind: str = "market"  # "limit": rest a limit order at `entry` until `valid_until`, as the backtest fills it
    valid_until: str | None = None  # close time of the bar the limit order is meant for

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["signal"] = self.signal.value
        return d


def closed_frame(strategy: LabStrategy, data: Data, now: pd.Timestamp) -> pd.DataFrame:
    """Strategy-timeframe bars that have fully closed by `now` (resampling leaves a forming last bin)."""
    df = strategy.frame(data)
    end = df.index + pd.Timedelta(seconds=TF_SECONDS[strategy.timeframe])
    return df[end <= now]


def _closed(df: pd.DataFrame, tf: str, now: pd.Timestamp) -> pd.DataFrame:
    return df[df.index + pd.Timedelta(seconds=TF_SECONDS[tf]) <= now]


def _data(base: pd.DataFrame, base_tf: str, now: pd.Timestamp, frames: dict[str, pd.DataFrame] | None) -> Data:
    """Closed bars only. `frames`: longer higher-timeframe history than the base candles hold (the daily trend
    filter of a 15m strategy needs 100+ days, the 5m history keeps 20)."""
    return Data(_closed(base, base_tf, now), base_tf, {tf: _closed(f, tf, now) for tf, f in (frames or {}).items()})


def evaluate(strategy: LabStrategy, base: pd.DataFrame, base_tf: str, now: pd.Timestamp,
             equity: float = 0.0, risk: float = 0.01, frames: dict[str, pd.DataFrame] | None = None) -> LiveSignal:
    data = _data(base, base_tf, now, frames)
    df = closed_frame(strategy, data, now)
    if len(df) < 2:
        return LiveSignal(strategy.code, Signal.HOLD, reason="мало истории")
    data._f[strategy.timeframe] = df  # the plan sees only closed bars
    plan = strategy.plan(data)
    last = len(df) - 1
    od = next((o for o in plan.orders if o.i == last), None)
    bar_time = df.index[last].isoformat()
    if od is None:
        lim = nearest_pending(strategy, data, float(df["close"].iat[last]))
        if lim is None:
            return LiveSignal(strategy.code, Signal.HOLD, bar_time=bar_time, reason="нет сигнала на закрытой свече")
        side = Signal.LONG if lim.side > 0 else Signal.SHORT
        qty = (equity * risk / abs(lim.price - lim.sl)) if equity > 0 and lim.price != lim.sl else None
        until = df.index[last] + 2 * pd.Timedelta(seconds=TF_SECONDS[strategy.timeframe])
        return LiveSignal(strategy.code, side, bar_time, float(lim.price), float(lim.sl), float(lim.tp), False, qty,
                          f"{strategy.name}: лимит {side.value} {lim.price:.6g} до {until:%H:%M} UTC",
                          order_kind="limit", valid_until=until.isoformat())
    close = float(df["close"].iat[last])
    entry = float(od.price) if od.price is not None else close
    sl = od.sl
    if sl is None and strategy.exits.stoploss is not None:
        sl = entry * (1 - od.side * strategy.exits.stoploss)
    tp, runner = od.tp, False
    if tp is None and sl is not None:
        tp, runner = entry + od.side * RUNNER_R * abs(entry - sl), True
    qty = (equity * risk / abs(entry - sl)) if (sl is not None and equity > 0 and entry != sl) else None
    side = Signal.LONG if od.side > 0 else Signal.SHORT
    if od.kind == "market" and strategy.limit_entry:
        until = df.index[last] + 2 * pd.Timedelta(seconds=TF_SECONDS[strategy.timeframe])
        return LiveSignal(strategy.code, side, bar_time, entry, sl, tp, runner, qty,
                          f"{strategy.name}: сигнал {side.value} (лимит по закрытию {entry:.6g} до {until:%H:%M} UTC)",
                          order_kind="limit", valid_until=until.isoformat())
    kind = {"market": "по рынку", "stop": "стоп-ордер", "limit": "лимит"}[od.kind]
    return LiveSignal(strategy.code, side, bar_time, entry, sl, tp, runner, qty,
                      f"{strategy.name}: сигнал {side.value} ({kind}) на закрытии {df.index[last]:%Y-%m-%d %H:%M} UTC")


def nearest_pending(strategy: LabStrategy, data: Data, close: float) -> Any:
    """The resting limit order closest to the price: one order per symbol, the one the next bar reaches first."""
    orders = [o for o in strategy.pending(data) if o.kind == "limit" and o.price and o.sl is not None
              and o.tp is not None]
    return min(orders, key=lambda o: abs(o.price - close) / close) if orders else None


def drifted(sig: LiveSignal, price: float) -> bool:
    """The market has left the signal price by more than MAX_DRIFT_R of the stop: not the tested trade any more."""
    if sig.entry is None or sig.stop_loss is None or sig.entry == sig.stop_loss:
        return False
    return abs(price - sig.entry) > MAX_DRIFT_R * abs(sig.entry - sig.stop_loss)


def manage(strategy: LabStrategy, base: pd.DataFrame, base_tf: str, now: pd.Timestamp, side: int, entry: float,
           opened_at: pd.Timestamp, frames: dict[str, pd.DataFrame] | None = None) -> dict[str, Any]:
    """'close' with the reason, or 'hold'. Mirrors the backtester's bar-close and exit-signal rules."""
    data = _data(base, base_tf, now, frames)
    df = closed_frame(strategy, data, now)
    if df.empty:
        return {"action": "hold", "reason": "нет закрытых свечей"}
    data._f[strategy.timeframe] = df
    plan = strategy.plan(data)
    last = len(df) - 1
    c = float(df["close"].iat[last])
    held = int(np.sum(df.index >= opened_at.floor(f"{TF_SECONDS[strategy.timeframe]}s")))
    ex = strategy.exits
    in_profit = side * (c - entry) > 0
    if plan.flat[last]:
        return {"action": "close", "reason": "закрытие сессии"}
    if ex.time_stop_bars and held >= ex.time_stop_bars:
        return {"action": "close", "reason": f"тайм-стоп {held} свечей"}
    if held > ex.exit_min_bars:
        sig = plan.exit_long[last] if side > 0 else plan.exit_short[last]
        if sig and (not ex.exit_profit_only or in_profit):
            return {"action": "close", "reason": "сигнал выхода стратегии"}
        sigp = plan.exit_long_if_profit if side > 0 else plan.exit_short_if_profit
        if sigp is not None and sigp[last] and in_profit:
            return {"action": "close", "reason": "сигнал выхода стратегии (в прибыли)"}
    if ex.roi:
        mins = (now - opened_at).total_seconds() / 60
        thr = roi_threshold(ex.roi, mins)
        if thr is not None and side * (c / entry - 1) >= thr:
            return {"action": "close", "reason": f"ROI {thr:.1%} достигнут"}
    return {"action": "hold", "reason": "правила стратегии держат позицию"}


def htf_trend(h1: pd.DataFrame, now: pd.Timestamp) -> dict[str, float] | None:
    """Last closed daily close vs SMA100 and 4h close vs EMA55, from 1h candles. None when history is short."""
    h1 = h1[h1.index + pd.Timedelta(hours=1) <= now]
    day = h1["close"].resample("1D").last().dropna()
    day = day[day.index + pd.Timedelta(days=1) <= now]
    h4 = h1["close"].resample("4h").last().dropna()
    h4 = h4[h4.index + pd.Timedelta(hours=4) <= now].iloc[-200:]
    if len(day) < 100 or len(h4) < 60:
        return None
    return {"day_close": float(day.iloc[-1]), "day_sma100": float(day.iloc[-100:].mean()),
            "h4_close": float(h4.iloc[-1]), "h4_ema55": float(ema(h4.tolist(), 55)[-1])}


def bars_to_frame(bars: list[Any]) -> pd.DataFrame:
    """swarm_core Bar list (ts in seconds) -> lab OHLCV frame."""
    return pd.DataFrame({
        "open": [b.open for b in bars], "high": [b.high for b in bars], "low": [b.low for b in bars],
        "close": [b.close for b in bars], "volume": [b.volume for b in bars],
        "buy_volume": [b.buy_volume or 0.0 for b in bars],
    }, index=pd.to_datetime([b.ts for b in bars], unit="s", utc=True))


def fill_gaps(df: pd.DataFrame, step: pd.Timedelta) -> tuple[pd.DataFrame, int]:
    """Bars the venue never printed (maintenance, no trades) as flat bars at the previous close with no volume.

    One missing 5m bar used to make the whole 20-day series unusable, so every 5m strategy went quiet without a word
    until the hole aged out. Returns the filled frame and how many bars were added."""
    if len(df) < 2:
        return df, 0
    grid = pd.date_range(df.index[0], df.index[-1], freq=step)
    missing = len(grid) - len(df.index.intersection(grid))
    if missing == 0 and len(grid) == len(df):
        return df, 0
    out = df[df.index.isin(grid)].reindex(grid)
    close = out["close"].ffill()
    for col in ("open", "high", "low"):
        out[col] = out[col].fillna(close)
    out["close"] = close
    out[["volume", "buy_volume"]] = out[["volume", "buy_volume"]].fillna(0.0)
    return out, missing
