"""«Если не трогать»: where the person's touch starts, how the untouched trade ends, what the totals say."""

from datetime import UTC, datetime, timedelta

import pytest
from swarm_core.analytics import whatif as W
from swarm_core.domain.models import Instrument
from swarm_core.indicators.ta import Bar

T0 = datetime(2026, 12, 22, 10, 0, tzinfo=UTC)
S0 = int(T0.timestamp())


def m(n):
    return T0 + timedelta(minutes=n)


def fill(n, side, source, price, qty):
    return W.Fill(m(n), side, source, price, qty, price * qty * 0.001)


def candles(*ohlc, step=60, start=S0):
    return [W.Candle(start + i * step, start + (i + 1) * step, *x) for i, x in enumerate(ohlc)]


def short(*more, moves=(), stop=110.0, target=50.0):
    return W.make_case("sell", 100.0, stop, target, T0, [fill(0, "sell", "agents:x", 100.0, 4.0), *more], moves)


def test_only_closes_by_hand_make_a_case():
    assert short(fill(5, "buy", "system:stop_loss", 110, 4)) is None
    assert short(fill(5, "buy", "agent:exit", 95, 4)) is None
    c = short(fill(5, "buy", "manual:close_25%", 95, 1), fill(9, "buy", "system:stop_loss", 110, 3))
    assert (c.qty, c.touched_at, len(c.cuts), c.moved) == (4.0, m(5), 1, False)
    assert c.risk == 40 and c.entry_fee == pytest.approx(0.4)


def test_the_first_moved_level_starts_the_story_and_the_swarms_level_stays():
    moves = [W.Move(m(1), "agent:exit", {"stop_loss": "110"}, {"stop_loss": "105"}),
             W.Move(m(2), "user", {"stop_loss": "105"}, {"stop_loss": "105.0"}),
             W.Move(m(3), "user", {"stop_loss": "105"}, {"stop_loss": "120"})]
    c = short(fill(5, "buy", "manual:close", 95, 4), moves=moves)
    assert (c.touched_at, c.stop, c.first_stop, c.moved) == (m(3), 105.0, 110.0, True)  # m(2) changed nothing


def test_stop_target_gap_and_both_in_one_candle():
    c = short(fill(0, "buy", "manual:close", 98, 4))
    assert W.simulate(c, candles((98, 109, 97, 100), (100, 111, 99, 105)), None).price == pytest.approx(110 * 1.0002)
    assert W.simulate(c, candles((98, 99, 49, 60)), None).reason == "target"
    assert W.simulate(c, candles((98, 111, 49, 60)), None).reason == "stop"
    assert W.simulate(c, candles((115, 116, 114, 115)), None).price == pytest.approx(115 * 1.0002)
    run = W.simulate(c, candles((98, 99, 97, 96)), None)
    assert (run.status, run.price) == ("running", 96)
    assert W.simulate(c, [], None).status == "no_data"


def test_candles_before_the_touch_do_not_count():
    c = short(fill(2.5, "buy", "manual:close", 98, 4))
    end = W.simulate(c, candles(*[(100, 120, 100, 100)] * 3, (99, 100, 98, 99)), None)
    assert end.status == "running"  # the candle of the touch itself is skipped too: its high may be from before


def test_rules_close_and_tighten_but_never_widen():
    c = short(fill(0, "buy", "manual:close", 98, 4))
    flat = candles(*[(98, 99, 97, 98)] * 3)
    end = W.simulate(c, flat, lambda t, s: ("close", "сигнал") if t == S0 + 120 else None)
    assert (end.reason, end.text, end.at) == ("rule", "сигнал", m(2))
    assert W.simulate(c, flat, lambda t, s: ("stop", 130)).status == "running"
    moved = W.simulate(c, candles((98, 99, 97, 98), (98, 101, 97, 98)), lambda t, s: ("stop", 100))
    assert (moved.reason, moved.at) == ("stop", m(2)) and "подтянут" in moved.text


def test_exit_agent_rule_is_the_live_one():
    inst = Instrument(venue="bybit", symbol="XUSDT", tick_size="0.1", lot_size="1", min_qty="1", fee_maker="0.0002",
                      fee_taker="0.00055")
    c = short(fill(0, "buy", "manual:close", 98, 4))
    assert W.exit_agent_rule(c, "breakout", inst, [], []) is None  # wide target: stop and target only
    bars = [Bar(ts=S0 + 300 * i, open=100, high=100, low=100, close=100 if i < 3 else 88, volume=1) for i in range(5)]
    rule = W.exit_agent_rule(c, "range_reversion", inst, bars, [])
    assert rule(S0 + 60, 110) is None and rule(S0 + 300, 110) is None  # between bars; not yet +1R
    what, level = rule(S0 + 1200, 110)
    assert what == "stop" and 99 < float(level) < 100  # +1.2R: breakeven after costs


def row(side="sell", at=0.0, diff=10.0, status="done"):
    c = short(fill(0, "buy", "manual:close", 98, 4))
    price = 100 + diff / 4
    return W.compare(c, W.End(status, "stop", "", price, m(at)), c.net(100, 0.0), 0.0) | {"side": side}


def test_verdicts_and_totals_leave_the_running_ones_out():
    rows = [row(diff=30), row(diff=-30), row(diff=1), row(diff=400, status="running")]
    assert [r["verdict"] for r in rows] == ["helped", "hurt", "same", "helped"]
    t = W.totals(rows)
    assert (t["done"]["trades"], t["done"]["helped"], t["done"]["hurt"], t["done"]["same"]) == (3, 1, 1, 1)
    assert t["done"]["diff"] == pytest.approx(1) and t["running"]["trades"] == 1 and t["few"]


def test_one_market_move_is_one_case():
    assert W.totals([row(at=0), row(at=60)])["together"] is None
    g = W.totals([row(at=0), row(at=60), row(at=170), row(at=400), row(side="buy", at=100)])["together"]
    assert (g["trades"], g["side"], g["to"]) == (3, "sell", m(170).isoformat())


def test_join_prefers_1m_and_fills_its_holes():
    one = candles(*[(1, 1, 1, 1)] * 5)
    five = candles(*[(2, 2, 2, 2)] * 3, step=300)
    out = W.join(one, five, T0)
    assert [c.end - c.start for c in out] == [60] * 5 + [300] * 2
    assert W.covered(out, T0, m(15)) and not W.covered(out, T0, m(90))
    assert not W.covered([out[0], W.Candle(S0 + 7200, S0 + 7500, 1, 1, 1, 1)], T0, m(125))
