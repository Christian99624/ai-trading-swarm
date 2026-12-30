"""Phone notifications (Web Push), the morning summary and the «Стоп всё» button."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from swarm_core.bus import streams as S
from swarm_core.db.models import OrderRow, PositionRow
from swarm_core.notify import store
from swarm_core.notify.health import SNAPSHOT
from swarm_core.risk.state import get_kill_switch, set_kill_switch

from services.gateway.deps import Session, api, bus, default_account

router = APIRouter(prefix=api)
DEMO_STALE_S = 60
HEALTH_STALE_S = 150  # the notifier checks every 30 s


# ---- notifications ---------------------------------------------------------------------


class SubscriptionIn(BaseModel):
    endpoint: str = Field(max_length=2048)
    keys: dict[str, str]
    device: str = Field("", max_length=200)


class PrefsIn(BaseModel):
    entries: bool | None = None
    exits: bool | None = None
    pauses: bool | None = None
    failures: bool | None = None
    keys: bool | None = None
    summary: bool | None = None
    weekly: bool | None = None
    summary_hour: int | None = Field(None, ge=0, le=23)
    tz: str | None = Field(None, max_length=64)


def _origin(request: Request) -> str:
    """The dashboard's public address as the browser sees it (behind Caddy: X-Forwarded-*)."""
    if request.headers.get("origin"):
        return request.headers["origin"]
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
    proto = request.headers.get("x-forwarded-proto", request.url.scheme)
    return f"{proto}://{host}"


@router.get("/notify/config")
async def notify_config() -> dict[str, Any]:
    keys = await store.vapid(Session)
    subs = await store.subscriptions(Session)
    return {"public_key": keys["public_key"], "prefs": await store.prefs(Session), "categories": store.CATEGORIES,
            "devices": [{"device": s.get("device", ""), "endpoint": s["endpoint"], "created_at": s.get("created_at")}
                        for s in subs]}


@router.post("/notify/subscribe")
async def subscribe(body: SubscriptionIn, request: Request) -> dict[str, Any]:
    if not body.endpoint.startswith("https://") or not {"p256dh", "auth"} <= body.keys.keys():
        raise HTTPException(400, "not a Web Push subscription")
    subs = [s for s in await store.subscriptions(Session) if s["endpoint"] != body.endpoint]
    subs.append({"endpoint": body.endpoint, "keys": {k: body.keys[k] for k in ("p256dh", "auth")},
                 "device": body.device, "origin": _origin(request), "created_at": datetime.now(UTC).isoformat()})
    await store.save_subscriptions(Session, subs[-20:])
    return {"ok": True, "devices": len(subs[-20:])}


class EndpointIn(BaseModel):
    endpoint: str


@router.post("/notify/unsubscribe")
async def unsubscribe(body: EndpointIn) -> dict[str, Any]:
    subs = await store.subscriptions(Session)
    left = [s for s in subs if s["endpoint"] != body.endpoint]
    await store.save_subscriptions(Session, left)
    return {"ok": True, "removed": len(subs) - len(left)}


@router.put("/notify/prefs")
async def put_prefs(body: PrefsIn) -> dict[str, Any]:
    if body.tz:
        from zoneinfo import ZoneInfo
        try:
            ZoneInfo(body.tz)
        except Exception as e:
            raise HTTPException(400, f"unknown time zone {body.tz}") from e
    new = {**await store.prefs(Session), **body.model_dump(exclude_none=True)}
    async with Session() as s:
        await store.put_state(s, store.PREFS_KEY, new)
        await s.commit()
    return new


@router.post("/notify/test")
async def test_push() -> dict[str, Any]:
    if not await store.subscriptions(Session):
        raise HTTPException(400, "на этом сервере ещё нет ни одного устройства с включёнными уведомлениями")
    await bus.r.rpush(store.OUTBOX, json.dumps({"kind": "test"}))
    return {"ok": True}


@router.get("/notify/history")
async def notify_history(limit: int = 50) -> list[dict[str, Any]]:
    return await store.history(bus, min(limit, store.HISTORY_LEN))


@router.get("/notify/health")
async def notify_health() -> dict[str, Any]:
    """Exchanges, services and API keys as the notifier last saw them; ``stale``: the notifier itself is silent."""
    got = await bus.get_json(SNAPSHOT)
    if not got:
        return {"ts": None, "stale": True, "exchanges": [], "services": [], "keys": []}
    return got | {"stale": datetime.now(UTC) - datetime.fromisoformat(got["ts"]) > timedelta(seconds=HEALTH_STALE_S)}


@router.get("/notify/summary")
async def latest_summary() -> dict[str, Any]:
    async with Session() as s:
        return await store.get_state(s, store.SUMMARY_KEY) or {}


