"""Night search: tries variants of the lab's best strategies and of simple rule families, and keeps only the ones that
hold on data the choice did not see.

How a variant gets through:
1. Choice, 2021-2023 only. Variants are tried in cells: one family on one timeframe, every stop / target / filter.
   A variant qualifies if it earned enough (TRAIN_*) and most of its neighbours (one setting changed by one step)
   were profitable too: a lone good setting among bad ones is luck.
2. Exam, 2024 to now. At most EXAMS_PER_CELL variants of a cell sit it, the best by 2021-2023. The usual lab verdict,
   walk-forward, costs x1.5, and the profit must not hang on one coin.
3. Correction for the number of tries: the Deflated Sharpe bar rises with every variant that has ever sat the exam,
   plus the lab's own strategies, whose results on the same years were seen before the families were chosen.
   All find results are judged again every night against the bar as it is now, so an old find can lose its place.

`passed`: everything held, the correction included. `candidate`: everything but the correction, so it may be luck.
Since the exam years are the same for every night, the only untouched data are the days after a find: `fresh`.

Nothing here trades. Finds get a row in the main lab report under the code `as_<id>`; the automatic PASS step skips
them (live_set.auto_add), only the user's own «+ В торговлю» puts one into trading.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import random
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd
import talib
from sqlalchemy import select

from swarm_core.db.models import SystemState
from swarm_core.lab import builder as B
from swarm_core.lab import funding as F
from swarm_core.lab import runner as R
from swarm_core.lab import validation as V
from swarm_core.lab.base import Data, LabStrategy, Plan
from swarm_core.lab.engine import Costs, TradeRec, simulate
from swarm_core.lab.metrics import size_trades, stats

PREFIX = "as_"  # strategy code prefix
KEY = "search:"  # system_state key prefix of the finds
TFS = ("30m", "1h", "3h", "4h", "6h", "1d")  # below 30m costs eat the edge (docs/strategy-lab.md)
TRIAL_RISK = 0.25  # share of the account's risk a find starts trading with

EXAMS_PER_CELL = 2
TRAIN_TRADES = 60
TRAIN_PF = 1.10
TRAIN_SHARPE = 0.5
TRAIN_DD = 0.25
MIN_NEIGHBOURS = 0.6  # share of neighbours with a profit in 2021-2023
MIN_COINS = 0.5  # share of traded coins with a profit in the exam
SEEN = 15  # exams sat by a first, smaller grid while this module was written: they were tries too
MAX_ONE_COIN = 0.5  # share of the exam's profit (sum over profitable coins) one coin may bring


# ---- what is tried ------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Candidate:
    family: str
    timeframe: str
    params: tuple[tuple[str, Any], ...]  # sorted, so that equal candidates get equal ids

    @property
    def p(self) -> dict[str, Any]:
        return dict(self.params)

    @property
    def cell(self) -> str:
        return f"{self.family}:{self.timeframe}"

    @property
    def id(self) -> str:
        raw = json.dumps([self.family, self.timeframe, self.params], ensure_ascii=False)
        return hashlib.sha1(raw.encode()).hexdigest()[:8]

    @property
    def code(self) -> str:
        return PREFIX + self.id

    def as_dict(self) -> dict[str, Any]:
        return {"family": self.family, "timeframe": self.timeframe, "params": self.p}

    @staticmethod
    def of(family: str, timeframe: str, params: dict[str, Any]) -> Candidate:
        return Candidate(family, timeframe, tuple(sorted(params.items())))

    @staticmethod
    def from_dict(d: dict[str, Any]) -> Candidate:
        return Candidate.of(d["family"], d["timeframe"], d["params"])


BASES: dict[str, tuple[str, tuple[str, ...]]] = {  # lab strategies whose stop, target, filter and timeframe vary
    "js_donchian_stop": ("Donchian + SMA200", ("3h", "4h", "6h")),
    "js_dual_thrust": ("Dual Thrust", ("3h", "4h", "6h")),
    "js_turtle": ("Черепахи", ("4h", "6h", "1d")),
    "ft_volatility_stop": ("Волатильность 3h", ("1h",)),  # its 3h resample is part of the rule
    "ft_adxsma": ("ADX + SMA 12/48", ("1h", "4h", "6h")),
    "js_macd_ema_stop": ("MACD + EMA100", ("1h", "4h")),
    "js_sma_cross_stop": ("SMA 50/200", ("3h", "4h")),
    "js_simple_bollinger_stop": ("Bollinger + Ichimoku", ("1h", "4h")),
    "js_ifr2_stop": ("RSI2 + Ichimoku", ("1h", "4h")),
    "js_rsi2_stop": ("RSI2 Коннорса", ("3h", "4h")),
}
BASE_GRID: dict[str, list[Any]] = {"stop_k": [0.75, 1.0, 1.5, 2.0], "target_r": [None, 3.0, 5.0],
                                   "trend": [False, True]}
RULE_TFS = ("30m", "1h", "4h")
RULES: dict[str, tuple[str, dict[str, list[Any]]]] = {  # families written as builder specs (`_spec`)
    "donchian": ("Пробой канала", {"n": [20, 55, 100], "stop": [2.0, 3.0, 4.0], "target_r": [None, 3.0, 6.0],
                                   "adx": [0, 20], "trend": [False, True]}),
    "supertrend": ("Supertrend", {"mult": [2.0, 3.0, 4.0], "stop": [2.0, 3.0, 4.0], "target_r": [None, 4.0],
                                  "trend": [False, True]}),
    "squeeze": ("Выход из Bollinger", {"width": [2.0, 2.5], "stop": [2.0, 3.0, 4.0], "target_r": [None, 3.0],
                                       "trend": [False, True]}),
    "pullback": ("Откат к EMA20", {"slow": [100, 200], "stop": [2.0, 3.0, 4.0], "target_r": [2.0, 4.0],
                                   "trend": [False, True]}),
    "rsi": ("Разворот RSI", {"level": [25, 30], "stop": [1.5, 2.5], "target_r": [1.5, 3.0], "trend": [False, True]}),
    "macd": ("MACD + EMA200", {"stop": [2.0, 3.0, 4.0], "target_r": [None, 3.0], "trend": [False, True]}),
    "cross": ("Пересечение EMA", {"slow": [50, 200], "stop": [2.0, 3.0, 4.0], "target_r": [None, 3.0],
                                  "trend": [False, True]}),
}


def _space(family: str) -> tuple[str, tuple[str, ...], dict[str, list[Any]]]:
    if family in BASES:
        title, tfs = BASES[family]
        return title, tfs, BASE_GRID
    if family in F.FAMILIES:
        title, grid = F.FAMILIES[family]
        return title, F.TFS, grid
    title, grid = RULES[family]
    return title, RULE_TFS, grid


def _variants(family: str, tf: str) -> list[Candidate]:
    grid = _space(family)[2]
    return [Candidate.of(family, tf, dict(zip(grid, v, strict=True))) for v in itertools.product(*grid.values())]


def cells() -> dict[str, list[Candidate]]:
    """Cell -> its variants. The order mixes families, so the first nights already see all of them; it is fixed, so
    the search goes on where it stopped."""
    out: dict[str, list[Candidate]] = {}
    for family in (*BASES, *RULES):
        for tf in _space(family)[1]:
            cs = _variants(family, tf)
            out[cs[0].cell] = cs
    keys = sorted(out)
    random.Random(7).shuffle(keys)
    for family, tf in itertools.product(F.FAMILIES, F.TFS):  # added 29.12.2026, after the first cells were tried
        cs = _variants(family, tf)
        out[cs[0].cell] = cs
        keys.append(cs[0].cell)
    return {k: out[k] for k in keys}


def neighbours(c: Candidate) -> list[Candidate]:
    """The variants one step away in one setting, on the same timeframe."""
    _, _, grid = _space(c.family)
    p = c.p
    out = []
    for k, values in grid.items():
        i = values.index(p[k])
        out += [Candidate.of(c.family, c.timeframe, p | {k: values[j]}) for j in (i - 1, i + 1) if 0 <= j < len(values)]
    return out


def title(c: Candidate) -> str:
    name = _space(c.family)[0]
    p = c.p
    bits = [c.timeframe]
    if c.family == "donchian":
        bits.append(f"канал {p['n']}")
    if c.family == "supertrend":
        bits.append(f"множитель {p['mult']:g}")
    if c.family == "squeeze":
        bits.append(f"полоса {p['width']:g}")
    if c.family == "cross":
        bits.append(f"EMA20/EMA{p['slow']}")
    if c.family == "pullback":
        bits.append(f"EMA{p['slow']}")
    if c.family == "rsi":
        bits.append(f"уровень {p['level']}")
    if c.family in F.FAMILIES:
        bits.append(f"фандинг {p['z']:g}σ" + (f" за {p['days']} дн." if "days" in p else f", канал {p['n']}"))
    if p.get("adx"):
        bits.append(f"ADX > {p['adx']}")
    bits.append(f"стоп ×{p['stop_k']:g}" if "stop_k" in p else f"стоп {p['stop']:g} ATR")
    if p["target_r"]:
        bits.append(f"цель {p['target_r']:g}R")
    if p["trend"]:
        bits.append("по дневному тренду")
    return f"{name}, {', '.join(bits)}"


# ---- a candidate as a lab strategy --------------------------------------------------------------------------


def _spec(c: Candidate) -> B.Spec:
    p = c.p
    o, k = B._o, B._c
    exit_long: list[Any] = []
    if c.family == "donchian":
        cond = [k(o("close"), "cross_up", o("donchian_high", p["n"]))]
        if p["adx"]:
            cond.append(k(o("adx", 14), "gt", o("value", value=p["adx"])))
        exit_long = [[k(o("close"), "lt", o("donchian_low", 20))]]
    elif c.family == "supertrend":
        cond = [k(o("supertrend", 10, p["mult"]), "cross_up", o("value", value=0))]
        exit_long = [[k(o("supertrend", 10, p["mult"]), "lt", o("value", value=0))]]
    elif c.family == "squeeze":
        cond = [k(o("close"), "cross_up", o("bb_upper", 20, p["width"])), k(o("volume"), "gt", o("volume_sma", 20))]
        exit_long = [[k(o("close"), "cross_down", o("bb_mid", 20, p["width"]))]]
    elif c.family == "pullback":
        cond = [k(o("ema", 50), "gt", o("ema", p["slow"])), k(o("low"), "lt", o("ema", 20)),
                k(o("close"), "gt", o("ema", 20))]
    elif c.family == "cross":
        cond = [k(o("ema", 20), "cross_up", o("ema", p["slow"]))]
        exit_long = [[k(o("ema", 20), "lt", o("ema", p["slow"]))]]
    elif c.family == "rsi":
        cond = [k(o("rsi", 14), "cross_up", o("value", value=p["level"]))]
        exit_long = [[k(o("rsi", 14), "gt", o("value", value=70))]]
    elif c.family == "macd":
        cond = [k(o("macd_hist"), "cross_up", o("value", value=0)), k(o("close"), "gt", o("ema", 200))]
        exit_long = [[k(o("macd_hist"), "lt", o("value", value=0))]]
    else:
        raise KeyError(c.family)
    return B.Spec.model_validate({
        "name": title(c), "timeframe": c.timeframe, "sides": "both", "long": [cond], "trend_filter": p["trend"],
        "exit": {"stop_kind": "atr", "stop_value": p["stop"], "target_r": p["target_r"], "exit_long": exit_long}})


def _base_variant(c: Candidate) -> type[LabStrategy]:
    from swarm_core.lab.strategies import REGISTRY

    base, p = REGISTRY[c.family], c.p

    def plan(self: LabStrategy, data: Data) -> Plan:
        out = base.plan(self, data)
        df = self.frame(data)
        close = df["close"].to_numpy(float)
        if p["trend"]:
            up, down = daily_trend(data, df, self.timeframe)
            out.orders = [o for o in out.orders if (up[o.i] if o.side > 0 else down[o.i])]
        for o in out.orders:
            ref = o.price if o.price is not None else close[o.i]
            sl = o.sl
            if sl is None and base.exits.stoploss is not None:
                sl = ref * (1 - o.side * base.exits.stoploss)
            if sl is None:
                continue
            dist = abs(ref - sl) * p["stop_k"]
            o.sl = ref - o.side * dist
            if p["target_r"]:
                o.tp = ref + o.side * p["target_r"] * dist
        # a wide stop with a far target can put a short's target below zero: such an order cannot exist
        out.orders = [o for o in out.orders if o.sl is not None and o.sl > 0 and (o.tp is None or o.tp > 0)]
        return out

    return type(f"Search_{c.id}", (base,), {"plan": plan, "daily_trend": p["trend"], "live_limits": False})


def daily_trend(data: Data, df: pd.DataFrame, tf: str) -> tuple[np.ndarray, np.ndarray]:
    """Above / below the 100-day average at the last closed daily candle."""
    from swarm_core.lab import indicators as I

    d = data.get("1d").copy()
    d["sma"] = talib.SMA(d["close"].to_numpy(float), B.TREND_SMA_DAYS)
    al = I.align_htf(df, tf, d, "1d", ["close", "sma"])
    return (al["close"] > al["sma"]).to_numpy(), (al["close"] < al["sma"]).to_numpy()


def compile_candidate(c: Candidate) -> type[LabStrategy]:
    if c.family in BASES:
        cls = _base_variant(c)
        cls.variant_of = c.family
    elif c.family in F.FAMILIES:
        cls = F.variant(c.id, c.family, c.timeframe, c.p, daily_trend)
        cls.variant_of = None
    else:
        cls = B.compile_spec(c.id, _spec(c))
        cls.variant_of = None
    cls.code, cls.name, cls.timeframe = c.code, title(c), c.timeframe
    cls.source = "ночной автопоиск"
    return cls


# ---- judging ------------------------------------------------------------------------------------------------


def coin_data(base: pd.DataFrame, tfs: tuple[str, ...] = TFS, funding: pd.Series | None = None) -> Data:
    """Candles of one coin on the search timeframes, without the 5m series they come from."""
    from swarm_core.lab.data import resample

    frames = {tf: resample(base, tf) for tf in tfs}
    out = Data(frames[tfs[0]], tfs[0], frames)
    out.funding = funding
    return out


def upto(d: Data, end: pd.Timestamp) -> Data:
    cut = {k: f.iloc[: int(f.index.searchsorted(end))] for k, f in d._f.items()}  # views, not copies
    out = Data(cut[d.base_tf], d.base_tf, cut)
    out.funding = d.funding[d.funding.index < end] if d.funding is not None else None
    return out


def trades_of(cls: type[LabStrategy], coins: dict[str, Data], costs: Costs | None = None) -> list[TradeRec]:
    s = cls()
    out: list[TradeRec] = []
    for sym, d in coins.items():
        df = s.frame(d)
        if len(df) < 60:  # listed later
            continue
        out += simulate(df, s.plan(d), s.exits, s.timeframe, sym, costs, start=R.START)
    return out


def train_stats(trades: list[TradeRec], n_symbols: int) -> dict[str, Any]:
    ins = [t for t in trades if t.entry_time < R.OOS_START]
    st = stats(size_trades(ins, "risk", R.EQUITY0, n_symbols=n_symbols), R.EQUITY0, R.START, R.OOS_START)
    return R._clean({k: st[k] for k in ("trades", "profit_factor", "net_pnl", "sharpe", "max_drawdown")})


def qualifies(st: dict[str, Any]) -> bool:
    return (st["trades"] >= TRAIN_TRADES and st["net_pnl"] > 0 and (st["profit_factor"] or 0) >= TRAIN_PF
            and (st["sharpe"] or 0) >= TRAIN_SHARPE and st["max_drawdown"] <= TRAIN_DD)


def neighbour_share(c: Candidate, cell: dict[str, dict[str, Any]]) -> float:
    ns = [cell[n.id] for n in neighbours(c) if n.id in cell]
    return sum(1 for s in ns if s["net_pnl"] > 0) / len(ns) if ns else 0.0


def pick(cs: list[Candidate], cell: dict[str, dict[str, Any]]) -> list[Candidate]:
    """Who sits the exam: only 2021-2023 results decide."""
    ok = [c for c in cs if qualifies(cell[c.id]) and neighbour_share(c, cell) >= MIN_NEIGHBOURS]
    out: dict[tuple[int, float], Candidate] = {}
    for c in sorted(ok, key=lambda c: -(cell[c.id]["sharpe"] or 0)):
        # a target that is never reached gives the same trades: a second exam would only raise the bar for the rest
        out.setdefault((cell[c.id]["trades"], round(cell[c.id]["net_pnl"], 2)), c)
    return list(out.values())[:EXAMS_PER_CELL]


def breadth(row: dict[str, Any]) -> dict[str, float]:
    pnl = [v["out_of_sample"]["net_pnl"] for v in row["per_symbol"].values() if v["out_of_sample"]["trades"]]
    won = [x for x in pnl if x > 0]
    return {"coins_positive": len(won) / len(pnl) if pnl else 0.0, "top_coin": max(won) / sum(won) if won else 1.0}


def judge(row: dict[str, Any], exams: int, lab_trials: int) -> dict[str, Any]:
    """Level and verdict of an exam row (runner.summarize) against the bar for `exams` variants tried so far."""
    val = row["validation"]
    d = row["search"]["daily"]
    daily = np.asarray(d["returns"], dtype=float)
    val["deflated"] = V.deflated_sharpe(daily, n_trials=max(1, exams + lab_trials))
    b = row["search"]["breadth"]
    why = [] if row["verdict_basic"] != "REJECT" else list(row["verdict_reasons_basic"])
    if b["coins_positive"] < MIN_COINS:
        why.append(f"в плюсе только {b['coins_positive']:.0%} монет")
    if b["top_coin"] > MAX_ONE_COIN:
        why.append(f"{b['top_coin']:.0%} прибыли дала одна монета")
    dsr = val["deflated"]["dsr"]
    luck = dsr is None or dsr < V.MIN_DSR
    # the other overfitting checks (walk-forward, costs x1.5) without the correction, which has its own level
    other, reasons = V.robust_verdict("PASS", val | {"deflated": {"dsr": 1.0}})
    if other != "PASS":
        why += reasons
    level = "failed" if why else "candidate" if luck else "passed"
    if luck:
        why.append(f"с поправкой на {exams + lab_trials} попыток не отличается от удачи "
                   f"(надёжность {dsr or 0:.0%}, нужно {V.MIN_DSR:.0%})")
    row["verdict"] = {"failed": "REJECT", "candidate": "WATCH", "passed": row["verdict_basic"]}[level]
    row["verdict_reasons"] = why or ["прошла все проверки, включая поправку на число попыток"]
    row["search"] |= {"level": level, "exams": exams, "lab_trials": lab_trials}
    return row


def exam(c: Candidate, coins: dict[str, Data], train: dict[str, Any], share: float,
         found_at: str | None = None) -> dict[str, Any]:
    """Full lab row of a variant: 2021-2023 next to 2024-now, coins, years, and the trades since it was found."""
    cls = compile_candidate(c)
    run = R.Run(cls(), trades_of(cls, coins), trades_of(cls, coins, Costs.zero()))
    row = R.summarize(run, list(coins))
    t0, returns = row.pop("_daily")
    days = pd.date_range(pd.Timestamp(t0), periods=len(returns), freq="D")
    oos = [round(float(x), 8) for x, d in zip(returns, days, strict=True) if d >= R.OOS_START]
    row["verdict_basic"], row["verdict_reasons_basic"] = row["verdict"], row["verdict_reasons"]
    row["native_timeframe"] = c.timeframe
    row["search"] = {**c.as_dict(), "id": c.id, "found_at": found_at, "train": train, "neighbours": share,
                     "breadth": breadth(row), "daily": {"start": R.OOS_START.isoformat(), "returns": oos},
                     "fresh": fresh(run.trades, found_at)}
    return R._clean(row)


def fresh(trades: list[TradeRec], found_at: str | None) -> dict[str, Any] | None:
    """Trades opened after the find: the only results nobody could have looked at while choosing."""
    if not found_at:
        return None
    t0 = pd.Timestamp(found_at)
    rs = [t.net_per_unit / t.risk_per_unit for t in trades if t.entry_time >= t0 and t.risk_per_unit]
    return {"since": found_at, "trades": len(rs), "net_r": float(sum(rs)), "wins": sum(1 for r in rs if r > 0)}


def twin(row: dict[str, Any], others: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The tested strategy whose weekly results move most like this one's."""
    def weekly(r: dict[str, Any]) -> pd.Series:
        s = pd.Series({pd.Timestamp(d): v for d, v in r.get("equity") or []}, dtype=float).pct_change()
        return s[s.index >= R.OOS_START.tz_localize(None)]

    a, best = weekly(row), None
    for o in others:
        if o["code"] == row["code"]:
            continue
        b = weekly(o)
        both = pd.concat([a, b], axis=1, join="inner").dropna()
        if len(both) < 26 or both.iloc[:, 0].std() == 0 or both.iloc[:, 1].std() == 0:
            continue
        corr = float(both.corr().iloc[0, 1])
        if best is None or corr > best["corr"]:
            best = {"code": o["code"], "name": o["name"], "corr": round(corr, 3)}
    return best


# ---- storage and the registry -------------------------------------------------------------------------------


def register(rec: dict[str, Any]) -> None:
    from swarm_core.lab.strategies import REGISTRY

    c = Candidate.from_dict(rec["candidate"])
    if c.code not in REGISTRY:
        REGISTRY[c.code] = compile_candidate(c)


async def sync(s: Any) -> None:
    """Put the finds into this process's lab REGISTRY, as builder.sync does for the user's strategies."""
    for row in (await s.scalars(select(SystemState).where(SystemState.key.like(f"{KEY}%")))).all():
        try:
            register(row.value)
        except Exception:  # a broken record must not stop the live set of everything else
            continue


async def remember(s: Any, finds: list[dict[str, Any]]) -> None:
    """Store the definitions of new finds. They are never deleted: a find that lost its place may still trade."""
    from swarm_core.lab import live_set

    for f in finds:
        c = Candidate.from_dict(f)
        if await s.get(SystemState, KEY + c.id) is None:
            await live_set.set_state(s, KEY + c.id, {
                "candidate": c.as_dict(), "found_at": f.get("found_at") or datetime.now(UTC).isoformat()})
