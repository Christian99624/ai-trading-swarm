"""Where notifications keep their state: VAPID keys, phone subscriptions and settings in Postgres
(system_state), the recent feed and the gateway -> notifier queue in Redis."""

from __future__ import annotations

import base64
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.dialects.postgresql import insert

from swarm_core.db.models import SystemState

VAPID_KEY = "notify:vapid"
SUBS_KEY = "notify:subs"
PREFS_KEY = "notify:prefs"
SUMMARY_KEY = "notify:summary"

HISTORY = "notify:history"  # Redis list, newest first
HISTORY_LEN = 200
OUTBOX = "notify:outbox"  # Redis list: gateway asks the notifier for a test push or a summary now

# category -> what the person sees in settings
CATEGORIES = {
    "entries": "Входы в сделки",
    "exits": "Выходы: стоп, тейк, закрытие",
    "pauses": "Автопауза стратегии",
    "failures": "Сбои бирж и сервисов, остановки торговли",
    "keys": "Срок ключей бирж",
    "summary": "Утренняя сводка",
    "weekly": "Недельный отчёт, по понедельникам",
}
DEFAULT_PREFS: dict[str, Any] = {**{k: True for k in CATEGORIES}, "summary_hour": 8, "tz": "Europe/Amsterdam"}


async def get_state(s: Any, key: str) -> dict[str, Any] | None:
    row = await s.get(SystemState, key)
    return dict(row.value) if row is not None else None


async def put_state(s: Any, key: str, value: dict[str, Any]) -> None:
    await s.execute(insert(SystemState).values(key=key, value=value).on_conflict_do_update(
        index_elements=["key"], set_={"value": value, "updated_at": datetime.now(UTC)}))


def new_vapid() -> dict[str, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"private_pem": pem, "public_key": base64.urlsafe_b64encode(raw).decode().rstrip("=")}


async def vapid(Session: Any) -> dict[str, str]:
    """The server's push identity. Made once, on first use, and kept: a new one would orphan every phone."""
    async with Session() as s:
        got = await get_state(s, VAPID_KEY)
        if got:
            return got
        keys = new_vapid()
        await s.execute(insert(SystemState).values(key=VAPID_KEY, value=keys).on_conflict_do_nothing())
        await s.commit()
        return await get_state(s, VAPID_KEY) or keys


async def prefs(Session: Any) -> dict[str, Any]:
    async with Session() as s:
        return {**DEFAULT_PREFS, **(await get_state(s, PREFS_KEY) or {})}


async def subscriptions(Session: Any) -> list[dict[str, Any]]:
    async with Session() as s:
        return list((await get_state(s, SUBS_KEY) or {}).get("subs", []))


async def save_subscriptions(Session: Any, subs: list[dict[str, Any]]) -> None:
    async with Session() as s:
        await put_state(s, SUBS_KEY, {"subs": subs})
        await s.commit()


async def remember(bus: Any, item: dict[str, Any]) -> None:
    await bus.r.lpush(HISTORY, json.dumps(item, ensure_ascii=False))
    await bus.r.ltrim(HISTORY, 0, HISTORY_LEN - 1)


async def history(bus: Any, limit: int = 50) -> list[dict[str, Any]]:
    return [json.loads(x) for x in await bus.r.lrange(HISTORY, 0, limit - 1)]
