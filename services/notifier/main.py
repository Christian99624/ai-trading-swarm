"""Notifier: pushes to the person's phone (Web Push from the dashboard, no Telegram).

What it sends: entries, exits (stop, take, close), lab auto-pauses, trading halts, services that stop
answering (and when they come back), agent errors, the morning summary and the weekly report. Every message also
lands in the terminal's bell feed (Redis notify:history), so nothing is lost when the phone is not subscribed.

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

import structlog
from sqlalchemy import func, select
from swarm_core.analytics import weekly
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.models import DecisionStepRow, PositionRow
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.log import setup_logging
from swarm_core.notify import messages as M
from swarm_core.notify import push, store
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
GRACE = {"agents": 0, "risk": 0, "execution": 0, "market-data": 120}  # extra seconds a problem must last


class Health:
    """Debounce: a service is reported down once, after its grace period, and up once when it is back."""

    def __init__(self) -> None:
        self.bad_since: dict[str, float] = {}
        self.alerted: set[str] = set()

    def update(self, service: str, ok: bool, now: float) -> str | None:
        """Returns "down", "up" or None."""
        if ok:
            self.bad_since.pop(service, None)
            if service in self.alerted:
                self.alerted.discard(service)
                return "up"
            return None
        first = self.bad_since.setdefault(service, now)
        if service not in self.alerted and now - first >= GRACE.get(service, 0):
            self.alerted.add(service)
            return "down"
        return None


class Notifier:
    def __init__(self) -> None:
        self.cfg = get_settings()
        self.bus = Bus(self.cfg.redis_url)
        self.Session = make_sessionmaker(make_engine(self.cfg.database_url))
        self.health = Health()
        self.down_at: dict[str, float] = {}
        self.started = datetime.now(UTC)

    # ---- delivery -------------------------------------------------------------------

    async def deliver(self, category: str, msg: dict[str, str], url: str = "/", tag: str | None = None) -> int:
        prefs = await store.prefs(self.Session)
        sent = 0
        if category == "test" or prefs.get(category, True):
            subs = await store.subscriptions(self.Session)
            if subs:
                keys = await store.vapid(self.Session)
                payload = {"title": msg["title"], "body": msg.get("body", ""), "url": url,
                           "tag": tag or category, "category": category}
                sent, gone = await push.send(subs, payload, keys["private_pem"])
                if gone:
                    await store.save_subscriptions(self.Session, [s for s in await store.subscriptions(self.Session)
                                                                  if s["endpoint"] not in gone])
                    log.info("push_subscriptions_dropped", n=len(gone))
        await store.remember(self.bus, {"ts": datetime.now(UTC).isoformat(), "category": category, **msg,
                                        "url": url, "pushed": sent})
        log.info("notified", category=category, title=msg["title"], pushed=sent)
        return sent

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

    async def probe(self) -> dict[str, tuple[bool, str]]:
        out: dict[str, tuple[bool, str]] = {}
        for svc, (stream, group, consumer, limit) in CONSUMERS.items():
            idle = await self.consumer_idle(stream, group, consumer)
            if idle is not None:
                out[svc] = (idle < limit, f"не читает события {idle / 60:.0f} мин")
        venue = self.cfg.agent_venue if self.cfg.agent_venue in self.cfg.venues else self.cfg.venues[0]
        hb = await self.bus.r.get(S.heartbeat_key(venue))
        age = time.time() - float(hb) if hb else None
        out["market-data"] = (age is not None and age < 60,
                              f"нет данных с {venue.capitalize()}" + (f" {age:.0f} с" if age else ""))
        acc = await self.account()
        if acc is not None:
            pf = await self.bus.get_json(S.portfolio_key(str(acc)))
            if pf and pf.get("ts"):
                lag = (datetime.now(UTC) - datetime.fromisoformat(pf["ts"])).total_seconds()
                ok_exec = out.get("execution", (True, ""))[0] and lag < 180
                out["execution"] = (ok_exec, out.get("execution", (True, ""))[1] if lag < 180
                                    else f"портфель не обновлялся {lag / 60:.0f} мин")
        return out

    async def health_loop(self) -> None:
        await asyncio.sleep(60)  # let the other services start after a server reboot
        last_err_check = datetime.now(UTC)
        while True:
            try:
                now = time.time()
                for svc, (ok, detail) in (await self.probe()).items():
                    change = self.health.update(svc, ok, now)
                    if change == "down":
                        self.down_at[svc] = now
                        await self.deliver("failures", M.down(svc, detail), "/", f"down-{svc}")
                    elif change == "up":
                        mins = (now - self.down_at.pop(svc, now)) / 60
                        await self.deliver("failures", M.up(svc, mins), "/", f"down-{svc}")
                if datetime.now(UTC) - last_err_check >= ERRORS_EVERY:
                    await self.check_agent_errors(last_err_check)
                    last_err_check = datetime.now(UTC)
            except Exception as e:
                log.error("health_failed", error=f"{type(e).__name__}: {e}")
            await asyncio.sleep(HEALTH_S)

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
        await asyncio.gather(self.poll_positions(), self.consume_events(), self.health_loop(),
                             self.summary_loop(), self.weekly_loop(), self.outbox_loop())


def main() -> None:
    setup_logging("notifier")
    asyncio.run(Notifier().run())


if __name__ == "__main__":
    main()
