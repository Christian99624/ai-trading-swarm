"""Kill switch state: Redis for speed (checked before every order), Postgres for durability."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.dialects.postgresql import insert

from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.db.models import AuditLogRow, RiskEventRow, SystemState

OFF = {"on": False, "reason": "", "ts": None, "actor": None}


async def get_kill_switch(bus: Bus) -> dict[str, Any]:
    # Fail closed: if Redis is unreachable this raises and callers must not trade.
    return await bus.get_json(S.KILL_SWITCH) or OFF


async def set_kill_switch(bus: Bus, Session, on: bool, reason: str, actor: str) -> dict[str, Any]:
    before = await get_kill_switch(bus)
    state = {"on": on, "reason": reason, "ts": datetime.now(UTC).isoformat(), "actor": actor}
    await bus.set_json(S.KILL_SWITCH, state)
    async with Session() as s:
        await s.execute(
            insert(SystemState).values(key="kill_switch", value=state)
            .on_conflict_do_update(index_elements=["key"], set_={"value": state, "updated_at": datetime.now(UTC)})
        )
        s.add(RiskEventRow(kind="kill_switch" if on else "resume", details=state))
        s.add(AuditLogRow(actor=actor, action="kill_switch_on" if on else "kill_switch_off",
                          target="system", before=before, after=state))
        await s.commit()
    await bus.publish(S.RISK_EVENTS, {"kind": "kill_switch", **state}, kind="risk")
    return state


async def restore_kill_switch(bus: Bus, Session) -> None:
    """On startup, Postgres is the source of truth (Redis may have been flushed)."""
    async with Session() as s:
        row = await s.get(SystemState, "kill_switch")
    if row is not None:
        await bus.set_json(S.KILL_SWITCH, row.value)
