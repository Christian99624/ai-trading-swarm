"""API Gateway: REST /api/v1 and WebSocket /ws for the trading terminal.

Run: uvicorn services.gateway.main:app --port 8000
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import structlog
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from swarm_core import stall
from swarm_core.accounts import keybox
from swarm_core.accounts.hl_limits import LIMITS as HL_LIMITS
from swarm_core.accounts.hl_limits import parse_limits
from swarm_core.adapters.hyperliquid.signing import address_of
from swarm_core.bus import streams as S
from swarm_core.db.models import (
    AuditLogRow,
    BalanceSnapshotRow,
    CandleRow,
    DecisionRow,
    DerivativesMetricRow,
    FillRow,
    FlowBarRow,
    InstrumentRow,
    LiquidationRow,
    OrderRow,
    PositionRow,
    RiskCheckRow,
    RiskEventRow,
    RiskLimitsRow,
)
from swarm_core.domain.models import TIMEFRAMES, OrderRequest, OrderType, Side, Venue
from swarm_core.lab import run_state as lab_run
from swarm_core.log import setup_logging
from swarm_core.notify.store import get_state, put_state
from swarm_core.prop.hyro import HYRO_CONFIG, Challenge, parse_challenge
from swarm_core.risk.engine import limits_from
from swarm_core.risk.monitor import gauges
from swarm_core.risk.state import get_kill_switch, set_kill_switch

from services.gateway import accounts_api, agents_api, analytics_api, builder_api, lab_api, notify_api, trades_api, whatif_api
from services.gateway.deps import Session, _d, api, bus, cfg, default_account

log = structlog.get_logger("gateway")


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging("gateway")
    async with stall.watched():
        yield
    await bus.close()


app = FastAPI(title="AI Trading Swarm Gateway", version="0.2.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=cfg.cors_origins, allow_methods=["*"], allow_headers=["*"])
app.include_router(accounts_api.router)
app.include_router(agents_api.router)
app.include_router(analytics_api.router)
app.include_router(whatif_api.router)
app.include_router(lab_api.router)
app.include_router(builder_api.router)
app.include_router(notify_api.router)
app.include_router(trades_api.router)


# ---- system --------------------------------------------------------------------------


@app.get(f"{api}/system/health")
async def health() -> dict[str, Any]:
    await bus.r.ping()
    return {"ok": True, "ts": datetime.now(UTC).isoformat()}


@app.get(f"{api}/prop/hyro")
async def prop_hyro_status() -> dict[str, Any]:
    """HyroTrader prop sub-account (services/prop_hyro): limits, floors, positions, recent actions."""
    st = await bus.get_json("hyro:status")
    return st or {"enabled": False, "ok": False, "error": "prop-hyro service is not running"}


@app.get(f"{api}/prop/hyro/trades")
async def prop_hyro_trades(limit: int = 200) -> dict[str, Any]:
    """Trades on the prop account (services/prop_hyro journal): open ones and the latest closed, newest first.

    Each carries the main position and decision it follows, so «Главная» can show its decision path."""
    opened = [S.loads(v) for v in (await bus.r.hgetall("hyro:open_trades")).values()]
    closed = [S.loads(v) for v in await bus.r.lrange("hyro:closed", 0, max(1, min(limit, 500)) - 1)]
    return {"open": sorted(opened, key=lambda t: t["opened_at"], reverse=True), "closed": closed}


@app.get(f"{api}/prop/simulator")
async def prop_simulator() -> dict[str, Any]:
    """Would the swarm pass the challenge on history (services/lab/prop_job.py): last report and run status."""
    path = Path(os.environ.get("LAB_RESULTS_DIR") or "data/lab/results") / "prop-challenge.json"
    st = await bus.get_json(lab_run.PROP_STATUS) or {"state": "never"}
    return {"run": st | {"available": bool(await bus.r.exists(lab_run.ALIVE)),
                         "requested": bool(await bus.r.exists(lab_run.PROP_REQUEST))},
            "report": json.loads(path.read_text()) if path.exists() else None}


@app.post(f"{api}/prop/simulator/run", status_code=202)
async def prop_simulator_run() -> dict[str, Any]:
    if not await bus.r.exists(lab_run.ALIVE):
        raise HTTPException(503, "сервис лаборатории не запущен")
    st = await bus.get_json(lab_run.PROP_STATUS) or {}
    # the lab does one job at a time: during the nightly run the request waits for its end
    if st.get("state") == "running" or not await bus.r.set(lab_run.PROP_REQUEST, "user", nx=True, ex=43_200):
        raise HTTPException(409, "расчёт уже идёт")
    return {"requested": True}


@app.post(f"{api}/prop/hyro/pause")
async def prop_hyro_pause(body: dict[str, Any]) -> dict[str, Any]:
    """Switch new trades on the HyroTrader account off / on. Open prop positions still follow the main ones."""
    paused = bool(body.get("paused"))
    await bus.r.set("hyro:paused", "1" if paused else "0")
    st = await bus.get_json("hyro:status") or {}
    return st | {"paused": paused}


@app.get(f"{api}/hyperliquid")
async def hyperliquid_status() -> dict[str, Any]:
    """Hyperliquid account (services/hyperliquid): equity, limits, positions, recent actions."""
    st = await bus.get_json("hl:status")
    return st or {"enabled": False, "ok": False, "error": "hyperliquid service is not running"}


@app.get(f"{api}/hyperliquid/trades")
async def hyperliquid_trades(limit: int = 200) -> dict[str, Any]:
    opened = [S.loads(v) for v in (await bus.r.hgetall("hl:open_trades")).values()]
    closed = [S.loads(v) for v in await bus.r.lrange("hl:closed", 0, max(1, min(limit, 500)) - 1)]
    return {"open": sorted(opened, key=lambda t: t["opened_at"], reverse=True), "closed": closed}


@app.put(f"{api}/hyperliquid/account")
async def hyperliquid_account_save(body: dict[str, Any]) -> dict[str, Any]:
    """Wallet address and API-wallet key from «Настройки профиля». The key is sealed at once: only
    services/hyperliquid can open it. It is never logged or returned."""
    address, key = str(body.get("address") or "").strip().lower(), str(body.get("key") or "").strip()
    if not re.fullmatch(r"0x[0-9a-f]{40}", address):
        raise HTTPException(422, "адрес кошелька: 0x и 40 символов")
    if len(key.split()) > 1:
        raise HTTPException(422, "это похоже на сид-фразу: она здесь не нужна, никому её не показывайте")
    if not re.fullmatch(r"(0x)?[0-9a-fA-F]{64}", key):
        raise HTTPException(422, "ключ API-кошелька: 64 символа 0-9 и a-f (можно с 0x)")
    try:
        agent = address_of(key)
    except Exception:
        raise HTTPException(422, "такого ключа не бывает: скопируйте его ещё раз") from None
    if agent == address:
        raise HTTPException(422, "адрес и ключ от одного кошелька. В поле адреса нужен основной кошелёк, где лежат "
                                 "USDC, а ключ от API-кошелька")
    st = await bus.get_json("hl:status") or {}
    if not st.get("seal_key"):
        raise HTTPException(503, "сервис Hyperliquid не запущен: ключ не сохранён")
    sealed = keybox.seal(st["seal_key"], "hyperliquid", {"key": key})
    async with Session() as s:
        await put_state(s, "hl:account", {"address": address, "agent": agent, "sealed": sealed})
        s.add(AuditLogRow(actor="user", action="hyperliquid_account_set", target=address, before={},
                          after={"agent": agent}))
        await s.commit()
    return {"address": address, "agent": agent}


@app.delete(f"{api}/hyperliquid/account")
async def hyperliquid_account_delete() -> dict[str, Any]:
    if await bus.r.hlen("hl:open_trades"):
        raise HTTPException(409, "на Hyperliquid есть открытые сделки роя: сначала закройте их")
    async with Session() as s:
        await put_state(s, "hl:account", {})
        s.add(AuditLogRow(actor="user", action="hyperliquid_account_removed", target="hyperliquid", before={},
                          after={}))
        await s.commit()
    return {"ok": True}


@app.post(f"{api}/hyperliquid/live")
async def hyperliquid_live(body: dict[str, Any]) -> dict[str, Any]:
    """Real orders on Hyperliquid on / off, by the person in «Настройки профиля». Bound to the connected wallet.
    Switching off stops new trades; open ones still follow the main account."""
    on = body.get("live")
    if not isinstance(on, bool):
        raise HTTPException(422, "live: true или false")
    st = await bus.get_json("hl:status") or {}
    if on and not (st.get("ok") and st.get("address") and st.get("agent")):
        raise HTTPException(409, st.get("error") or "сначала подключите кошелёк и ключ")
    async with Session() as s:
        await put_state(s, "hl:live", {"on": on, "address": st.get("address")})
        s.add(AuditLogRow(actor="user", action="hyperliquid_live", target=st.get("address") or "hyperliquid",
                          before={"live": bool(st.get("live"))}, after={"live": on}))
        await s.commit()
    return {"live": on}


@app.put(f"{api}/hyperliquid/limits")
async def hyperliquid_limits(body: dict[str, Any]) -> dict[str, Any]:
    """Risk per trade, loss limits, positions and total size of the Hyperliquid account, set by the owner in the
    profile. For new trades only; a total loss limit that is already reached is refused, as it would close them all."""
    try:
        new = {k: str(v) for k, v in parse_limits(body).items()}
    except ValueError as e:
        raise HTTPException(422, str(e)) from None
    st = await bus.get_json("hl:status") or {}
    before = {k: str(st.get(k)) for k in new}
    base, equity = Decimal(st.get("base") or 0), Decimal(st.get("equity") or 0)
    if not st.get("ok") or base <= 0:
        raise HTTPException(409, st.get("error") or "нет связи со счётом Hyperliquid, попробуйте позже")
    floor = base * (1 - Decimal(new["max_loss_pct"]) / 100)
    if equity <= floor and not st.get("halt"):
        raise HTTPException(409, f"на счёте {equity:.2f} USDC, это уже ниже нового общего лимита ({floor:.2f}): "
                                 "рой сразу закрыл бы все сделки")
    async with Session() as s:
        await put_state(s, HL_LIMITS, new)
        s.add(AuditLogRow(actor="user", action="hyperliquid_limits", target=st.get("address") or "hyperliquid",
                          before=before, after=new))
        await s.commit()
    return new


@app.post(f"{api}/hyperliquid/pause")
async def hyperliquid_pause(body: dict[str, Any]) -> dict[str, Any]:
    """Switch new trades on Hyperliquid off / on. Open positions still follow the main ones."""
    paused = bool(body.get("paused"))
    await bus.r.set("hl:paused", "1" if paused else "0")
    return (await bus.get_json("hl:status") or {}) | {"paused": paused}


def _hyro_default() -> Challenge:
    return Challenge(program=cfg.hyro_program, initial=cfg.hyro_initial_balance, daily_pct=cfg.hyro_daily_dd,
                     max_pct=cfg.hyro_max_dd, daily_mode=cfg.hyro_daily_mode)


@app.get(f"{api}/prop/hyro/config")
async def prop_hyro_config() -> dict[str, Any]:
    """Challenge settings picked in «Настройки профиля» (balance, phase, target, loss limits, minimum days)."""
    async with Session() as s:
        raw = await get_state(s, HYRO_CONFIG)
    try:
        return parse_challenge(raw or {}, _hyro_default()).as_dict() | {"saved": raw is not None}
    except (ValueError, ArithmeticError):
        return _hyro_default().as_dict() | {"saved": False}


@app.post(f"{api}/prop/hyro/config")
async def prop_hyro_config_save(body: dict[str, Any]) -> dict[str, Any]:
    """Save the challenge settings; a new phase or balance starts the progress (days, best day) from zero."""
    async with Session() as s:
        before = await get_state(s, HYRO_CONFIG)
        try:
            c = parse_challenge(body, parse_challenge(before or {}, _hyro_default()))
        except (ValueError, ArithmeticError) as e:
            raise HTTPException(422, str(e)) from e
        await put_state(s, HYRO_CONFIG, c.as_dict())
        await s.commit()
    if before is None or before.get("phase") != c.phase or before.get("initial") != str(c.initial):
        await bus.r.delete("hyro:days", "hyro:eod")
        await bus.r.set("hyro:days_since", datetime.now(UTC).isoformat())
    return c.as_dict() | {"saved": True}


@app.get(f"{api}/bybit-demo")
async def bybit_demo_status() -> dict[str, Any]:
    """State of the Bybit demo follower (services/bybit_demo): balance, positions, recent actions."""
    st = await bus.get_json("bybitdemo:status")
    return st or {"enabled": False, "ok": False, "error": "bybit-demo service is not running"}


@app.get(f"{api}/system/mode")
async def mode() -> dict[str, Any]:
    return {"mode": cfg.execution_mode, "live_trading_enabled": cfg.live_trading_enabled}


@app.get(f"{api}/venues")
async def venues() -> list[dict[str, Any]]:
    out = []
    now = time.time()
    for v in cfg.venues:
        hb = await bus.r.get(S.heartbeat_key(v))
        age = now - float(hb) if hb else None
        out.append({"venue": v, "connected": age is not None and age < 10,
                    "heartbeat_age_s": round(age, 2) if age is not None else None})
    return out


# ---- market --------------------------------------------------------------------------


@app.get(f"{api}/market/instruments")
async def instruments() -> list[dict[str, Any]]:
    async with Session() as s:
        rows = (await s.scalars(select(InstrumentRow).order_by(InstrumentRow.venue, InstrumentRow.symbol))).all()
    return [{"venue": r.venue, "symbol": r.symbol, "tick_size": _d(r.tick_size), "lot_size": _d(r.lot_size),
             "min_qty": _d(r.min_qty), "fee_maker": _d(r.fee_maker), "fee_taker": _d(r.fee_taker)} for r in rows]


@app.get(f"{api}/market/candles")
async def candles(venue: Venue, symbol: str, tf: str = "1m", limit: int = Query(500, le=5000)) -> list[dict]:
    if tf not in TIMEFRAMES:
        raise HTTPException(400, "unsupported timeframe")
    async with Session() as s:
        c = CandleRow
        rows = (await s.execute(select(c.ts, c.open, c.high, c.low, c.close, c.volume, c.buy_volume).where(
            c.venue == venue.value, c.symbol == symbol, c.timeframe == tf).order_by(desc(c.ts)).limit(limit))).all()
    return [{"time": int(r.ts.timestamp()), "open": float(r.open), "high": float(r.high), "low": float(r.low),
             "close": float(r.close), "volume": float(r.volume),
             "buy_volume": float(r.buy_volume) if r.buy_volume is not None else None} for r in reversed(rows)]


@app.get(f"{api}/market/orderbook/{{venue}}/{{symbol}}")
async def orderbook(venue: Venue, symbol: str) -> dict[str, Any]:
    book = await bus.get_json(S.book_key(venue.value, symbol))
    if book is None:
        raise HTTPException(404, "no live book")
    return book


@app.get(f"{api}/market/flow")
async def flow(venue: Venue, symbol: str, minutes: int = Query(240, le=10080)) -> list[dict]:
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    async with Session() as s:
        rows = (await s.scalars(select(FlowBarRow).where(
            FlowBarRow.venue == venue.value, FlowBarRow.symbol == symbol, FlowBarRow.ts >= since)
            .order_by(FlowBarRow.ts))).all()
    return [{"time": int(r.ts.timestamp()), "delta": float(r.delta), "cvd": float(r.cvd)} for r in rows]


def is_big_trade(symbol: str, price: Any, qty: Any) -> bool:
    """A trade worth marking on the tape: 50k USDT on BTC/ETH, 10k on the thinner coins."""
    return Decimal(str(price)) * Decimal(str(qty)) >= (50_000 if symbol in ("BTCUSDT", "ETHUSDT") else 10_000)


@app.get(f"{api}/market/pulse")
async def pulse(venue: Venue, symbol: str) -> dict[str, Any]:
    """Funding, open interest against an hour ago and the last hour's liquidations, for the terminal side rail."""
    now = datetime.now(UTC)
    hour_ago = now - timedelta(hours=1)
    snap = await bus.get_json(S.mark_key(venue.value, symbol)) or {}
    d = DerivativesMetricRow
    async with Session() as s:
        oi = select(d.open_interest).where(d.venue == venue.value, d.symbol == symbol, d.open_interest.is_not(None))
        # the figures are stored once a minute: a gap longer than 10 minutes counts as unknown, not as "no change"
        last = await s.scalar(oi.where(d.ts >= now - timedelta(minutes=10)).order_by(desc(d.ts)).limit(1))
        before = await s.scalar(oi.where(d.ts <= hour_ago, d.ts >= hour_ago - timedelta(minutes=10))
                                .order_by(desc(d.ts)).limit(1))
        liq = dict((await s.execute(
            select(LiquidationRow.side, func.sum(LiquidationRow.price * LiquidationRow.qty))
            .where(LiquidationRow.venue == venue.value, LiquidationRow.symbol == symbol, LiquidationRow.ts >= hour_ago)
            .group_by(LiquidationRow.side))).all())
    return {"funding_rate": snap.get("funding_rate"), "open_interest": _d(last),
            "oi_change_1h": float(last / before - 1) if last is not None and before else None,
            # a liquidated long is closed by a sell order, a liquidated short by a buy order
            "liq_long_1h": float(liq.get("sell") or 0), "liq_short_1h": float(liq.get("buy") or 0)}


