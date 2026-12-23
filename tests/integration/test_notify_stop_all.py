"""«Стоп всё», phone notifications and the morning summary, on real Postgres + Redis (paper execution)."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from swarm_core.bus import streams as S
from swarm_core.db.models import PositionRow
from swarm_core.notify import push

from tests.integration.conftest import set_market

pytestmark = pytest.mark.integration

SUB = {"endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "BPk", "auth": "xyz"}, "device": "iPhone"}


async def order(client, **kw):
    body = {"venue": "binance", "symbol": "BTCUSDT", "side": "buy", "qty": "0.02", "stop_loss": "98010"} | kw
    r = await client.post("/api/v1/orders", json=body)
    assert r.status_code == 200, r.text
    return r.json()


async def test_stop_all_closes_positions_and_cancels_limits(stack):
    bus, client, exe = stack
    assert (await order(client))["status"] == "filled"
    lim = await order(client, type="limit", price="99800", qty="0.001", stop_loss="98800")
    assert lim["status"] in ("new", "accepted"), lim
    pre = (await client.get("/api/v1/system/stop-all")).json()
    assert (pre["positions"], pre["orders"], pre["hyperliquid"], pre["prop"]) == (1, 1, 0, 0)

    assert (await client.post("/api/v1/system/stop-all", json={"confirm": "no"})).status_code == 400
    r = (await client.post("/api/v1/system/stop-all", json={"confirm": "STOP"})).json()
    assert (r["positions_before"], r["orders_before"], r["positions_left"], r["orders_left"]) == (1, 1, 0, 0)
    assert r["kill_switch"]["on"] is True
    assert (r["hyperliquid_before"], r["hyperliquid_left"]) == (0, 0) and await bus.r.get(S.STOP_ALL)
    async with exe.Session() as s:
        p = await s.scalar(select(PositionRow))
    assert p.closed_at is not None and p.close_reason == "stop_all"
    blocked = await order(client, qty="0.01")
    assert blocked["status"] == "rejected"  # no new entries until resume


async def test_stop_all_waits_for_prop_and_hyperliquid(stack, monkeypatch):
    """Counts only the swarm's trades there and says when they are not closed yet."""
    bus, client, exe = stack
    st = {"ok": True, "positions": [{"symbol": "AVAXUSDT", "managed": True, "manual": True}, {"managed": False}]}
    await bus.set_json("hl:status", st)
    hyro = {"positions": [{"managed": True, "manual": False}, {"managed": False, "manual": True}, {"managed": False}]}
    await bus.set_json("hyro:status", hyro)
    pre = (await client.get("/api/v1/system/stop-all")).json()
    assert (pre["hyperliquid"], pre["prop"]) == (1, 2)
    sleeps = []

    async def sleep(s):  # the service answers on the third look
        sleeps.append(s)
        if len(sleeps) == 3:
            await bus.set_json("hl:status", st | {"positions": []})
        if len(sleeps) == 5:
            await bus.set_json("hyro:status", {"positions": []})

    from services.gateway import notify_api

    monkeypatch.setattr(notify_api, "asyncio", SimpleNamespace(sleep=sleep))
    r = (await client.post("/api/v1/system/stop-all", json={"confirm": "STOP"})).json()
    assert (r["hyperliquid_before"], r["hyperliquid_left"], len(sleeps)) == (1, 0, 5)
    assert (r["prop_before"], r["prop_left"]) == (2, 0)


async def test_stop_all_says_when_an_exchange_does_not_answer(stack):
    """A status without a link has no positions: they are unknown, not zero."""
    bus, client, exe = stack
    await bus.set_json("hyro:status", {"enabled": True, "ok": False, "error": "10016 Internal System Error"})
    await bus.set_json("hl:status", {"enabled": True, "ok": False, "error": "timeout"})
    await bus.r.hset("hl:open_trades", "ETHUSDT", "{}")
    pre = (await client.get("/api/v1/system/stop-all")).json()
    assert (pre["hyperliquid"], pre["offline"]) == (1, ["prop", "hyperliquid"])
    key = S.portfolio_key((await bus.r.get(S.DEFAULT_ACCOUNT)).decode())
    await bus.set_json(key, await bus.get_json(key) | {"ts": "2026-12-23T10:25:00+00:00"})
    assert (await client.get("/api/v1/system/stop-all")).json()["offline"] == ["demo", "prop", "hyperliquid"]


async def test_notifications_entry_exit_and_summary(stack, monkeypatch):
    bus, client, exe = stack
    sent = []

    async def fake_send(subs, payload, pem, ttl=0):
        sent.append((len(subs), payload))
        return len(subs), []

    monkeypatch.setattr(push, "send", fake_send)
    cfg = (await client.get("/api/v1/notify/config")).json()
    assert len(cfg["public_key"]) > 80 and cfg["prefs"]["entries"] is True
    assert (await client.post("/api/v1/notify/subscribe", json=SUB,
                              headers={"origin": "https://x.sslip.io"})).json()["devices"] == 1
    assert (await client.post("/api/v1/notify/subscribe", json=SUB)).json()["devices"] == 1  # same phone again
    bad = await client.post("/api/v1/notify/subscribe", json={**SUB, "endpoint": "http://evil"})
    assert bad.status_code == 400

    from services.notifier.main import Notifier

    n = Notifier()
    await n.check_positions()  # nothing yet
    assert sent == []
    assert (await order(client))["status"] == "filled"
    await n.check_positions()
    assert [p["title"] for _, p in sent] == ["Вход LONG BTC · manual"]
    await n.check_positions()  # sent once
    assert len(sent) == 1

    await client.put("/api/v1/notify/prefs", json={"exits": False})
    await set_market(bus)
    await client.post("/api/v1/positions/binance/BTCUSDT/close")
    await n.check_positions()
    assert len(sent) == 1  # exits switched off: only in the feed
    hist = (await client.get("/api/v1/notify/history")).json()
    assert hist[0]["title"].startswith("Закрыта") and hist[0]["pushed"] == 0
    assert hist[1]["title"].startswith("Вход") and hist[1]["pushed"] == 1

    out = await n.build_summary(datetime.now(ZoneInfo("Europe/Amsterdam")))
    assert out["trades"] == 1 and out["entries"] == 1
    assert (await client.get("/api/v1/notify/summary")).json()["label"] == out["label"]
    await n.send_summary(datetime.now(ZoneInfo("Europe/Amsterdam")))
    assert sent[-1][1]["title"].startswith("Сводка") and sent[-1][1]["url"] == "/?summary=1"

    assert (await client.post("/api/v1/notify/unsubscribe", json={"endpoint": SUB["endpoint"]})).json()["removed"] == 1
    assert (await client.post("/api/v1/notify/test")).status_code == 400
    await n.bus.close()
