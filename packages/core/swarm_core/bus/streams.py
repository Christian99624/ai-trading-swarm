"""Event bus on Redis Streams, plus small helpers for latest-value keys."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from typing import Any

import orjson
import redis.asyncio as redis
import structlog
from pydantic import BaseModel
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError

log = structlog.get_logger("bus")

# redis-py's own 5 s is close to our 1-3 s blocking reads: a service that stood still for a few seconds took an answer
# that had long arrived for a timeout. A closed connection still fails at once.
SOCKET_TIMEOUT_S = 20
RETRY_MAX_S = 5
LINK_ERRORS = (RedisConnectionError, RedisTimeoutError)

# stream names
MD_CANDLES = "md.candles"
MD_TRADES = "md.trades"
MD_BOOK = "md.book"  # throttled for UI
MD_DERIVS = "md.derivatives"
MD_LIQ = "md.liquidations"
MD_FLOW = "md.flow"
ORDER_REQUESTS = "orders.requests"
ORDER_APPROVED = "orders.approved"
ORDER_EVENTS = "orders.events"
PORTFOLIO = "portfolio.updates"
RISK_EVENTS = "risk.events"
AGENT_ACTIONS = "agents.actions"
AGENT_COMMANDS = "agents.commands"  # confirm/reject proposals, settings changes

# keys
KILL_SWITCH = "risk:kill_switch"
TRADING_MODE = "system:mode"
DEFAULT_ACCOUNT = "system:default_account"
AGENTS_ENABLED = "agents:enabled"
AGENTS_APPROVAL = "agents:approval"
NEWS_LATEST = "news:latest"


def book_key(venue: str, symbol: str) -> str:
    return f"md:book:{venue}:{symbol}"


def mark_key(venue: str, symbol: str) -> str:
    return f"md:mark:{venue}:{symbol}"


# position id -> {"venue", "symbol", "side", "trigger", "stop"}: move the stop to `stop` once the mark reaches `trigger`
AUTO_BE = "positions:auto_breakeven"

# "<venue>:<symbol>" -> {"at": iso, "source": str, "fraction": str | None (whole position)}: the person closed or cut
# this main-account position by hand (terminal buttons, or on the exchange itself). Strategy exits, stops and takes
# don't write it. Followers (prop, Hyperliquid) then leave their copy alone instead of closing it too. Overwritten,
# never deleted by readers: each follower keeps its own "seen" time.
MANUAL_EXITS = "positions:manual_exit"
STOP_ALL = "stop_all:at"  # when «Стоп всё» was last pressed: the followers close every trade opened before that


def managed_key(venue: str, symbol: str) -> str:
    return f"agents:managed:{venue}:{symbol}"


def heartbeat_key(venue: str) -> str:
    return f"md:heartbeat:{venue}"


def portfolio_key(account_id: str) -> str:
    return f"portfolio:{account_id}"


def _default(o: Any) -> Any:
    if isinstance(o, Decimal):
        return str(o)
    raise TypeError(type(o))


def dumps(obj: BaseModel | dict[str, Any]) -> bytes:
    if isinstance(obj, BaseModel):
        obj = obj.model_dump(mode="json")
    return orjson.dumps(obj, default=_default)


def loads(raw: bytes | str) -> dict[str, Any]:
    return orjson.loads(raw)


class Bus:
    def __init__(self, url: str) -> None:
        self.r: redis.Redis = redis.from_url(url, socket_timeout=SOCKET_TIMEOUT_S)

    @staticmethod
    async def _until_done[T](what: str, call: Callable[[], Awaitable[T]]) -> T:
        """Repeat a call that is safe to repeat until Redis answers: a service must outlive a lost link."""
        delay = 0.5
        while True:
            try:
                return await call()
            except LINK_ERRORS as e:
                log.warning("redis_retry", what=what, error=str(e)[:200], retry_in_s=delay)
                await asyncio.sleep(delay)
                delay = min(delay * 2, RETRY_MAX_S)

    async def publish(self, stream: str, payload: BaseModel | dict[str, Any], kind: str = "",
                      maxlen: int = 50_000) -> str:
        fields = {"kind": kind, "data": dumps(payload)}
        return (await self.r.xadd(stream, fields, maxlen=maxlen, approximate=True)).decode()

    async def ensure_group(self, stream: str, group: str) -> None:
        try:
            await self.r.xgroup_create(stream, group, id="$", mkstream=True)
        except ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise

    async def consume(
        self, streams: list[str], group: str, consumer: str, block_ms: int = 1000
    ) -> AsyncIterator[tuple[str, str, str, dict[str, Any]]]:
        """Yield (stream, id, kind, data). Caller must ``ack`` after handling. A lost link to Redis is waited out."""
        for s in streams:
            await self._until_done("group", lambda s=s: self.ensure_group(s, group))
        start = "0"  # first re-deliver anything pending for this consumer (crash recovery), then new
        while True:
            try:
                resp = await self.r.xreadgroup(group, consumer, {s: start for s in streams},
                                               count=100, block=None if start == "0" else block_ms)
            except LINK_ERRORS as e:
                log.warning("redis_read_failed", group=group, error=str(e)[:200])
                await asyncio.sleep(1)
                start = "0"  # Redis may have handed us messages in the answer that was lost: they are pending now
                continue
            got = False
            for stream, entries in resp or []:
                for msg_id, fields in entries:
                    if not fields:
                        continue
                    got = True
                    yield (stream.decode(), msg_id.decode(), fields.get(b"kind", b"").decode(),
                           loads(fields[b"data"]))
            if start == "0" and not got:
                start = ">"

    async def ack(self, stream: str, group: str, msg_id: str) -> None:
        await self._until_done("ack", lambda: self.r.xack(stream, group, msg_id))

    async def tail(self, streams: list[str], block_ms: int = 1000
                   ) -> AsyncIterator[tuple[str, str, dict[str, Any]]]:
        """Fan-out reader (no group): only events newer than the call."""
        last = {s: "$" for s in streams}
        while True:
            try:
                resp = await self.r.xread(last, count=500, block=block_ms)
            except LINK_ERRORS as e:
                log.warning("redis_read_failed", streams=len(streams), error=str(e)[:200])
                await asyncio.sleep(1)
                continue
            for stream, entries in resp or []:
                name = stream.decode()
                for msg_id, fields in entries:
                    last[name] = msg_id.decode()
                    yield name, fields.get(b"kind", b"").decode(), loads(fields[b"data"])

    async def set_json(self, key: str, value: BaseModel | dict[str, Any], ex: int | None = None) -> None:
        await self.r.set(key, dumps(value), ex=ex)

    async def get_json(self, key: str) -> dict[str, Any] | None:
        raw = await self.r.get(key)
        return loads(raw) if raw else None

    async def close(self) -> None:
        await self.r.aclose()
