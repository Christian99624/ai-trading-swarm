"""Execution Engine (Stage 2: paper trading).

* Accepts only orders that carry a valid Risk Engine approval token.
* Idempotent: a client_order_id that already exists is never executed twice.
* Fills simulated against the real order book / trade tape (swarm_core.paper.matching).
* Owns the paper ledger; publishes the portfolio state that the Risk Engine reads.
* Protective SL/TP on positions are checked on every real trade print and executed as
  market orders through the live book (like exchange-side stop orders).

Real-money execution is not implemented in Stage 2; ``LIVE_TRADING_ENABLED`` stays false.

Run: python -m services.execution.main
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import select, update
from swarm_core import stall
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.models import (
    Account,
    AuditLogRow,
    BalanceSnapshotRow,
    FillRow,
    OrderRow,
    PositionRow,
    SystemState,
)
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.domain.models import (
    Instrument,
    OrderBook,
    OrderRequest,
    OrderType,
    Side,
    Trade,
)
from swarm_core.log import setup_logging
from swarm_core.paper.ledger import Ledger
from swarm_core.paper.matching import (
    PaperRejected,
    RestingOrder,
    SimFill,
    execute_on_arrival,
    match_resting,
    vwap,
)
from swarm_core.risk.engine import verify_token
from swarm_core.risk.manual_pause import MAIN, closed_by_hand, start_pause
from swarm_core.risk.state import get_kill_switch

log = structlog.get_logger("execution")
GROUP = "execution"
PAPER_ACCOUNT = "paper-main"


class ExecutionService:
    def __init__(self) -> None:
        self.cfg = get_settings()
        if self.cfg.live_trading_enabled:
            raise SystemExit("Live trading is not available before Stage 6. Set LIVE_TRADING_ENABLED=false.")
        self.bus = Bus(self.cfg.redis_url)
        self.Session = make_sessionmaker(make_engine(self.cfg.database_url))
        self.secret = self.cfg.risk_token_secret.encode()
        self.account_id: uuid.UUID | None = None
        self.ledger: Ledger | None = None
        self.resting: dict[str, list[tuple[RestingOrder, OrderRow]]] = {}  # key -> orders
        self.instruments: dict[str, Instrument] = {}
        self.marks: dict[str, Decimal] = {}
        self.day = datetime.now(UTC).date()
        self.day_start_equity = Decimal(0)
        self.equity_peak = Decimal(0)
        self.consecutive_losses = 0
        self.week = ""  # ISO year-week, UTC
        self.week_start_equity = Decimal(0)
        self.last_loss_at: datetime | None = None
        self.lock = asyncio.Lock()

    # ---- bootstrap ------------------------------------------------------------------

    async def bootstrap(self) -> None:
        async with self.Session() as s:
            acc = await s.scalar(select(Account).where(Account.name == PAPER_ACCOUNT))
            if acc is None:
                acc = Account(name=PAPER_ACCOUNT, venue="paper", mode="paper",
                              starting_balance=self.cfg.paper_starting_balance)
                s.add(acc)
                await s.commit()
            self.account_id = acc.id
            state = await s.get(SystemState, f"ledger:{acc.id}")
        self.ledger = Ledger(starting_balance=acc.starting_balance)
        if state:
            self._restore(state.value)
        else:
            self.day_start_equity = self.equity_peak = self.week_start_equity = self.ledger.balance
        await self._restore_resting()
        await self.publish_portfolio()
        log.info("bootstrap", account=str(self.account_id), balance=str(self.ledger.balance))

    def _restore(self, v: dict[str, Any]) -> None:
        assert self.ledger
        self.ledger.balance = Decimal(v["balance"])
        self.ledger.total_fees = Decimal(v["total_fees"])
        for k, p in v["positions"].items():
            pos = self.ledger.position(k)
            pos.qty, pos.avg_entry = Decimal(p["qty"]), Decimal(p["avg_entry"])
            pos.realized_pnl, pos.fees = Decimal(p["realized_pnl"]), Decimal(p["fees"])
        self.day = date.fromisoformat(v["day"])
        self.day_start_equity = Decimal(v["day_start_equity"])
        self.equity_peak = Decimal(v["equity_peak"])
        self.consecutive_losses = int(v["consecutive_losses"])
        self.week = v.get("week", "")
        self.week_start_equity = Decimal(v.get("week_start_equity", v["day_start_equity"]))
        self.last_loss_at = datetime.fromisoformat(v["last_loss_at"]) if v.get("last_loss_at") else None

    async def _restore_resting(self) -> None:
        async with self.Session() as s:
            rows = (await s.scalars(select(OrderRow).where(
                OrderRow.account_id == self.account_id,
                OrderRow.status.in_(["new", "partially_filled"]), OrderRow.type == "limit"))).all()
        for row in rows:
            ro = RestingOrder(order_id=row.id, side=Side(row.side), price=row.price,
                              remaining=row.qty - row.filled_qty)
            self.resting.setdefault(f"{row.venue}:{row.symbol}", []).append((ro, row))

    async def _save_ledger(self, s) -> None:
        from sqlalchemy.dialects.postgresql import insert
        assert self.ledger
        value = {
            "balance": str(self.ledger.balance), "total_fees": str(self.ledger.total_fees),
            "positions": {k: {"qty": str(p.qty), "avg_entry": str(p.avg_entry),
                              "realized_pnl": str(p.realized_pnl), "fees": str(p.fees)}
                          for k, p in self.ledger.positions.items()},
            "day": self.day.isoformat(), "day_start_equity": str(self.day_start_equity),
            "equity_peak": str(self.equity_peak), "consecutive_losses": self.consecutive_losses,
            "week": self.week, "week_start_equity": str(self.week_start_equity),
            "last_loss_at": self.last_loss_at.isoformat() if self.last_loss_at else None,
        } | self._extra_state()
        await s.execute(insert(SystemState).values(key=f"ledger:{self.account_id}", value=value)
                        .on_conflict_do_update(index_elements=["key"], set_={"value": value,
                                               "updated_at": datetime.now(UTC)}))

    def _extra_state(self) -> dict[str, Any]:
        return {}

    async def instrument(self, venue: str, symbol: str) -> Instrument | None:
        key = f"{venue}:{symbol}"
        if key not in self.instruments:
            raw = await self.bus.get_json(f"md:instrument:{venue}:{symbol}")
            if raw is None:
                return None
            self.instruments[key] = Instrument.model_validate(raw)
        return self.instruments[key]

    async def book(self, venue: str, symbol: str) -> OrderBook | None:
        raw = await self.bus.get_json(S.book_key(venue, symbol))
        return OrderBook.model_validate(raw) if raw else None

    # ---- orders ---------------------------------------------------------------------

    async def handle_approved(self, data: dict[str, Any]) -> None:
        order = OrderRequest.model_validate(data["order"])
        qty = Decimal(data["approved_qty"])
        if not verify_token(self.secret, data["token"], order.client_order_id, order.side, qty):
            log.error("invalid_token", coid=order.client_order_id)
            await self._event(order.client_order_id, "rejected", "invalid or expired risk approval token",
                              order=order)
            return
        if (await get_kill_switch(self.bus))["on"]:
            await self._event(order.client_order_id, "rejected", "kill switch engaged", order=order)
            return
        async with self.Session() as s:
            if await s.scalar(select(OrderRow.id).where(OrderRow.client_order_id == order.client_order_id)):
                log.warning("duplicate_order_ignored", coid=order.client_order_id)
                return
        await asyncio.sleep(self.cfg.paper_latency_ms / 1000)  # simulated round-trip
        await self.execute(order, qty, requested=Decimal(data["requested_qty"]))

    async def execute(self, order: OrderRequest, qty: Decimal, requested: Decimal,
                      close_reason: str | None = None) -> None:
        assert self.ledger
        venue, sym = order.venue.value, order.symbol
        inst = await self.instrument(venue, sym)
        now = datetime.now(UTC)
        row = OrderRow(
            id=uuid.uuid4(), client_order_id=order.client_order_id, account_id=self.account_id,
            venue=venue, symbol=sym, side=order.side.value, type=order.type.value, qty=qty,
            requested_qty=requested, price=order.price, stop_loss=order.stop_loss,
            take_profit=order.take_profit, reduce_only=order.reduce_only, status="new",
            source=order.source, decision_id=order.decision_id,
        )
        try:
            if inst is None:
                raise PaperRejected("unknown instrument")
            if order.reduce_only:
                held = self.ledger.position(f"{venue}:{sym}").qty
                if held == 0 or (held > 0) == (order.side is Side.BUY):
                    raise PaperRejected("reduce-only order would not reduce a position")
                qty = min(qty, abs(held))
            fills, remaining = execute_on_arrival(
                side=order.side, order_type=order.type, qty=qty, limit_price=order.price,
                book=await self.book(venue, sym), instrument=inst, now=now,
            )
        except PaperRejected as e:
            row.status, row.reject_reason = "rejected", str(e)
            async with self.Session() as s:
                s.add(row)
                await s.commit()
            await self._event(order.client_order_id, "rejected", str(e), order=order)
            return

        async with self.lock:
            async with self.Session() as s:
                s.add(row)
                await s.flush()
                await self._apply_fills(s, row, order.side, fills, inst, order, close_reason)
                if remaining > 0:
                    if order.type is OrderType.LIMIT:
                        row.status = "partially_filled" if fills else "new"
                        ro = RestingOrder(order_id=row.id, side=order.side, price=order.price, remaining=remaining)
                        self.resting.setdefault(f"{venue}:{sym}", []).append((ro, row))
                    else:
                        row.status = "partially_filled" if fills else "canceled"
                        row.reject_reason = "insufficient visible liquidity; remainder canceled"
                else:
                    row.status = "filled"
                await self._save_ledger(s)
                await s.commit()
        await self._event(order.client_order_id, row.status, row.reject_reason, order=order, row=row)
        await self.publish_portfolio()

    async def _apply_fills(self, s, row: OrderRow, side: Side, fills: list[SimFill], inst: Instrument,
                           order: OrderRequest | None, close_reason: str | None) -> None:
        assert self.ledger
        key = f"{row.venue}:{row.symbol}"
        for f in fills:
            before = self.ledger.position(key).qty
            res = self.ledger.apply_fill(key, side, f.qty, f.price, f.fee)
            s.add(FillRow(order_id=row.id, ts=f.ts, price=f.price, qty=f.qty, fee=f.fee,
                          fee_currency="USDT", liquidity=f.liquidity, slippage_bps=f.slippage_bps,
                          realized_pnl=res.realized_pnl))
            await self._update_position_rows(s, key, row, before, f, res, order, close_reason)
        if fills:
            row.filled_qty = (row.filled_qty or Decimal(0)) + sum((f.qty for f in fills), Decimal(0))
            row.avg_price = vwap(fills)

    async def _update_position_rows(self, s, key, row, before, f: SimFill, res, order, close_reason) -> None:
        assert self.ledger
        pos = self.ledger.position(key)
        open_row = await s.scalar(select(PositionRow).where(
            PositionRow.account_id == self.account_id, PositionRow.venue == row.venue,
            PositionRow.symbol == row.symbol, PositionRow.closed_at.is_(None)))
        if open_row is not None:
            open_row.fees += f.fee
            open_row.realized_pnl += res.realized_pnl
            if res.closed_qty > 0 and (pos.qty == 0 or (pos.qty > 0) != (before > 0)):
                open_row.closed_at, open_row.exit_price = f.ts, f.price
                open_row.close_reason = close_reason or (
                    ("agent_exit" if order.source == "agent:exit" else "manual") if order else "system")
                net = open_row.realized_pnl - open_row.fees
                self.consecutive_losses = self.consecutive_losses + 1 if net < 0 else 0
                if net < 0:
                    self.last_loss_at = f.ts
                if open_row.decision_id is not None and closed_by_hand(row.source):
                    try:
                        until = await start_pause(self.bus, MAIN, row.symbol)
                        log.info("manual_pause", symbol=row.symbol, until=until.isoformat())
                    except Exception as e:  # the close itself must be booked whatever happens to the pause
                        log.error("manual_pause_failed", symbol=row.symbol, error=str(e))
                open_row = None
            else:
                open_row.qty, open_row.avg_entry = abs(pos.qty), pos.avg_entry
        if pos.qty != 0 and open_row is None:
            s.add(PositionRow(
                account_id=self.account_id, venue=row.venue, symbol=row.symbol,
                side="buy" if pos.qty > 0 else "sell", qty=abs(pos.qty), avg_entry=pos.avg_entry,
                stop_loss=order.stop_loss if order else None, take_profit=order.take_profit if order else None,
                fees=f.fee if res.opened_qty == f.qty else Decimal(0), opened_at=f.ts,
                source=row.source, decision_id=row.decision_id,
            ))
        elif open_row is not None and order is not None and not order.reduce_only:
            if order.stop_loss is not None:
                open_row.stop_loss = order.stop_loss
            if order.take_profit is not None:
                open_row.take_profit = order.take_profit

    async def _event(self, coid: str, status: str, reason: str | None, order: OrderRequest | None = None,
                     row: OrderRow | None = None) -> None:
        payload: dict[str, Any] = {"client_order_id": coid, "status": status, "reason": reason}
        if order is not None:
            payload |= {"symbol": order.symbol, "venue": order.venue.value, "side": order.side.value,
                        "source": order.source}
        if row is not None:
            payload |= {"order_id": str(row.id), "filled_qty": str(row.filled_qty),
                        "avg_price": str(row.avg_price) if row.avg_price else None}
        await self.bus.publish(S.ORDER_EVENTS, payload, kind="order")

    async def handle_cancel(self, data: dict[str, Any]) -> None:
        coid = data["client_order_id"]
        for _key, items in self.resting.items():
            for ro, row in list(items):
                if row.client_order_id == coid:
                    items.remove((ro, row))
                    await self._set_status(row.id, "canceled", "canceled by " + data.get("actor", "user"))
                    await self._event(coid, "canceled", None)
                    return

    async def cancel_all(self, reason: str) -> None:
        for items in self.resting.values():
            for _ro, row in items:
                await self._set_status(row.id, "canceled", reason)
                await self._event(row.client_order_id, "canceled", reason)
            items.clear()

    async def _set_status(self, order_id: uuid.UUID, status: str, reason: str | None) -> None:
        async with self.Session() as s:
            await s.execute(update(OrderRow).where(OrderRow.id == order_id)
                            .values(status=status, reject_reason=reason))
            await s.commit()

    # ---- market events --------------------------------------------------------------

    async def on_trade(self, t: Trade) -> None:
        key = f"{t.venue.value}:{t.symbol}"
        self.marks[key] = t.price
        inst = await self.instrument(t.venue.value, t.symbol)
        if inst is None:
            return
        for ro, row in list(self.resting.get(key, [])):
            fill = match_resting(ro, t, inst)
            if fill is None:
                continue
            async with self.lock:
                async with self.Session() as s:
                    db_row = await s.get(OrderRow, row.id)
                    await self._apply_fills(s, db_row, ro.side, [fill], inst, None, None)
                    db_row.filled_qty = db_row.qty - ro.remaining
                    db_row.status = "filled" if ro.remaining == 0 else "partially_filled"
                    await self._save_ledger(s)
                    await s.commit()
            if ro.remaining == 0:
                self.resting[key].remove((ro, row))
            await self._event(row.client_order_id, db_row.status, None, row=db_row)
            await self.publish_portfolio()
        await self.check_protective(key, t)

    async def check_protective(self, key: str, t: Trade) -> None:
        assert self.ledger
        pos = self.ledger.position(key)
        if pos.qty == 0:
            return
        async with self.Session() as s:
            prow = await s.scalar(select(PositionRow).where(
                PositionRow.account_id == self.account_id, PositionRow.venue == t.venue.value,
                PositionRow.symbol == t.symbol, PositionRow.closed_at.is_(None)))
        if prow is None:
            return
        long = pos.qty > 0
        reason = None
        if prow.stop_loss is not None and ((long and t.price <= prow.stop_loss) or
                                           (not long and t.price >= prow.stop_loss)):
            reason = "stop_loss"
        elif prow.take_profit is not None and ((long and t.price >= prow.take_profit) or
                                               (not long and t.price <= prow.take_profit)):
            reason = "take_profit"
        if reason:
            await self.close_position(t.venue.value, t.symbol, reason)

    async def close_position(self, venue: str, symbol: str, reason: str) -> None:
        assert self.ledger
        pos = self.ledger.position(f"{venue}:{symbol}")
        if pos.qty == 0:
            return
        order = OrderRequest(account_id=self.account_id, venue=venue, symbol=symbol,
                             side=Side.SELL if pos.qty > 0 else Side.BUY, qty=abs(pos.qty),
                             reduce_only=True, source=f"system:{reason}")
        log.info("protective_close", symbol=symbol, reason=reason)
        await self.execute(order, abs(pos.qty), abs(pos.qty), close_reason=reason)

    # ---- auto breakeven (set by the person per position) ---------------------------------

    async def auto_breakeven(self, marks: dict[str, Decimal]) -> None:
        """Once the mark reaches a position's trigger, move its stop to the stored breakeven price.

        Rules live in the Redis hash ``S.AUTO_BE`` (set from the terminal). A stop only gets tighter; the rule is
        removed once applied or when its position is gone. The exchange engine pushes the new stop to Bybit on its
        next protection sync.
        """
        rules = await self.bus.r.hgetall(S.AUTO_BE)
        for pid_raw, raw in rules.items():
            pid = pid_raw.decode() if isinstance(pid_raw, bytes) else pid_raw
            try:
                rule = json.loads(raw)
                mark = marks.get(f"{rule['venue']}:{rule['symbol']}")
                async with self.Session() as s:
                    row = await s.get(PositionRow, uuid.UUID(pid))
                    if row is None or row.closed_at is not None:
                        await self.bus.r.hdel(S.AUTO_BE, pid)
                        continue
                    if not mark:
                        continue
                    long, trigger, stop = row.side == "buy", Decimal(rule["trigger"]), Decimal(rule["stop"])
                    if (mark < trigger) if long else (mark > trigger):
                        continue
                    tighter = row.stop_loss is None or ((stop > row.stop_loss) if long else (stop < row.stop_loss))
                    valid = (mark > stop) if long else (mark < stop)
                    if tighter and valid:
                        before = str(row.stop_loss)
                        row.stop_loss = stop
                        s.add(AuditLogRow(actor="user:auto_breakeven", action="position_protect", target=pid,
                                          before={"stop_loss": before}, after={"stop_loss": str(stop)}))
                        await s.commit()
                        log.info("auto_breakeven", symbol=row.symbol, stop=str(stop), mark=str(mark))
                    await self.bus.r.hdel(S.AUTO_BE, pid)
            except Exception as e:  # one bad rule must not stop the loop
                log.warning("auto_breakeven_failed", position=pid, error=str(e))

    # ---- portfolio ------------------------------------------------------------------

    async def refresh_marks(self) -> None:
        assert self.ledger
        for key, pos in self.ledger.positions.items():
            if pos.qty == 0:
                continue
            venue, sym = key.split(":", 1)
            mark = await self.bus.get_json(S.mark_key(venue, sym))
            if mark and mark.get("mark_price"):
                self.marks[key] = Decimal(mark["mark_price"])

    async def publish_portfolio(self) -> dict[str, Any]:
        assert self.ledger
        equity = self.ledger.equity(self.marks)
        now = datetime.now(UTC)
        today = now.date()
        if today != self.day:
            self.day, self.day_start_equity = today, equity
        iso = now.isocalendar()
        week = f"{iso.year}-W{iso.week:02d}"
        if week != self.week:
            self.week, self.week_start_equity = week, equity
        self.equity_peak = max(self.equity_peak, equity)
        positions = {}
        upnl = Decimal(0)
        net_exposure = Decimal(0)
        for k, p in self.ledger.positions.items():
            if p.qty == 0:
                continue
            mark = self.marks.get(k)
            u = p.unrealized(mark) if mark else Decimal(0)
            upnl += u
            net_exposure += p.qty * (mark or p.avg_entry)
            positions[k] = {"qty": str(p.qty), "avg_entry": str(p.avg_entry),
                            "mark": str(mark) if mark else None, "unrealized_pnl": str(u),
                            "realized_pnl": str(p.realized_pnl)}
        realized = sum((p.realized_pnl for p in self.ledger.positions.values()), Decimal(0))
        state = {
            "account_id": str(self.account_id), "mode": "paper", "ts": datetime.now(UTC).isoformat(),
            "starting_balance": str(self.ledger.starting_balance), "balance": str(self.ledger.balance),
            "equity": str(equity), "unrealized_pnl": str(upnl), "realized_pnl": str(realized),
            "fees": str(self.ledger.total_fees), "gross_exposure": str(self.ledger.gross_exposure(self.marks)),
            "open_positions": self.ledger.open_position_count(), "positions": positions,
            "day_start_equity": str(self.day_start_equity), "equity_peak": str(self.equity_peak),
            "consecutive_losses": self.consecutive_losses,
            "week_start_equity": str(self.week_start_equity), "net_exposure": str(net_exposure),
            "last_loss_at": self.last_loss_at.isoformat() if self.last_loss_at else None,
        }
        await self.bus.set_json(S.portfolio_key(str(self.account_id)), state)
        await self.bus.r.set(S.DEFAULT_ACCOUNT, str(self.account_id))
        await self.bus.publish(S.PORTFOLIO, state, kind="portfolio", maxlen=5000)
        return state

    async def portfolio_loop(self) -> None:
        n = 0
        while True:
            await asyncio.sleep(1)
            try:
                await self.refresh_marks()
                await self.auto_breakeven({k: v for k, v in self.marks.items()})
                st = await self.publish_portfolio()
                n += 1
                if n % 60 == 0:
                    async with self.Session() as s:
                        s.add(BalanceSnapshotRow(
                            account_id=self.account_id, ts=datetime.now(UTC), balance=Decimal(st["balance"]),
                            equity=Decimal(st["equity"]), unrealized_pnl=Decimal(st["unrealized_pnl"]),
                            realized_pnl_total=Decimal(st["realized_pnl"]), fees_total=Decimal(st["fees"]),
                            gross_exposure=Decimal(st["gross_exposure"])))
                        await self._save_ledger(s)
                        await s.commit()
            except Exception as e:
                log.error("portfolio_loop_failed", error=str(e))

    # ---- loops ----------------------------------------------------------------------

    async def consume_orders(self) -> None:
        streams = [S.ORDER_APPROVED, "orders.control"]
        async for stream, msg_id, kind, data in self.bus.consume(streams, GROUP, "exec-1"):
            try:
                if stream == S.ORDER_APPROVED:
                    await self.handle_approved(data)
                elif kind == "cancel":
                    await self.handle_cancel(data)
                elif kind == "cancel_all":
                    await self.cancel_all(data.get("reason", "cancel all"))
                elif kind == "flatten":
                    for key, pos in list(self.ledger.positions.items()):
                        if pos.qty != 0:
                            v, sym = key.split(":", 1)
                            await self.close_position(v, sym, data.get("reason", "flatten"))
            except Exception as e:
                log.error("order_handling_failed", error=str(e), data=str(data)[:300])
            finally:
                await self.bus.ack(stream, GROUP, msg_id)

    async def consume_trades(self) -> None:
        async for _, _, data in self.bus.tail([S.MD_TRADES]):
            try:
                await self.on_trade(Trade.model_validate(data))
            except Exception as e:
                log.error("trade_handling_failed", error=str(e))

    async def run(self) -> None:
        await self.bootstrap()
        await asyncio.gather(self.consume_orders(), self.consume_trades(), self.portfolio_loop())


def main() -> None:
    setup_logging("execution")
    mode = get_settings().execution_mode
    if mode == "bybit_demo":
        from services.execution.exchange import ExchangeExecutionService

        stall.run(ExchangeExecutionService().run())
    elif mode == "paper":
        stall.run(ExecutionService().run())
    else:
        raise SystemExit(f"unknown EXECUTION_MODE={mode!r} (paper | bybit_demo)")


if __name__ == "__main__":
    main()
