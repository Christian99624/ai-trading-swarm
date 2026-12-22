"""Account-level limit utilisation and breach detection. Pure functions over the portfolio snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from swarm_core.risk.engine import RiskLimits


@dataclass(frozen=True)
class Gauge:
    name: str
    value: Decimal  # current level in the limit's own units
    limit: Decimal
    breach_kills: bool  # crossing it engages the kill switch

    @property
    def utilisation(self) -> float:
        return float(self.value / self.limit) if self.limit else 0.0

    @property
    def breached(self) -> bool:
        return self.value >= self.limit


def _frac_down(start: str | None, now: Decimal) -> Decimal:
    s = Decimal(start) if start else Decimal(0)
    return max(Decimal(0), (s - now) / s) if s > 0 else Decimal(0)


def gauges(pf: dict[str, Any], lim: RiskLimits) -> list[Gauge]:
    eq = Decimal(pf["equity"])
    eq_pos = eq if eq > 0 else Decimal(1)
    return [
        Gauge("daily_loss", _frac_down(pf.get("day_start_equity"), eq), lim.daily_loss_limit, True),
        Gauge("weekly_loss", _frac_down(pf.get("week_start_equity"), eq), lim.weekly_loss_limit, True),
        Gauge("drawdown", _frac_down(pf.get("equity_peak"), eq), lim.max_drawdown, True),
        Gauge("gross_exposure", Decimal(pf.get("gross_exposure") or 0) / eq_pos, lim.max_exposure, False),
        Gauge("net_exposure", abs(Decimal(pf.get("net_exposure") or 0)) / eq_pos, lim.max_net_exposure, False),
        Gauge("open_positions", Decimal(pf.get("open_positions") or 0), Decimal(lim.max_open_positions), False),
        Gauge("consecutive_losses", Decimal(pf.get("consecutive_losses") or 0),
              Decimal(lim.max_consecutive_losses), False),
    ]


LABELS = {"daily_loss": "daily loss", "weekly_loss": "weekly loss", "drawdown": "drawdown"}


def kill_reason(pf: dict[str, Any], lim: RiskLimits) -> str | None:
    for g in gauges(pf, lim):
        if g.breach_kills and g.breached:
            return f"auto: {LABELS[g.name]} {g.value:.2%} reached limit {g.limit:.2%}"
    return None


def stale_venues(positions: dict[str, Any], heartbeat_age: dict[str, float | None], threshold_s: float) -> list[str]:
    """Venues that hold open positions but whose market data went quiet."""
    held = {k.split(":", 1)[0] for k, p in positions.items() if Decimal(p.get("qty", "0")) != 0}
    out = []
    for v in sorted(held):
        age = heartbeat_age.get(v)
        if age is None or age > threshold_s:
            out.append(v)
    return out