# ---- trading -------------------------------------------------------------------------


class OrderIn(BaseModel):
    venue: Venue
    symbol: str
    side: Side
    type: OrderType = OrderType.MARKET
    qty: Decimal = Field(gt=0)
    price: Decimal | None = None
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    reduce_only: bool = False
    valid_minutes: int | None = Field(None, ge=1, le=1440)  # limit orders: cancel what is not filled by then


def _limit_key(client_order_id: str) -> str:
    return f"orders:valid_until:{client_order_id}"


async def _submit(order: OrderRequest, wait_s: float = 3.0) -> dict[str, Any]:
    """Publish to the Risk Engine and wait briefly for the outcome event."""
    last = await bus.r.xrevrange(S.ORDER_EVENTS, count=1)
    since = last[0][0].decode() if last else "0"
    await bus.publish(S.ORDER_REQUESTS, order, kind="order")
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        resp = await bus.r.xread({S.ORDER_EVENTS: since}, count=100, block=250)
        for _, entries in resp or []:
            for msg_id, fields in entries:
                since = msg_id.decode()
                ev = S.loads(fields[b"data"])
                if ev.get("client_order_id") == order.client_order_id:
                    return ev
    return {"client_order_id": order.client_order_id, "status": "pending"}


@app.post(f"{api}/orders")
async def place_order(body: OrderIn) -> dict[str, Any]:
    if body.type is OrderType.LIMIT and body.price is None:
        raise HTTPException(400, "limit order requires price")
    until = None
    if body.type is OrderType.LIMIT and body.valid_minutes:
        until = datetime.now(UTC) + timedelta(minutes=body.valid_minutes)
    order = OrderRequest(account_id=await default_account(), **body.model_dump(exclude={"valid_minutes"}),
                         source="manual", expires_at=until)
    if until and cfg.execution_mode == "bybit_demo":  # paper limits rest until cancelled
        await bus.set_json(_limit_key(order.client_order_id), {"valid_until": until.isoformat()}, ex=2 * 86_400)
    return await _submit(order)


