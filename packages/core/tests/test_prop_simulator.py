"""Challenge simulator: every HyroTrader rule on hand-made candles and trades."""

from decimal import Decimal as D

import numpy as np
import pandas as pd
import pytest
from swarm_core.lab.engine import TradeRec
from swarm_core.prop import simulator as S
from swarm_core.prop.hyro import make_rules

T0 = pd.Timestamp("2025-01-01", tz="UTC")
INIT = 5000


def ts(day, hour=0, minute=0):
    return T0 + pd.Timedelta(days=day, hours=hour, minutes=minute)


def frames(days, moves=(), symbols=("BTCUSDT", "ETHUSDT", "SOLUSDT")):
    """Flat 100 USDT candles; `moves`: (symbol, time, low, high) overrides for one 5m candle."""
    idx = pd.date_range(T0 - S.DAY, ts(days), freq="5min", inclusive="left")
    out = {}
    for s in symbols:
        f = pd.DataFrame({"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "volume": 1e6}, index=idx)
        for sym, t, lo, hi in moves:
            if sym == s:
                f.loc[t, ["low", "high"]] = [lo, hi]
        out[s] = f
    return out


def trade(day, exit_, *, stop=98.0, side=1, risk=0.01, symbol="BTCUSDT", hour=10, hold_h=1, days=0, code="x"):
    return S.SimTrade(code, symbol, side, ts(day, hour), ts(day + days, hour + hold_h), 100.0, exit_, stop, None, 0.0,
                      0.0, risk)


def run(trades, days, moves=(), size=1.0, rules=None, limits=None, **kw):
    limits = limits or S.BookLimits(same_side_gap_s=0)  # the tests put several trades on one candle
    fr = frames(days, moves)
    return S.simulate(S.main_book(trades, limits), S.market(fr, T0, ts(days)), rules or make_rules("two_step", D(INIT)),
                      S.TWO_STEP, size, limits.max_leverage, limits.max_open, **kw)


@pytest.fixture(autouse=True)
def no_costs(monkeypatch):
    monkeypatch.setattr(S, "COSTS", S.Costs.zero())


def test_passes_both_phases_and_counts_days():
    # 1% risk on a 2% stop: +6% of the price = +3% of the account a day
    r = run([trade(d, 106.0) for d in range(12)], 12)
    assert r.outcome[0] == S.PASSED
    # phase 1 needs 10% at 3% a day: day 4; phase 2 needs 5% but a day counts for at most 2%: 3 days, so the
    # 4-trading-day minimum decides
    assert r.phase1_days[0] == 4 and r.days[0] == 8
    assert r.outcome[5] == S.RUNNING and r.phase[5] == 1  # started on day 5, the data ended in phase 2


def test_one_day_counts_for_at_most_40_percent_of_the_target():
    # +9% on the first day, then three days of +1%: 4% counts from the first day, 7% together, not 10%
    r = run([trade(0, 118.0)] + [trade(d, 102.0) for d in (1, 2, 3)], 5)
    assert r.outcome[0] == S.RUNNING and r.phase[0] == 0
    r = run([trade(0, 118.0)] + [trade(d, 102.0) for d in range(1, 7)], 8)
    assert r.phase1_days[0] == 7  # 4% + 6 x 1%


def test_days_with_a_move_below_one_percent_are_not_trading_days():
    # +0.9% on 1.25x the account makes +1.1% a day, yet the days do not qualify
    small = [trade(d, 100.9, stop=99.7) for d in range(10)]
    r = run(small, 10)
    assert r.phase[0] == 0 and r.curve[9, 0] > 1.10
    # the profit is there after 9 days, the fourth qualifying day is the 14th
    ok = small + [trade(d, 101.0) for d in (10, 11, 12, 13)]
    assert run(ok, 16).phase1_days[0] == 14


def test_guard_stops_before_the_daily_limit_and_trades_again_next_day():
    # five positions of 1% risk each, never closed at the stop, all fall through 4.5%: the guard closes them
    syms = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    tr = [trade(0, 100.0, stop=90.0, risk=0.01, symbol=s, hold_h=8) for s in syms]
    moves = [(s, ts(0, 12), 91.0, 100.0) for s in syms]
    r = run(tr, 3, moves)
    assert r.outcome[0] == S.RUNNING  # -2.7%: nothing to do
    assert r.curve[0, 0] == pytest.approx(1.0)
    # a peak of +4% first: the trailing floor moves up with it, -2.7% is now within the guard's distance
    tr[0].entry = 100.0
    up = [(s, ts(0, 11), 100.0, 114.0) for s in syms]
    r = run(tr, 3, moves + up)
    assert r.curve[0, 0] == pytest.approx(1 + 0.042 - 0.05 + 0.005, abs=1e-6)
    swing = make_rules("two_step", D(INIT), daily_mode="swing")
    assert run(tr, 3, moves + up, rules=swing).curve[0, 0] == pytest.approx(1.0)


def test_gap_through_the_daily_floor_fails():
    tr = [trade(0, 88.0, stop=99.0, symbol="BTCUSDT")]  # filled 12% below entry, 11 stops away
    assert run(tr, 2).outcome[0] == S.MAX  # -12% is under both floors
    tr = [trade(0, 93.0, stop=99.0, symbol="BTCUSDT")]
    assert run(tr, 2).outcome[0] == S.DAILY


def test_losing_streak_ends_stuck_above_the_max_floor():
    r = run([trade(d, 98.0) for d in range(60)], 60)
    assert r.outcome[0] == S.STOPPED  # our guard never lets it reach -10%
    assert np.nanmin(r.curve[:, 0]) > 0.90


def test_no_trades_for_30_days_fails():
    r = run([trade(0, 102.0)], 40)
    assert r.outcome[0] == S.INACTIVE and r.days[0] == 32


def test_guard_caps_size_by_risk_room_volume_and_lot():
    def pnl(**kw):
        return run([trade(0, 102.0, **{k: v for k, v in kw.items() if k in ("risk", "stop")})], 1,
                   **{k: v for k, v in kw.items() if k not in ("risk", "stop")}).curve[0, 0] - 1
    assert pnl() == pytest.approx(0.01)
    assert pnl(risk=0.0025) == pytest.approx(0.0025)
    assert pnl(risk=0.0025, size=2.0) == pytest.approx(0.005)
    assert pnl(size=2.0) == pytest.approx(0.01)  # risk cap 1%
    # stop 0.5% away: 1% risk needs 2x the account, the margin rule allows 1.25x
    assert pnl(stop=99.5) == pytest.approx(1.25 * 0.02)
    assert pnl(lots={"BTCUSDT": 2.0}) == pytest.approx(0.0096)  # 25 -> 24 coins


def test_own_risk_and_target_guard_of_the_prop_settings():
    def curve(trades, days, **kw):
        ch = S.Challenge(**kw)
        return S.simulate(S.main_book(trades, S.BookLimits()), S.market(frames(days), T0, ts(days)),
                          make_rules("two_step", D(INIT)), ch).curve[:, 0]
    # 0.5% at the stop with fees: 0.005 / (2 + 0.11) x 2 of the price, whatever the main account risked
    assert curve([trade(0, 102.0, risk=0.01)], 1, own_risk=0.005)[0] - 1 == pytest.approx(0.005 * 2 / 2.11)
    # +4% a day (4% is the day's cap): 8% of the 10% target after two days, so the third trade is halved
    big = [trade(d, 108.0) for d in (0, 1)] + [trade(2, 101.0)]
    plain, guarded = curve(big, 3), curve(big, 3, target_guard=True)
    assert plain[2] - plain[1] == pytest.approx(0.005) and guarded[2] - guarded[1] == pytest.approx(0.0025)


def test_low_turnover_coin_is_capped_at_5_percent():
    fr = frames(1)
    fr["BTCUSDT"]["volume"] = 10.0
    r = S.simulate(S.main_book([trade(0, 102.0)], S.BookLimits()), S.market(fr, T0, ts(1)),
                   make_rules("two_step", D(INIT)))
    assert r.curve[0, 0] - 1 == pytest.approx(0.05 * 0.02)


def test_trades_opened_before_the_start_are_not_copied():
    r = run([trade(0, 110.0, days=2)], 4)
    assert r.curve[3, 0] == pytest.approx(1.05) and r.curve[3, 1] == 1.0


def test_main_book_applies_the_swarms_own_limits():
    same = [trade(0, 101.0, symbol=f"C{k}", hold_h=5) for k in range(8)]
    no_gap = S.BookLimits(same_side_gap_s=0)
    assert len(S.main_book(same, no_gap)) == 6  # at most six one way
    shorts = [trade(0, 99.0, symbol=f"S{k}", side=-1, stop=102.0) for k in range(3)]
    assert len(S.main_book(same + shorts, no_gap)) == 8  # and eight in all
    # entries on one side are an hour apart, the other side is free
    hours = [trade(0, 101.0, symbol=f"H{h}", hour=h, hold_h=5) for h in (1, 2, 3)]
    assert len(S.main_book(same + shorts, S.BookLimits())) == 2 and len(S.main_book(hours, S.BookLimits())) == 3
    twice = [trade(0, 101.0, code="ag_breakout"), trade(0, 101.0, code="js_dual_thrust")]
    assert [t.code for t in S.main_book(twice, S.BookLimits())] == ["js_dual_thrust"]  # one position per coin


def test_random_orders_of_simultaneous_signals():
    # three signals on one candle, one free place: by coin name the first always wins, a random order picks others too
    tr = [trade(0, 101.0, symbol=s) for s in ("BTCUSDT", "ETHUSDT", "SOLUSDT")]
    one = S.BookLimits(max_open=1)
    assert [t.symbol for t in S.main_book(tr, one)] == ["BTCUSDT"]
    picks = [S.main_book(tr, one, k)[0].symbol for k in range(12)]
    assert picks == [S.main_book(tr, one, k)[0].symbol for k in range(12)] and len(set(picks)) == 3
    # a Lab strategy still goes before the agents' setups
    both = [trade(0, 101.0, code="ag_breakout"), trade(0, 101.0, code="js_dual_thrust")]
    assert {S.main_book(both, one, k)[0].code for k in range(12)} == {"js_dual_thrust"}


def test_report_averages_the_orders_and_gives_their_spread():
    # BTC always wins, ETH always loses, both signal at the same hour: the order decides
    tr = [trade(d, x, symbol=s) for d in range(70) for s, x in (("BTCUSDT", 106.0), ("ETHUSDT", 98.0))]
    r = S.report(tr, frames(70), make_rules("two_step", D(INIT)), T0, ts(70), sizes=(1.0,), orders=5,
                 book=S.BookLimits(max_open=1))
    v = r["variants"][0]
    days = 70 - v["horizon"] + 1
    assert r["orders"] == 5 and r["trades"] == 70 and sum(r["trades_by_strategy"].values()) == 70
    assert v["starts"] == 5 * days == v["passed"] + v["failed"] + v["unfinished"]
    assert len(v["spread"]) == 5 and v["spread"] == sorted(v["spread"])
    assert sum(v["spread"]) / 5 == pytest.approx(v["passed"] / v["starts"])
    assert sum(m[k] for m in r["months"] for k in ("passed", "failed", "slow", "open")) == 5 * 70
    assert tr[0].slot == -1  # the trades themselves are left as they were


def test_exit_time_inside_a_long_candle():
    fr = frames(1, [("BTCUSDT", ts(0, 9, 35), 97.0, 100.0)])["BTCUSDT"]
    rec = TradeRec("BTCUSDT", 1, ts(0), ts(0, 6), ts(0, 6), 100.0, 98.0 * (1 - S.COSTS.slippage), 98.0, None,
                   "stop_loss", 0.0005, 0.0005, 1)
    assert S.to_sim(rec, "x", "6h", fr, 0.01).exit_time == ts(0, 9, 35)
    rec.reason, rec.exit_time = "exit_signal", ts(0, 12)
    assert S.to_sim(rec, "x", "6h", fr, 0.01).exit_time == ts(0, 12)
    rec.stop = None
    assert S.to_sim(rec, "x", "6h", fr, 0.01) is None


def test_summary_leaves_out_starts_without_time_to_finish():
    n = 100
    out = np.full(n, S.PASSED)
    out[:10] = S.DAILY
    res = S.Result(pd.date_range(T0, periods=n, freq="D"), out, np.full(n, 20), np.zeros(n, int), np.full(n, 9),
                   np.zeros((1, n)))
    s = S.summarize(res, horizon=60)
    assert (s["starts"], s["passed"], s["failed"], s["unfinished"]) == (41, 31, 10, 0)
    assert s["reasons"]["daily"] == 10 and s["days"]["median"] == 20
    assert s["by_day"][0] == {"days": 30, "passed": 31, "failed": 10}
    assert sum(m["passed"] + m["failed"] for m in S.by_month(res, 60)) == n
