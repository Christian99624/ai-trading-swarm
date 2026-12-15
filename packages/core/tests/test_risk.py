from decimal import Decimal as D
from uuid import uuid4

from swarm_core.domain.models import OrderRequest, Side, Venue
from swarm_core.risk.engine import (
    RiskContext,
    RiskLimits,
    Verdict,
    evaluate,
    issue_token,
    position_size_for_risk,
    verify_token,
)

LIM = RiskLimits()


def ctx(**kw) -> RiskContext:
    base = dict(
        equity=D("10000"), day_start_equity=D("10000"), equity_peak=D("10000"),
        open_positions=0, gross_exposure=D("0"), existing_position_qty=D("0"),
        consecutive_losses=0, mid_price=D("100000"), book_age_s=0.5,
        broker_heartbeat_age_s=1.0, kill_switch=False,
    )
    base.update(kw)
    return RiskContext(**base)


def order(**kw) -> OrderRequest:
    base = dict(account_id=uuid4(), venue=Venue.BINANCE, symbol="BTCUSDT", side=Side.BUY,
                qty=D("0.05"), stop_loss=D("98000"))
    base.update(kw)
    return OrderRequest(**base)


def test_size_for_risk(btc):
    # 1% of 10k = 100 USDT; stop 2000 away -> 0.05 BTC
    assert position_size_for_risk(D("10000"), D("0.01"), D("100000"), D("98000"), btc) == D("0.05")


def test_approves_within_limits(btc):
    d = evaluate(order(), btc, ctx(), LIM)
    assert d.verdict is Verdict.APPROVE and d.approved_qty == D("0.05")


def test_reduces_oversized_order(btc):
    d = evaluate(order(qty=D("0.2")), btc, ctx(), LIM)
    assert d.verdict is Verdict.REDUCE and d.approved_qty == D("0.05")


def test_rejects_without_stop(btc):
    d = evaluate(order(stop_loss=None), btc, ctx(), LIM)
    assert d.verdict is Verdict.REJECT and "stop" in d.reason


def test_rejects_stop_on_wrong_side(btc):
    d = evaluate(order(stop_loss=D("101000")), btc, ctx(), LIM)
    assert d.verdict is Verdict.REJECT


def test_kill_switch_and_stale_data_and_broker(btc):
    assert evaluate(order(), btc, ctx(kill_switch=True), LIM).verdict is Verdict.REJECT
    assert evaluate(order(), btc, ctx(book_age_s=30), LIM).verdict is Verdict.REJECT
    assert evaluate(order(), btc, ctx(broker_heartbeat_age_s=None), LIM).verdict is Verdict.REJECT


def test_daily_loss_blocks_new_entries_but_not_exits(btc):
    c = ctx(equity=D("9690"), existing_position_qty=D("0.05"))
    assert evaluate(order(), btc, c, LIM).verdict is Verdict.REJECT
    exit_order = order(side=Side.SELL, qty=D("0.05"), stop_loss=None, reduce_only=True)
    assert evaluate(exit_order, btc, c, LIM).verdict is Verdict.APPROVE


def test_max_open_positions(btc):
    d = evaluate(order(), btc, ctx(open_positions=5), LIM)
    assert d.verdict is Verdict.REJECT


def test_token_roundtrip_and_tamper():
    s = b"secret"
    t = issue_token(s, "ats-1", Side.BUY, D("0.05"))
    assert verify_token(s, t, "ats-1", Side.BUY, D("0.050"))
    assert not verify_token(s, t, "ats-1", Side.BUY, D("0.06"))
    assert not verify_token(s, t, "ats-2", Side.BUY, D("0.05"))
    assert not verify_token(b"other", t, "ats-1", Side.BUY, D("0.05"))
