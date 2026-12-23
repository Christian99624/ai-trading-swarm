"""The share of the risk per trade a swarm decision was sized with, for the accounts that copy it at their own risk.

A decision carries one number: the strategy's share (lab/quality.py, or the fixed share of an agent setup) times the
size cuts of the filter agents, e.g. for coins that move together. The copying accounts multiply their own risk by it,
so a strategy on trial is small on every account.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from swarm_core.db.models import DecisionStepRow

ONE = Decimal(1)


def similarity_mult(rows: Iterable[tuple[float | None, float]]) -> float:
    """Size multiplier from the open positions on the same side: (1h correlation, risk of the position in units of the
    account's risk per trade). 1 / sqrt(1 + sum of correlation x risk): the total risk of a bunch of similar trades
    grows like that of independent ones."""
    return (1 + sum(max(c, 0.0) * max(r, 0.0) for c, r in rows if c is not None)) ** -0.5


def open_risk(entry: Any, stop: Any, qty: Any, budget: Decimal) -> float:
    """Loss at the stop in units of the risk per trade. A position without a stop or a budget counts as a full one."""
    if stop in (None, "", "None") or budget <= 0:
        return 1.0
    return float(abs(Decimal(str(entry)) - Decimal(str(stop))) * abs(Decimal(str(qty))) / budget)


async def decision_share(s: Any, decision_id: uuid.UUID | None) -> Decimal:
    """Share between 0 and 1; 1 when the trade has no decision or was decided before shares were stored."""
    if decision_id is None:
        return ONE
    output = await s.scalar(select(DecisionStepRow.output).where(
        DecisionStepRow.decision_id == decision_id, DecisionStepRow.agent_code == "risk_manager").limit(1))
    v = ((output or {}).get("data") or {}).get("risk_share")
    return ONE if v is None else min(max(Decimal(str(v)), Decimal(0)), ONE)
