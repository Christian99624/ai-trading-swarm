"""«Анализ → Издержки»: what fees take from each account and each strategy, and what slippage would add.

The demo account stores the fee of every fill. The copies on the prop account and Hyperliquid keep only the result
after fees, and all their orders are market orders, so their fee is the exchange's taker rate on the turnover.
Bybit demo fills market orders at the last price, so slippage there is an estimate at the share the lab assumes.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from swarm_core.lab.engine import Costs

TAKER = {"prop": 0.00055, "hyperliquid": 0.00045}  # no VIP level; matches the fills of 17-30.12.2026
SLIPPAGE = Costs().slippage
HEAVY_R = 0.10  # fees above this share of the risk are worth a remark
ENOUGH = 5  # trades before a strategy gets a remark


@dataclass(frozen=True)
class CostTrade:
    strategy: str
    gross: float  # before fees
    fees: float
    turnover: float  # entries and exits, USD
    taken: float  # part of the turnover by market and stop orders: only it can slip
    risk: float | None = None  # USD lost at the first stop, before fees


def from_copy(account: str, t: dict[str, Any], strategy: str, stop: float | None) -> CostTrade | None:
    """A closed trade of the prop or Hyperliquid journal. None: the exchange reported no result for it."""
    if t.get("pnl") is None or not t.get("exit_price") or not t.get("entry"):
        return None
    qty, entry = float(t["qty"]), float(t["entry"])
    turnover = qty * (entry + float(t["exit_price"]))
    fees = turnover * TAKER[account]
    return CostTrade(strategy=strategy, gross=float(t["pnl"]) + fees, fees=fees, turnover=turnover, taken=turnover,
                     risk=abs(entry - stop) * qty if stop else None)


def total(trades: list[CostTrade]) -> dict[str, Any]:
    gross, fees = sum(t.gross for t in trades), sum(t.fees for t in trades)
    turnover = sum(t.turnover for t in trades)
    in_r = [t.fees / t.risk for t in trades if t.risk]
    return {"trades": len(trades), "gross": gross, "fees": fees, "net": gross - fees, "turnover": turnover,
            "slippage_est": sum(t.taken for t in trades) * SLIPPAGE,
            "fee_pct": fees / turnover * 100 if turnover else None,
            "fee_r": sum(in_r) / len(in_r) if in_r else None}


def report(trades: Iterable[CostTrade]) -> dict[str, Any]:
    trades = list(trades)
    by: dict[str, list[CostTrade]] = {}
    for t in trades:
        by.setdefault(t.strategy, []).append(t)
    rows = sorted(({"strategy": k, **total(v)} for k, v in by.items()), key=lambda r: r["fees"], reverse=True)
    for r in rows:
        eaten = r["gross"] > 0 and r["fees"] >= r["gross"] / 2
        r["heavy"] = r["trades"] >= ENOUGH and (eaten or (r["fee_r"] or 0) >= HEAVY_R)
    return {**total(trades), "strategies": rows}
