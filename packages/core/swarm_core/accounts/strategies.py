"""The swarm's strategies as site users see them: plain names and results on the swarm's own account."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, select

from swarm_core.db.models import DecisionRow, StrategyRow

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
