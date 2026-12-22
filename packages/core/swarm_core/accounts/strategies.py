"""The swarm's strategies as site users see them: plain names and results on the swarm's own account."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, select

from swarm_core.db.models import DecisionRow, StrategyRow
from swarm_core.lab.results import results_path

DAYS = 30
NAMES = {
    "trend_pullback": "Откат по тренду", "range_reversion": "Отбой во флэте", "breakout": "Пробой уровня",
    "liquidation_fade": "Каскад ликвидаций", "funding_reversal": "Экстремальный фандинг",
    "session_breakout": "Открытие сессии", "vwap_reversion": "Возврат к VWAP",
}


def public_name(code: str, name: str) -> str:
    if code.startswith("lab:cb_"):  # made in the owner's builder: its name is the owner's private text
        return f"Авторская стратегия {code[-4:]}"
    return NAMES.get(code, name)


async def catalog(s: Any) -> dict[str, dict[str, Any]]:
    """Strategies that trade now: code -> name, and the last 30 days on the swarm's account (r = risked amounts)."""
    since = datetime.now(UTC) - timedelta(days=DAYS)
    done = {code: (n, wins, float(r)) for code, n, wins, r in await s.execute(
        select(DecisionRow.strategy_code, func.count(), func.sum(case((DecisionRow.r_multiple > 0, 1), else_=0)),
               func.sum(DecisionRow.r_multiple))
        .where(DecisionRow.r_multiple.is_not(None), DecisionRow.closed_at >= since)
        .group_by(DecisionRow.strategy_code))}
    out = {}
    for r in await s.scalars(select(StrategyRow).where(StrategyRow.is_enabled).order_by(StrategyRow.code)):
        if r.code.startswith("lab:") and not (r.params or {}).get("live"):
            continue  # tested in the lab, doesn't trade
        n, wins, total = done.get(r.code, (0, 0, 0.0))
        out[r.code] = {"code": r.code, "name": public_name(r.code, r.name), "trades": n, "wins": wins,
                       "r": round(total, 1)}
    return out


# ---- rating --------------------------------------------------------------------------------
# Everything is in percent of the account at RISK_PCT risked per trade, so 1 R = 1%. The swarm's own account risks
# different amounts on different strategies; this way they compare, and a user's own risk scales the numbers.

RISK_PCT = 1
MIN_TRADES = 10  # fewer closed trades on the demo account: shown, but without a place
MIN_HISTORY_TRADES = 30  # the lab's own minimum


def curve(rs: Iterable[float]) -> tuple[float, float]:
    """Sum of the results and the deepest fall from a peak on the way there, in trade order (both in R)."""
    total = peak = fall = 0.0
    for r in rs:
        total += r
        peak = max(peak, total)
        fall = max(fall, peak - total)
    return total, fall


_docs: dict[str | None, tuple[float, dict[str, Any]]] = {}  # parsed result files: timeframe -> (mtime, content)


def _lab(tf: str | None) -> dict[str, Any]:
    """The few fields the rating needs out of a lab result file (megabytes), re-read when the lab writes a new one."""
    try:
        p = results_path(tf)
        mtime = p.stat().st_mtime
        if tf not in _docs or _docs[tf][0] != mtime:
            doc = json.loads(p.read_text())
            _docs[tf] = (mtime, {"since": doc.get("oos_start"), "rows": {r["code"]: {
                "timeframe": r.get("timeframe"), "sides": r.get("sides"), "sizing": r.get("sizing"),
                **{k: (r.get("out_of_sample") or {}).get(k) for k in ("trades", "cagr", "max_drawdown")}}
                for r in doc["strategies"]}})
        return _docs[tf][1]
    except (OSError, ValueError, KeyError):  # no such test, or the file is being replaced right now
        return {"since": None, "rows": {}}


def history(code: str, timeframe: str | None) -> dict[str, Any]:
    """The lab test a strategy trades from, on data the strategy was not selected on (out of sample)."""
    lab_code = code.removeprefix("lab:") if code.startswith("lab:") else f"ag_{code}"
    doc = _lab(None)
    row = doc["rows"].get(lab_code)
    if timeframe and (row is None or row["timeframe"] != timeframe):  # trades on another timeframe than its own
        doc = _lab(timeframe)
        row = doc["rows"].get(lab_code)
    if row is None:
        return {"timeframe": timeframe, "sides": None, "history": None}
    # without a stop the lab sizes by the whole balance: not comparable with a fixed risk per trade
    known = row["sizing"] == "risk" and (row["trades"] or 0) >= MIN_HISTORY_TRADES
    return {"timeframe": row["timeframe"], "sides": row["sides"], "history": {
        "trades": row["trades"], "since": doc["since"], "year_pct": round(row["cagr"] * 100, 1),
        "drawdown_pct": round(row["max_drawdown"] * 100, 1)} if known else None}


async def rating(s: Any) -> list[dict[str, Any]]:
    """Every strategy that trades now with return and drawdown: last DAYS days on the swarm's demo account, and the
    lab's test on history."""
    since = datetime.now(UTC) - timedelta(days=DAYS)
    items = await catalog(s)
    rs: dict[str, list[float]] = defaultdict(list)
    for code, r in await s.execute(
            select(DecisionRow.strategy_code, DecisionRow.r_multiple)
            .where(DecisionRow.r_multiple.is_not(None), DecisionRow.closed_at >= since,
                   DecisionRow.strategy_code.in_(items)).order_by(DecisionRow.closed_at)):
        rs[code].append(float(r))
    tfs = {c: (p or {}).get("timeframe") for c, p in await s.execute(
        select(StrategyRow.code, StrategyRow.params).where(StrategyRow.code.in_(items)))}
    out = []
    for code, item in items.items():
        total, fall = curve(rs[code])
        out.append({"code": code, "name": item["name"], "demo": {
            "trades": len(rs[code]), "wins": sum(r > 0 for r in rs[code]),
            "return_pct": round(total * RISK_PCT, 1), "drawdown_pct": round(fall * RISK_PCT, 1)},
            **history(code, tfs.get(code) if code.startswith("lab:") else None)})
    return out