@app.delete(f"{api}/orders/{{client_order_id}}")
async def cancel_order(client_order_id: str) -> dict[str, Any]:
    await bus.publish("orders.control", {"client_order_id": client_order_id, "actor": "user"}, kind="cancel")
    return {"client_order_id": client_order_id, "status": "cancel_requested"}


def _order_dict(r: OrderRow) -> dict[str, Any]:
    return {"id": str(r.id), "client_order_id": r.client_order_id, "venue": r.venue, "symbol": r.symbol,
            "side": r.side, "type": r.type, "qty": _d(r.qty), "requested_qty": _d(r.requested_qty),
            "price": _d(r.price), "status": r.status, "filled_qty": _d(r.filled_qty),
            "avg_price": _d(r.avg_price), "stop_loss": _d(r.stop_loss),
            "take_profit": _d(r.take_profit), "source": r.source,
            "reason": r.reject_reason, "created_at": r.created_at.isoformat()}


@app.get(f"{api}/orders")
async def orders(status: str | None = None, limit: int = Query(200, le=1000)) -> list[dict[str, Any]]:
    async with Session() as s:
        q = (select(OrderRow, DecisionRow.strategy_code)
             .outerjoin(DecisionRow, DecisionRow.id == OrderRow.decision_id)
             .order_by(desc(OrderRow.created_at)).limit(limit))
        if status == "open":
            q = q.where(OrderRow.status.in_(["new", "partially_filled"]), OrderRow.type == "limit")
        elif status:
            q = q.where(OrderRow.status == status)
        rows = (await s.execute(q)).all()
    out = []
    for r, strategy in rows:
        d = _order_dict(r) | {"strategy": strategy or None, "valid_until": None}
        if r.type == "limit" and r.status in ("new", "partially_filled"):
            lim = (await bus.get_json(f"agents:limit:{r.client_order_id}")  # a lab limit rests until its bar ends
                   or await bus.get_json(_limit_key(r.client_order_id)))
            d["valid_until"] = (lim or {}).get("valid_until")
        out.append(d)
    return out


