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
    d = evaluate(order(), btc, ctx(open_positions=LIM.max_open_positions), LIM)
    assert d.verdict is Verdict.REJECT


def test_token_roundtrip_and_tamper():
    s = b"secret"
    t = issue_token(s, "ats-1", Side.BUY, D("0.05"))
    assert verify_token(s, t, "ats-1", Side.BUY, D("0.050"))
    assert not verify_token(s, t, "ats-1", Side.BUY, D("0.06"))
    assert not verify_token(s, t, "ats-2", Side.BUY, D("0.05"))
    assert not verify_token(b"other", t, "ats-1", Side.BUY, D("0.05"))


# ---- Stage 4 rules -------------------------------------------------------------------


def test_weekly_loss_limit(btc):
    d = evaluate(order(), btc, ctx(equity=D("9300"), day_start_equity=D("9300"), equity_peak=D("9300"),
                                   week_start_equity=D("10000")), LIM)
    assert d.verdict is Verdict.REJECT and "weekly" in d.reason
    exit_ = order(side=Side.SELL, qty=D("0.05"), stop_loss=None)
    assert evaluate(exit_, btc, ctx(equity=D("9300"), week_start_equity=D("10000"),
                                    existing_position_qty=D("0.05")), LIM).approved


def test_loss_streak_cooldown_expires(btc):
    hot = ctx(consecutive_losses=4, last_loss_age_s=600)
    d = evaluate(order(), btc, hot, LIM)
    assert d.verdict is Verdict.REJECT and "cooldown" in d.reason and "110 min left" in d.reason
    assert evaluate(order(), btc, ctx(consecutive_losses=4, last_loss_age_s=121 * 60), LIM).approved


def test_order_rate_limit(btc):
    assert evaluate(order(), btc, ctx(orders_last_minute=10), LIM).reason == "order rate limit"
    assert evaluate(order(), btc, ctx(orders_last_minute=9), LIM).approved


def test_wide_spread_blocks_market_entries_only(btc):
    wide = ctx(spread_bps=D("40"))
    assert evaluate(order(), btc, wide, LIM).reason == "spread too wide for a market order"
    assert evaluate(order(price=D("100000")), btc, wide, LIM).approved  # limit orders set their own price
    exit_ = order(side=Side.SELL, stop_loss=None)
    assert evaluate(exit_, btc, ctx(spread_bps=D("40"), existing_position_qty=D("0.05")), LIM).approved


def test_net_exposure_reduces_same_direction_but_allows_hedge(btc):
    # already net long 19k on 10k equity, cap 2x = 20k: only 1k of room -> 0.01 BTC
    c = ctx(net_exposure=D("19000"), gross_exposure=D("19000"))
    d = evaluate(order(), btc, c, LIM)
    assert d.verdict is Verdict.REDUCE and d.approved_qty == D("0.01")
    short = order(side=Side.SELL, stop_loss=D("102000"))
    assert evaluate(short, btc, c, LIM).approved_qty == D("0.05")


def test_expired_token_rejected():
    tok = issue_token(b"s", "c1", Side.BUY, D("1"), ttl_s=-1)
    assert not verify_token(b"s", tok, "c1", Side.BUY, D("1"))


async def test_risk_waits_briefly_for_a_late_book_at_bar_close(monkeypatch):
    from types import SimpleNamespace

    import services.risk.main as rm

    monkeypatch.setattr(rm, "BOOK_WAIT_S", 0)
    svc = rm.RiskService.__new__(rm.RiskService)
    ages = iter([9.0, 7.0, 1.0])

    async def context(order):
        return SimpleNamespace(book_age_s=next(ages), mid_price=100)
    svc.context = context
    ctx = await svc.fresh_context(object(), 5.0)
    assert ctx.book_age_s == 1.0

    svc.context = lambda order: _const(SimpleNamespace(book_age_s=60.0, mid_price=100))
    assert (await svc.fresh_context(object(), 5.0)).book_age_s == 60.0  # a silent feed is still refused later


async def _const(v):
    return v
