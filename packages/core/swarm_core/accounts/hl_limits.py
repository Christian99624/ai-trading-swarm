"""Hyperliquid limits the owner sets in «Настройки профиля» (system_state ``hl:limits``), over the server's HL_* values.

The gateway checks and saves them, services/hyperliquid reads them every few seconds."""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from typing import Any

LIMITS = "hl:limits"
D = Decimal
#      field             lowest    highest   what the person sees in the error
RANGES: dict[str, tuple[Decimal, Decimal, str]] = {
    "risk_pct": (D("0.1"), D(10), "риск на сделку: от 0,1 до 10%"),
    "daily_loss_pct": (D(1), D(50), "дневной лимит: от 1 до 50%"),
    "max_loss_pct": (D(1), D(50), "общий лимит: от 1 до 50%"),
    "max_positions": (D(1), D(10), "число позиций: целое от 1 до 10"),
    "max_notional": (D("0.5"), D(5), "общий объём: от 0,5 до 5 балансов"),
}
MARGIN_USE = D("0.95")  # of the free margin; the rest is for fees and the entry's slippage


def parse_limits(raw: dict[str, Any]) -> dict[str, Decimal | int]:
    """All five values, checked. ValueError carries the text for the person."""
    out: dict[str, Decimal | int] = {}
    for k, (low, high, text) in RANGES.items():
        try:
            v = D(str(raw.get(k)).strip().replace(",", "."))
        except InvalidOperation:
            raise ValueError(text) from None
        if not v.is_finite() or not low <= v <= high or (k == "max_positions" and v != int(v)):
            raise ValueError(text)
        out[k] = int(v) if k == "max_positions" else v
    if out["daily_loss_pct"] > out["max_loss_pct"]:
        raise ValueError("дневной лимит не может быть больше общего")
    return out


def as_settings(limits: dict[str, Any], leverage: int) -> dict[str, Any]:
    """The HL_* settings they replace; leverage grows when the total size would not fit into the margin otherwise."""
    need = math.ceil(D(limits["max_notional"]) / MARGIN_USE)
    return {f"hl_{k}": v for k, v in limits.items()} | {"hl_leverage": max(leverage, need)}
