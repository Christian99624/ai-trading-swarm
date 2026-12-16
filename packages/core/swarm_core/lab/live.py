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

from swarm_core.lab.base import Data, LabStrategy, Signal
from swarm_core.lab.engine import roi_threshold
from swarm_core.lab.indicators import TF_SECONDS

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

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["signal"] = self.signal.value
        return d


def closed_frame(strategy: LabStrategy, data: Data, now: pd.Timestamp) -> pd.DataFrame:
    """Strategy-timeframe bars that have fully closed by `now` (resampling leaves a forming last bin)."""
    df = strategy.frame(data)
    end = df.index + pd.Timedelta(seconds=TF_SECONDS[strategy.timeframe])
    return df[end <= now]


def evaluate(strategy: LabStrategy, base: pd.DataFrame, base_tf: str, now: pd.Timestamp,
             equity: float = 0.0, risk: float = 0.01) -> LiveSignal:
    data = Data(base[base.index + pd.Timedelta(seconds=TF_SECONDS[base_tf]) <= now], base_tf)
    df = closed_frame(strategy, data, now)
    if len(df) < 2:
        return LiveSignal(strategy.code, Signal.HOLD, reason="мало истории")
    data._f[strategy.timeframe] = df  # the plan sees only closed bars
    plan = strategy.plan(data)
    last = len(df) - 1
    od = next((o for o in plan.orders if o.i == last), None)
    bar_time = df.index[last].isoformat()
    if od is None:
        return LiveSignal(strategy.code, Signal.HOLD, bar_time=bar_time, reason="нет сигнала на закрытой свече")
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
    kind = {"market": "по рынку", "stop": "стоп-ордер", "limit": "лимит"}[od.kind]
    return LiveSignal(strategy.code, side, bar_time, entry, sl, tp, runner, qty,
                      f"{strategy.name}: сигнал {side.value} ({kind}) на закрытии {df.index[last]:%Y-%m-%d %H:%M} UTC")


def manage(strategy: LabStrategy, base: pd.DataFrame, base_tf: str, now: pd.Timestamp, side: int, entry: float,
           opened_at: pd.Timestamp) -> dict[str, Any]:
    """'close' with the reason, or 'hold'. Mirrors the backtester's bar-close and exit-signal rules."""
    data = Data(base[base.index + pd.Timedelta(seconds=TF_SECONDS[base_tf]) <= now], base_tf)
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


def bars_to_frame(bars: list[Any]) -> pd.DataFrame:
    """swarm_core Bar list (ts in seconds) -> lab OHLCV frame."""
    return pd.DataFrame({
        "open": [b.open for b in bars], "high": [b.high for b in bars], "low": [b.low for b in bars],
        "close": [b.close for b in bars], "volume": [b.volume for b in bars],
        "buy_volume": [b.buy_volume or 0.0 for b in bars],
    }, index=pd.to_datetime([b.ts for b in bars], unit="s", utc=True))
