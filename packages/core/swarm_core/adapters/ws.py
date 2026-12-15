"""Reconnecting WebSocket helper with exponential backoff and jitter."""

from __future__ import annotations

import asyncio
import random
from collections.abc import AsyncIterator

import structlog
import websockets
from websockets.asyncio.client import ClientConnection

log = structlog.get_logger(__name__)


async def reconnecting(
    url: str, *, name: str, max_backoff: float = 30.0
) -> AsyncIterator[ClientConnection]:
    """Yield a fresh connection each time the previous one drops."""
    attempt = 0
    while True:
        try:
            async with websockets.connect(url, ping_interval=20, max_size=2**23) as ws:
                log.info(f"{name}.ws_connected", url=url[:80])
                attempt = 0
                yield ws
        except (OSError, websockets.WebSocketException) as e:
            log.warning(f"{name}.ws_error", error=str(e))
        attempt += 1
        delay = min(max_backoff, 2 ** min(attempt, 5)) * (0.5 + random.random() / 2)
        await asyncio.sleep(delay)
