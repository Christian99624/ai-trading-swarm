"""REST candle paging of the Bybit adapter."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
from swarm_core.adapters.bybit.client import BybitLinear


async def test_pages_do_not_lose_a_bar_when_start_is_off_the_grid():
    def handler(req: httpx.Request) -> httpx.Response:  # inclusive range, newest first, like Bybit
        p = req.url.params
        step = 3_600_000
        first = -(-int(p["start"]) // step) * step
        ts = list(range(first, int(p["end"]) + 1, step))[: int(p["limit"])]
        rows = [[str(t), "1", "2", "0.5", "1.5", "10", "15"] for t in reversed(ts)]
        return httpx.Response(200, json={"retCode": 0, "result": {"list": rows}})

    ad = BybitLinear()
    ad.http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="https://api.bybit.com")
    start = datetime(2026, 7, 20, 23, 0, 25, tzinfo=UTC)
    got = await ad.candles("BTCUSDT", "1h", start, start + timedelta(days=150))
    gaps = [b.ts for a, b in zip(got, got[1:], strict=False) if b.ts - a.ts != timedelta(hours=1)]
    assert gaps == [] and len(got) >= 150 * 24
    await ad.http.aclose()
