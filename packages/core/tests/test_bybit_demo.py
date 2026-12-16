import hashlib
import hmac
from decimal import Decimal as D

import pytest
from swarm_core.adapters.bybit.demo import BybitDemoClient, fmt, sign
from swarm_core.demo.follower import paper_net_by_symbol, plan, round_lot, target_qty

LOT, MIN = D("0.001"), D("0.001")


def p(net, last, demo, managed=True, ratio=D("1"), allow=True):
    return plan("BTCUSDT", D(net), None if last is None else D(last), D(demo), managed, ratio, LOT, MIN, allow)


def test_demo_client_refuses_real_hosts():
    with pytest.raises(ValueError):
        BybitDemoClient("k", "s", base_url="https://api.bybit.com")
    with pytest.raises(ValueError):
        BybitDemoClient("", "", )


def test_sign_matches_v5_spec():
    expect = hmac.new(b"sec", b"1700000000000key5000category=linear", hashlib.sha256).hexdigest()
    assert sign("sec", "1700000000000", "key", "category=linear") == expect
    assert fmt(D("0.0100")) == "0.01" and fmt(D("1E+2")) == "100"


def test_rounding_and_target():
    assert round_lot(D("0.12345"), LOT) == D("0.123")
    assert target_qty(D("-0.5"), D("2"), LOT, MIN) == D("-1.000")
    assert target_qty(D("0.0004"), D("1"), LOT, MIN) == 0


def test_open_when_paper_opens():
    [a] = p("0.5", None, "0", managed=False, ratio=D("0.5"))
    assert (a.kind, a.side, a.qty, a.reduce_only) == ("open", "Buy", D("0.250"), False)


def test_no_open_while_kill_switch():
    assert p("0.5", None, "0", managed=False, allow=False) == []


def test_close_when_paper_flat():
    [a] = p("0", "0.5", "0.25")
    assert (a.kind, a.side, a.qty, a.reduce_only) == ("close", "Sell", D("0.25"), True)


def test_flip_closes_then_opens():
    a, b = p("-0.5", "0.5", "0.5")
    assert a.kind == "close" and a.side == "Sell" and b.kind == "open" and b.side == "Sell"


def test_unmanaged_position_is_left_alone():
    assert p("0", None, "1", managed=False) == []
    assert p("0.5", None, "-1", managed=False) == []


def test_no_resize_on_equity_drift_only():
    assert p("0.5", "0.5", "0.4", ratio=D("1")) == []


def test_partial_close_reduces():
    [a] = p("0.25", "0.5", "0.5")
    assert (a.kind, a.side, a.qty, a.reduce_only) == ("reduce", "Sell", D("0.25"), True)


def test_add_when_paper_adds():
    [a] = p("1.0", "0.5", "0.5")
    assert (a.kind, a.qty) == ("add", D("0.5"))


def test_closed_on_exchange_is_not_reentered():
    # demo SL hit on Bybit while paper position still open -> stay flat
    assert p("0.5", "0.5", "0") == []
    # paper flips later -> new trade is copied
    [a] = p("-0.5", "0.5", "0")
    assert a.kind == "open" and a.side == "Sell"


def test_paper_net_by_symbol_sums_venues_and_filters():
    pos = {"binance:BTCUSDT": {"qty": "0.3"}, "bybit:BTCUSDT": {"qty": "-0.1"}, "binance:ETHUSDT": {"qty": "1"}}
    assert paper_net_by_symbol(pos) == {"BTCUSDT": D("0.2"), "ETHUSDT": D("1")}
    assert paper_net_by_symbol(pos, {"binance:ETHUSDT"}) == {"ETHUSDT": D("1")}


async def test_client_sends_signed_requests_to_demo_host():
    import json

    import httpx

    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        if req.url.path == "/v5/position/list":
            return httpx.Response(200, json={"retCode": 0, "result": {"list": [
                {"symbol": "BTCUSDT", "side": "Buy", "size": "0.01"}, {"symbol": "ETHUSDT", "side": "", "size": "0"}]}})
        if req.url.path == "/v5/position/set-leverage":
            return httpx.Response(200, json={"retCode": 110043, "retMsg": "leverage not modified"})
        return httpx.Response(200, json={"retCode": 0, "result": {"orderId": "abc"}})

    http = httpx.AsyncClient(base_url="https://api-demo.bybit.com", transport=httpx.MockTransport(handler))
    c = BybitDemoClient("key", "sec", http=http)
    assert [p["symbol"] for p in await c.positions()] == ["BTCUSDT"]
    await c.set_leverage("BTCUSDT", 5)  # "not modified" is fine
    assert await c.market("BTCUSDT", "Sell", D("0.010"), True, "x") == "abc"
    order = seen[-1]
    assert order.url.host == "api-demo.bybit.com"
    body = order.content.decode()
    assert json.loads(body) == {"category": "linear", "symbol": "BTCUSDT", "side": "Sell", "orderType": "Market",
                                "qty": "0.01", "reduceOnly": True, "positionIdx": 0, "orderLinkId": "x"}
    h = order.headers
    assert h["X-BAPI-SIGN"] == sign("sec", h["X-BAPI-TIMESTAMP"], "key", body)
    get = seen[0]
    assert get.headers["X-BAPI-SIGN"] == sign("sec", get.headers["X-BAPI-TIMESTAMP"], "key", get.url.query.decode())
