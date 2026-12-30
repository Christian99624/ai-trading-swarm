"""Risk Engine service: the only path from an order request to execution.

Consumes ``orders.requests``, evaluates each order with the deterministic rules in
``swarm_core.risk.engine`` and, when approved, forwards it with an HMAC approval token to
``orders.approved``. Also watches account limits continuously and engages the kill switch
automatically when the daily loss or drawdown limit is breached.

Run: python -m services.risk.main
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from uuid import UUID

import structlog
from sqlalchemy import select
from swarm_core import stall
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.models import OrderRow, RiskCheckRow, RiskEventRow, RiskLimitsRow
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.domain.models import Instrument, OrderRequest
from swarm_core.log import setup_logging
from swarm_core.risk.engine import RiskContext, RiskLimits, evaluate, issue_token, limits_from
from swarm_core.risk.monitor import kill_reason, stale_venues
from swarm_core.risk.state import get_kill_switch, restore_kill_switch, set_kill_switch

log = structlog.get_logger("risk")
GROUP = "risk"
BOOK_WAIT_TRIES = 6  # a late book at a bar close: up to 3 s more before "market data stale"
BOOK_WAIT_S = 0.5


class RiskService:
    def __init__(self) -> None:
        self.cfg = get_settings()
        self.bus = Bus(self.cfg.redis_url)
        self.Session = make_sessionmaker(make_engine(self.cfg.database_url))
        self.secret = self.cfg.risk_token_secret.encode()

    async def limits(self, account_id: UUID) -> RiskLimits:
        async with self.Session() as s:
            row = await s.get(RiskLimitsRow, account_id)
        return limits_from(row if row is not None else self.cfg)

    async def context(self, order: OrderRequest) -> RiskContext:
        venue, sym = order.venue.value, order.symbol
        pf = await self.bus.get_json(S.portfolio_key(str(order.account_id)))
        book = await self.bus.get_json(S.book_key(venue, sym))
        hb = await self.bus.r.get(S.heartbeat_key(venue))
        ks = await get_kill_switch(self.bus)
        now = time.time()
        mid = book_age = None
        if book and book["bids"] and book["asks"]:
            mid = (Decimal(book["bids"][0]["price"]) + Decimal(book["asks"][0]["price"])) / 2
            book_age = now - datetime.fromisoformat(book["ts"]).timestamp()
        if pf is None:
            raise RuntimeError("portfolio state unavailable (execution service not running?)")
        pos_qty = Decimal(pf["positions"].get(f"{venue}:{sym}", {}).get("qty", "0"))
        spread_bps = None
        if mid:
            spread_bps = (Decimal(book["asks"][0]["price"]) - Decimal(book["bids"][0]["price"])) / mid * 10_000
        last_loss = pf.get("last_loss_at")
        rate_key = f"risk:orders:{order.account_id}"
        await self.bus.r.zremrangebyscore(rate_key, 0, now - 60)
        recent = await self.bus.r.zcard(rate_key)
        return RiskContext(
            equity=Decimal(pf["equity"]), day_start_equity=Decimal(pf["day_start_equity"]),
            equity_peak=Decimal(pf["equity_peak"]), open_positions=int(pf["open_positions"]),
            gross_exposure=Decimal(pf["gross_exposure"]), existing_position_qty=pos_qty,
            consecutive_losses=int(pf["consecutive_losses"]), mid_price=mid, book_age_s=book_age,
            broker_heartbeat_age_s=(now - float(hb)) if hb else None, kill_switch=ks["on"],
            week_start_equity=Decimal(pf["week_start_equity"]) if pf.get("week_start_equity") else None,
            net_exposure=Decimal(pf.get("net_exposure") or 0),
            last_loss_age_s=(now - datetime.fromisoformat(last_loss).timestamp()) if last_loss else None,
            orders_last_minute=recent, spread_bps=spread_bps,
        )

    async def fresh_context(self, order: OrderRequest, max_age_s: float) -> RiskContext:
        """At a bar close every coin's candle lands at once and the book of a coin can be a few seconds late; wait
        for it briefly instead of refusing the order (3 of 18 decisions were lost to this on the demo). A feed that
        stays silent is still refused."""
        ctx = await self.context(order)
        for _ in range(BOOK_WAIT_TRIES):
            if ctx.book_age_s is not None and ctx.book_age_s <= max_age_s and ctx.mid_price:
                break
            await asyncio.sleep(BOOK_WAIT_S)
            ctx = await self.context(order)
        return ctx

    async def handle(self, data: dict) -> None:
        order = OrderRequest.model_validate(data)
        inst_raw = await self.bus.get_json(f"md:instrument:{order.venue.value}:{order.symbol}")
        if inst_raw is None:
            await self._reject(order, "unknown instrument", [])
            return
        instrument = Instrument.model_validate(inst_raw)
        limits = await self.limits(order.account_id)
        try:
            ctx = await self.fresh_context(order, limits.max_book_age_s)
        except RuntimeError as e:
            await self._reject(order, str(e), [])
            return
        decision = evaluate(order, instrument, ctx, limits)
        rules = [asdict(r) for r in decision.rules]
        async with self.Session() as s:
            s.add(RiskCheckRow(client_order_id=order.client_order_id, verdict=decision.verdict.value,
                               approved_qty=decision.approved_qty, reason=decision.reason, rules=rules))
            await s.commit()
        if not decision.approved:
            await self._reject(order, decision.reason, rules)
            return
        if not order.reduce_only and decision.reason != "reduces existing position":
            now = time.time()
            await self.bus.r.zadd(f"risk:orders:{order.account_id}", {order.client_order_id: now})
            await self.bus.r.expire(f"risk:orders:{order.account_id}", 120)
        token = issue_token(self.secret, order.client_order_id, order.side, decision.approved_qty)
        await self.bus.publish(S.ORDER_APPROVED, {
            "order": order.model_dump(mode="json"), "approved_qty": str(decision.approved_qty),
            "requested_qty": str(order.qty), "verdict": decision.verdict.value, "token": token,
            "rules": rules,
        }, kind="approved")
        log.info("approved", coid=order.client_order_id, qty=str(decision.approved_qty),
                 verdict=decision.verdict.value)

    async def _reject(self, order: OrderRequest, reason: str, rules: list) -> None:
        async with self.Session() as s:
            exists = await s.scalar(select(OrderRow.id).where(OrderRow.client_order_id == order.client_order_id))
            if not exists:
                s.add(OrderRow(
                    client_order_id=order.client_order_id, account_id=order.account_id,
                    venue=order.venue.value, symbol=order.symbol, side=order.side.value,
                    type=order.type.value, qty=order.qty, requested_qty=order.qty, price=order.price,
                    stop_loss=order.stop_loss, take_profit=order.take_profit,
                    reduce_only=order.reduce_only, status="rejected", source=order.source,
                    reject_reason=reason, decision_id=order.decision_id,
                ))
                s.add(RiskEventRow(kind="reject", details={"client_order_id": order.client_order_id,
                                                           "reason": reason}))
                await s.commit()
        await self.bus.publish(S.ORDER_EVENTS, {
            "client_order_id": order.client_order_id, "status": "rejected", "reason": reason,
            "rules": rules, "symbol": order.symbol, "venue": order.venue.value, "side": order.side.value,
        }, kind="order")
        await self.bus.publish(S.RISK_EVENTS, {"kind": "reject", "reason": reason,
                                               "client_order_id": order.client_order_id}, kind="risk")
        log.info("rejected", coid=order.client_order_id, reason=reason)

    async def consume(self) -> None:
        async for stream, msg_id, _kind, data in self.bus.consume([S.ORDER_REQUESTS], GROUP, "risk-1"):
            try:
                await self.handle(data)
            except Exception as e:
                # fail closed: the order is rejected, never silently dropped or approved
                log.error("handle_failed", error=f"{type(e).__name__}: {e}", data=str(data)[:300])
                await self._fail_closed(data, f"risk engine error: {type(e).__name__}")
            finally:
                await self.bus.ack(stream, GROUP, msg_id)

    async def _fail_closed(self, data: dict, reason: str) -> None:
        """Best-effort rejection when evaluation itself failed (e.g. database down). Redis only."""
        try:
            await self.bus.publish(S.ORDER_EVENTS, {
                "client_order_id": data.get("client_order_id"), "status": "rejected", "reason": reason,
                "rules": [], "symbol": data.get("symbol"), "venue": data.get("venue"), "side": data.get("side"),
                "source": data.get("source")}, kind="order")
            await self.bus.publish(S.RISK_EVENTS, {"kind": "engine_error", "reason": reason,
                                                   "client_order_id": data.get("client_order_id")}, kind="risk")
        except Exception as e:
            log.error("fail_closed_publish_failed", error=str(e))

    async def monitor(self) -> None:
        """Auto-block trading when account-level limits are breached."""
        while True:
            await asyncio.sleep(1)
            try:
                ks = await get_kill_switch(self.bus)
                if ks["on"]:
                    continue
                keys = [k async for k in self.bus.r.scan_iter("portfolio:*")]
                for key in keys:
                    pf = await self.bus.get_json(key.decode())
                    if not pf:
                        continue
                    reason = kill_reason(pf, await self.limits(UUID(pf["account_id"])))
                    if reason is None:
                        reason = await self.check_feeds(pf)
                    if reason:
                        await set_kill_switch(self.bus, self.Session, True, reason, actor="risk-engine")
                        log.warning("auto_kill_switch", reason=reason)
            except Exception as e:
                log.error("monitor_failed", error=str(e))

    async def check_feeds(self, pf: dict) -> str | None:
        """Alert when a venue with open positions goes quiet; kill switch if it stays quiet."""
        now = time.time()
        ages: dict[str, float | None] = {}
        for v in self.cfg.venues:
            hb = await self.bus.r.get(S.heartbeat_key(v))
            ages[v] = (now - float(hb)) if hb else None
        stale = stale_venues(pf.get("positions", {}), ages, self.cfg.feed_stale_alert_s)
        for v in stale:
            if await self.bus.r.set(f"risk:feed_alert:{v}", "1", ex=600, nx=True):
                age = ages.get(v)
                detail = f"{v}: no market data for {age:.0f}s with open positions" if age else f"{v}: no market data"
                async with self.Session() as s:
                    s.add(RiskEventRow(kind="feed_stale", details={"venue": v, "age_s": age}))
                    await s.commit()
                await self.bus.publish(S.RISK_EVENTS, {"kind": "feed_stale", "reason": detail, "venue": v},
                                       kind="risk")
                log.warning("feed_stale", venue=v, age=age)
        for v in self.cfg.venues:
            if v not in stale:
                await self.bus.r.delete(f"risk:feed_alert:{v}")
        kill_after = self.cfg.feed_stale_kill_s
        if kill_after:
            dead = [v for v in stale if (ages.get(v) or 0) > kill_after]
            if dead:
                return f"auto: no market data from {', '.join(dead)} for over {kill_after}s with open positions"
        return None

    async def run(self) -> None:
        await restore_kill_switch(self.bus, self.Session)
        await asyncio.gather(self.consume(), self.monitor())


def main() -> None:
    setup_logging("risk")
    stall.run(RiskService().run())


if __name__ == "__main__":
    main()