@router.post("/notify/summary/run")
async def run_summary(push: bool = False) -> dict[str, Any]:
    """Build the summary for the last 24 h now (the notifier does it); push=true also sends it to the phone."""
    async with Session() as s:
        before = (await store.get_state(s, store.SUMMARY_KEY) or {}).get("created_at")
    await bus.r.rpush(store.OUTBOX, json.dumps({"kind": "summary", "push": push}))
    for _ in range(40):
        await asyncio.sleep(0.5)
        async with Session() as s:
            got = await store.get_state(s, store.SUMMARY_KEY) or {}
        if got.get("created_at") and got.get("created_at") != before:
            return got
    raise HTTPException(504, "сервис уведомлений не ответил (notifier запущен?)")


# ---- «Стоп всё» ------------------------------------------------------------------------


def _lost(st: dict[str, Any]) -> bool:
    return bool(st.get("enabled")) and not st.get("ok")


async def _offline() -> list[str]:
    """Accounts whose exchange does not answer: what is open there is unknown and cannot be closed now. The main one
    publishes its state every few seconds, only after Bybit has answered."""
    main = await bus.get_json(S.portfolio_key(str(await default_account()))) or {}
    old = "ts" in main and datetime.now(UTC) - datetime.fromisoformat(main["ts"]) > timedelta(seconds=DEMO_STALE_S)
    return ["demo"] * old + [name for name, key in (("prop", "hyro:status"), ("hyperliquid", "hl:status"))
            if _lost(await bus.get_json(key) or {})]


async def _open_counts() -> tuple[int, int]:
    acc = await default_account()
    async with Session() as s:
        pos = await s.scalar(select(func.count()).select_from(PositionRow).where(
            PositionRow.account_id == acc, PositionRow.closed_at.is_(None))) or 0
        orders = await s.scalar(select(func.count()).select_from(OrderRow).where(
            OrderRow.account_id == acc, OrderRow.status.in_(("new", "partially_filled")),
            OrderRow.type == "limit")) or 0
    return pos, orders


async def _hl_open() -> int:
    """Real trades of the swarm on Hyperliquid, as its service last saw them (positions opened there by hand: no).
    Without a link to the exchange its status has no positions: then the ones it opened and has not seen closed."""
    st = await bus.get_json("hl:status") or {}
    if _lost(st):
        return await bus.r.hlen("hl:open_trades")
    return sum(1 for p in st.get("positions") or [] if p.get("managed"))


async def _prop_open() -> int:
    """The same on the prop: copies and trades opened or changed by hand in the terminal."""
    st = await bus.get_json("hyro:status") or {}
    if st.get("dry_run"):
        return 0
    if _lost(st):
        return await bus.r.hlen("hyro:open_trades")
    return sum(1 for p in st.get("positions") or [] if p.get("managed") or p.get("manual"))


@router.get("/system/stop-all")
async def stop_all_preview() -> dict[str, Any]:
    pos, orders = await _open_counts()
    return {"positions": pos, "orders": orders, "hyperliquid": await _hl_open(),
            "prop": await _prop_open(), "offline": await _offline(), "kill_switch": await get_kill_switch(bus)}


class StopAllIn(BaseModel):
    confirm: str


@router.post("/system/stop-all")
async def stop_all(body: StopAllIn) -> dict[str, Any]:
    """One press: stop new trades (kill switch), cancel every resting limit, close every position at market.
    The prop and Hyperliquid close all of the swarm's trades, also those living apart from the main account.
    Trading stays stopped until «Возобновить»."""
    if body.confirm != "STOP":
        raise HTTPException(400, "нужно подтверждение")
    pos0, orders0 = await _open_counts()
    hl = hl0 = await _hl_open()
    prop = prop0 = await _prop_open()
    state = await set_kill_switch(bus, Session, True, "«Стоп всё» из терминала", actor="user")
    await bus.r.set(S.STOP_ALL, datetime.now(UTC).isoformat())
    await bus.publish("orders.control", {"reason": "stop_all"}, kind="cancel_all")
    await bus.publish("orders.control", {"reason": "stop_all"}, kind="flatten")
    pos, orders = pos0, orders0
    for _ in range(30):  # the execution service closes them one by one; Bybit answers in about a second each
        await asyncio.sleep(0.5)
        pos, orders = await _open_counts()
        hl, prop = await _hl_open(), await _prop_open()
        if pos == orders == hl == prop == 0:
            break
    return {"kill_switch": state, "positions_before": pos0, "orders_before": orders0,
            "positions_left": pos, "orders_left": orders, "prop_before": prop0, "prop_left": prop,
            "hyperliquid_before": hl0, "hyperliquid_left": hl,
            "offline": await _offline()}
