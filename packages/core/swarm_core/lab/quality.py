"""How much of the account's risk a live lab strategy may use: 1 is the full risk per trade.

Rules, checked on Bybit 2021-2026 (docs/strategy-lab.md, «Доля риска»):

* **Trial.** A strategy added to trading starts at TRIAL_SHARE. After TRIAL_TRADES closed trades it gets its full share
  while its average R is above zero and at least PASS_PART of the lab test's. The full test average would be too strict:
  with a win rate near 25%, 30 trades say little, and almost half of the good strategies would stay at a quarter. The
  mark is checked again after every trade, so a strategy that falls below it goes back to a quarter.
* **Weak test.** When the test itself does not tell the strategy from zero (mean below MIN_T standard errors), it
  stays at UNPROVEN_SHARE, trial or not.
* A strategy that traded before trials existed has no trial. Cutting proven strategies after a poor stretch was
  rejected on history: it only followed the noise.
* The owner can give a strategy its full share (`risk_full` in its params).

The share only lowers the strategy's own `risk_mult`, never raises it. Test numbers come from the lab report; the lab
service, which has the reports, stores them in `system_state` for the agents.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from sqlalchemy import select

from swarm_core.config.settings import Settings
from swarm_core.db.models import DecisionRow, OrderRow, StrategyRow
from swarm_core.lab import live_set

TRIAL_TRADES = 30
TRIAL_SHARE = 0.25
PASS_PART = 0.5
UNPROVEN_SHARE = 0.25
MIN_T = 1.0
TESTS_KEY = "lab_tests"  # system_state: {code: {"timeframe", "n", "avg_r", "r_sd"}}


def report_of(code: str, timeframe: str, load: Any = live_set.load_results) -> dict[str, Any] | None:
    """Lab report of the run the strategy trades from: its own timeframe or a timeframe test."""
    from swarm_core.lab.strategies import REGISTRY

    tf = None if code in REGISTRY and REGISTRY[code].timeframe == timeframe else timeframe
    return next((r for r in (load(tf) or {}).get("strategies", []) if r.get("code") == code), None)


def test_stats(report: dict[str, Any] | None) -> dict[str, Any] | None:
    """Trades, average R and its spread over the whole test, both periods. `r_sd` is None for reports written before
    the lab stored it."""
    parts = [p for k in ("in_sample", "out_of_sample") if (p := (report or {}).get(k)) and p.get("avg_r") is not None]
    # a report without trade counts (hand-made or very old) counts every period once
    n = sum(p.get("trades") or 1 for p in parts)
    if not n:
        return None
    mean = sum((p.get("trades") or 1) * p["avg_r"] for p in parts) / n
    sd = None
    if all(p.get("r_sd") is not None for p in parts):
        sd = math.sqrt(max(sum((p.get("trades") or 1) * (p["r_sd"] ** 2 + p["avg_r"] ** 2) for p in parts) / n
                           - mean ** 2, 0.0))
    return {"n": n, "avg_r": mean, "r_sd": sd}


def weak(test: dict[str, Any] | None) -> bool:
    """The test does not tell the strategy from one that earns nothing. Unknown spread: not judged."""
    if not test or test.get("r_sd") is None:
        return False
    se = test["r_sd"] / math.sqrt(test["n"])
    return test["avg_r"] <= 0 if se == 0 else test["avg_r"] / se < MIN_T


def share(live_r: list[float], test: dict[str, Any] | None, *, base: float = 1.0, trial: bool = False,
          full: bool = False) -> dict[str, Any]:
    """{'share', 'base', 'status', 'reason', 'n', 'need', 'avg_r', 'pass_r', 'test_r'}.
    status: full, trial, failed, weak, owner."""
    n = len(live_r)
    mean = sum(live_r) / n if n else None
    pass_r = max(0.0, test["avg_r"] * PASS_PART) if test else 0.0
    out = {"base": base, "n": n, "need": TRIAL_TRADES, "avg_r": mean, "pass_r": pass_r,
           "test_r": test["avg_r"] if test else None}

    def res(status: str, value: float, reason: str) -> dict[str, Any]:
        return out | {"share": min(base, value), "status": status, "reason": reason}

    if full:
        return res("owner", base, "полный риск включён вручную")
    if weak(test):
        return res("weak", UNPROVEN_SHARE, f"в тесте прибыль не отличается от нуля ({test['avg_r']:+.2f}R за сделку)")
    if trial and n < TRIAL_TRADES:
        return res("trial", TRIAL_SHARE, f"испытательный срок, сделок {n} из {TRIAL_TRADES}")
    if trial and not (mean > 0 and mean >= pass_r):
        return res("failed", TRIAL_SHARE, f"испытательный срок не пройден: {mean:+.2f}R за сделку на {n} сделках, "
                                          + (f"нужно от {pass_r:+.2f}R" if pass_r else "нужно больше нуля"))
    if trial:
        return res("full", base, f"испытательный срок пройден: {mean:+.2f}R за сделку на {n} сделках")
    return res("full", base, "обычная доля стратегии")


def since(params: dict[str, Any] | None) -> datetime | None:
    """Live trades count from here: added to trading, or turned back on after an automatic pause."""
    p = params or {}
    return max((datetime.fromisoformat(x) for x in (p.get("added_at"), p.get("paused_at")) if x), default=None)


async def live_results(s: Any, code: str, params: dict[str, Any] | None) -> list[float]:
    """R of the strategy's closed trades. Counted from the order that opened the trade: `decisions.r_multiple` divides
    by the size left at the close, so after a partial close it is too high (FIL 22.12: 2.68R instead of 1.01R)."""
    q = (select(DecisionRow.r_multiple, DecisionRow.realized_pnl, OrderRow.avg_price, OrderRow.stop_loss,
                OrderRow.filled_qty)
         .outerjoin(OrderRow, OrderRow.client_order_id == DecisionRow.client_order_id)
         .where(DecisionRow.strategy_code == live_set.PREFIX + code, DecisionRow.closed_at.is_not(None)))
    start = since(params)
    rows = (await s.execute(q if start is None else q.where(DecisionRow.ts >= start))).all()
    return [r for row in rows if (r := result_r(*row)) is not None]


def result_r(r_multiple: Any, pnl: Any, entry: Any, stop: Any, qty: Any) -> float | None:
    if None not in (pnl, entry, stop, qty) and entry != stop and qty:
        return float(pnl / (abs(entry - stop) * qty))
    return None if r_multiple is None else float(r_multiple)


async def store_tests(s: Any, cfg: Settings, load: Any = live_set.load_results) -> dict[str, Any]:
    """Called by the lab service: the test numbers of every strategy in trading, for services without the reports."""
    out = {}
    for code, e in (await live_set.entries(s, cfg)).items():
        t = test_stats(report_of(code, e["timeframe"], load))
        if t:
            out[code] = t | {"timeframe": e["timeframe"]}
    await live_set.set_state(s, TESTS_KEY, out)
    return out


async def shares(s: Any, cfg: Settings) -> dict[str, dict[str, Any]]:
    """Risk share of every lab strategy in trading, by its code without the prefix."""
    live = await live_set.entries(s, cfg)
    tests = await live_set.get_state(s, TESTS_KEY) or {}
    out = {}
    for code, e in live.items():
        p = (await s.get(StrategyRow, live_set.PREFIX + code)).params or {}
        test = tests.get(code)
        if test and test.get("timeframe") != e["timeframe"]:
            test = None  # added on another timeframe since the lab service looked
        live_r = await live_results(s, code, p)
        out[code] = share(live_r, test, base=float(e.get("risk_mult") or 1.0), trial=bool(p.get("trial")),
                          full=bool(p.get("risk_full")))
    return out