@app.get(f"{api}/orders/{{client_order_id}}/risk")
async def order_risk(client_order_id: str) -> list[dict[str, Any]]:
    async with Session() as s:
        rows = (await s.scalars(select(RiskCheckRow).where(RiskCheckRow.client_order_id == client_order_id)
                                .order_by(RiskCheckRow.created_at))).all()
    return [{"verdict": r.verdict, "approved_qty": _d(r.approved_qty), "reason": r.reason, "rules": r.rules,
             "created_at": r.created_at.isoformat()} for r in rows]


def _pos_dict(r: PositionRow) -> dict[str, Any]:
    return {"id": str(r.id), "venue": r.venue, "symbol": r.symbol, "side": r.side, "qty": _d(r.qty),
            "avg_entry": _d(r.avg_entry), "stop_loss": _d(r.stop_loss),
            "take_profit": _d(r.take_profit), "realized_pnl": _d(r.realized_pnl),
            "fees": _d(r.fees), "opened_at": r.opened_at.isoformat(),
            "closed_at": r.closed_at.isoformat() if r.closed_at else None,
            "exit_price": _d(r.exit_price), "close_reason": r.close_reason,
            "source": r.source, "decision_id": str(r.decision_id) if r.decision_id else None}


@app.get(f"{api}/positions")
async def positions() -> list[dict[str, Any]]:
    acc = await default_account()
    pf = await bus.get_json(S.portfolio_key(str(acc))) or {"positions": {}}
    async with Session() as s:
        rows = (await s.scalars(select(PositionRow).where(PositionRow.account_id == acc,
                                                           PositionRow.closed_at.is_(None)))).all()
    auto_be = await bus.r.hgetall(S.AUTO_BE)
    auto_be = {(k.decode() if isinstance(k, bytes) else k): json.loads(v) for k, v in auto_be.items()}
    out = []
    for r in rows:
        d = _pos_dict(r)
        live = pf["positions"].get(f"{r.venue}:{r.symbol}", {})
        d["mark"], d["unrealized_pnl"] = live.get("mark"), live.get("unrealized_pnl")
        rule = auto_be.get(str(r.id))
        d["auto_breakeven"] = {"trigger": rule["trigger"], "stop": rule["stop"]} if rule else None
        out.append(d)
    return out


