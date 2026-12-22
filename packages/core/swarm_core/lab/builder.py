"""Strategy builder: strategies the user assembles on the dashboard from rule blocks, without code.

A spec (indicator conditions for the entry, a stop, a target, optional exit signal and time stop) is stored in
`system_state` under `builder:<id>` and compiled into an ordinary `LabStrategy` class with the code `cb_<id>`.
The class goes into the lab REGISTRY of every process that reads the live set (`live_set.entries` calls `sync`),
so the lab backtest, the live signal and the exit management run the very same plan as the hand-written
strategies, and the lab's verdict, the «+ В торговлю» step and the auto-pause apply to it unchanged.

Short rules are the mirror of the long rules unless written out: «выше» becomes «ниже», the upper Bollinger /
Donchian band the lower one, an RSI level x becomes 100 - x, a MACD level x becomes -x.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any, Literal

import numpy as np
import pandas as pd
import talib
from pydantic import BaseModel, Field
from sqlalchemy import select

from swarm_core.db.models import SystemState
from swarm_core.lab import indicators as I
from swarm_core.lab.base import Data, ExitRules, LabStrategy, Order, Plan, no_bars

PREFIX = "cb_"  # strategy code prefix
KEY = "builder:"  # system_state key prefix
TIMEFRAMES = ("5m", "15m", "30m", "1h", "4h")
RISKS = (0.25, 0.5, 1.0)  # % of the account per trade; the lab's 1% times risk_mult
TREND_SMA_DAYS = 100
MAX_GROUPS = 4
MAX_CONDS = 8

Kind = Literal["close", "open", "high", "low", "value", "ema", "sma", "rsi", "atr", "adx", "bb_upper", "bb_mid",
               "bb_lower", "donchian_high", "donchian_low", "supertrend", "macd", "macd_signal", "macd_hist",
               "vwap", "volume", "volume_sma"]
Op = Literal["gt", "lt", "cross_up", "cross_down", "was_above", "was_below"]

# kind -> (label, has period, default period, has multiplier, default multiplier)
INDICATORS: dict[str, tuple[str, bool, int | None, bool, float | None]] = {
    "close": ("Цена закрытия", False, None, False, None),
    "open": ("Цена открытия", False, None, False, None),
    "high": ("Максимум свечи", False, None, False, None),
    "low": ("Минимум свечи", False, None, False, None),
    "value": ("Число", False, None, False, None),
    "ema": ("EMA", True, 50, False, None),
    "sma": ("SMA", True, 50, False, None),
    "rsi": ("RSI", True, 14, False, None),
    "atr": ("ATR", True, 14, False, None),
    "adx": ("ADX", True, 14, False, None),
    "bb_upper": ("Bollinger верх", True, 20, True, 2.0),
    "bb_mid": ("Bollinger середина", True, 20, True, 2.0),
    "bb_lower": ("Bollinger низ", True, 20, True, 2.0),
    "donchian_high": ("Donchian макс.", True, 20, False, None),
    "donchian_low": ("Donchian мин.", True, 20, False, None),
    "supertrend": ("Supertrend", True, 10, True, 3.0),
    "macd": ("MACD 12/26", False, None, False, None),
    "macd_signal": ("MACD сигнальная", False, None, False, None),
    "macd_hist": ("MACD гистограмма", False, None, False, None),
    "vwap": ("VWAP дня", False, None, False, None),
    "volume": ("Объём", False, None, False, None),
    "volume_sma": ("Средний объём", True, 20, False, None),
}
OPS: dict[str, str] = {"gt": "выше", "lt": "ниже", "cross_up": "пересёк вверх", "cross_down": "пересёк вниз",
                       "was_above": "был выше за N свечей", "was_below": "был ниже за N свечей"}
MIRROR_OP = {"gt": "lt", "lt": "gt", "cross_up": "cross_down", "cross_down": "cross_up",
             "was_above": "was_below", "was_below": "was_above"}
MIRROR_KIND = {"bb_upper": "bb_lower", "bb_lower": "bb_upper", "donchian_high": "donchian_low",
               "donchian_low": "donchian_high", "low": "high", "high": "low"}
OSCILLATOR = {"rsi"}  # 0..100: a level x mirrors to 100 - x
CENTERED = {"macd", "macd_signal", "macd_hist", "supertrend"}  # around 0: x mirrors to -x


class Operand(BaseModel):
    kind: Kind
    period: int | None = None
    mult: float | None = None
    value: float | None = None


class Cond(BaseModel):
    left: Operand
    op: Op
    right: Operand
    bars: int | None = None  # was_above / was_below: within the last N bars


class Exit(BaseModel):
    stop_kind: Literal["atr", "swing", "pct"] = "atr"  # ATR x value | extreme of the last value bars | value %
    stop_value: float = 2.0
    target_r: float | None = 3.0  # None: no take profit, the trade ends by stop, exit signal or time stop
    exit_long: list[list[Cond]] = Field(default_factory=list)  # OR of AND groups; shorts use the mirror
    time_stop_bars: int | None = None


class Spec(BaseModel):
    name: str
    timeframe: Literal["5m", "15m", "30m", "1h", "4h"] = "15m"
    sides: Literal["long", "short", "both"] = "both"
    symbols: list[str] = Field(default_factory=list)
    long: list[list[Cond]] = Field(default_factory=list)  # entry: OR of groups, AND inside a group
    short: list[list[Cond]] | None = None  # None: mirror of `long`
    trend_filter: bool = False  # longs only above the daily SMA100, shorts only below
    exit: Exit = Field(default_factory=Exit)
    risk_pct: float = 0.25


class SpecError(ValueError):
    """What is wrong with a spec, in words for the dashboard."""


def check(spec: Spec, allowed_symbols: list[str]) -> None:
    def cond_ok(c: Cond, where: str) -> None:
        for o in (c.left, c.right):
            label, has_p, _, has_m, _ = INDICATORS[o.kind]
            if o.kind == "value" and o.value is None:
                raise SpecError(f"{where}: не задано число")
            if has_p and o.period is not None and not 2 <= o.period <= 500:
                raise SpecError(f"{where}: период {label} от 2 до 500")
            if has_m and o.mult is not None and not 0.1 <= o.mult <= 10:
                raise SpecError(f"{where}: множитель {label} от 0.1 до 10")
        if c.left.kind == "value" and c.right.kind == "value":
            raise SpecError(f"{where}: сравниваются два числа")
        if c.op in ("was_above", "was_below") and not 1 <= (c.bars or 0) <= 200:
            raise SpecError(f"{where}: укажите N свечей от 1 до 200")

    def groups_ok(gs: list[list[Cond]], what: str, need: bool) -> None:
        if need and not any(gs):
            raise SpecError(f"{what}: добавьте хотя бы одно условие")
        if len(gs) > MAX_GROUPS:
            raise SpecError(f"{what}: не больше {MAX_GROUPS} групп ИЛИ")
        for gi, g in enumerate(gs):
            if len(g) > MAX_CONDS:
                raise SpecError(f"{what}: не больше {MAX_CONDS} условий в группе")
            for ci, c in enumerate(g):
                cond_ok(c, f"{what}, группа {gi + 1}, условие {ci + 1}")

    if not spec.name.strip() or len(spec.name) > 60:
        raise SpecError("название: от 1 до 60 символов")
    groups_ok(spec.long, "вход в лонг", spec.sides != "short" or spec.short is None)
    if spec.short is not None:
        groups_ok(spec.short, "вход в шорт", spec.sides != "long")
    groups_ok(spec.exit.exit_long, "выход по сигналу", False)
    bad = [s for s in spec.symbols if s not in allowed_symbols]
    if bad or not spec.symbols:
        raise SpecError(f"монеты не из лаборатории: {', '.join(bad)}" if bad else "выберите хотя бы одну монету")
    e = spec.exit
    lim = {"atr": (0.3, 10), "swing": (2, 200), "pct": (0.1, 20)}[e.stop_kind]
    if not lim[0] <= e.stop_value <= lim[1]:
        raise SpecError(f"стоп: от {lim[0]:g} до {lim[1]:g}")
    if e.target_r is not None and not 0.3 <= e.target_r <= 20:
        raise SpecError("цель: от 0.3R до 20R")
    if e.time_stop_bars is not None and not 1 <= e.time_stop_bars <= 2000:
        raise SpecError("лимит времени: от 1 до 2000 свечей")
    if spec.risk_pct not in RISKS:
        raise SpecError("риск на сделку: 0.25%, 0.5% или 1%")


# ---- mirror ---------------------------------------------------------------------------------------------


def _mirror_operand(o: Operand, other: Operand) -> Operand:
    if o.kind == "value":
        if other.kind in OSCILLATOR and o.value is not None:
            return o.model_copy(update={"value": 100 - o.value})
        if other.kind in CENTERED and o.value is not None:
            return o.model_copy(update={"value": -o.value})
        return o
    return o.model_copy(update={"kind": MIRROR_KIND.get(o.kind, o.kind)})


def mirror(groups: list[list[Cond]]) -> list[list[Cond]]:
    return [[Cond(left=_mirror_operand(c.left, c.right), op=MIRROR_OP[c.op], right=_mirror_operand(c.right, c.left),
                  bars=c.bars) for c in g] for g in groups]


def short_rules(spec: Spec) -> list[list[Cond]]:
    return mirror(spec.long) if spec.short is None else spec.short


# ---- evaluation -------------------------------------------------------------------------------------------


def _series(df: pd.DataFrame, o: Operand, cache: dict[tuple, np.ndarray]) -> np.ndarray:
    _, _, dp, _, dm = INDICATORS[o.kind]
    p = o.period or dp or 0
    m = o.mult if o.mult is not None else (dm or 0.0)
    key = (o.kind, p, m, o.value)
    if key in cache:
        return cache[key]
    c = df["close"].to_numpy(float)
    if o.kind in ("close", "open", "high", "low", "volume"):
        out = df[o.kind].to_numpy(float)
    elif o.kind == "value":
        out = np.full(len(df), float(o.value or 0.0))
    elif o.kind == "ema":
        out = talib.EMA(c, p)
    elif o.kind == "sma":
        out = talib.SMA(c, p)
    elif o.kind == "rsi":
        out = talib.RSI(c, p)
    elif o.kind == "atr":
        out = I.atr(df, p)
    elif o.kind == "adx":
        out = I.adx(df, p)
    elif o.kind.startswith("bb_"):
        up, mid, lo = talib.BBANDS(c, p, m, m)
        out = {"bb_upper": up, "bb_mid": mid, "bb_lower": lo}[o.kind]
    elif o.kind == "donchian_high":  # the previous N bars: a close above it is a breakout
        out = df["high"].rolling(p).max().shift(1).to_numpy()
    elif o.kind == "donchian_low":
        out = df["low"].rolling(p).min().shift(1).to_numpy()
    elif o.kind == "supertrend":
        d = I.supertrend_dir(df, p, m)
        out = np.where(d == "up", 1.0, np.where(d == "down", -1.0, np.nan))
    elif o.kind.startswith("macd"):
        macd, sig, hist = talib.MACD(c, 12, 26, 9)
        out = {"macd": macd, "macd_signal": sig, "macd_hist": hist}[o.kind]
    elif o.kind == "vwap":
        out = I.session_vwap(df, df.index.floor("1D").asi8)
    elif o.kind == "volume_sma":
        out = talib.SMA(df["volume"].to_numpy(float), p)
    else:  # pragma: no cover - Literal keeps this out
        raise SpecError(f"неизвестный индикатор {o.kind}")
    out = np.asarray(out, dtype=float)
    cache[key] = out
    return out


def _cond(df: pd.DataFrame, c: Cond, cache: dict[tuple, np.ndarray]) -> np.ndarray:
    a, b = _series(df, c.left, cache), _series(df, c.right, cache)
    with np.errstate(invalid="ignore"):
        if c.op == "gt":
            r = a > b
        elif c.op == "lt":
            r = a < b
        elif c.op == "cross_up":
            r = np.r_[False, (a[1:] > b[1:]) & (a[:-1] <= b[:-1])]
        elif c.op == "cross_down":
            r = np.r_[False, (a[1:] < b[1:]) & (a[:-1] >= b[:-1])]
        else:
            hit = (a > b) if c.op == "was_above" else (a < b)
            r = pd.Series(hit.astype(float)).rolling(int(c.bars or 1), min_periods=1).max().to_numpy() > 0
    return np.asarray(r, dtype=bool) & ~np.isnan(a) & ~np.isnan(b)


def signals(df: pd.DataFrame, groups: list[list[Cond]], cache: dict[tuple, np.ndarray] | None = None) -> np.ndarray:
    """True on the bars where any group has all its conditions true."""
    cache = {} if cache is None else cache
    out = np.zeros(len(df), dtype=bool)
    for g in groups:
        if not g:
            continue
        acc = np.ones(len(df), dtype=bool)
        for c in g:
            acc &= _cond(df, c, cache)
        out |= acc
    return out


def _periods(spec: Spec) -> int:
    ps = [30]
    for gs in (spec.long, spec.short or [], spec.exit.exit_long):
        for g in gs:
            for c in g:
                for o in (c.left, c.right):
                    ps.append(o.period or INDICATORS[o.kind][2] or 0)
                ps.append(c.bars or 0)
    if spec.exit.stop_kind == "swing":
        ps.append(int(spec.exit.stop_value))
    return max(ps)


def describe(spec: Spec) -> str:
    def op(o: Operand) -> str:
        if o.kind == "value":
            return f"{o.value:g}"
        label, has_p, dp, has_m, dm = INDICATORS[o.kind]
        args = [str(o.period or dp)] if has_p else []
        if has_m:
            args.append(f"{o.mult if o.mult is not None else dm:g}")
        return f"{label} {' '.join(args)}".strip()

    def groups(gs: list[list[Cond]]) -> str:
        def one(c: Cond) -> str:
            return f"{op(c.left)} {OPS[c.op].replace('N', str(c.bars or ''))} {op(c.right)}"
        return " ИЛИ ".join("(" + " И ".join(one(c) for c in g) + ")" for g in gs if g)

    e = spec.exit
    stop = {"atr": f"{e.stop_value:g} × ATR 14", "swing": f"за экстремумом {e.stop_value:g} свечей",
            "pct": f"{e.stop_value:g}%"}[e.stop_kind]
    parts = [f"Лонг: {groups(spec.long)}" if spec.sides != "short" else "",
             f"Шорт: {'зеркально' if spec.short is None else groups(spec.short)}" if spec.sides != "long" else "",
             "только по дневному тренду (SMA100)" if spec.trend_filter else "",
             f"стоп {stop}", f"цель {e.target_r:g}R" if e.target_r else "без цели",
             f"выход: {groups(e.exit_long)}" if any(e.exit_long) else "",
             f"не дольше {e.time_stop_bars} свечей" if e.time_stop_bars else ""]
    return "; ".join(p for p in parts if p)


def compile_spec(sid: str, spec: Spec) -> type[LabStrategy]:
    """A LabStrategy class for the spec. The plan: market orders at the next open on the closed-bar signal, the
    stop from the spec, the target in R of that stop."""
    longs = spec.long if spec.sides != "short" else []
    shorts = short_rules(spec) if spec.sides != "long" else []
    ex_long = spec.exit.exit_long
    ex_short = mirror(ex_long)
    e = spec.exit

    def plan(self: LabStrategy, data: Data) -> Plan:
        df = self.frame(data)
        n = len(df)
        cache: dict[tuple, np.ndarray] = {}
        lg = signals(df, longs, cache) if longs else no_bars(n)
        sh = signals(df, shorts, cache) if shorts else no_bars(n)
        both = lg & sh
        lg, sh = lg & ~both, sh & ~both
        if spec.trend_filter:
            d = data.get("1d").copy()
            d["sma"] = talib.SMA(d["close"].to_numpy(float), TREND_SMA_DAYS)
            al = I.align_htf(df, self.timeframe, d, "1d", ["close", "sma"])
            lg &= (al["close"] > al["sma"]).to_numpy()
            sh &= (al["close"] < al["sma"]).to_numpy()
        c = df["close"].to_numpy(float)
        if e.stop_kind == "atr":
            a = I.atr(df, 14)
        elif e.stop_kind == "swing":
            k = max(2, int(e.stop_value))
            lo = df["low"].rolling(k).min().to_numpy()
            hi = df["high"].rolling(k).max().to_numpy()
        orders: list[Order] = []
        for i in np.flatnonzero(lg | sh):
            side = 1 if lg[i] else -1
            if e.stop_kind == "atr":
                sl = c[i] - side * e.stop_value * a[i]
            elif e.stop_kind == "swing":
                sl = lo[i] if side > 0 else hi[i]
            else:
                sl = c[i] * (1 - side * e.stop_value / 100)
            if sl != sl or side * (c[i] - sl) <= 0:
                continue  # no history for the stop yet, or the swing stop is not behind the price
            tp = c[i] + side * e.target_r * abs(c[i] - sl) if e.target_r else None
            orders.append(Order(i=int(i), side=side, sl=float(sl), tp=None if tp is None else float(tp), tag="cb"))
        xl = signals(df, ex_long, cache) if any(ex_long) else no_bars(n)
        xs = signals(df, ex_short, cache) if any(ex_short) else no_bars(n)
        return Plan(orders=orders, exit_long=xl, exit_short=xs, flat=no_bars(n), entry_long=lg, entry_short=sh)

    return type(f"Builder_{sid}", (LabStrategy,), {
        "code": PREFIX + sid, "name": spec.name.strip(), "source": "конструктор стратегий", "license": "своя",
        "timeframe": spec.timeframe, "market": "crypto", "sides": "both" if spec.sides == "both" else spec.sides,
        "warmup": max(300, 3 * _periods(spec)), "exits": ExitRules(time_stop_bars=e.time_stop_bars),
        "sizing": "risk", "summary": describe(spec), "original": {}, "deviations": [], "variant_of": None,
        "improvement": "", "plan": plan, "fixed_timeframe": True, "daily_trend": spec.trend_filter,
        "builder": True,
    })


# ---- storage and the registry -----------------------------------------------------------------------------

_loaded: dict[str, str] = {}  # id -> updated_at of the compiled version


def new_id() -> str:
    return secrets.token_hex(3)


def code_of(sid: str) -> str:
    return PREFIX + sid


async def records(s: Any, *, include_deleted: bool = True) -> dict[str, dict[str, Any]]:
    rows = (await s.scalars(select(SystemState).where(SystemState.key.like(f"{KEY}%")))).all()
    out = {r.key.removeprefix(KEY): r.value for r in rows}
    return {k: v for k, v in out.items() if include_deleted or not v.get("deleted")}


def register(sid: str, rec: dict[str, Any]) -> None:
    from swarm_core.lab.strategies import REGISTRY

    stamp = str(rec.get("updated_at"))
    if _loaded.get(sid) == stamp and code_of(sid) in REGISTRY:
        return
    REGISTRY[code_of(sid)] = compile_spec(sid, Spec.model_validate(rec["spec"]))
    _loaded[sid] = stamp


async def sync(s: Any) -> None:
    """Put the stored builder strategies into this process's lab REGISTRY (deleted ones too: open positions and
    the history keep their strategy). Cheap: one small query, classes are rebuilt only after an edit."""
    for sid, rec in (await records(s)).items():
        try:
            register(sid, rec)
        except Exception:  # a broken record must not stop the live set of everything else
            continue


def stamp() -> str:
    return datetime.now(UTC).isoformat()


# ---- templates the dashboard offers as a start -------------------------------------------------------------


def _c(left: dict[str, Any], op: str, right: dict[str, Any], bars: int | None = None) -> dict[str, Any]:
    return {"left": left, "op": op, "right": right, "bars": bars}


def _o(kind: str, period: int | None = None, mult: float | None = None, value: float | None = None) -> dict[str, Any]:
    return {"kind": kind, "period": period, "mult": mult, "value": value}


TEMPLATES: list[dict[str, Any]] = [
    {"name": "Пробой Donchian", "timeframe": "1h", "sides": "both", "trend_filter": True,
     "long": [[_c(_o("close"), "cross_up", _o("donchian_high", 20)), _c(_o("adx", 14), "gt", _o("value", value=20))]],
     "exit": {"stop_kind": "atr", "stop_value": 2.5, "target_r": 3.0, "exit_long": [], "time_stop_bars": None}},
    {"name": "Откат к EMA", "timeframe": "15m", "sides": "both", "trend_filter": False,
     "long": [[_c(_o("ema", 50), "gt", _o("ema", 200)), _c(_o("low"), "lt", _o("ema", 20)),
               _c(_o("close"), "gt", _o("ema", 20))]],
     "exit": {"stop_kind": "swing", "stop_value": 10, "target_r": 2.0, "exit_long": [], "time_stop_bars": 96}},
    {"name": "Разворот RSI", "timeframe": "15m", "sides": "both", "trend_filter": False,
     "long": [[_c(_o("rsi", 14), "was_below", _o("value", value=30), 5),
               _c(_o("rsi", 14), "cross_up", _o("value", value=30)),
               _c(_o("close"), "gt", _o("bb_lower", 20, 2.0))]],
     "exit": {"stop_kind": "atr", "stop_value": 1.5, "target_r": 1.5,
              "exit_long": [[_c(_o("rsi", 14), "gt", _o("value", value=70))]], "time_stop_bars": 48}},
    {"name": "Сжатие Bollinger", "timeframe": "1h", "sides": "both", "trend_filter": False,
     "long": [[_c(_o("close"), "cross_up", _o("bb_upper", 20, 2.0)), _c(_o("volume"), "gt", _o("volume_sma", 20)),
               _c(_o("supertrend", 10, 3.0), "gt", _o("value", value=0))]],
     "exit": {"stop_kind": "atr", "stop_value": 2.0, "target_r": 3.0, "exit_long": [], "time_stop_bars": None}},
]
