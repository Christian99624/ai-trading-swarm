"""The owner's notes and tags on trades. One system_state row per trade, so no table of their own is needed."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from swarm_core.db.models import SystemState

KEY = "trade_note:"
MAX_NOTE, MAX_TAGS, MAX_TAG = 2000, 10, 32
# offered before the owner has tags of their own
PRESETS = ("Хороший вход", "Поздний вход", "Ранний выход", "Стоп слишком близко", "Против тренда", "На новостях",
           "Ошибка")


def clean_tags(tags: list[str]) -> list[str]:
    """Trimmed, without repeats (letter case ignored), in the order they were added."""
    out: dict[str, str] = {}
    for t in tags:
        name = " ".join(t.split()).lstrip("#").strip()
        if len(name) > MAX_TAG:
            raise ValueError(f"тег длиннее {MAX_TAG} символов")
        if name:
            out.setdefault(name.casefold(), name)
    if len(out) > MAX_TAGS:
        raise ValueError(f"не больше {MAX_TAGS} тегов на сделку")
    return list(out.values())


async def all_notes(s: Any) -> dict[str, dict[str, Any]]:
    rows = (await s.scalars(select(SystemState).where(SystemState.key.startswith(KEY, autoescape=True)))).all()
    return {r.key.removeprefix(KEY): r.value for r in rows}


async def save(s: Any, position_id: UUID, note: str, tags: list[str]) -> dict[str, Any] | None:
    """Store the note; an empty one removes the row. The caller commits."""
    key, note = f"{KEY}{position_id}", note.strip()
    if not note and not tags:
        await s.execute(delete(SystemState).where(SystemState.key == key))
        return None
    now = datetime.now(UTC)
    value = {"note": note, "tags": tags, "updated_at": now.isoformat()}
    await s.execute(insert(SystemState).values(key=key, value=value)
                    .on_conflict_do_update(index_elements=["key"], set_={"value": value, "updated_at": now}))
    return value
