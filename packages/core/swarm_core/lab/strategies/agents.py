"""The platform's own Entry Agent setups, run through the lab engine.

The real `EntryAgent` code is called bar by bar on closed 5m candles with the same inputs the live service builds:
5m bars for the setup, market states (regime, swing levels) and the 4h/daily trend. Setups that need data the
archives do not have (liquidations, funding) are left out. Exits in the backtest are the agent's stop and target only;
for range and VWAP setups the live Exit Agent can also close earlier, so their live results can differ.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import ClassVar

import numpy as np
import pandas as pd

from swarm_core.agents.base import Stance
from swarm_core.agents.entry import EntryAgent
from swarm_core.indicators.ta import Bar, atr, ema, market_state
from swarm_core.lab.base import Data, ExitRules, LabStrategy, Order, Plan

SOURCE = "swarm_core/agents/entry.py"
WINDOW = {"5m": 300, "15m": 200, "1h": 200}  # bars the live service loads per timeframe (enough for VWAP of a day)
SETUPS = ("trend_pullback", "range_reversion", "breakout", "session_breakout", "vwap_reversion")
_cache: dict[tuple[int, int], dict[str, list[Order]]] = {}


def _bars(df: pd.DataFrame) -> list[Bar]:
    ts = df.index.as_unit("s").asi8.tolist()
    o, h, low, c, v = (df[k].to_numpy(float).tolist() for k in ("open", "high", "low", "close", "volume"))
    return [Bar(ts[i], o[i], h[i], low[i], c[i], v[i]) for i in range(len(ts))]


def _close_index(df: pd.DataFrame, sec: int) -> np.ndarray:
    """Index of each bar's close time (open + tf) for searchsorted against 5m closes."""
    return df.index.as_unit("s").asi8 + sec


class _States(dict):
    """Market states of one bar; the 5m state is expensive and needed only when a setup is about to fire."""

    def __init__(self, bars: list[Bar], **known: object) -> None:
        super().__init__(known)
        self.bars = bars

    def get(self, key, default=None):
        if key == "5m" and "5m" not in self:
            self["5m"] = market_state(self.bars)
        return super().get(key, default)


