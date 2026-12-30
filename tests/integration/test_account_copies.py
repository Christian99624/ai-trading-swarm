"""«Счета»: a main trade next to its copy on the prop and the reason it is missing on Hyperliquid."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

from swarm_core.bus import streams as S
from swarm_core.db.models import PositionRow

from tests.integration.conftest import RUNNING


async def test_copies_show_the_copy_or_the_reason(stack):
    bus, client, _ = stack
    acc = uuid.UUID((await bus.r.get(S.DEFAULT_ACCOUNT)).decode())
    now, ids = datetime.now(UTC), [uuid.uuid4() for _ in range(3)]
    async with RUNNING["exe"].Session() as s:
        for i, (sym, closed) in enumerate((("SOLUSDT", None), ("AVAXUSDT", 2), ("ARBUSDT", 50))):
            s.add(PositionRow(id=ids[i], account_id=acc, venue="bybit", symbol=sym, side="sell", qty=D(1),
                              avg_entry=D(10), realized_pnl=D(5), fees=D(1),
                              opened_at=now - timedelta(hours=60 if i else 1),
                              closed_at=now - timedelta(hours=closed) if closed else None))
        await s.commit()
    get = lambda q="": client.get(f"/api/v1/accounts/copies{q}")  # noqa: E731
    first = (await get()).json()["trades"]
    assert [t["symbol"] for t in first] == ["SOLUSDT", "AVAXUSDT"]  # ARB closed over a day ago
    assert first[0]["hyro"] is None and first[1]["net_pnl"] == "4"

    await bus.set_json("hyro:status", {"enabled": True, "ok": True})
    await bus.set_json("hl:status", {"enabled": True, "ok": True})
    await bus.r.hset("hyro:open_trades", "SOLUSDT", S.dumps(
        {"symbol": "SOLUSDT", "position_id": str(ids[0]), "qty": "0.1", "opened_at": now.isoformat()}))
    await bus.r.lpush("hl:skips", S.dumps(
        {"main_id": str(ids[0]), "symbol": "SOLUSDT", "reason": "уже открыто 4 позиций", "ts": now.isoformat()}))
    t = (await get("?hours=72")).json()["trades"]
    assert len(t) == 3 and t[0]["hyro"]["state"] == "open"
    assert t[0]["hl"] == {"state": "skipped", "reason": "уже открыто 4 позиций"}
    assert t[1]["hl"]["state"] == "unknown"