@app.post(f"{api}/positions/{{venue}}/{{symbol}}/close")
async def close_position(venue: Venue, symbol: str,
                         share: float = Query(1.0, alias="fraction", gt=0, le=1)) -> dict[str, Any]:
    """Close the position by market; ``fraction`` < 1 closes that share of it (25%, 50%, 75% buttons)."""
    fraction = Decimal(str(share))
    acc = await default_account()
    pf = await bus.get_json(S.portfolio_key(str(acc))) or {"positions": {}}
    pos = pf["positions"].get(f"{venue.value}:{symbol}")
    if not pos or Decimal(pos["qty"]) == 0:
        raise HTTPException(404, "no open position")
    qty = Decimal(pos["qty"])
    size = abs(qty)
    if fraction < 1:
        inst = await bus.get_json(f"md:instrument:{venue.value}:{symbol}")
        lot = Decimal(inst["lot_size"]) if inst else Decimal(0)
        min_qty = Decimal(inst["min_qty"]) if inst else Decimal(0)
        part = (size * fraction / lot).to_integral_value(ROUND_DOWN) * lot if lot > 0 else size * fraction
        if part <= 0 or part < min_qty or size - part < min_qty:
            raise HTTPException(400, f"слишком маленькая часть: {part} (минимум {min_qty}, остаток тоже не меньше)")
        size = part
    order = OrderRequest(account_id=acc, venue=venue, symbol=symbol, side=Side.SELL if qty > 0 else Side.BUY,
                         qty=size, reduce_only=True,
                         source="manual:close" if fraction >= 1 else f"manual:close_{int(fraction * 100)}%")
    # mark it before the order goes: followers must not see the main position shrink without knowing it was by hand
    field = f"{venue.value}:{symbol}"
    await bus.r.hset(S.MANUAL_EXITS, field, json.dumps({"at": datetime.now(UTC).isoformat(), "source": order.source,
                                                         "fraction": None if fraction >= 1 else str(fraction)}))
    res = await _submit(order)
    if res.get("status") == "rejected":
        await bus.r.hdel(S.MANUAL_EXITS, field)
    return res


class AutoBreakevenIn(BaseModel):
    trigger: Decimal  # mark price at which the stop moves to breakeven


@app.put(f"{api}/positions/{{position_id}}/auto-breakeven")
async def set_auto_breakeven(position_id: UUID, body: AutoBreakevenIn) -> dict[str, Any]:
    """Move the stop to breakeven (entry + both fees + slippage) once the mark reaches ``trigger``."""
    from swarm_core.agents.exit import breakeven

    async with Session() as s:
        row = await s.get(PositionRow, position_id)
    if row is None or row.closed_at is not None:
        raise HTTPException(404, "no open position")
    inst = await bus.get_json(f"md:instrument:{row.venue}:{row.symbol}")
    if inst is None:
        raise HTTPException(503, "instrument unknown")
    long = row.side == "buy"
    stop = breakeven(row.avg_entry, long, Decimal(inst["fee_taker"]), Decimal(inst["tick_size"]))
    if (long and body.trigger <= stop) or (not long and body.trigger >= stop):
        raise HTTPException(400, "trigger must be beyond the breakeven price")
    rule = {"venue": row.venue, "symbol": row.symbol, "side": row.side, "trigger": str(body.trigger),
            "stop": str(stop)}
    await bus.r.hset(S.AUTO_BE, str(row.id), json.dumps(rule))
    async with Session() as s:
        s.add(AuditLogRow(actor="user", action="auto_breakeven_set", target=str(row.id), before={}, after=rule))
        await s.commit()
    return {"trigger": rule["trigger"], "stop": rule["stop"]}


@app.delete(f"{api}/positions/{{position_id}}/auto-breakeven")
async def clear_auto_breakeven(position_id: UUID) -> dict[str, Any]:
    await bus.r.hdel(S.AUTO_BE, str(position_id))
    return {"ok": True}


class ProtectIn(BaseModel):
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None


