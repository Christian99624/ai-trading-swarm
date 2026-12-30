"""Position sizing over a trade list and the statistics the lab reports.

Sizing (platform rules): a stop-based strategy risks `risk` (1%) of current equity to its stop; a strategy
without a stop gets an equal notional slice of equity per symbol (its original "whole balance" sizing, split
across the traded symbols). Notional per position is capped at `max_leverage` x equity.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from swarm_core.lab.engine import TradeRec


@dataclass(slots=True)  # a 3m test holds hundreds of thousands of these
class Sized:
    t: TradeRec
    qty: float
    pnl: float  # net of fees and slippage
    gross: float  # before fees (slippage is inside the fill prices)
    fees: float
    risk_usd: float
    r: float  # pnl in units of the risk budget (1% of equity at entry)
    equity_at_entry: float


MAX_OPEN = 5  # Risk Engine default `max_open_positions`


def size_trades(trades: list[TradeRec], sizing: str, equity0: float = 10_000.0, risk: float = 0.01,
                n_symbols: int = 3, max_leverage: float = 3.0, max_open: int | None = MAX_OPEN) -> list[Sized]:
    """Size trades on one account. `max_open` mirrors the Risk Engine's open-position limit: a signal that
    arrives while that many positions are open is skipped, as the platform would reject it."""
    out: list[Sized] = []
    if max_open:
        n_symbols = min(n_symbols, max_open)
    open_heap: list[tuple[pd.Timestamp, int, float]] = []  # (exit_time, seq, pnl) not yet realised
    eq = equity0
    for seq, t in enumerate(sorted(trades, key=lambda t: (t.entry_time, t.symbol))):
        while open_heap and open_heap[0][0] <= t.entry_time:
            eq += heapq.heappop(open_heap)[2]
        if eq <= equity0 * 1e-6:  # account blown
            break
        if max_open and len(open_heap) >= max_open:
            continue
        budget = risk * eq
        rpu = t.risk_per_unit
        if sizing == "risk" and rpu:
            qty = budget / rpu
        else:
            qty = eq / n_symbols / t.entry
        qty = min(qty, max_leverage * eq / t.entry)
        fees = qty * (t.fee_rate_in * t.entry + t.fee_rate_out * t.exit)
        gross = qty * t.gross_per_unit
        pnl = gross - fees
        out.append(Sized(t=t, qty=qty, pnl=pnl, gross=gross, fees=fees, risk_usd=qty * rpu if rpu else budget,
                         r=pnl / budget, equity_at_entry=eq))
        heapq.heappush(open_heap, (t.exit_time, seq, pnl))
    return out


def equity_curve(sized: list[Sized], equity0: float, start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    """Daily realised equity (closed trades), UTC days from start to end."""
    days = pd.date_range(start.normalize(), end.normalize(), freq="D", tz="UTC")
    if not sized:
        return pd.Series(equity0, index=days)
    pnl = pd.Series([s.pnl for s in sized], index=pd.DatetimeIndex([s.t.exit_time for s in sized]).normalize())
    daily = pnl.groupby(level=0).sum().reindex(days, fill_value=0.0)
    return equity0 + daily.cumsum()


def stats(sized: list[Sized], equity0: float, start: pd.Timestamp, end: pd.Timestamp) -> dict[str, Any]:
    n = len(sized)
    curve = equity_curve(sized, equity0, start, end)
    peak = curve.cummax()
    mdd = float(((peak - curve) / peak).max()) if len(curve) else 0.0
    rets = curve.pct_change().dropna()
    sd = float(rets.std())
    sharpe = float(rets.mean() / sd * math.sqrt(365)) if sd > 0 else None
    years = max((end - start).days / 365.25, 1e-9)
    end_eq = float(curve.iloc[-1])
    if n == 0:
        return {"trades": 0, "win_rate": None, "profit_factor": None, "net_pnl": 0.0, "return_pct": 0.0,
                "cagr": 0.0, "max_drawdown": mdd, "sharpe": None, "avg_rr": None, "avg_r": None, "r_sd": None,
                "planned_rr": None, "fees": 0.0, "gross_pnl": 0.0, "cost_share": None, "trades_per_month": 0.0,
                "exposure_days": 0.0, "avg_bars": None, "long_share": None}
    pnl = np.array([s.pnl for s in sized])
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    gp, gl = float(wins.sum()), float(-losses.sum())
    rs = np.array([s.r for s in sized])
    prr = [s.t.planned_rr for s in sized if s.t.planned_rr is not None]
    fees = float(sum(s.fees for s in sized))
    gross = float(sum(s.gross for s in sized))
    win_r, loss_r = rs[rs > 0], rs[rs < 0]
    return {
        "trades": n,
        "win_rate": float(len(wins) / n),
        "profit_factor": gp / gl if gl > 0 else (None if gp == 0 else float("inf")),
        "net_pnl": float(pnl.sum()),
        "return_pct": end_eq / equity0 - 1,
        "cagr": (end_eq / equity0) ** (1 / years) - 1 if end_eq > 0 else -1.0,
        "max_drawdown": mdd,
        "sharpe": sharpe,
        "avg_rr": float(win_r.mean() / -loss_r.mean()) if len(win_r) and len(loss_r) else None,  # payoff in R
        "avg_r": float(rs.mean()),
        "r_sd": float(rs.std()),
        "planned_rr": float(np.median(prr)) if prr else None,
        "fees": fees,
        "gross_pnl": gross,
        "cost_share": fees / abs(gross) if gross else None,
        "trades_per_month": n / (years * 12),
        "avg_bars": float(np.mean([s.t.bars for s in sized])),
        "long_share": float(np.mean([s.t.side > 0 for s in sized])),
        "exit_reasons": pd.Series([s.t.reason for s in sized]).value_counts().to_dict(),
    }


# Out-of-sample acceptance. Thresholds are fixed before looking at any result.
MIN_TRADES = 30
MIN_PF = 1.15
MIN_SHARPE = 0.5
MAX_DD = 0.20
POLICY_DD = 0.10  # the platform's hard drawdown limit


def verdict(ins: dict[str, Any], oos: dict[str, Any]) -> tuple[str, list[str]]:
    """PASS / WATCH / REJECT with the reasons, judged on out-of-sample first."""
    why: list[str] = []
    if oos["trades"] < MIN_TRADES:
        why.append(f"OOS: {oos['trades']} сделок, нужно ≥ {MIN_TRADES}")
    if oos["net_pnl"] <= 0:
        why.append("OOS: убыток после комиссий")
    pf = oos["profit_factor"]
    if pf is None or pf < MIN_PF:
        why.append(f"OOS: profit factor {pf:.2f} < {MIN_PF}" if pf is not None else "OOS: нет profit factor")
    sh = oos["sharpe"]
    if sh is None or sh < MIN_SHARPE:
        why.append(f"OOS: Sharpe {sh:.2f} < {MIN_SHARPE}" if sh is not None else "OOS: нет Sharpe")
    if oos["max_drawdown"] > MAX_DD:
        why.append(f"OOS: просадка {oos['max_drawdown']:.0%} > {MAX_DD:.0%}")
    if why:
        return "REJECT", why
    notes = []
    if ins["net_pnl"] <= 0 or (ins["profit_factor"] or 0) < 1.0:
        notes.append("In-sample убыточен: результат OOS может быть случайным")
    if oos["max_drawdown"] > POLICY_DD:
        notes.append(f"просадка {oos['max_drawdown']:.0%} выше лимита платформы {POLICY_DD:.0%}")
    return ("WATCH", notes) if notes else ("PASS", ["прошла все пороги OOS, in-sample тоже в плюсе"])
