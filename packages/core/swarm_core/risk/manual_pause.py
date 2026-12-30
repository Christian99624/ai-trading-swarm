"""Pause on one coin after the person closed a strategy's trade on it by hand.

For 4 hours the swarm doesn't open this coin again by itself on that account: any strategy, both sides. Stops, takes
and the strategies' own exits don't start it, and the person's own orders are not held back. Every account has its own
pause, but the prop and Hyperliquid only copy new demo trades, so a pause on demo also means nothing new to copy.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from swarm_core.bus.streams import Bus

PAUSE = timedelta(hours=4)
MAIN, HYRO, HYPERLIQUID = "main", "hyro", "hl"


def pause_key(account: str, symbol: str) -> str:
    return f"manual_pause:{account}:{symbol}"


def closed_by_hand(source: str) -> bool:
    """Order source of a close the person made: terminal buttons and tickets, or on the exchange itself."""
    return source.startswith(("manual", "system:exchange"))


async def start_pause(bus: Bus, account: str, symbol: str, now: datetime | None = None) -> datetime:
    until = (now or datetime.now(UTC)) + PAUSE
    await bus.set_json(pause_key(account, symbol), {"until": until.isoformat()}, ex=int(PAUSE.total_seconds()))
    return until


async def pause_reason(bus: Bus, account: str, symbol: str, now: datetime | None = None) -> str | None:
    """Why the swarm may not open this coin now, or None."""
    raw = await bus.get_json(pause_key(account, symbol))
    if raw is None:
        return None
    left = (datetime.fromisoformat(raw["until"]) - (now or datetime.now(UTC))).total_seconds()
    if left <= 0:
        return None
    m = max(1, round(left / 60))
    return f"монету закрыли вручную: пауза {PAUSE.seconds // 3600} ч, осталось {m // 60} ч {m % 60} мин"