def _htf(data: Data) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Close times and values of closed daily (close, SMA100) and 4h (close, EMA55) bars, as live.htf_trend."""
    h1 = data.get("1h")["close"]
    day, h4 = h1.resample("1D").last().dropna(), h1.resample("4h").last().dropna()
    c4 = h4.tolist()
    e4 = np.array([ema(c4[max(0, j - 199):j + 1], 55)[-1] if j >= 59 else np.nan for j in range(len(c4))], float)
    return (day.index.as_unit("s").asi8 + 86400, day.to_numpy(float), day.rolling(100).mean().to_numpy(float),
            h4.index.as_unit("s").asi8 + 14400, h4.to_numpy(float), e4)


def scan(data: Data) -> dict[str, list[Order]]:
    """Run every OHLCV setup of the Entry Agent on each closed 5m bar. Cached per data object."""
    base = data.get("5m")
    key = (id(base), len(base))
    if key in _cache:
        return _cache[key]
    m5, m15, h1 = _bars(base), _bars(data.get("15m")), _bars(data.get("1h"))
    c15, c1h = _close_index(data.get("15m"), 900), _close_index(data.get("1h"), 3600)
    dt, dc, ds, ft, fc, fe = _htf(data)
    agent = EntryAgent.__new__(EntryAgent)  # setups only use helpers, not the agent's runtime state
    agent.code, agent.name = EntryAgent.code, EntryAgent.name
    tick = SimpleNamespace(tick_size=Decimal("0.00000001"))
    out: dict[str, list[Order]] = {s: [] for s in SETUPS}
    states: dict[str, tuple[int, object]] = {}
    fns = {s: getattr(agent, f"_{s}") for s in SETUPS}
    for i in range(WINDOW["5m"], len(m5)):
        now = m5[i].ts + 300  # this 5m bar just closed
        j1 = int(np.searchsorted(c1h, now, side="right"))  # closed 1h bars
        j15 = int(np.searchsorted(c15, now, side="right"))
        if j1 < 60 or j15 < 60:
            continue
        if states.get("1h", (None,))[0] != j1:
            states["1h"] = (j1, market_state(h1[max(0, j1 - WINDOW["1h"]):j1]))
        if states.get("15m", (None,))[0] != j15:
            states["15m"] = (j15, market_state(m15[max(0, j15 - WINDOW["15m"]):j15]))
        st1, st15 = states["1h"][1], states["15m"][1]
        if st1 is None:
            continue
        bars = m5[i + 1 - WINDOW["5m"]:i + 1]
        a = atr(bars)[-1]
        e21 = ema([b.close for b in bars[-120:]], 21)[-1]
        if not a or e21 is None:
            continue
        ctx = SimpleNamespace(bars={"5m": bars}, timeframe="5m", instrument=tick,
                              states=_States(bars, **{"1h": st1, **({"15m": st15} if st15 else {})}))
        jd, j4 = int(np.searchsorted(dt, now, side="right")) - 1, int(np.searchsorted(ft, now, side="right")) - 1
        ctx.htf = None if jd < 0 or j4 < 0 or np.isnan(ds[jd]) or np.isnan(fe[j4]) else {
            "day_close": dc[jd], "day_sma100": ds[jd], "h4_close": fc[j4], "h4_ema55": fe[j4]}
        for name, fn in fns.items():
            op = fn(ctx, bars, a, e21, st1.regime)
            if op is None or op.levels is None:
                continue
            side = 1 if op.stance is Stance.LONG else -1
            out[name].append(Order(i=i, side=side, sl=float(op.levels.stop_loss), tp=float(op.levels.take_profit),
                                   tag=name))
    if len(_cache) > 16:
        _cache.clear()
    _cache[key] = out
    return out


class _AgentSetup(LabStrategy):
    setup: ClassVar[str]
    source = SOURCE
    license = "own code"
    timeframe = "5m"
    fixed_timeframe = True  # the agent works on 5m; timeframe tests skip it
    sides = "both"
    exits = ExitRules()
    deviations = ["Выход в бэктесте только по стопу и цели агента; живой Exit Agent может закрыть раньше.",
                  "Если сработало несколько сетапов на одной свече, в бою берётся первый по приоритету; здесь каждый "
                  "сетап проверяется отдельно."]

    def plan(self, data: Data) -> Plan:
        df = self.frame(data)
        n = len(df)
        z = np.zeros(n, dtype=bool)
        return Plan(orders=list(scan(data)[self.setup]), exit_long=z, exit_short=z, flat=z,
                    entry_long=z, entry_short=z)


def _make(code: str, setup: str, name: str, summary: str) -> type[LabStrategy]:
    return type(code, (_AgentSetup,), {
        "code": code, "setup": setup, "name": name, "summary": summary,
        "original": {"entry": summary, "exit": "стоп и цель Entry Agent (цель: ближайший уровень с R:R ≥ 1.5, "
                     "иначе 2R)", "sl_tp": "из сетапа", "sizing": "риск 1% до стопа", "data": "5m + 15m/1h состояние"},
    })


AgTrendPullback = _make("ag_trend_pullback", "trend_pullback", "Агенты: откат по тренду",
                        "Тренд от 5m до 1d в одну сторону, откат к EMA21 на 5m, стоп ≥ 2 ATR часа, цель 5R.")
AgRangeReversion = _make("ag_range_reversion", "range_reversion", "Агенты: отбой во флэте",
                         "Флэт на 1h, свеча-отбой от уровня с 2+ касаниями.")
AgBreakout = _make("ag_breakout", "breakout", "Агенты: пробой уровня",
                   "Закрытие за уровнем с объёмом выше 1.5x среднего, стоп ≥ 2 ATR часа, цель 5R.")
AgSessionBreakout = _make("ag_session_breakout", "session_breakout", "Агенты: открытие сессии",
                          "Пробой 30-минутного диапазона открытия сессии по тренду 15m–1d, стоп ≥ 2 ATR часа, цель 5R.")
AgVwapReversion = _make("ag_vwap_reversion", "vwap_reversion", "Агенты: возврат к VWAP",
                        "Во флэте прокол полосы 2σ дневного VWAP и возврат внутрь, цель VWAP.")

AGENT_SETUPS: list[type[LabStrategy]] = [AgTrendPullback, AgRangeReversion, AgBreakout, AgSessionBreakout,
                                         AgVwapReversion]