@app.patch(f"{api}/positions/{{position_id}}")
async def protect(position_id: UUID, body: ProtectIn) -> dict[str, Any]:
    async with Session() as s:
        row = await s.get(PositionRow, position_id)
        if row is None or row.closed_at is not None:
            raise HTTPException(404, "no open position")
        mark_raw = await bus.get_json(S.mark_key(row.venue, row.symbol))
        mark = Decimal(mark_raw["mark_price"]) if mark_raw and mark_raw.get("mark_price") else None
        long = row.side == "buy"
        if body.stop_loss is not None and mark is not None:
            if (long and body.stop_loss >= mark) or (not long and body.stop_loss <= mark):
                raise HTTPException(400, "stop loss must be on the losing side of the current mark")
        if body.take_profit is not None and mark is not None:
            if (long and body.take_profit <= mark) or (not long and body.take_profit >= mark):
                raise HTTPException(400, "take profit must be on the winning side of the current mark")
        before = {"stop_loss": str(row.stop_loss), "take_profit": str(row.take_profit)}
        if body.stop_loss is not None:
            row.stop_loss = body.stop_loss
        if body.take_profit is not None:
            row.take_profit = body.take_profit
        s.add(AuditLogRow(actor="user", action="position_protect", target=str(row.id), before=before,
                          after={"stop_loss": str(row.stop_loss), "take_profit": str(row.take_profit)}))
        await s.commit()
        return _pos_dict(row)


# ---- manual control of the prop account (services/prop_hyro executes, so only it holds the prop key) ----

HYRO_AUTO_BE = "hyro:auto_be"
HYRO_CMD_TIMEOUT_S = 20


async def _hyro_command(op: str, symbol: str, **kw: Any) -> dict[str, Any]:
    return await _follower_command("hyro", "проп-счёт", op, symbol, **kw)


async def _follower_command(prefix: str, name: str, op: str, symbol: str, **kw: Any) -> dict[str, Any]:
    """Queue a command for the service that holds the account's key and wait for its answer."""
    st = await bus.get_json(f"{prefix}:status") or {}
    if not st.get("enabled") or not st.get("ok"):
        raise HTTPException(503, st.get("error") or f"{name} не подключён")
    cid = uuid4().hex
    await bus.r.rpush(f"{prefix}:commands", json.dumps({"id": cid, "op": op, "symbol": symbol, "ts": time.time()} | kw))
    # short waits: the Redis client may drop a blocking read after ~5 s (socket timeout on the server)
    got, deadline = None, time.monotonic() + HYRO_CMD_TIMEOUT_S
    while got is None and time.monotonic() < deadline:
        got = await bus.r.blpop([f"{prefix}:cmd:{cid}"], timeout=4)
    if got is None:
        raise HTTPException(504, f"{name} не ответил, проверьте позицию через минуту")
    res = json.loads(got[1])
    async with Session() as s:
        s.add(AuditLogRow(actor="user", action=f"{prefix}_{op}", target=symbol, before={}, after=kw | {"result": res}))
        await s.commit()
    if not res.get("ok"):
        raise HTTPException(400, res.get("error") or "отклонено")
    return res


def _hyro_position(st: dict[str, Any], symbol: str) -> dict[str, Any]:
    p = next((x for x in st.get("positions") or [] if x.get("symbol") == symbol), None)
    if p is None:
        raise HTTPException(404, "на проп-счёте нет такой позиции")
    return p


@app.post(f"{api}/prop/hyro/positions/{{symbol}}/protect")
async def hyro_protect(symbol: str, body: ProtectIn) -> dict[str, Any]:
    """Stop / take of a prop position, set by hand: the prop then keeps them instead of the main account's."""
    if body.stop_loss is None and body.take_profit is None:
        raise HTTPException(400, "нечего менять")
    kw = {k: str(v) for k, v in (("stop_loss", body.stop_loss), ("take_profit", body.take_profit)) if v is not None}
    return await _hyro_command("protect", symbol, **kw)


@app.post(f"{api}/hyperliquid/positions/{{symbol}}/protect")
async def hyperliquid_protect(symbol: str, body: ProtectIn) -> dict[str, Any]:
    """Stop / take of a Hyperliquid trade, set by hand: from then on it lives apart from the main one."""
    if body.stop_loss is None and body.take_profit is None:
        raise HTTPException(400, "нечего менять")
    kw = {k: str(v) for k, v in (("stop_loss", body.stop_loss), ("take_profit", body.take_profit)) if v is not None}
    return await _follower_command("hl", "Hyperliquid", "protect", symbol, **kw)


@app.post(f"{api}/hyperliquid/positions/{{symbol}}/close")
async def hyperliquid_close(symbol: str, share: float = Query(1.0, alias="fraction", gt=0, le=1)) -> dict[str, Any]:
    """Close a trade the swarm opened on Hyperliquid (or 25/50/75% of it) by market."""
    return await _follower_command("hl", "Hyperliquid", "close", symbol, fraction=str(share))


class HyroOrderIn(BaseModel):
    symbol: str
    side: Side
    qty: Decimal = Field(gt=0)
    stop_loss: Decimal = Field(gt=0)  # the prop account never opens without a stop
    take_profit: Decimal | None = None


@app.post(f"{api}/prop/hyro/orders")
async def hyro_order(body: HyroOrderIn) -> dict[str, Any]:
    """Market order on the prop account only (manual), sized in the terminal; the drawdown guard may shrink it."""
    kw: dict[str, Any] = {"side": body.side.value, "qty": str(body.qty), "stop_loss": str(body.stop_loss)}
    if body.take_profit is not None:
        kw["take_profit"] = str(body.take_profit)
    return await _hyro_command("open", body.symbol, **kw)


@app.post(f"{api}/prop/hyro/positions/{{symbol}}/close")
async def hyro_close(symbol: str, share: float = Query(1.0, alias="fraction", gt=0, le=1)) -> dict[str, Any]:
    """Close a prop position (or 25/50/75% of it) by market."""
    return await _hyro_command("close", symbol, fraction=str(share))


