"""Shared gateway singletons and helpers."""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID

from fastapi import HTTPException
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.session import make_engine, make_sessionmaker

cfg = get_settings()
bus = Bus(cfg.redis_url)
Session = make_sessionmaker(make_engine(cfg.database_url))
api = "/api/v1"


async def default_account() -> UUID:
    raw = await bus.r.get(S.DEFAULT_ACCOUNT)
    if not raw:
        raise HTTPException(503, "execution service has not published an account yet")
    return UUID(raw.decode())


def _d(v: Decimal | None) -> str | None:
    """Decimal -> plain string without trailing zeros or exponent."""
    if v is None:
        return None
    return format(v.normalize(), "f")
