from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal as D

import pytest
from swarm_core.prop.hyro import (
    Challenge,
    check_account,
    day_start,
    floors,
    make_rules,
    parse_challenge,
    position_risk,
    progress,
    size_entry,
)

LOT, MIN = D("0.001"), D("0.001")


def rules(**kw):
    return make_rules("two_step", D("10000"), **kw)


def test_presets_and_validation():
    r = rules()
    assert (r.daily_pct, r.max_pct) == (D("0.05"), D("0.10"))
    assert make_rules("one_step", D("5000")).daily_pct == D("0.04")
    assert make_rules("core", D("5000"), daily_pct=D("0.02")).daily_pct == D("0.02")
    with pytest.raises(ValueError):
        make_rules("two_step", D("0"))
    with pytest.raises(ValueError):
        make_rules("lucid", D("10000"))


def test_trailing_and_swing_floors():
    # HyroTrader FAQ example: 5,000 account, 5% -> 250; trailing peak 5,200 -> floor 4,950
    r = make_rules("two_step", D("5000"))
    assert floors(r, D("5000"), D("5200")).daily == D("4950")
    # swing: start of day 4,900 -> floor 4,650
    s = make_rules("two_step", D("5000"), daily_mode="swing")
    assert floors(s, D("4900"), D("5200")).daily == D("4650")
    assert floors(r, D("5000"), D("5000")).max == D("4500")
    assert floors(r, D("4600"), D("4600")).nearest == D("4500")


def test_day_start_at_reset_hour():
    assert day_start(datetime(2026, 12, 21, 0, 30, tzinfo=UTC), 0) == datetime(2026, 12, 21, tzinfo=UTC)
    assert day_start(datetime(2026, 12, 21, 0, 30, tzinfo=UTC), 1) == datetime(2026, 12, 20, 1, tzinfo=UTC)


def test_position_risk():
    assert position_risk(True, D("1"), D("100"), D("95")) == D("5")
    assert position_risk(False, D("-2"), D("100"), D("103")) == D("6")
    assert position_risk(True, D("1"), D("100"), D("101")) == 0  # stop already in profit
    assert position_risk(True, D("1"), D("100"), None) == D("100")


def test_account_states():
    r = rules()
    fl = floors(r, D("10000"), D("10000"))  # daily floor 9,500, max 9,000
    assert check_account(r, D("10000"), fl, D("0")).state == "ok"
    assert check_account(r, D("10000"), fl, D("400")).state == "block"  # 9500 + 100 safety + 400 = 10,000
    assert check_account(r, D("9540"), fl, D("0")).state == "flatten"


def test_entry_capped_by_risk_room_and_notional():
    r = rules()
    fl = floors(r, D("10000"), D("10000"))
    acc = check_account(r, D("10000"), fl, D("0"))  # room 400
    # risk cap 1% = 100 USDT; stop 10 away -> 10 units
    dec = size_entry(r, acc, D("50"), D("100"), D("90"), D("0"), False, D("0"), LOT, MIN)
    assert dec.qty == D("10") and dec.reason
    # notional cap: 25% margin × 5x = 12,500; 12,000 already open -> 5 units at 100
    dec = size_entry(r, acc, D("8"), D("100"), D("99"), D("12000"), False, D("0"), LOT, MIN)
    assert dec.qty == D("5")
    # low-cap: 5% = 500 notional
    dec = size_entry(r, acc, D("8"), D("100"), D("99"), D("0"), True, D("0"), LOT, MIN)
    assert dec.qty == D("5")
    # full size passes untouched
    assert size_entry(r, acc, D("2"), D("100"), D("95"), D("0"), False, D("0"), LOT, MIN).reason == ""


def test_entry_refused_without_stop_or_when_blocked():
    r = rules()
    fl = floors(r, D("10000"), D("10000"))
    ok = check_account(r, D("10000"), fl, D("0"))
    assert size_entry(r, ok, D("1"), D("100"), None, D("0"), False, D("0"), LOT, MIN).qty == 0
    blocked = check_account(r, D("10000"), fl, D("400"))
    assert size_entry(r, blocked, D("1"), D("100"), D("99"), D("0"), False, D("0"), LOT, MIN).qty == 0


def test_challenge_defaults_and_validation():
    c = parse_challenge({"initial": "5000"}, Challenge())
    assert (c.target(), c.days_needed()) == (D("0.10"), 4)
    c2 = parse_challenge({"phase": "2"}, c)
    assert c2.target() == D("0.05")  # phase 2 default, not phase 1's saved 10%
    assert parse_challenge({"phase": "funded"}, c).target() == 0
    for bad in ({"initial": "5"}, {"phase": "3"}, {"daily_pct": "0.9"}, {"program": "lucid"}, {"min_days": "99"}):
        with pytest.raises(ValueError):
            parse_challenge(bad, c)


def test_progress_target_days_and_40pct_rule():
    c = Challenge(initial=D("5000"))  # target 500, 4 days
    p = progress(c, D("5250"), 2, {"2026-12-21": D("5100"), "2026-12-22": D("5250")})
    assert p["done"] == "0.5" and not p["passed"] and not p["consistency_hit"]
    # one day +400 of a 500 target: only 200 (40%) of it counts
    p = progress(c, D("5500"), 4, {"2026-12-21": D("5400"), "2026-12-22": D("5500")})
    assert p["consistency_hit"] and D(p["counted_profit"]) == D("300") and not p["passed"]
    p = progress(c, D("5520"), 4, {"d1": D("5180"), "d2": D("5360"), "d3": D("5520")})
    assert p["passed"] and p["risk_mult"] == "0"


def test_target_guard_steps():
    c = Challenge(initial=D("5000"))
    assert progress(c, D("5100"), 1, {})["risk_mult"] == "1"
    assert progress(c, D("5360"), 1, {"a": D("5180"), "b": D("5360")})["risk_mult"] == "0.5"
    assert progress(c, D("5460"), 1, {"a": D("5180"), "b": D("5360"), "c": D("5460")})["risk_mult"] == "0.25"
    assert progress(Challenge(initial=D("5000"), target_guard=False), D("5460"), 1, {})["risk_mult"] == "1"


def test_risk_choice_validation_and_ratio():
    from swarm_core.prop.hyro import risk_ratio
    base = Challenge(initial=D("5000"))
    assert parse_challenge({"risk_pct": "0.5"}, base).risk_pct == D("0.5")
    assert parse_challenge({"risk_pct": "0.5"}, base).as_dict()["risk_pct"] == "0.5"
    assert parse_challenge({"risk_pct": None}, replace(base, risk_pct=D("1"))).risk_pct is None
    assert parse_challenge({}, replace(base, risk_pct=D("1"))).risk_pct == D("1")
    with pytest.raises(ValueError):
        parse_challenge({"risk_pct": "3"}, base)
    assert risk_ratio(D("5000"), D("1"), D("100"), D("98"), D("-10")) == D("50") / D("2.11") / 10
    assert risk_ratio(D("5000"), D("1"), D("100"), None, D("10")) is None