@app.put(f"{api}/prop/hyro/positions/{{symbol}}/auto-breakeven")
async def hyro_set_auto_breakeven(symbol: str, body: AutoBreakevenIn) -> dict[str, Any]:
    """Breakeven rule for a prop position; the prop service applies it once the mark reaches ``trigger``."""
    from swarm_core.agents.exit import breakeven

    st = await bus.get_json("hyro:status") or {}
    p = _hyro_position(st, symbol)
    inst = await bus.get_json(f"md:instrument:bybit:{symbol}")
    if inst is None:
        raise HTTPException(503, "instrument unknown")
    long = p["side"] == "Buy"
    stop = breakeven(Decimal(str(p["avg_price"])), long, Decimal(inst["fee_taker"]), Decimal(inst["tick_size"]))
    if (long and body.trigger <= stop) or (not long and body.trigger >= stop):
        raise HTTPException(400, "trigger must be beyond the breakeven price")
    rule = {"side": p["side"], "trigger": str(body.trigger), "stop": str(stop)}
    await bus.r.hset(HYRO_AUTO_BE, symbol, json.dumps(rule))
    async with Session() as s:
        s.add(AuditLogRow(actor="user", action="hyro_auto_breakeven_set", target=symbol, before={}, after=rule))
        await s.commit()
    return {"trigger": rule["trigger"], "stop": rule["stop"]}


@app.delete(f"{api}/prop/hyro/positions/{{symbol}}/auto-breakeven")
async def hyro_clear_auto_breakeven(symbol: str) -> dict[str, Any]:
    await bus.r.hdel(HYRO_AUTO_BE, symbol)
    return {"ok": True}


@app.get(f"{api}/trades")
async def closed_trades(limit: int = Query(200, le=2000)) -> list[dict[str, Any]]:
    acc = await default_account()
    async with Session() as s:
        rows = (await s.execute(select(PositionRow, DecisionRow.strategy_code, DecisionRow.r_multiple)
                                .outerjoin(DecisionRow, DecisionRow.id == PositionRow.decision_id)
                                .where(PositionRow.account_id == acc, PositionRow.closed_at.is_not(None))
                                .order_by(desc(PositionRow.closed_at)).limit(limit))).all()
    return [_pos_dict(r) | {"net_pnl": _d(r.realized_pnl - r.fees), "strategy": strategy, "r_multiple": _d(rm)}
            for r, strategy, rm in rows]


@app.get(f"{api}/fills")
async def fills(limit: int = Query(200, le=2000)) -> list[dict[str, Any]]:
    async with Session() as s:
        rows = (await s.execute(select(FillRow, OrderRow).join(OrderRow, FillRow.order_id == OrderRow.id)
                                .order_by(desc(FillRow.ts)).limit(limit))).all()
    return [{"ts": f.ts.isoformat(), "symbol": o.symbol, "venue": o.venue, "side": o.side, "price": _d(f.price),
             "qty": _d(f.qty), "fee": _d(f.fee), "liquidity": f.liquidity, "slippage_bps": _d(f.slippage_bps),
             "realized_pnl": _d(f.realized_pnl), "client_order_id": o.client_order_id} for f, o in rows]


# ---- portfolio -----------------------------------------------------------------------


@app.get(f"{api}/portfolio/summary")
async def portfolio_summary() -> dict[str, Any]:
    pf = await bus.get_json(S.portfolio_key(str(await default_account())))
    if pf is None:
        raise HTTPException(503, "portfolio state unavailable")
    return pf


@app.get(f"{api}/portfolio/equity")
async def equity_curve(hours: int = Query(24 * 7, le=24 * 365)) -> list[dict[str, Any]]:
    acc = await default_account()
    since = datetime.now(UTC) - timedelta(hours=hours)
    async with Session() as s:
        q = (select(BalanceSnapshotRow)
             .where(BalanceSnapshotRow.account_id == acc, BalanceSnapshotRow.ts >= since)
             .order_by(BalanceSnapshotRow.ts))
        rows = (await s.scalars(q)).all()
    return [{"time": int(r.ts.timestamp()), "equity": float(r.equity), "balance": float(r.balance)} for r in rows]


# ---- risk ----------------------------------------------------------------------------


class LimitsIn(BaseModel):
    risk_per_trade: Decimal = Field(gt=0, le=Decimal("0.05"))
    daily_loss_limit: Decimal = Field(gt=0, le=Decimal("0.2"))
    max_drawdown: Decimal = Field(gt=0, le=Decimal("0.5"))
    max_open_positions: int = Field(ge=1, le=50)
    max_exposure: Decimal = Field(gt=0, le=20)
    max_leverage: Decimal = Field(gt=0, le=20)
    max_consecutive_losses: int = Field(ge=1, le=50)
    weekly_loss_limit: Decimal = Field(gt=0, le=Decimal("0.5"))
    max_net_exposure: Decimal = Field(gt=0, le=20)
    loss_cooldown_minutes: int = Field(ge=0, le=10_080)
    max_orders_per_minute: int = Field(ge=1, le=600)
    max_spread_bps: Decimal = Field(gt=0, le=1000)


def _limits_from_cfg() -> dict[str, Any]:
    return {k: getattr(cfg, k) for k in LimitsIn.model_fields}


@app.get(f"{api}/risk/limits")
async def get_limits() -> dict[str, Any]:
    acc = await default_account()
    async with Session() as s:
        row = await s.get(RiskLimitsRow, acc)
    if row is None:
        return {k: str(v) for k, v in _limits_from_cfg().items()}
    return {k: str(getattr(row, k)) for k in LimitsIn.model_fields}


