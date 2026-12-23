"""Live trading next to the lab test, and the account day by day. Pure functions over trades and lab results.

«Демо против теста»: for every strategy that trades, its live profit factor, win rate and average R next to the
out-of-sample numbers of the lab run it trades from. Agent setups (`breakout`) are tested in the lab as `ag_<code>`;
lab strategies trade as `lab:<code>` on the timeframe stored with them, which may be a timeframe test.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, timedelta, tzinfo
from decimal import Decimal
from typing import Any

from swarm_core.analytics.metrics import Trade, summarize
from swarm_core.lab import monitor, quality

LAB_PREFIX = "lab:"
OOS_KEYS = ("trades", "win_rate", "profit_factor", "avg_r", "net_pnl", "max_drawdown", "trades_per_month",
            "cost_share", "sharpe")


def lab_ref(strategy: str, timeframes: dict[str, str],
            native_tf: Callable[[str], str | None]) -> tuple[str, str | None]:
    """(lab code, timeframe test or None for the native run) that a live strategy was tested as."""
    if strategy.startswith(LAB_PREFIX):
        code = strategy.removeprefix(LAB_PREFIX)
        tf = timeframes.get(code)
        return code, (None if tf is None or tf == native_tf(code) else tf)
    return f"ag_{strategy}", None


def find_lab(code: str, doc: dict[str, Any] | None) -> dict[str, Any] | None:
    for r in (doc or {}).get("strategies", []):
        if r.get("code") == code:
            return r
    return None


def lab_side(r: dict[str, Any] | None, tf: str | None) -> dict[str, Any] | None:
    if r is None:
        return None
    o = r.get("out_of_sample") or {}
    return {"code": r["code"], "timeframe": tf or r.get("timeframe"), "verdict": r.get("verdict"),
            **{k: o.get(k) for k in OOS_KEYS}}


def gaps(live: dict[str, Any], lab: dict[str, Any] | None) -> dict[str, float | None]:
    """Live minus lab for the three numbers the screen compares."""
    def d(k: str) -> float | None:
        a, b = live.get(k), (lab or {}).get(k)
        if a is None or b is None:
            return None
        a, b = min(float(a), 99.0), min(float(b), 99.0)  # an all-wins PF is inf live, 999 in the lab file
        return a - b
    return {"profit_factor": d("profit_factor"), "win_rate": d("win_rate"), "avg_r": d("avg_r")}


def live_vs_lab(trades: Sequence[Trade], strategies: Iterable[str], timeframes: dict[str, str],
                native_tf: Callable[[str], str | None], load: Callable[[str | None], dict[str, Any] | None],
                status: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """One row per strategy: live summary, lab out-of-sample, the gaps and the auto-pause statistic.

    `strategies` adds the ones that trade live without a closed trade yet, so the screen shows them as waiting.
    """
    by: dict[str, list[Trade]] = defaultdict(list)
    for t in trades:
        if t.strategy:
            by[t.strategy].append(t)
    docs: dict[str | None, dict[str, Any] | None] = {}
    out = []
    for code in sorted(set(by) | set(strategies)):
        ts = by.get(code, [])
        live = summarize(ts)
        lab_code, tf = lab_ref(code, timeframes, native_tf)
        if tf not in docs:
            docs[tf] = load(tf)
        report = find_lab(lab_code, docs[tf])
        lab, test = lab_side(report, tf), quality.test_stats(report) or {}
        rs = [t.r for t in ts if t.r is not None]
        v = monitor.verdict(rs, test.get("avg_r"), test.get("r_sd"))  # as the auto-pause sees it
        out.append({"strategy": code, "name": code.removeprefix(LAB_PREFIX),
                    "kind": "lab" if code.startswith(LAB_PREFIX) else "agents",
                    "live": live, "lab": lab, "gap": gaps(live, lab),
                    "check": {"n": v["n"], "t": v["t"], "reason": v["reason"], "below_test": v["pause"]},
                    **((status or {}).get(code) or {"enabled": None, "note": None})})
    return sorted(out, key=lambda r: (-r["live"]["trades"], r["strategy"]))


def _day(ts: datetime, tz: tzinfo) -> date:
    return ts.astimezone(tz).date()


def daily(points: Sequence[tuple[datetime, Decimal]], start: Decimal | None, trades: Sequence[Trade],
          tz: tzinfo) -> dict[str, Any]:
    """Equity at each day's close, the day's change, drawdown from the running peak (at the close and the
    deepest inside the day), and realized net PnL per strategy by the day a trade closed.

    `points` are fine-grained equity snapshots in time order; `start` is the equity before the first one.
    """
    days: dict[date, dict[str, Any]] = {}
    peak = float(start) if start is not None else None
    prev_close = float(start) if start is not None else None
    for ts, eq in points:
        e = float(eq)
        peak = e if peak is None else max(peak, e)
        dd = (peak - e) / peak if peak else 0.0
        d = days.setdefault(_day(ts, tz), {"open": prev_close if prev_close is not None else e, "max_dd": 0.0})
        d["close"], d["dd"], d["peak"] = e, dd, peak
        d["max_dd"] = max(d["max_dd"], dd)
        prev_close = e
    per: dict[date, dict[str, list[Trade]]] = defaultdict(lambda: defaultdict(list))
    names: set[str] = set()
    for t in trades:
        key = t.strategy or ("manual" if t.source == "manual" else "—")
        per[_day(t.closed_at, tz)][key].append(t)
        names.add(key)
    all_days = sorted(set(days) | set(per))
    if all_days:  # days without a snapshot or a trade still get a row, so the chart has no gaps
        d0, d1 = all_days[0], all_days[-1]
        all_days = [d0 + timedelta(days=i) for i in range((d1 - d0).days + 1)]
    rows = []
    last: dict[str, Any] | None = None
    cum: dict[str, float] = defaultdict(float)
    for dt in all_days:
        d = days.get(dt)
        if d is None and last is not None:  # no snapshot that day: equity unchanged since the last one
            d = {"open": last["close"], "close": last["close"], "dd": last["dd"], "max_dd": last["dd"],
                 "peak": last["peak"]}
        by_s = {}
        for k, ts in per.get(dt, {}).items():
            pnl = float(sum((t.pnl for t in ts), Decimal(0)))
            cum[k] += pnl
            by_s[k] = {"pnl": pnl, "trades": len(ts), "wins": sum(1 for t in ts if t.pnl > 0),
                       "r": sum(t.r for t in ts if t.r is not None) if any(t.r is not None for t in ts) else None}
        rows.append({
            "date": dt.isoformat(),
            "equity": d["close"] if d else None,
            "change": d["close"] - d["open"] if d else None,
            "change_pct": (d["close"] - d["open"]) / d["open"] if d and d["open"] else None,
            "drawdown_pct": d["dd"] if d else None,
            "max_drawdown_pct": d["max_dd"] if d else None,
            "realized": sum(v["pnl"] for v in by_s.values()),
            "trades": sum(v["trades"] for v in by_s.values()),
            "by_strategy": by_s,
            "cumulative": dict(cum),
        })
        if d:
            last = d
    totals = defaultdict(float)
    for t in trades:
        totals[t.strategy or ("manual" if t.source == "manual" else "—")] += float(t.pnl)
    strategies = [{"strategy": k, "net_pnl": v,
                   "trades": sum(1 for t in trades if (t.strategy or ("manual" if t.source == "manual" else "—")) == k)}
                  for k, v in sorted(totals.items(), key=lambda kv: kv[1], reverse=True)]
    return {"days": rows, "strategies": strategies,
            "max_drawdown_pct": max((r["max_drawdown_pct"] or 0.0 for r in rows), default=0.0),
            "worst_day": min((r for r in rows if r["change"] is not None), key=lambda r: r["change"], default=None),
            "best_day": max((r for r in rows if r["change"] is not None), key=lambda r: r["change"], default=None)}
