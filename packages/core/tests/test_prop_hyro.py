from datetime import UTC, datetime
from decimal import Decimal as D

import pytest
from swarm_core.prop.hyro import check_account, day_start, floors, make_rules, position_risk, size_entry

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
