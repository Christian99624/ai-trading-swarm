"""Notifier: pushes to the person's phone (Web Push from the dashboard, no Telegram).

What it sends: entries, exits (stop, take, close), lab auto-pauses, trading halts, exchanges and services that stop
answering (and when they come back), API keys about to end, agent errors, the morning summary and the weekly report.
Every message also lands in the terminal's bell feed (Redis notify:history), so nothing is lost when the phone is not
subscribed. The last check of exchanges, services and keys is in Redis ``notify:health`` (the bell's «Связь» tab).

Run: python -m services.notifier.main
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

import httpx
import structlog
from sqlalchemy import func, select, text
from swarm_core import stall
from swarm_core.accounts.demo_key import expiry_date
from swarm_core.adapters.bybit.demo import BybitDemoClient
from swarm_core.analytics import weekly
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.models import DecisionStepRow, PositionRow
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.lab import run_state
from swarm_core.log import setup_logging
from swarm_core.notify import messages as M
from swarm_core.notify import push, store
from swarm_core.notify.health import ALERTS, KEY_DAYS, SNAPSHOT, Fault, Health, classify, key_step, key_view
from swarm_core.notify.summary import gather, position_context, trade_r
from swarm_core.risk.state import get_kill_switch

log = structlog.get_logger("notifier")

GROUP = "notifier"
POLL_S = 10
LOOKBACK = timedelta(minutes=15)  # positions opened/closed this recently are checked against what was sent
SEEN_TTL = 3 * 86400
HEALTH_S = 30
ERRORS_EVERY = timedelta(minutes=15)
ERRORS_QUIET = 3600  # one agent-error push per hour at most

# service -> (Redis stream it reads, consumer group, consumer, seconds without a read before it counts as down)
CONSUMERS = {
    "agents": (S.MD_CANDLES, "agents", "agents-1", 600),
    "risk": (S.ORDER_REQUESTS, "risk", "risk-1", 180),
    "execution": (S.ORDER_APPROVED, "execution", "exec-1", 180),
}
# seconds a problem must last before the push; services above already waited in their limit
GRACE = {"market-data": 120, "x:bybit": 90, "x:hl": 90, "a:demo": 180, "a:prop": 180, "a:hl": 180, "prop-hyro": 120,
         "hyperliquid-svc": 120, "gateway": 120, "terminal": 120, "accounts": 120, "lab": 900,
         "postgres": 60, "redis": 60}
WEB = {"gateway": "http://gateway:8000/api/v1/system/health", "terminal": "http://terminal:3000/",
       "accounts": "http://accounts:9000/auth/config"}
FOLLOWERS = {"prop": ("hyro:status", "prop-hyro"), "hl": ("hl:status", "hyperliquid-svc")}
EXCHANGES = {"bybit": ("Bybit", ("demo", "prop")), "hl": ("Hyperliquid", ("hl",))}
STATUS_STALE_S = 120  # a follower writes its status every few seconds, also when its exchange is down
DEMO_LAG_S = 45  # the main account is republished every 2 s; later than this we ask Bybit ourselves
EXEC_LAG_S = 180
KEYS_EVERY_S, KEYS_RETRY_S = 6 * 3600, 1800
KEY_NAME = {"demo": "Bybit, демо", "prop": "Bybit, проп", "hl": "Hyperliquid"}
KEY_HOW = {
    "demo": "Создайте новый ключ в Bybit в режиме Demo Trading и замените его на сервере",
    "prop": "Создайте новый ключ на проп-субсчёте Bybit и введите его через hyro-keys.sh",
    "hl": "Выпустите новый на app.hyperliquid.xyz/API и введите в настройках профиля",
}


class Notifier:
    def __init__(self) -> None:
        self.cfg = get_settings()
        self.bus = Bus(self.cfg.redis_url)
        self.Session = make_sessionmaker(make_engine(self.cfg.database_url))
        self.health = Health(GRACE)
        self.http = httpx.AsyncClient(timeout=5)
        self.demo_client: BybitDemoClient | None = None
        self.settings: tuple[dict[str, Any], list[dict[str, Any]], dict[str, str]] | None = None
        self.unsaved: list[dict[str, Any]] = []  # feed entries from while Redis was down
        self.open: dict[str, int] = {}  # account -> open positions when its exchange last answered
        self.before: dict[str, dict[str, int]] = {}  # exchange -> the same, at the start of its failure
        self.keys: dict[str, dict[str, Any]] = {}
        self.started = datetime.now(UTC)

    # ---- delivery -------------------------------------------------------------------

    async def load_settings(self) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, str]]:
        """Prefs, phones and the push key. The last ones read still serve when the database is what has failed."""
        async def read() -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, str]]:
            return (await store.prefs(self.Session), await store.subscriptions(self.Session),
                    await store.vapid(self.Session))
        try:
            self.settings = await asyncio.wait_for(read(), 10)
        except Exception as e:
            if self.settings is None:
                raise
            log.warning("settings_from_memory", error=f"{type(e).__name__}: {e}"[:200])
        return self.settings

    async def deliver(self, category: str, msg: dict[str, str], url: str = "/", tag: str | None = None) -> int:
        prefs, subs, keys = await self.load_settings()
        sent = 0
        if subs and (category == "test" or prefs.get(category, True)):
            payload = {"title": msg["title"], "body": msg.get("body", ""), "url": url,
                       "tag": tag or category, "category": category}
            sent, gone = await push.send(subs, payload, keys["private_pem"])
            if gone:
                try:
                    await store.save_subscriptions(self.Session, [s for s in await store.subscriptions(self.Session)
                                                                  if s["endpoint"] not in gone])
                    log.info("push_subscriptions_dropped", n=len(gone))
                except Exception as e:  # the push itself is out: drop them next time
                    log.warning("push_subscriptions_kept", error=str(e)[:200])
        self.unsaved.append({"ts": datetime.now(UTC).isoformat(), "category": category, **msg,
                             "url": url, "pushed": sent})
        await self.save_feed()
        log.info("notified", category=category, title=msg["title"], pushed=sent)
        return sent

    async def save_feed(self) -> None:
        try:
            while self.unsaved:
                await store.remember(self.bus, self.unsaved[0])
                self.unsaved.pop(0)
        except Exception as e:  # Redis is down: kept, saved by a later health pass
            log.warning("feed_not_saved", waiting=len(self.unsaved), error=str(e)[:200])

    async def account(self) -> UUID | None:
        raw = await self.bus.r.get(S.DEFAULT_ACCOUNT)
        return UUID(raw.decode()) if raw else None

    # ---- trades ---------------------------------------------------------------------

    async def poll_positions(self) -> None:
        while True:
            try:
                await self.check_positions()
            except Exception as e:
                log.error("poll_positions_failed", error=f"{type(e).__name__}: {e}")
            await asyncio.sleep(POLL_S)

    async def check_positions(self) -> None:
        acc = await self.account()
        if acc is None:
            return
        since = datetime.now(UTC) - LOOKBACK
        async with self.Session() as s:
            opened = (await s.scalars(select(PositionRow).where(
                PositionRow.account_id == acc, PositionRow.opened_at >= since)
                .order_by(PositionRow.opened_at))).all()
            closed = (await s.scalars(select(PositionRow).where(
                PositionRow.account_id == acc, PositionRow.closed_at >= since)
                .order_by(PositionRow.closed_at))).all()
            out: list[tuple[str, dict[str, str], str]] = []
            for p in opened:
                if await self.bus.r.set(f"notify:seen:open:{p.id}", "1", ex=SEEN_TTL, nx=True):
                    strat, stop, _ = await position_context(s, p)
                    out.append(("entries", M.entry(p.symbol, p.side, p.avg_entry, stop, p.take_profit,
                                                   p.qty, strat), f"open-{p.id}"))
            for p in closed:
                if await self.bus.r.set(f"notify:seen:close:{p.id}", "1", ex=SEEN_TTL, nx=True):
                    strat, stop, dr = await position_context(s, p)
                    net = p.realized_pnl - p.fees
                    out.append(("exits", M.exit_(p.symbol, p.side, net, p.close_reason, p.exit_price,
                                                 trade_r(net, p.avg_entry, p.qty, stop, dr), strat), f"close-{p.id}"))
        for cat, msg, tag in out:
            await self.deliver(cat, msg, "/", tag)

    # ---- bus events: auto-pauses, halts, stale feeds ----------------------------------

    async def events_loop(self) -> None:
        while True:
            try:
                await self.consume_events()
            except Exception as e:  # Redis went away: the notifier must live on to report it
                log.error("events_failed", error=f"{type(e).__name__}: {e}")
            await asyncio.sleep(5)

    async def consume_events(self) -> None:
        async for stream, msg_id, kind, data in self.bus.consume([S.AGENT_ACTIONS, S.RISK_EVENTS], GROUP, "notifier-1"):
            try:
                if stream == S.AGENT_ACTIONS and kind == "lab_monitor" and data.get("action") == "paused":
                    await self.deliver("pauses", M.pause(data), "/", f"pause-{data.get('code')}")
                elif stream == S.RISK_EVENTS and data.get("kind") == "kill_switch":
                    if data.get("on") and data.get("actor") != "user":
                        await self.deliver("failures", M.halted(data), "/", "halt")
                elif stream == S.RISK_EVENTS and data.get("kind") == "feed_stale":
                    await self.deliver("failures", {"title": "Нет рыночных данных при открытых позициях",
                                                    "body": str(data.get("reason", ""))}, "/", "feed")
            except Exception as e:
                log.error("event_failed", error=f"{type(e).__name__}: {e}")
            finally:
                await self.bus.ack(stream, GROUP, msg_id)

    # ---- health ---------------------------------------------------------------------

    async def consumer_idle(self, stream: str, group: str, consumer: str) -> float | None:
        try:
            for c in await self.bus.r.xinfo_consumers(stream, group):
                name = c.get("name")
                name = name.decode() if isinstance(name, bytes) else name
                if name == consumer:
                    return float(c.get("idle", 0)) / 1000
        except Exception:
            return None
        return None

    async def base_probe(self) -> dict[str, tuple[bool, str]]:
        """Redis and Postgres: when one is down nothing else can be judged."""
        async def db() -> None:
            async with self.Session() as s:
                await s.execute(text("SELECT 1"))

        out = {}
        for name, call in (("redis", self.bus.r.ping), ("postgres", db)):
            try:
                await asyncio.wait_for(call(), 8)
                out[name] = (True, "")
            except Exception as e:
                out[name] = (False, "нет ответа" if isinstance(e, TimeoutError) else "соединение не открывается")
        return out

    async def web_probe(self, name: str) -> tuple[bool, str]:
        try:
            code = (await self.http.get(WEB[name])).status_code
        except httpx.HTTPError:
            return False, "нет ответа"
        return code < 500, f"ошибка HTTP {code}"

    async def ask_demo(self) -> Fault | None:
        """Our own read-only question to Bybit about the demo account: is it the exchange or our service?"""
        try:
            self.demo_client = self.demo_client or BybitDemoClient(self.cfg.bybit_demo_api_key or "",
                                                                   self.cfg.bybit_demo_api_secret or "")
            await self.demo_client.wallet()
            return None
        except ValueError:
            return Fault("key", "ключ не задан")
        except Exception as e:
            return classify(str(e))

    async def probe(self) -> tuple[dict[str, tuple[bool, str]], dict[str, Fault | None]]:
        """Services -> (ok, detail) and accounts -> what keeps them from trading (None: all good). An account that
        is switched off, or whose service is silent, is not in the second answer: nothing is known about its link."""
        out: dict[str, tuple[bool, str]] = {}
        for svc, (stream, group, consumer, limit) in CONSUMERS.items():
            idle = await self.consumer_idle(stream, group, consumer)
            if idle is not None:
                out[svc] = (idle < limit, f"события не читаются {idle / 60:.0f} мин")
        venue = self.cfg.agent_venue if self.cfg.agent_venue in self.cfg.venues else self.cfg.venues[0]
        hb = await self.bus.r.get(S.heartbeat_key(venue))
        age = time.time() - float(hb) if hb else None
        out["market-data"] = (age is not None and age < 60,
                              f"нет данных с {venue.capitalize()}" + (f" {age:.0f} с" if age else ""))
        out["lab"] = (bool(await self.bus.r.exists(run_state.ALIVE)), "сервис не подаёт сигнал")
        web = await asyncio.gather(*(self.web_probe(n) for n in WEB))
        out |= dict(zip(WEB, web, strict=True))

        now = datetime.now(UTC)
        links: dict[str, Fault | None] = {}
        acc = await self.account()
        pf = await self.bus.get_json(S.portfolio_key(str(acc))) if acc else None
        if acc and pf and pf.get("ts"):
            lag = (now - datetime.fromisoformat(pf["ts"])).total_seconds()
            fault = None
            if self.cfg.execution_mode == "bybit_demo":
                fault = await self.ask_demo() if lag > DEMO_LAG_S else None
                links["demo"] = fault
            if fault:  # the service waits for Bybit: not its failure
                out["execution"] = (True, "")
            elif lag >= EXEC_LAG_S:
                out["execution"] = (False, f"портфель не обновлялся {lag / 60:.0f} мин")
            if lag <= DEMO_LAG_S:
                async with self.Session() as s:
                    self.open["demo"] = await s.scalar(select(func.count()).select_from(PositionRow).where(
                        PositionRow.account_id == acc, PositionRow.closed_at.is_(None))) or 0
        for name, (key, svc) in FOLLOWERS.items():
            st = await self.bus.get_json(key)
            if not st or not st.get("enabled"):
                continue
            quiet = (now - datetime.fromisoformat(st["updated"])).total_seconds()
            out[svc] = (quiet < STATUS_STALE_S, f"молчит {quiet / 60:.0f} мин")
            if quiet >= STATUS_STALE_S:
                continue
            links[name] = None if st.get("ok") else classify(st.get("error"))
            if st.get("ok"):
                self.open[name] = len(st.get("positions") or [])
                if name == "hl":
                    self.set_hl_key(st, now)
        return out, links

    def set_hl_key(self, st: dict[str, Any], now: datetime) -> None:
        if not st.get("agent"):
            self.keys.pop("hl", None)
            return
        ms = st.get("agent_until")
        self.keys["hl"] = key_view("hl", KEY_NAME["hl"], datetime.fromtimestamp(ms / 1000, UTC) if ms else None, now)

    def hhmm(self, ts: float) -> str:
        zone = ZoneInfo((self.settings[0].get("tz") if self.settings else None) or "Europe/Amsterdam")
        return datetime.fromtimestamp(ts, zone).strftime("%H:%M")

    async def judge(self, services: dict[str, tuple[bool, str]], links: dict[str, Fault | None],
                    now: float) -> None:
        """Turn one probe into pushes: a problem once it has lasted, and once more when it is over."""
        for svc, (ok, detail) in services.items():
            change = self.health.update(svc, ok, now)
            if change == "down":
                await self.report(M.down(svc, detail), svc)
            elif change == "up":
                began, ended = self.health.clear(svc)
                await self.report(M.up(svc, (ended - began) / 60), svc)

        for ex, (name, accounts) in EXCHANGES.items():
            known = [a for a in accounts if a in links]
            if not known:
                continue
            lost = [a for a in known if (f := links[a]) and f.kind == "link"]
            key = f"x:{ex}"
            change = self.health.update(key, not lost, now)
            if change == "down":
                counts = {a: self.open[a] for a in lost if a in self.open}
                self.before[ex] = {a: self.open[a] for a in known if a in self.open}
                fault = links[lost[0]]
                await self.report(M.exchange_down(name, lost, fault.text if fault else "",
                                                  self.hhmm(self.health.alerted[key]), counts), key)
            elif change == "up":
                began, ended = self.health.clear(key)
                after = {a: self.open[a] for a in known if a in self.open}
                await self.report(M.exchange_up(name, self.hhmm(began), self.hhmm(ended), (ended - began) / 60,
                                                self.before.pop(ex, {}), after), key)

        for acc, fault in links.items():
            if fault and fault.kind == "link":
                continue  # says nothing about the key or the settings
            change = self.health.update(f"a:{acc}", fault is None, now)
            if change == "down" and fault:
                await self.report(M.account_problem(acc, fault.kind, fault.text), f"a:{acc}")
            elif change == "up":
                self.health.clear(f"a:{acc}")
                await self.report(M.account_ok(acc), f"a:{acc}")

    async def report(self, msg: dict[str, str], key: str) -> None:
        await self.deliver("failures", msg, "/?health=1", f"down-{key}")

    def snapshot(self, services: dict[str, tuple[bool, str]], links: dict[str, Fault | None]) -> dict[str, Any]:
        def row(key: str, name: str, detail: str) -> dict[str, Any]:
            """down: reported; warn: seen, but not for long enough yet; or over, but not for long enough yet."""
            began = self.health.alerted.get(key) or self.health.bad_since.get(key)
            state = "down" if key in self.health.alerted else "warn" if began else "ok"
            return {"id": key, "name": name, "state": state, "detail": detail if began else "",
                    "since": datetime.fromtimestamp(began, UTC).isoformat() if began else None}

        exchanges = []
        for ex, (_, accounts) in EXCHANGES.items():
            for a in accounts:
                if a in links:
                    f = links[a]
                    r = row(f"x:{ex}" if f and f.kind == "link" else f"a:{a}", KEY_NAME[a], f.text if f else "")
                    exchanges.append(r | {"id": a, "open": self.open.get(a)})
        return {"ts": datetime.now(UTC).isoformat(), "exchanges": exchanges,
                "services": [row(k, M.SERVICE_NAME.get(k, k), d) for k, (_, d) in services.items()],
                "keys": [self.keys[k] for k in KEY_NAME if k in self.keys]}

    async def check_health(self) -> None:
        now, known = time.time(), dict(self.health.alerted)
        base = await self.base_probe()
        links: dict[str, Fault | None] = {}
        services = base
        if all(ok for ok, _ in base.values()):
            await self.load_settings()  # fresh copy for the moment the database is gone
            await self.save_feed()
            more, links = await self.probe()
            services = more | base
        try:
            await self.judge(services, links, now)
        finally:
            if base["redis"][0]:
                if self.health.alerted != known:
                    await self.bus.set_json(ALERTS, self.health.alerted)
                await self.bus.set_json(SNAPSHOT, self.snapshot(services, links))

    async def health_loop(self) -> None:
        await asyncio.sleep(60)  # let the other services start after a server reboot
        try:
            self.health.restore(await self.bus.get_json(ALERTS) or {})
        except Exception as e:
            log.error("alerts_not_restored", error=str(e)[:200])
        last_err_check = datetime.now(UTC)
        while True:
            try:
                await self.check_health()
                if datetime.now(UTC) - last_err_check >= ERRORS_EVERY:
                    await self.check_agent_errors(last_err_check)
                    last_err_check = datetime.now(UTC)
            except Exception as e:
                log.error("health_failed", error=f"{type(e).__name__}: {e}")
            await asyncio.sleep(HEALTH_S)

    # ---- API keys ---------------------------------------------------------------------

    async def read_bybit_keys(self, now: datetime) -> bool:
        """When the demo and prop keys end (read-only call). False: Bybit did not say for one of them."""
        c, done = self.cfg, True
        pairs = {}
        if c.execution_mode == "bybit_demo" or c.bybit_demo_enabled:
            pairs["demo"] = (c.bybit_demo_api_key, c.bybit_demo_api_secret)
        if c.hyro_enabled:
            pairs["prop"] = (c.hyro_api_key, c.hyro_api_secret)
        for kid, (key, secret) in pairs.items():
            if not key or not secret:
                continue
            client = BybitDemoClient(key, secret)
            try:
                info = await client._call("GET", "/v5/user/query-api")
                bound = any(ip != "*" for ip in info.get("ips") or [])  # keys bound to an IP do not end
                until = None if bound else expiry_date(info.get("expiredAt"))
                self.keys[kid] = key_view(kid, KEY_NAME[kid], until, now)
            except Exception as e:
                done = False
                log.warning("key_check_failed", account=kid, error=str(e)[:200])
            finally:
                await client.close()
        return done

    async def remind_keys(self, now: datetime) -> None:
        prefs, _, _ = await self.load_settings()
        zone = ZoneInfo(prefs.get("tz") or "Europe/Amsterdam")
        awake = int(prefs.get("summary_hour", 8)) <= now.astimezone(zone).hour < 22
        for kid, k in self.keys.items():
            if not k["until"]:
                continue
            until = datetime.fromisoformat(k["until"])
            step = key_step(until, now)
            if step is None or (step > 0 and not awake):  # nobody needs "14 days left" at night
                continue
            seen = f"notify:key:{kid}:{until.date()}"
            last = await self.bus.r.get(seen)
            if last is not None and int(last) <= step:
                continue
            local = until.astimezone(zone)
            view = key_view(kid, k["name"], until, now)
            await self.deliver("keys", M.key_ends(k["name"], local.strftime("%d.%m.%Y"), view["days"], step == 0,
                                                  KEY_HOW[kid]), "/?health=1", f"key-{kid}")
            await self.bus.r.set(seen, step, ex=(max(KEY_DAYS) + 30) * 86400)

    async def keys_loop(self) -> None:
        due = 0.0
        await asyncio.sleep(5)
        while True:
            try:
                now = datetime.now(UTC)
                if time.monotonic() >= due:
                    due = time.monotonic() + KEYS_RETRY_S
                    if await self.read_bybit_keys(now):
                        due = time.monotonic() + KEYS_EVERY_S
                await self.remind_keys(now)
            except Exception as e:
                log.error("keys_failed", error=f"{type(e).__name__}: {e}")
            await asyncio.sleep(300)

    async def check_agent_errors(self, since: datetime) -> None:
        async with self.Session() as s:
            rows = (await s.execute(select(DecisionStepRow.agent_code, func.count(), func.max(DecisionStepRow.error))
                                    .where(DecisionStepRow.error.is_not(None), DecisionStepRow.created_at >= since)
                                    .group_by(DecisionStepRow.agent_code))).all()
        if not rows:
            return
        if not await self.bus.r.set("notify:agent_errors", "1", ex=ERRORS_QUIET, nx=True):
            return
        counts = {code: n for code, n, _ in rows}
        await self.deliver("failures", M.agent_errors(counts, str(rows[0][2])[:120]), "/", "agent-errors")

    # ---- morning summary ------------------------------------------------------------

    async def summary_loop(self) -> None:
        while True:
            try:
                prefs = await store.prefs(self.Session)
                local = datetime.now(ZoneInfo(prefs.get("tz") or "Europe/Amsterdam"))
                if local.hour == int(prefs.get("summary_hour", 8)):
                    if await self.bus.r.set(f"notify:summary:done:{local.date()}", "1", ex=3 * 86400, nx=True):
                        await self.send_summary(local)
            except Exception as e:
                log.error("summary_failed", error=f"{type(e).__name__}: {e}")
            await asyncio.sleep(30)

    async def build_summary(self, local: datetime) -> dict[str, Any]:
        until = datetime.now(UTC)
        since = until - timedelta(hours=24)
        alerts = [f"{h['title']}" for h in await store.history(self.bus, store.HISTORY_LEN)
                  if h.get("category") == "failures" and h.get("ts", "") >= since.isoformat()
                  and not h["title"].startswith("Восстановлено")]
        x = await gather(self.Session, await self.account(), since, until, alerts, await get_kill_switch(self.bus))
        out = M.compose_summary(x, local.strftime("%d.%m"))
        out["created_at"] = until.isoformat()
        async with self.Session() as s:
            await store.put_state(s, store.SUMMARY_KEY, out)
            await s.commit()
        return out

    async def send_summary(self, local: datetime) -> None:
        out = await self.build_summary(local)
        await self.deliver("summary", out["push"], "/?summary=1", "summary")

    # ---- weekly report --------------------------------------------------------------

    async def weekly_loop(self) -> None:
        while True:
            try:
                await self.check_weekly(datetime.now(UTC))
            except Exception as e:
                log.error("weekly_failed", error=f"{type(e).__name__}: {e}")
            await asyncio.sleep(30)

    async def check_weekly(self, now: datetime) -> None:
        """On Monday from the summary hour on (a notifier that was down in that hour still sends it), once a week."""
        prefs = await store.prefs(self.Session)
        zone = ZoneInfo(prefs.get("tz") or "Europe/Amsterdam")
        local = now.astimezone(zone)
        if local.weekday() != 0 or local.hour < int(prefs.get("summary_hour", 8)):
            return
        week = weekly.last_finished(now, zone)
        key = f"notify:weekly:done:{week}"
        acc = await self.account()
        if acc is None or await self.bus.r.exists(key):
            return
        out = await weekly.report(self.Session, acc, week, zone, now)
        if await self.bus.r.set(key, "1", ex=8 * 86400, nx=True):
            await self.deliver("weekly", M.weekly(out), f"/?week={week}", "weekly")

    # ---- requests from the gateway ----------------------------------------------------

    async def outbox_loop(self) -> None:
        while True:
            try:
                got = await self.bus.r.blpop([store.OUTBOX], timeout=3)  # redis-py read timeout is 5 s
                if not got:
                    continue
                req = json.loads(got[1])
                if req.get("kind") == "test":
                    await self.deliver("test", {
                        "title": "Тестовое уведомление",
                        "body": "Уведомления работают. Так будут приходить входы, стопы и сбои."})
                elif req.get("kind") == "summary":
                    prefs = await store.prefs(self.Session)
                    local = datetime.now(ZoneInfo(prefs.get("tz") or "Europe/Amsterdam"))
                    if req.get("push"):
                        await self.send_summary(local)
                    else:
                        await self.build_summary(local)
            except Exception as e:
                log.error("outbox_failed", error=f"{type(e).__name__}: {e}")
                await asyncio.sleep(2)

    async def run(self) -> None:
        await store.vapid(self.Session)
        log.info("notifier_started", subscriptions=len(await store.subscriptions(self.Session)))
        await asyncio.gather(self.poll_positions(), self.events_loop(), self.health_loop(), self.keys_loop(),
                             self.summary_loop(), self.weekly_loop(), self.outbox_loop())


def main() -> None:
    setup_logging("notifier")
    stall.run(Notifier().run())


if __name__ == "__main__":
    main()
