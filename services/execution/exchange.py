"""Execution on the Bybit **demo trading** account (virtual money) — ``EXECUTION_MODE=bybit_demo``.

Same contract as the paper engine (risk-token check, idempotency, kill switch, the same DB rows, order events
and portfolio state), but the exchange is the source of truth:

* Limit orders (Strategy Lab strategies that enter at a level, e.g. sa_msb_ob_cf) rest on Bybit until the end
  of the bar they were placed for; ``check_limits`` books fills and cancels the rest. One per symbol.
* Approved orders are sent to Bybit as market orders (``orderLinkId`` = our ``client_order_id``); the real fill
  price, quantity and fee come back from Bybit.
* Stop-loss / take-profit live on the exchange (``/v5/position/trading-stop``) and are re-synced every loop from
  the open position row, so trailing-stop moves by the Exit agent and manual edits reach Bybit. A restart
  between entry and stop is covered by the same loop.
* Backup: if the mark price crosses a stop / take-profit while Bybit still shows the position, the engine closes it.
* Positions that change on Bybit without our order (exchange SL/TP, liquidation, manual close in the app) are
  booked as fills from ``/v5/position/closed-pnl``.
* Balance, equity, unrealized PnL and positions in the portfolio state come from the Bybit wallet, so risk
  limits and sizing use the demo balance.

Only ``api-demo.bybit.com`` is reachable through ``BybitDemoClient``.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Any

import structlog
from sqlalchemy import select
from swarm_core.adapters.bybit.demo import BybitDemoClient, BybitDemoError
from swarm_core.bus import streams as S
from swarm_core.db.models import Account, BalanceSnapshotRow, OrderRow, PositionRow, RiskEventRow, SystemState
from swarm_core.domain.models import OrderRequest, OrderType, Side
from swarm_core.paper.ledger import Ledger
from swarm_core.paper.matching import SimFill

from services.execution.main import ExecutionService

log = structlog.get_logger("execution.bybit_demo")
DEMO_ACCOUNT = "bybit-demo"
VENUE = "bybit"
FINAL = {"Filled", "PartiallyFilledCanceled", "Cancelled", "Rejected", "Deactivated"}
PROTECT_RETRY_S = 60
EQUITY_BASIS = "usdt"  # portfolio equity = USDT equity of the unified account
INFLIGHT_RECHECK_S = 10  # unconfirmed orders older than this are looked up on Bybit by the loop
EXTERNAL_FILL_WAIT_S = 60  # wait this long for Bybit to list an exchange-side fill before using the mark
MISMATCH_LOOPS = 2  # consecutive loops a position must differ before it is booked as an exchange-side change
LIMIT_DEFAULT_TTL = timedelta(minutes=5)  # a limit order without expires_at rests one 5m bar
LIMIT_LOST_AFTER = timedelta(minutes=2)  # past its time and still unknown to Bybit: it was never placed
BACKUP_CROSS = Decimal("0.001")  # mark must be 0.1% beyond the stop before the backup close fires


def _d(v: Any) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else Decimal(0)


def to_tick(price: Decimal | None, tick: Decimal) -> Decimal | None:
    if price is None or tick <= 0:
        return price
    return (price / tick).to_integral_value(rounding=ROUND_HALF_UP) * tick


def to_lot(qty: Decimal, lot: Decimal) -> Decimal:
    return (qty / lot).to_integral_value(rounding=ROUND_DOWN) * lot if lot > 0 else qty


def close_reason_for(long: bool, exit_price: Decimal, sl: Decimal | None, tp: Decimal | None) -> str:
    """Name an exchange-side close by the protective level it is nearest to (0.3% tolerance)."""
    tol = Decimal("0.003")
    if sl is not None and ((long and exit_price <= sl * (1 + tol)) or (not long and exit_price >= sl * (1 - tol))):
        return "stop_loss"
    if tp is not None and ((long and exit_price >= tp * (1 - tol)) or (not long and exit_price <= tp * (1 + tol))):
        return "take_profit"
    return "exchange"


def backup_trigger(long: bool, mark: Decimal, sl: Decimal | None, tp: Decimal | None) -> str | None:
    lo, hi = 1 - BACKUP_CROSS, 1 + BACKUP_CROSS
    if sl is not None and ((long and mark <= sl * lo) or (not long and mark >= sl * hi)):
        return "stop_loss"
    if tp is not None and ((long and mark >= tp * hi) or (not long and mark <= tp * lo)):
        return "take_profit"
    return None


class ExchangeExecutionService(ExecutionService):
    def __init__(self) -> None:
        super().__init__()
        self.ex = BybitDemoClient(self.cfg.bybit_demo_api_key or "", self.cfg.bybit_demo_api_secret or "")
        self.wallet: dict[str, Decimal] = {}
        self.ex_pos: dict[str, dict[str, Any]] = {}
        self.busy: set[str] = set()  # symbols with an order in flight: the sync loop leaves them alone
        self.leverage_set: set[str] = set()
        self.protect_tried: dict[str, tuple[str, float]] = {}
        self.mismatch: dict[str, int] = {}
        self.pending_external: dict[str, datetime] = {}
        self.order_seq = 0  # bumped when an order starts and ends
        self.resting: dict[str, tuple[str, datetime]] = {}  # limit orders on Bybit: coid -> (symbol, cancel at)

    # ---- bootstrap ------------------------------------------------------------------

    async def bootstrap(self) -> None:
        self.wallet = await self.ex.wallet()
        async with self.Session() as s:
            acc = await s.scalar(select(Account).where(Account.name == DEMO_ACCOUNT))
            if acc is None:
                acc = Account(name=DEMO_ACCOUNT, venue=VENUE, mode="demo", starting_balance=self.wallet["equity"])
                s.add(acc)
                await s.commit()
            self.account_id = acc.id
            state = await s.get(SystemState, f"ledger:{acc.id}")
        self.ledger = Ledger(starting_balance=acc.starting_balance)
        if state:
            self._restore(state.value)
        if not state or state.value.get("equity_basis") != EQUITY_BASIS:
            # first start, or limits were tracked on another equity figure: start the counters from now
            eq = self.wallet["equity"]
            self.day_start_equity = self.equity_peak = self.week_start_equity = eq
            self.ledger.starting_balance = eq
            async with self.Session() as s:
                row = await s.get(Account, self.account_id)
                row.starting_balance = eq
                await self._save_ledger(s)
                await s.commit()
        await self.refresh_exchange()
        await self.recover_inflight()
        await self.publish_portfolio()
        log.info("bootstrap", account=str(self.account_id), equity=str(self.wallet["equity"]),
                 open_on_exchange=len(self.ex_pos))

    async def refresh_exchange(self) -> None:
        self.wallet = await self.ex.wallet()
        out = {}
        for p in await self.ex.positions():
            size = _d(p["size"]) * (1 if p["side"] == "Buy" else -1)
            out[p["symbol"]] = {"qty": size, "avg": _d(p.get("avgPrice")), "mark": _d(p.get("markPrice")),
                                "upnl": _d(p.get("unrealisedPnl")), "value": _d(p.get("positionValue")),
                                "sl": _d(p.get("stopLoss")) or None, "tp": _d(p.get("takeProfit")) or None}
            if out[p["symbol"]]["mark"] > 0:
                self.marks[f"{VENUE}:{p['symbol']}"] = out[p["symbol"]]["mark"]
        self.ex_pos = out

    # ---- orders ---------------------------------------------------------------------

    async def execute(self, order: OrderRequest, qty: Decimal, requested: Decimal,
                      close_reason: str | None = None) -> None:
        assert self.ledger
        sym = order.symbol
        row = OrderRow(
            id=uuid.uuid4(), client_order_id=order.client_order_id, account_id=self.account_id,
            venue=order.venue.value, symbol=sym, side=order.side.value, type=order.type.value, qty=qty,
            requested_qty=requested, price=order.price, stop_loss=order.stop_loss,
            take_profit=order.take_profit, reduce_only=order.reduce_only, status="new",
            source=order.source, decision_id=order.decision_id,
        )
        inst = await self.instrument(VENUE, sym)
        reason = None
        if order.venue.value != VENUE:
            reason = "this account trades on Bybit only (set AGENT_VENUE=bybit)"
        elif order.type is OrderType.LIMIT and (order.price is None or order.reduce_only):
            reason = "limit orders need a price and cannot be reduce-only"
        elif order.type is OrderType.LIMIT and self.ex_pos.get(sym, {}).get("qty", Decimal(0)) != 0:
            reason = "a position is already open on this symbol"
        elif inst is None:
            reason = "unknown instrument"
        if reason is None:
            assert inst
            if order.reduce_only:
                held = self.ex_pos.get(sym, {}).get("qty", Decimal(0))
                if held == 0 or (held > 0) == (order.side is Side.BUY):
                    reason = "reduce-only order would not reduce a position"
                qty = min(qty, abs(held))
            qty = to_lot(qty, inst.lot_size)
            if reason is None and qty < inst.min_qty:
                reason = f"qty below Bybit minimum {inst.min_qty}"
        if reason:
            await self._reject(row, order, reason)
            return
        row.qty = qty
        async with self.Session() as s:  # persisted before sending: a crash mid-order is recovered at bootstrap
            s.add(row)
            await s.commit()
        self.busy.add(sym)
        self.order_seq += 1
        try:
            if not order.reduce_only and sym not in self.leverage_set:
                await self.ex.set_leverage(sym, self.cfg.bybit_demo_leverage)
                self.leverage_set.add(sym)
            side = "Buy" if order.side is Side.BUY else "Sell"
            if order.type is OrderType.LIMIT:
                await self._place_limit(row, order, inst, side)
                return
            if not order.reduce_only:  # a resting limit must not fill on top of the position this order opens
                for coid, (s2, _) in list(self.resting.items()):
                    if s2 == sym:
                        await self._cancel_limit(coid, sym, "a market order opens a position on this symbol")
            try:
                await self.ex.market(sym, side, qty, order.reduce_only, order.client_order_id,
                                     to_tick(order.stop_loss, inst.tick_size),
                                     to_tick(order.take_profit, inst.tick_size))
            except BybitDemoError as e:  # Bybit answered and refused: definitely not placed
                await self._set_status(row.id, "rejected", f"Bybit: {e.msg} ({e.code})")
                await self._event(order.client_order_id, "rejected", f"Bybit: {e.msg} ({e.code})", order=order)
                return
            except Exception as e:  # timeout / 5xx: the order may or may not exist; look it up below
                log.warning("order_send_ambiguous", coid=order.client_order_id, error=str(e))
            info = await self._wait_order(sym, order.client_order_id)
            if not info or info.get("orderStatus") not in FINAL:
                log.warning("order_unconfirmed", coid=order.client_order_id)  # stays "new"; the loop re-checks it
                await self._event(order.client_order_id, "new", "waiting for Bybit confirmation", order=order)
                return
            row = await self._finish(row, order, info, close_reason)
        finally:
            self.busy.discard(sym)
            self.order_seq += 1
        await self._event(order.client_order_id, row.status, row.reject_reason, order=order, row=row)
        await self.publish_portfolio()

    async def _place_limit(self, row: OrderRow, order: OrderRequest, inst: Any, side: str) -> None:
        """One resting limit per symbol: a newer one replaces the older. Fills are booked by the loop."""
        sym = order.symbol
        for coid, (s2, _) in list(self.resting.items()):
            if s2 == sym:
                await self._cancel_limit(coid, sym, "replaced by a newer limit order")
        try:
            await self.ex.limit(sym, side, row.qty, to_tick(order.price, inst.tick_size), order.client_order_id,
                                to_tick(order.stop_loss, inst.tick_size), to_tick(order.take_profit, inst.tick_size))
        except BybitDemoError as e:
            await self._set_status(row.id, "rejected", f"Bybit: {e.msg} ({e.code})")
            await self._event(order.client_order_id, "rejected", f"Bybit: {e.msg} ({e.code})", order=order)
            return
        except Exception as e:  # ambiguous: track it anyway, the loop finds out and cancels it on time
            log.warning("limit_send_ambiguous", coid=order.client_order_id, error=str(e))
        until = order.expires_at or datetime.now(UTC) + LIMIT_DEFAULT_TTL
        self.resting[order.client_order_id] = (sym, until)
        log.info("limit_resting", coid=order.client_order_id, symbol=sym, price=str(order.price),
                 until=until.isoformat())
        await self._event(order.client_order_id, "new", "limit order resting on Bybit", order=order)

    async def _cancel_limit(self, coid: str, sym: str, why: str) -> None:
        try:
            await self.ex.cancel(sym, coid)
        except BybitDemoError as e:  # already filled or gone: the status check books what happened
            log.info("limit_cancel_refused", coid=coid, error=str(e))
        except Exception as e:
            log.warning("limit_cancel_failed", coid=coid, error=str(e))
            return
        log.info("limit_cancel", coid=coid, symbol=sym, reason=why)

    async def handle_cancel(self, data: dict[str, Any]) -> None:
        """Cancel one resting limit on Bybit (the paper version walks the paper order book instead)."""
        coid = data["client_order_id"]
        if coid in self.resting:
            sym, _ = self.resting[coid]
            self.resting[coid] = (sym, datetime.now(UTC))  # the loop re-cancels if Bybit did not take it
            await self._cancel_limit(coid, sym, "canceled by " + data.get("actor", "user"))

    async def cancel_all(self, reason: str) -> None:
        """«Стоп всё» / kill switch: take every resting limit off Bybit. The status loop books each one
        as canceled once Bybit confirms, and cancels again any that are still there."""
        now = datetime.now(UTC)
        for coid, (sym, _) in list(self.resting.items()):
            self.resting[coid] = (sym, now)
            await self._cancel_limit(coid, sym, reason)
        log.info("cancel_all", n=len(self.resting), reason=reason)

    async def check_limits(self) -> None:
        """Book filled limit orders, cancel the ones whose bar is over, and book those once Bybit confirms."""
        now = datetime.now(UTC)
        for coid, (sym, until) in list(self.resting.items()):
            try:
                info = await self.ex.order(sym, coid)
            except Exception as e:
                log.warning("limit_status_failed", coid=coid, error=str(e))
                continue
            if info is not None and info.get("orderStatus") in FINAL:
                await self._book_limit(coid, info)
            elif (info is not None and info.get("orderStatus") == "New"
                  and self.ex_pos.get(sym, {}).get("qty", Decimal(0)) != 0):
                await self._cancel_limit(coid, sym, "a position opened on this symbol")
            elif now >= until:
                await self._cancel_limit(coid, sym, "its bar is over")
                if now - until > LIMIT_LOST_AFTER and info is None:
                    self.resting.pop(coid, None)  # never reached Bybit
                    async with self.Session() as s:
                        row = await s.scalar(select(OrderRow).where(OrderRow.client_order_id == coid))
                        if row is not None and row.status == "new":
                            row.status, row.reject_reason = "canceled", "limit order not found on Bybit"
                            await s.commit()

    async def _book_limit(self, coid: str, info: dict[str, Any]) -> None:
        self.resting.pop(coid, None)
        async with self.Session() as s:
            row = await s.scalar(select(OrderRow).where(OrderRow.client_order_id == coid))
        if row is None or row.status != "new":
            return
        order = OrderRequest(client_order_id=row.client_order_id, account_id=row.account_id, venue=row.venue,
                             symbol=row.symbol, side=Side(row.side), type=OrderType.LIMIT, price=row.price,
                             qty=row.qty, stop_loss=row.stop_loss, take_profit=row.take_profit,
                             source=row.source, decision_id=row.decision_id)
        self.busy.add(row.symbol)
        self.order_seq += 1
        try:
            row = await self._finish(row, order, info, None)
        finally:
            self.busy.discard(row.symbol)
            self.order_seq += 1
        await self._event(coid, row.status, row.reject_reason, order=order, row=row)
        await self.publish_portfolio()

    async def _finish(self, row: OrderRow, order: OrderRequest, info: dict[str, Any] | None,
                      close_reason: str | None) -> OrderRow:
        """Book Bybit's fill report for a persisted order row, then put SL/TP on the exchange."""
        sym = row.symbol
        inst = await self.instrument(VENUE, sym)
        assert inst
        filled = _d(info.get("cumExecQty")) if info else Decimal(0)
        fills = []
        if filled > 0:
            price = _d(info.get("avgPrice"))
            book = await self.book(VENUE, sym)
            slip = Decimal(0)
            if book and book.bids and book.asks:
                mid = (book.bids[0].price + book.asks[0].price) / 2
                slip = ((price - mid) / mid * 10_000 * order.side.sign).quantize(Decimal("0.01"))
            liq = "maker" if order.type is OrderType.LIMIT else "taker"
            fills = [SimFill(price=price, qty=filled, fee=_d(info.get("cumExecFee")), liquidity=liq,
                             slippage_bps=slip, ts=datetime.now(UTC))]
        async with self.lock:
            async with self.Session() as s:
                db_row = await s.get(OrderRow, row.id)
                await self._apply_fills(s, db_row, order.side, fills, inst, order, close_reason)
                if filled >= db_row.qty:
                    db_row.status = "filled"
                elif filled > 0:
                    db_row.status, db_row.reject_reason = "partially_filled", "remainder canceled by Bybit"
                elif order.type is OrderType.LIMIT and info and info.get("orderStatus") == "Cancelled":
                    db_row.status, db_row.reject_reason = "canceled", "limit order not filled in its bar"
                else:
                    db_row.status = "rejected"
                    db_row.reject_reason = f"Bybit: {info.get('rejectReason') if info else 'no fill reported'}"
                await self._save_ledger(s)
                await s.commit()
        await self.refresh_exchange()
        if fills and not order.reduce_only:
            await self.sync_protection(sym)
        return db_row

    async def recover_inflight(self, min_age_s: float = 0) -> None:
        """Orders persisted but not confirmed (restart, timeout, slow fill): ask Bybit what happened to them."""
        cutoff = datetime.now(UTC).timestamp() - min_age_s
        async with self.Session() as s:
            rows = (await s.scalars(select(OrderRow).where(
                OrderRow.account_id == self.account_id, OrderRow.status == "new"))).all()
        for row in rows:
            if row.client_order_id in self.resting:
                continue  # check_limits owns it
            if row.type == OrderType.LIMIT.value:  # after a restart: watch it again, cancel it at once
                self.resting[row.client_order_id] = (row.symbol, datetime.now(UTC))
                continue
            if row.symbol in self.busy or row.created_at.timestamp() > cutoff:
                continue
            order = OrderRequest(client_order_id=row.client_order_id, account_id=row.account_id, venue=row.venue,
                                 symbol=row.symbol, side=Side(row.side), qty=row.qty, stop_loss=row.stop_loss,
                                 take_profit=row.take_profit, reduce_only=row.reduce_only, source=row.source,
                                 decision_id=row.decision_id)
            info = await self.ex.order(row.symbol, row.client_order_id)
            if info is None and row.created_at.timestamp() > datetime.now(UTC).timestamp() - 120:
                continue  # Bybit may not list it yet; give it two minutes before calling it lost
            if info is not None and info.get("orderStatus") not in FINAL:
                continue
            row = await self._finish(row, order, info, None)
            log.warning("inflight_recovered", coid=row.client_order_id, status=row.status)
            await self._event(row.client_order_id, row.status, row.reject_reason, order=order, row=row)

    async def _wait_order(self, sym: str, link_id: str) -> dict[str, Any] | None:
        info = None
        for _ in range(20):
            await asyncio.sleep(0.3)
            try:
                info = await self.ex.order(sym, link_id)
            except BybitDemoError as e:
                log.warning("order_status_failed", symbol=sym, error=str(e))
                continue
            if info and info.get("orderStatus") in FINAL:
                return info
        return info

    async def _reject(self, row: OrderRow, order: OrderRequest, reason: str) -> None:
        row.status, row.reject_reason = "rejected", reason
        async with self.Session() as s:
            s.add(row)
            await s.commit()
        await self._event(order.client_order_id, "rejected", reason, order=order)

    # ---- exchange-side changes, protection ------------------------------------------

    def _extra_state(self) -> dict[str, Any]:
        return {"equity_basis": EQUITY_BASIS}

    async def open_row(self, sym: str) -> PositionRow | None:
        async with self.Session() as s:
            return await s.scalar(select(PositionRow).where(
                PositionRow.account_id == self.account_id, PositionRow.venue == VENUE,
                PositionRow.symbol == sym, PositionRow.closed_at.is_(None)))

    async def sync_protection(self, sym: str) -> None:
        """Make the Bybit SL/TP equal the open position row's (rounded to the tick)."""
        prow = await self.open_row(sym)
        exp = self.ex_pos.get(sym)
        inst = await self.instrument(VENUE, sym)
        if prow is None or exp is None or inst is None:
            return
        sl, tp = to_tick(prow.stop_loss, inst.tick_size), to_tick(prow.take_profit, inst.tick_size)
        if (sl or None) == exp["sl"] and (tp or None) == exp["tp"]:
            return
        want = f"{sl}|{tp}"
        now = asyncio.get_running_loop().time()
        last = self.protect_tried.get(sym)
        if last and last[0] == want and now - last[1] < PROTECT_RETRY_S:
            return
        self.protect_tried[sym] = (want, now)
        try:
            await self.ex.trading_stop(sym, sl, tp)
            exp["sl"], exp["tp"] = sl, tp
            log.info("protection_set", symbol=sym, stop_loss=str(sl), take_profit=str(tp))
        except BybitDemoError as e:
            log.warning("protection_failed", symbol=sym, error=str(e))
            async with self.Session() as s:
                s.add(RiskEventRow(kind="protection_failed", details={
                    "account_id": str(self.account_id), "symbol": sym, "stop_loss": str(sl),
                    "take_profit": str(tp), "error": e.msg}))
                await s.commit()

    async def book_external(self, sym: str, ledger_qty: Decimal, ex_qty: Decimal) -> None:
        """Bybit position differs from ours without an order of ours: book the difference as a fill."""
        assert self.ledger
        inst = await self.instrument(VENUE, sym)
        if inst is None:
            return
        diff = ex_qty - ledger_qty
        side = Side.BUY if diff > 0 else Side.SELL
        qty = abs(diff)
        prow = await self.open_row(sym)
        reduced = abs(ex_qty) < abs(ledger_qty)
        price, fee, reason = None, None, None
        if reduced:
            got = await self.external_fill(sym, side, qty, prow)
            if got is None:
                first = self.pending_external.setdefault(sym, datetime.now(UTC))
                if (datetime.now(UTC) - first).total_seconds() < EXTERNAL_FILL_WAIT_S:
                    return  # Bybit hasn't listed the execution yet; the next loops try again
                log.error("external_fill_not_found", symbol=sym, qty=str(qty))  # booked at mark, marked provisional
            else:
                price, fee, reason = got
        self.pending_external.pop(sym, None)
        provisional = price is None
        if price is None:
            price = self.marks.get(f"{VENUE}:{sym}") or (prow.avg_entry if prow else Decimal(0))
        if fee is None:
            fee = qty * price * inst.fee_taker
        if reason is None:
            long = ledger_qty > 0
            reason = close_reason_for(long, price, prow.stop_loss if prow else None,
                                      prow.take_profit if prow else None) if ledger_qty != 0 else "exchange"
        if provisional:
            reason = f"{reason}?"[:32]
        if reduced and reason.startswith("exchange"):  # cut by hand on Bybit itself: followers keep their copy
            frac = None if ex_qty == 0 else str((qty / abs(ledger_qty)).quantize(Decimal("0.01")))
            await self.bus.r.hset(S.MANUAL_EXITS, f"{VENUE}:{sym}", S.dumps(
                {"at": datetime.now(UTC).isoformat(), "source": f"system:{reason}", "fraction": frac}))
        coid = f"ats-ex-{uuid.uuid4().hex[:20]}"
        row = OrderRow(id=uuid.uuid4(), client_order_id=coid, account_id=self.account_id, venue=VENUE, symbol=sym,
                       side=side.value, type="market", qty=qty, requested_qty=qty,
                       reduce_only=abs(ex_qty) < abs(ledger_qty),
                       status="filled", source=f"system:{reason}")
        fill = SimFill(price=price, qty=qty, fee=fee, liquidity="taker", slippage_bps=Decimal(0), ts=datetime.now(UTC))
        async with self.lock:
            async with self.Session() as s:
                s.add(row)
                await s.flush()
                await self._apply_fills(s, row, side, [fill], inst, None, reason)
                await self._save_ledger(s)
                await s.commit()
        log.info("external_change_booked", symbol=sym, qty=str(qty), price=str(price), reason=reason)
        await self._event(coid, "filled", reason, row=row)

    async def external_fill(self, sym: str, side: Side, qty: Decimal, prow: PositionRow | None
                            ) -> tuple[Decimal, Decimal, str] | None:
        """Price, fee and reason of a fill Bybit made on its own (stop / take-profit / liquidation / app)."""
        start = int(prow.opened_at.timestamp() * 1000) if prow else None
        want = "Buy" if side is Side.BUY else "Sell"
        execs = [e for e in await self.ex.executions(sym, start_ms=start)
                 if e.get("side") == want and e.get("execType", "Trade") in ("Trade", "BustTrade")
                 and not str(e.get("orderLinkId") or "").startswith("ats-")]
        if not execs:
            return None
        execs.sort(key=lambda e: int(e.get("execTime") or 0), reverse=True)
        picked, total, value, fee = [], Decimal(0), Decimal(0), Decimal(0)
        for e in execs:  # newest first, until the missing quantity is covered
            q = _d(e.get("execQty"))
            picked.append(e)
            total += q
            value += q * _d(e.get("execPrice"))
            fee += _d(e.get("execFee"))
            if total >= qty:
                break
        if total < qty:
            return None
        kind = str(picked[0].get("stopOrderType") or "")
        reason = ("stop_loss" if "StopLoss" in kind else "take_profit" if "TakeProfit" in kind
                  else "liquidation" if picked[0].get("execType") == "BustTrade" else "exchange")
        return value / total, fee, reason

    async def reconcile(self, seq_at_fetch: int) -> None:
        assert self.ledger
        if seq_at_fetch != self.order_seq:
            return  # an order started or finished while the exchange snapshot was taken: it may be stale
        for key, pos in list(self.ledger.positions.items()):
            venue, sym = key.split(":", 1)
            if venue != VENUE or sym in self.busy:
                continue
            ex_qty = self.ex_pos.get(sym, {}).get("qty", Decimal(0))
            if pos.qty == 0 and ex_qty == 0:
                continue
            if ex_qty != pos.qty:
                if pos.qty == 0:
                    continue  # a position we never opened (manual trade / unconfirmed order): leave it to recovery
                self.mismatch[sym] = self.mismatch.get(sym, 0) + 1
                if self.mismatch[sym] >= MISMATCH_LOOPS:
                    self.mismatch.pop(sym, None)
                    await self.book_external(sym, pos.qty, ex_qty if (ex_qty > 0) == (pos.qty > 0) else Decimal(0))
                continue
            self.mismatch.pop(sym, None)
            await self.sync_protection(sym)
            prow = await self.open_row(sym)
            mark = self.ex_pos[sym]["mark"]
            if prow is not None and mark > 0:
                hit = backup_trigger(pos.qty > 0, mark, prow.stop_loss, prow.take_profit)
                if hit:
                    log.warning("backup_close", symbol=sym, reason=hit, mark=str(mark))
                    await self.close_position(VENUE, sym, hit)

    # ---- portfolio ------------------------------------------------------------------

    async def publish_portfolio(self) -> dict[str, Any]:
        assert self.ledger
        now = datetime.now(UTC)
        equity = self.wallet.get("equity", Decimal(0))
        if now.date() != self.day:
            self.day, self.day_start_equity = now.date(), equity
        iso = now.isocalendar()
        week = f"{iso.year}-W{iso.week:02d}"
        if week != self.week:
            self.week, self.week_start_equity = week, equity
        self.equity_peak = max(self.equity_peak, equity)
        positions, gross, net = {}, Decimal(0), Decimal(0)
        for sym, p in self.ex_pos.items():
            key = f"{VENUE}:{sym}"
            val = abs(p["qty"]) * (p["mark"] or p["avg"])
            gross += val
            net += val if p["qty"] > 0 else -val
            positions[key] = {"qty": str(p["qty"]), "avg_entry": str(p["avg"]), "mark": str(p["mark"]),
                              "unrealized_pnl": str(p["upnl"]),
                              "realized_pnl": str(self.ledger.position(key).realized_pnl)}
        realized = sum((p.realized_pnl for p in self.ledger.positions.values()), Decimal(0))
        state = {
            "account_id": str(self.account_id), "mode": "demo", "venue": VENUE, "ts": now.isoformat(),
            "starting_balance": str(self.ledger.starting_balance), "balance": str(self.wallet.get("wallet", 0)),
            "account_equity": str(self.wallet.get("account_equity", 0)),
            "equity": str(equity), "available": str(self.wallet.get("available", 0)),
            "unrealized_pnl": str(self.wallet.get("upnl", 0)), "realized_pnl": str(realized),
            "fees": str(self.ledger.total_fees), "gross_exposure": str(gross), "open_positions": len(positions),
            "positions": positions, "day_start_equity": str(self.day_start_equity),
            "equity_peak": str(self.equity_peak), "consecutive_losses": self.consecutive_losses,
            "week_start_equity": str(self.week_start_equity), "net_exposure": str(net),
            "last_loss_at": self.last_loss_at.isoformat() if self.last_loss_at else None,
        }
        await self.bus.set_json(S.portfolio_key(str(self.account_id)), state)
        await self.bus.r.set(S.DEFAULT_ACCOUNT, str(self.account_id))
        await self.bus.publish(S.PORTFOLIO, state, kind="portfolio", maxlen=5000)
        return state

    async def portfolio_loop(self) -> None:
        n = 0
        while True:
            await asyncio.sleep(2)
            try:
                seq = self.order_seq
                await self.refresh_exchange()
                await self.reconcile(seq)
                if self.resting:
                    await self.check_limits()
                await self.auto_breakeven({f"{VENUE}:{sym}": p["mark"] for sym, p in self.ex_pos.items()
                                           if p.get("mark")})
                if n % 5 == 0:
                    await self.recover_inflight(min_age_s=INFLIGHT_RECHECK_S)
                st = await self.publish_portfolio()
                n += 1
                if n % 30 == 0:
                    async with self.Session() as s:
                        s.add(BalanceSnapshotRow(
                            account_id=self.account_id, ts=datetime.now(UTC), balance=Decimal(st["balance"]),
                            equity=Decimal(st["equity"]), unrealized_pnl=Decimal(st["unrealized_pnl"]),
                            realized_pnl_total=Decimal(st["realized_pnl"]), fees_total=Decimal(st["fees"]),
                            gross_exposure=Decimal(st["gross_exposure"])))
                        await self._save_ledger(s)
                        await s.commit()
            except Exception as e:
                log.error("exchange_loop_failed", error=str(e))
                await asyncio.sleep(5)

    async def run(self) -> None:
        await self.bootstrap()
        await asyncio.gather(self.consume_orders(), self.portfolio_loop())
