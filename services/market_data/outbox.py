"""Everything the live feed sends to Redis, one round trip per FLUSH_S.

The consumer of the feed only fills the outbox and never waits for Redis. When it did (one reply per book, candle and
ticker), a slow Redis held up the whole queue: on 22.12.2026 up to 72,000 events waited and quotes stood still.
"""

from __future__ import annotations

import asyncio
from typing import Any

import structlog
from pydantic import BaseModel
from swarm_core.bus.streams import Bus, dumps

log = structlog.get_logger("market_data")
FLUSH_S = 0.1
CHUNK = 2000  # entries per round trip after a long stall

Payload = BaseModel | dict[str, Any]


class Outbox:
    def __init__(self, bus: Bus) -> None:
        self.bus = bus
        self._keys: dict[str, tuple[Payload | str, int]] = {}
        self._unset: set[str] = set()  # keys removed while a round trip was under way
        self._latest: dict[str, tuple[str, Payload, str, int]] = {}
        self._all: list[tuple[str, Payload, str, int]] = []

    def __len__(self) -> int:
        return len(self._keys) + len(self._latest) + len(self._all)

    def set(self, key: str, value: Payload | str, ex: int) -> None:
        self._keys[key] = (value, ex)

    def latest(self, slot: str, stream: str, payload: Payload, kind: str, maxlen: int) -> None:
        """Stream entry that replaces the one of the same slot if that is still waiting."""
        self._latest[slot] = (stream, payload, kind, maxlen)

    def drop(self, slot: str) -> None:
        self._latest.pop(slot, None)

    def append(self, stream: str, payload: Payload, kind: str, maxlen: int) -> None:
        """Stream entry that is always sent, in order."""
        self._all.append((stream, payload, kind, maxlen))

    def unset(self, key: str) -> None:
        self._keys.pop(key, None)
        self._unset.add(key)

    async def flush(self) -> None:
        """After a failed round trip its key values stay unless newer ones wait: setting them twice does no harm. Its
        stream entries are not repeated (Redis may have taken part of them); the ones not sent yet stay."""
        self._unset.clear()
        keys, self._keys = self._keys, {}
        entries, self._latest = list(self._latest.values()), {}
        entries += self._all
        self._all = []
        while keys or entries:
            pipe = self.bus.r.pipeline(transaction=False)
            for key, (value, ex) in keys.items():
                pipe.set(key, value if isinstance(value, str) else dumps(value), ex=ex)
            for stream, payload, kind, maxlen in entries[:CHUNK]:
                pipe.xadd(stream, {"kind": kind, "data": dumps(payload)}, maxlen=maxlen, approximate=True)
            entries = entries[CHUNK:]
            try:
                await pipe.execute()
                keys = {}
            except Exception:
                self._keys = {k: v for k, v in keys.items() if k not in self._unset} | self._keys
                self._all = entries + self._all
                raise

    async def run(self) -> None:
        while True:
            await asyncio.sleep(FLUSH_S)
            try:
                await self.flush()
            except Exception as e:
                log.error("outbox_flush_failed", error=str(e)[:200])