@app.put(f"{api}/risk/limits")
async def put_limits(body: LimitsIn) -> dict[str, Any]:
    acc = await default_account()
    before = await get_limits()
    async with Session() as s:
        row = await s.get(RiskLimitsRow, acc)
        if row is None:
            row = RiskLimitsRow(account_id=acc, **body.model_dump())
            s.add(row)
        else:
            for k, v in body.model_dump().items():
                setattr(row, k, v)
        row.updated_by, row.updated_at = "user", datetime.now(UTC)
        s.add(AuditLogRow(actor="user", action="risk_limits_update", target=str(acc), before=before,
                          after={k: str(v) for k, v in body.model_dump().items()}))
        await s.commit()
    return await get_limits()


@app.get(f"{api}/risk/overview")
async def risk_overview() -> dict[str, Any]:
    """How close every account limit is to firing, plus feed health and loss-streak cooldown."""
    acc = await default_account()
    pf = await bus.get_json(S.portfolio_key(str(acc)))
    if pf is None:
        raise HTTPException(503, "no portfolio yet")
    async with Session() as s:
        row = await s.get(RiskLimitsRow, acc)
    lim = limits_from(row if row is not None else cfg)
    now = time.time()
    feeds = []
    for v in cfg.venues:
        hb = await bus.r.get(S.heartbeat_key(v))
        feeds.append({"venue": v, "age_s": round(now - float(hb), 1) if hb else None})
    cooldown_left = None
    if int(pf.get("consecutive_losses") or 0) >= lim.max_consecutive_losses and pf.get("last_loss_at"):
        age = now - datetime.fromisoformat(pf["last_loss_at"]).timestamp()
        cooldown_left = max(0, round(lim.loss_cooldown_minutes - age / 60))
    rate = await bus.r.zcount(f"risk:orders:{acc}", now - 60, "+inf")
    return {
        "kill_switch": await get_kill_switch(bus),
        "gauges": [{"name": g.name, "value": _d(g.value.quantize(Decimal("0.0001"))), "limit": _d(g.limit),
                    "utilisation": round(g.utilisation, 4), "kills": g.breach_kills} for g in gauges(pf, lim)]
                  + [{"name": "order_rate", "value": str(rate), "limit": str(lim.max_orders_per_minute),
                      "utilisation": round(rate / lim.max_orders_per_minute, 4), "kills": False}],
        "feeds": feeds, "feed_stale_alert_s": cfg.feed_stale_alert_s, "feed_stale_kill_s": cfg.feed_stale_kill_s,
        "cooldown_minutes_left": cooldown_left,
    }


@app.get(f"{api}/risk/status")
async def risk_status() -> dict[str, Any]:
    async with Session() as s:
        events = (await s.scalars(select(RiskEventRow).order_by(desc(RiskEventRow.ts)).limit(50))).all()
    return {"kill_switch": await get_kill_switch(bus),
            "events": [{"ts": e.ts.isoformat(), "kind": e.kind, "details": e.details} for e in events]}


class KillIn(BaseModel):
    reason: str = "manual"
    flatten: bool = False


@app.post(f"{api}/risk/kill-switch")
async def kill(body: KillIn) -> dict[str, Any]:
    state = await set_kill_switch(bus, Session, True, body.reason, actor="user")
    await bus.publish("orders.control", {"reason": "kill switch"}, kind="cancel_all")
    if body.flatten:
        await bus.r.set(S.STOP_ALL, datetime.now(UTC).isoformat())
        await bus.publish("orders.control", {"reason": "kill switch flatten"}, kind="flatten")
    return state


@app.post(f"{api}/risk/resume")
async def resume() -> dict[str, Any]:
    return await set_kill_switch(bus, Session, False, "resumed by user", actor="user")


# ---- websocket -----------------------------------------------------------------------

STREAM_CHANNELS = {
    S.MD_CANDLES: "market.candles", S.MD_BOOK: "market.book", S.MD_FLOW: "market.flow",
    S.MD_TRADES: "market.trades", S.MD_DERIVS: "market.derivatives", S.MD_LIQ: "market.liquidations",
    S.ORDER_EVENTS: "orders", S.PORTFOLIO: "portfolio", S.RISK_EVENTS: "risk", S.AGENT_ACTIONS: "agents.actions",
}


def _channel(stream: str, data: dict[str, Any]) -> str:
    base = STREAM_CHANNELS[stream]
    if base.startswith("market."):
        key = f"{data.get('venue')}:{data.get('symbol')}"
        if base == "market.candles":
            return f"{base}.{key}.{data.get('timeframe')}"
        return f"{base}.{key}"
    return base


@app.websocket("/ws")
async def ws(socket: WebSocket) -> None:
    """Client sends {"op":"subscribe","channels":[...]}; prefixes match (e.g. "market.book")."""
    await socket.accept()
    subs: set[str] = set()

    async def reader() -> None:
        while True:
            msg = await socket.receive_json()
            chans = set(msg.get("channels", []))
            if msg.get("op") == "subscribe":
                subs.update(chans)
            elif msg.get("op") == "unsubscribe":
                subs.difference_update(chans)

    async def writer() -> None:
        last_trade_push: dict[str, float] = {}
        async for stream, kind, data in bus.tail(list(STREAM_CHANNELS)):
            ch = _channel(stream, data)
            if not any(ch == s or ch.startswith(s + ".") for s in subs):
                continue
            if stream == S.MD_TRADES:  # thin the tape for the browser: 10/s per symbol, big trades always pass
                now = time.monotonic()
                data["big"] = is_big_trade(data["symbol"], data["price"], data["qty"])
                if not data["big"] and now - last_trade_push.get(ch, 0) < 0.1:
                    continue
                last_trade_push[ch] = now
            await socket.send_text(S.dumps({"channel": ch, "kind": kind, "data": data}).decode())

    tasks = [asyncio.create_task(reader()), asyncio.create_task(writer())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
    except WebSocketDisconnect:
        pass
    finally:
        for t in tasks:
            t.cancel()
