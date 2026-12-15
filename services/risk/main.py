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
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.models import OrderRow, RiskCheckRow, RiskEventRow, RiskLimitsRow
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.domain.models import Instrument, OrderRequest
from swarm_core.log import setup_logging
from swarm_core.risk.engine import RiskContext, RiskLimits, evaluate, issue_token
from swarm_core.risk.state import get_kill_switch, restore_kill_switch, set_kill_switch

log = structlog.get_logger("risk")
GROUP = "risk"


class RiskService:
    def __init__(self) -> None:
        self.cfg = get_settings()
        self.bus = Bus(self.cfg.redis_url)
        self.Session = make_sessionmaker(make_engine(self.cfg.database_url))
        self.secret = self.cfg.risk_token_secret.encode()

    async def limits(self, account_id: UUID) -> RiskLimits:
        async with self.Session() as s:
            row = await s.get(RiskLimitsRow, account_id)
        c = self.cfg
        if row is None:
            return RiskLimits(
                risk_per_trade=c.risk_per_trade, daily_loss_limit=c.daily_loss_limit,
                max_drawdown=c.max_drawdown, max_open_positions=c.max_open_positions,
                max_exposure=c.max_exposure, max_leverage=c.max_leverage,
                max_consecutive_losses=c.max_consecutive_losses,
            )
        return RiskLimits(
            risk_per_trade=row.risk_per_trade, daily_loss_limit=row.daily_loss_limit,
            max_drawdown=row.max_drawdown, max_open_positions=row.max_open_positions,
            max_exposure=row.max_exposure, max_leverage=row.max_leverage,
            max_consecutive_losses=row.max_consecutive_losses,
        )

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
        return RiskContext(
            equity=Decimal(pf["equity"]), day_start_equity=Decimal(pf["day_start_equity"]),
            equity_peak=Decimal(pf["equity_peak"]), open_positions=int(pf["open_positions"]),
            gross_exposure=Decimal(pf["gross_exposure"]), existing_position_qty=pos_qty,
            consecutive_losses=int(pf["consecutive_losses"]), mid_price=mid, book_age_s=book_age,
            broker_heartbeat_age_s=(now - float(hb)) if hb else None, kill_switch=ks["on"],
        )

    async def handle(self, data: dict) -> None:
        order = OrderRequest.model_validate(data)
        inst_raw = await self.bus.get_json(f"md:instrument:{order.venue.value}:{order.symbol}")
        if inst_raw is None:
            await self._reject(order, "unknown instrument", [])
            return
        instrument = Instrument.model_validate(inst_raw)
        try:
            ctx = await self.context(order)
        except RuntimeError as e:
            await self._reject(order, str(e), [])
            return
        decision = evaluate(order, instrument, ctx, await self.limits(order.account_id))
        rules = [asdict(r) for r in decision.rules]
        async with self.Session() as s:
            s.add(RiskCheckRow(client_order_id=order.client_order_id, verdict=decision.verdict.value,
                               approved_qty=decision.approved_qty, reason=decision.reason, rules=rules))
            await s.commit()
        if not decision.approved:
            await self._reject(order, decision.reason, rules)
            return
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
                log.error("handle_failed", error=str(e), data=str(data)[:300])
            finally:
                await self.bus.ack(stream, GROUP, msg_id)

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
                    lim = await self.limits(UUID(pf["account_id"]))
                    eq = Decimal(pf["equity"])
                    daily = (Decimal(pf["day_start_equity"]) - eq) / Decimal(pf["day_start_equity"])
                    dd = (Decimal(pf["equity_peak"]) - eq) / Decimal(pf["equity_peak"])
                    reason = None
                    if daily >= lim.daily_loss_limit:
                        reason = f"auto: daily loss {daily:.2%} reached limit {lim.daily_loss_limit:.2%}"
                    elif dd >= lim.max_drawdown:
                        reason = f"auto: drawdown {dd:.2%} reached limit {lim.max_drawdown:.2%}"
                    if reason:
                        await set_kill_switch(self.bus, self.Session, True, reason, actor="risk-engine")
                        log.warning("auto_kill_switch", reason=reason)
            except Exception as e:
                log.error("monitor_failed", error=str(e))

    async def run(self) -> None:
        await restore_kill_switch(self.bus, self.Session)
        await asyncio.gather(self.consume(), self.monitor())


def main() -> None:
    setup_logging("risk")
    asyncio.run(RiskService().run())


if __name__ == "__main__":
    main()

