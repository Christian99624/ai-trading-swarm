"""Deterministic pre-trade risk engine. No LLM, no network: pure checks on a snapshot.

Every order (manual or agent-generated, paper or live) passes ``evaluate``. An approved
order gets an HMAC approval token bound to its client_order_id, side, qty and expiry;
execution refuses any order without a valid token.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal
from enum import StrEnum

from swarm_core.domain.models import Instrument, OrderRequest, Side


class Verdict(StrEnum):
    APPROVE = "approve"
    REDUCE = "reduce"
    REJECT = "reject"


@dataclass(frozen=True)
class RiskLimits:
    risk_per_trade: Decimal = Decimal("0.01")  # fraction of equity lost if SL is hit
    daily_loss_limit: Decimal = Decimal("0.03")  # fraction of start-of-day equity
    max_drawdown: Decimal = Decimal("0.10")  # fraction of equity peak
    max_open_positions: int = 5
    max_exposure: Decimal = Decimal("3")  # gross notional / equity
    max_leverage: Decimal = Decimal("5")  # per position notional / equity
    max_consecutive_losses: int = 4
    max_price_deviation_bps: Decimal = Decimal("100")  # limit price vs mid
    require_stop_loss: bool = True
    max_book_age_s: float = 5.0
    max_broker_heartbeat_age_s: float = 10.0


@dataclass(frozen=True)
class RiskContext:
    equity: Decimal
    day_start_equity: Decimal
    equity_peak: Decimal
    open_positions: int
    gross_exposure: Decimal
    existing_position_qty: Decimal  # signed qty already held in this instrument
    consecutive_losses: int
    mid_price: Decimal | None
    book_age_s: float | None
    broker_heartbeat_age_s: float | None
    kill_switch: bool
    trading_enabled: bool = True


@dataclass(frozen=True)
class RuleResult:
    rule: str
    passed: bool
    detail: str


@dataclass
class RiskDecision:
    verdict: Verdict
    approved_qty: Decimal
    rules: list[RuleResult] = field(default_factory=list)
    reason: str = ""

    @property
    def approved(self) -> bool:
        return self.verdict in (Verdict.APPROVE, Verdict.REDUCE)


def _floor_lot(qty: Decimal, instrument: Instrument) -> Decimal:
    return (qty / instrument.lot_size).to_integral_value(rounding=ROUND_DOWN) * instrument.lot_size


def position_size_for_risk(
    equity: Decimal,
    risk_fraction: Decimal,
    entry: Decimal,
    stop: Decimal,
    instrument: Instrument,
) -> Decimal:
    """Qty such that hitting ``stop`` loses ``risk_fraction`` of equity (fees excluded)."""
    per_unit = abs(entry - stop)
    if per_unit == 0:
        return Decimal(0)
    return _floor_lot(equity * risk_fraction / per_unit, instrument)


def evaluate(
    order: OrderRequest,
    instrument: Instrument,
    ctx: RiskContext,
    limits: RiskLimits,
) -> RiskDecision:
    rules: list[RuleResult] = []

    def check(name: str, ok: bool, detail: str) -> bool:
        rules.append(RuleResult(name, ok, detail))
        return ok

    def reject(reason: str) -> RiskDecision:
        return RiskDecision(Verdict.REJECT, Decimal(0), rules, reason)

    # 1. system state -------------------------------------------------------------
    if not check("kill_switch", not ctx.kill_switch, "kill switch engaged" if ctx.kill_switch else "off"):
        return reject("kill switch engaged")
    if not check("trading_enabled", ctx.trading_enabled, str(ctx.trading_enabled)):
        return reject("trading disabled")
    hb_ok = (
        ctx.broker_heartbeat_age_s is not None
        and ctx.broker_heartbeat_age_s <= limits.max_broker_heartbeat_age_s
    )
    if not check("broker_connection", hb_ok, f"heartbeat age {ctx.broker_heartbeat_age_s}s"):
        return reject("broker connection not healthy")
    data_ok = ctx.book_age_s is not None and ctx.book_age_s <= limits.max_book_age_s and ctx.mid_price
    if not check("market_data_fresh", bool(data_ok), f"book age {ctx.book_age_s}s"):
        return reject("market data stale or missing")
    assert ctx.mid_price is not None

    reducing = ctx.existing_position_qty != 0 and (
        (ctx.existing_position_qty > 0) != (order.side is Side.BUY)
    ) and order.qty <= abs(ctx.existing_position_qty)

    # Orders that only reduce an existing position are always allowed through the
    # loss limits: blocking an exit would increase risk.
    if not reducing:
        # 2. account loss limits --------------------------------------------------
        daily_loss = (ctx.day_start_equity - ctx.equity) / ctx.day_start_equity
        if not check(
            "daily_loss_limit",
            daily_loss < limits.daily_loss_limit,
            f"today {daily_loss:.4f} vs limit {limits.daily_loss_limit}",
        ):
            return reject("daily loss limit reached")
        dd = (ctx.equity_peak - ctx.equity) / ctx.equity_peak
        if not check(
            "max_drawdown", dd < limits.max_drawdown, f"dd {dd:.4f} vs {limits.max_drawdown}"
        ):
            return reject("maximum drawdown reached")
        if not check(
            "consecutive_losses",
            ctx.consecutive_losses < limits.max_consecutive_losses,
            f"{ctx.consecutive_losses} in a row",
        ):
            return reject("too many consecutive losses")
        opens_new = ctx.existing_position_qty == 0
        if not check(
            "max_open_positions",
            not opens_new or ctx.open_positions < limits.max_open_positions,
            f"{ctx.open_positions} open",
        ):
            return reject("maximum open positions reached")

        # 3. stop loss --------------------------------------------------------------
        if limits.require_stop_loss:
            if not check("stop_loss_present", order.stop_loss is not None, str(order.stop_loss)):
                return reject("order has no stop loss")
        if order.stop_loss is not None:
            ref = order.price or ctx.mid_price
            wrong_side = (order.side is Side.BUY and order.stop_loss >= ref) or (
                order.side is Side.SELL and order.stop_loss <= ref
            )
            if not check("stop_loss_side", not wrong_side, f"sl {order.stop_loss} ref {ref}"):
                return reject("stop loss on the wrong side of entry")

    # 4. price sanity -----------------------------------------------------------------
    if order.price is not None:
        dev = abs(order.price - ctx.mid_price) / ctx.mid_price * Decimal(10_000)
        if not check(
            "price_deviation",
            dev <= limits.max_price_deviation_bps,
            f"{dev:.1f} bps from mid",
        ):
            return reject("limit price too far from market")

    qty = _floor_lot(order.qty, instrument)
    if not check("lot_size", qty >= instrument.min_qty, f"qty {qty} min {instrument.min_qty}"):
        return reject("quantity below minimum lot")

    if reducing:
        return RiskDecision(Verdict.APPROVE, qty, rules, "reduces existing position")

    # 5. sizing -----------------------------------------------------------------------
    verdict = Verdict.APPROVE
    entry = order.price or ctx.mid_price
    if order.stop_loss is not None:
        max_qty = position_size_for_risk(
            ctx.equity, limits.risk_per_trade, entry, order.stop_loss, instrument
        )
        ok = qty <= max_qty
        check("risk_per_trade", ok, f"qty {qty} max {max_qty}")
        if not ok:
            qty, verdict = max_qty, Verdict.REDUCE

    new_pos_notional = (abs(ctx.existing_position_qty) + qty) * entry
    lev_cap = _floor_lot(ctx.equity * limits.max_leverage / entry - abs(ctx.existing_position_qty), instrument)
    ok = new_pos_notional <= ctx.equity * limits.max_leverage
    check("max_leverage", ok, f"position notional {new_pos_notional:.2f}")
    if not ok:
        qty, verdict = min(qty, max(lev_cap, Decimal(0))), Verdict.REDUCE

    exp_room = ctx.equity * limits.max_exposure - ctx.gross_exposure
    ok = qty * entry <= exp_room
    check("max_exposure", ok, f"room {exp_room:.2f}")
    if not ok:
        qty, verdict = min(qty, _floor_lot(max(exp_room, Decimal(0)) / entry, instrument)), Verdict.REDUCE

    if qty < instrument.min_qty:
        rules.append(RuleResult("final_qty", False, f"{qty} after limits"))
        return reject("no room left within risk limits")

    return RiskDecision(verdict, qty, rules, "within limits" if verdict is Verdict.APPROVE else "size reduced")


# --- approval tokens -------------------------------------------------------------------


def _payload(client_order_id: str, side: Side, qty: Decimal, expires: int) -> bytes:
    return f"{client_order_id}|{side.value}|{qty.normalize()}|{expires}".encode()


def issue_token(secret: bytes, client_order_id: str, side: Side, qty: Decimal, ttl_s: int = 10) -> str:
    expires = int(time.time()) + ttl_s
    sig = hmac.new(secret, _payload(client_order_id, side, qty, expires), hashlib.sha256).hexdigest()
    return f"{expires}.{sig}"


def verify_token(secret: bytes, token: str, client_order_id: str, side: Side, qty: Decimal) -> bool:
    try:
        expires_s, sig = token.split(".", 1)
        expires = int(expires_s)
    except ValueError:
        return False
    if expires < int(time.time()):
        return False
    expected = hmac.new(secret, _payload(client_order_id, side, qty, expires), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)
