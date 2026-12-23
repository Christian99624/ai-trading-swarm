"""Pushes about failing exchanges, services and ending keys, on real Postgres + Redis (Bybit is a stub)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from redis.exceptions import ConnectionError as RedisDown
from swarm_core.adapters.bybit.demo import BybitDemoClient, BybitDemoError
from swarm_core.bus import streams as S
from swarm_core.notify import push

pytestmark = pytest.mark.integration
SUB = {"endpoint": "https://web.push.apple.com/abc", "keys": {"p256dh": "BPk", "auth": "xyz"}, "device": "iPhone"}


@pytest.fixture
async def watch(stack, monkeypatch):
    """A notifier with a clock of its own; ``at(seconds)`` runs one health pass at that moment."""
    bus, client, exe = stack
    sent: list[dict] = []

    async def fake_send(subs, payload, pem, ttl=0):
        sent.append(payload)
        return len(subs), []

    monkeypatch.setattr(push, "send", fake_send)
    await client.post("/api/v1/notify/subscribe", json=SUB)
    from services.notifier import main as nm

    n = nm.Notifier()
    n.cfg = n.cfg.model_copy(update={"execution_mode": "bybit_demo", "bybit_demo_api_key": "k",
                                     "bybit_demo_api_secret": "s", "hyro_enabled": True, "hyro_api_key": "p",
                                     "hyro_api_secret": "s"})

    async def web(name):
        return True, ""

    n.web_probe = web
    await bus.r.set("lab:run:alive", "1")
    start = datetime(2026, 12, 23, 10, 25, tzinfo=UTC).timestamp()
    clock = {"t": start}
    monkeypatch.setattr(nm.time, "time", lambda: clock["t"])

    async def at(seconds: float) -> list[str]:
        clock["t"] = start + seconds
        await bus.r.set(S.heartbeat_key("binance"), str(clock["t"]))
        before = len(sent)
        await n.check_health()
        return [p["title"] for p in sent[before:]]

    yield n, bus, client, exe, sent, at
    await n.http.aclose()
    await n.bus.close()


async def follower(bus, key, ok=True, error=None, n=0):
    await bus.set_json(key, {"enabled": True, "ok": ok, "error": error, "updated": datetime.now(UTC).isoformat(),
                             **({"positions": [{}] * n} if ok else {})})


async def test_bybit_outage_gives_one_push_and_one_recovery(watch, monkeypatch):
    """23.12.2026: api-demo answered 10016 for 13 minutes, the demo and the prop both went silent, on and off."""
    n, bus, client, exe, sent, at = watch
    down = {"on": False}

    async def wallet(self):
        if down["on"]:
            raise BybitDemoError("/v5/account/wallet-balance", 10016, "Internal System Error.")
        return {}

    monkeypatch.setattr(BybitDemoClient, "wallet", wallet)
    acc = (await bus.r.get(S.DEFAULT_ACCOUNT)).decode()
    pf = await bus.get_json(S.portfolio_key(acc))
    fresh = {"now": True}
    real = n.bus.get_json

    async def get_json(key):  # the paper service in the fixture keeps publishing: age its state by hand
        if key == S.portfolio_key(acc):
            ts = datetime.now(UTC) - (timedelta(0) if fresh["now"] else timedelta(minutes=5))
            return pf | {"ts": ts.isoformat()}
        return await real(key)

    n.bus.get_json = get_json
    await follower(bus, "hyro:status", n=4)
    await follower(bus, "hl:status", n=1)
    assert await at(-30) == []

    down["on"], fresh["now"] = True, False
    bad = "/v5/account/wallet-balance: 10016 Internal System Error."
    await follower(bus, "hyro:status", ok=False, error=bad)
    assert await at(0) == [] and await at(60) == []
    h = (await client.get("/api/v1/notify/health")).json()
    assert [(e["id"], e["state"]) for e in h["exchanges"]] == [("demo", "warn"), ("prop", "warn"), ("hl", "ok")]
    assert await at(90) == ["Bybit не отвечает: демо и проп"]  # not «Исполнение ордеров не отвечает»
    assert sent[-1]["body"].startswith("С 11:25 внутренняя ошибка биржи (код 10016). Открыто: демо 0, проп 4,")
    assert sent[-1]["url"] == "/?health=1" and sent[-1]["category"] == "failures"

    await follower(bus, "hyro:status", n=4)  # answers for a moment, then fails again: silence
    down["on"], fresh["now"] = False, True
    assert await at(300) == []
    down["on"], fresh["now"] = True, False
    assert await at(330) == []
    h = (await client.get("/api/v1/notify/health")).json()
    assert h["exchanges"][0]["state"] == "down" and h["stale"] is False
    assert next(s for s in h["services"] if s["id"] == "execution")["state"] == "ok"

    down["on"], fresh["now"] = False, True
    assert await at(780) == []
    assert await at(840) == ["Восстановлено: Bybit отвечает"]
    assert sent[-1]["body"] == "Перерыв 13 мин, с 11:25 до 11:38. Открыто: демо 0, проп 4."
    assert await at(870) == []
    assert await bus.get_json("notify:health:alerts") == {}


async def test_refused_key_is_not_an_outage(watch):
    n, bus, client, exe, sent, at = watch
    await follower(bus, "hyro:status", ok=False, error="/v5/account/wallet-balance: 33004 Your api key has expired.")
    assert await at(0) == [] and await at(180) == ["Bybit, проп: ключ не работает"]
    await follower(bus, "hyro:status")
    assert await at(210) == [] and await at(270) == ["Восстановлено: Bybit, проп"]


async def test_silent_service_and_restart(watch):
    """A follower that stopped writing is a service failure; a restarted notifier does not repeat the push."""
    n, bus, client, exe, sent, at = watch
    old = (datetime.now(UTC) - timedelta(minutes=4)).isoformat()
    await bus.set_json("hl:status", {"enabled": True, "ok": True, "updated": old, "positions": []})
    assert await at(0) == [] and await at(120) == ["Сбой: Сервис Hyperliquid не отвечает"]
    assert sent[-1]["body"].startswith("Молчит 4 мин. Сделки на Hyperliquid не копируются.")

    from swarm_core.notify.health import Health

    n.health = Health(n.health.grace)
    n.health.restore(await bus.get_json("notify:health:alerts"))
    assert await at(150) == []


async def test_push_still_goes_out_without_redis_and_database(watch, monkeypatch):
    n, bus, client, exe, sent, at = watch
    assert await at(0) == []
    real_ping, real_push, real_session = n.bus.r.ping, n.bus.r.lpush, n.Session

    async def dead(*a, **kw):
        raise RedisDown("refused")

    def no_db():
        raise OSError("refused")

    n.bus.r.ping = n.bus.r.lpush = dead
    n.Session = no_db
    assert await at(30) == []
    assert sorted(await at(90)) == ["Сбой: Redis не отвечает", "Сбой: База данных не отвечает"]
    n.bus.r.ping, n.bus.r.lpush, n.Session = real_ping, real_push, real_session
    assert await at(120) == []
    feed = [i["title"] for i in (await client.get("/api/v1/notify/history")).json()]
    assert "Сбой: Redis не отвечает" in feed  # saved once Redis is back
    assert sorted(await at(180)) == ["Восстановлено: Redis", "Восстановлено: База данных"]


async def test_key_reminders(watch, monkeypatch):
    n, bus, client, exe, sent, at = watch
    until = {"k": "2027-03-17T12:00:00Z", "p": "2027-03-01T00:00:00Z"}

    async def call(self, method, path, params=None):
        assert (method, path) == ("GET", "/v5/user/query-api")
        return {"expiredAt": until[self.key], "ips": ["1.2.3.4"] if self.key == "p" else ["*"]}

    monkeypatch.setattr(BybitDemoClient, "_call", call)

    async def on(day: str) -> list[str]:
        now, before = datetime.fromisoformat(day), len(sent)
        assert await n.read_bybit_keys(now)
        await n.remind_keys(now)
        return [p["title"] for p in sent[before:]]

    assert await on("2026-12-23T12:00:00+00:00") == []
    assert [(k["id"], k["days"]) for k in n.keys.values()] == [("demo", 84), ("prop", None)]  # bound to an IP: no end
    assert await on("2027-03-04T02:00:00+00:00") == []  # night
    assert await on("2027-03-04T09:00:00+00:00") == ["Ключ скоро истечёт: Bybit, демо, 13 дней"]
    assert await on("2027-03-05T09:00:00+00:00") == []  # once per step
    assert await on("2027-03-14T13:00:00+00:00") == ["Ключ скоро истечёт: Bybit, демо, 2 дня"]
    assert await on("2027-03-17T23:00:00+00:00") == ["Ключ истёк: Bybit, демо"]  # also at night
    until["k"] = "2027-06-17T12:00:00Z"  # replaced
    assert await on("2027-03-18T09:00:00+00:00") == []
    await client.put("/api/v1/notify/prefs", json={"keys": False})
    assert await on("2027-06-10T09:00:00+00:00") == []
