from decimal import Decimal as D

import httpx
import pytest
from cryptography.exceptions import InvalidTag
from swarm_core.accounts import demo_key, keybox

INFO = {"readOnly": 0, "userID": 77, "ips": ["1.2.3.4"], "expiredAt": "1970-01-01T00:00:00Z",
        "permissions": {"ContractTrade": ["Order", "Position"]}}
WALLET = {"list": [{"totalEquity": "60000", "coin": [{"coin": "USDT", "equity": "50000.5", "walletBalance": "50000"}]}]}


def bybit(info=INFO, code=0, status=200, seen=None):
    def handle(r: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append((r.method, r.url.host, r.url.path))
        res = info if r.url.path == "/v5/user/query-api" else WALLET
        return httpx.Response(status, json={"retCode": code, "retMsg": "x", "result": res})
    return httpx.AsyncClient(base_url="https://api-demo.bybit.com", transport=httpx.MockTransport(handle))


def test_seal_roundtrip_and_binding():
    priv, pub = keybox.new_pair()
    data = {"key": "K1", "secret": "S1"}
    box = keybox.seal(pub, "ann", data)
    assert keybox.unseal(priv, "ann", box) == data
    assert "S1" not in box and box != keybox.seal(pub, "ann", data)
    with pytest.raises(InvalidTag):
        keybox.unseal(priv, "eve", box)
    with pytest.raises(InvalidTag):
        keybox.unseal(keybox.new_pair()[0], "ann", box)


async def test_good_key_uses_only_reads_on_the_demo_host():
    seen = []
    i = await demo_key.check("k", "s", bybit(seen=seen))
    assert (i.uid, i.equity, i.ip_bound, i.expires_at) == ("77", D("50000.5"), True, None)
    assert {(m, h) for m, h, _ in seen} == {("GET", "api-demo.bybit.com")}


async def test_key_without_ip_has_an_expiry():
    i = await demo_key.check("k", "s", bybit(INFO | {"ips": ["*"], "expiredAt": "2027-03-21T10:00:00Z"}))
    assert not i.ip_bound and i.expires_at.isoformat() == "2027-03-21T10:00:00+00:00"


@pytest.mark.parametrize("change", [
    {"readOnly": 1}, {"permissions": {"ContractTrade": ["Order"]}}, {"permissions": {}}])
async def test_key_that_cannot_trade_is_rejected(change):
    with pytest.raises(demo_key.KeyRejected):
        await demo_key.check("k", "s", bybit(INFO | change))


@pytest.mark.parametrize("code,status,err", [
    (10003, 200, demo_key.KeyRejected), (10004, 200, demo_key.KeyRejected), (10010, 200, demo_key.KeyRejected),
    (0, 401, demo_key.KeyRejected), (10016, 200, demo_key.BybitUnavailable), (0, 403, demo_key.BybitUnavailable),
    (0, 502, demo_key.BybitUnavailable)])
async def test_bybit_errors(code, status, err):
    with pytest.raises(err):
        await demo_key.check("k", "s", bybit(code=code, status=status))
