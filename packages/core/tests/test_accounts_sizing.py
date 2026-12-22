from dataclasses import replace
from decimal import Decimal as D

import pytest
from swarm_core.accounts.sizing import Instrument, Room, size

INST = Instrument(D("0.1"), D("0.1"), D("1000"), D(5), D("0.01"))
ROOM = Room(D(10000), D(10000), D(10000), D(5), D(0), D(0))


def go(room=ROOM, risk="1", long=True, entry="100", stop="98", take="106", price="100", inst=INST):
    return size(room, D(risk), long, D(entry), stop and D(stop), take and D(take), D(price), inst)


def test_loses_no_more_than_the_chosen_risk():
    q, why = go()
    assert why == "" and q == D("47.3") and q * (2 + D("0.11")) <= 100
    assert go(long=False, stop="102", take="94")[0] == D("47.3")
    assert go(price="99")[0] <= D("47.4")  # closer to the stop: not bigger
    assert go(risk="0.25")[0] == D("11.8")


@pytest.mark.parametrize("kw,why", [
    ({"stop": None}, "стоп"), ({"stop": "101"}, "стоп"), ({"price": "97.9"}, "прошла стоп"),
    ({"price": "106.5"}, "цели"), ({"price": "100.6"}, "далеко"), ({"risk": "0.001"}, "минимального")])
def test_skips(kw, why):
    q, reason = go(**kw)
    assert q == 0 and why in reason


def test_caps():
    assert go(stop="99.9")[0] == D(200)  # tight stop: at most 2x equity
    assert go(replace(ROOM, gross=D(29000)), stop="99.9")[0] == D(10)  # 3x in total
    assert go(replace(ROOM, available=D(100)))[0] == D("4.5")
    assert go(replace(ROOM, equity=D(9600)))[0] == D("45.4")
    # 5% daily floor: 450 used by open stops leaves 50 for this trade
    assert go(replace(ROOM, open_risk=D(450)))[0] == D("23.6")
    assert go(replace(ROOM, open_risk=D(500))) == (0, "дневной лимит потерь")
