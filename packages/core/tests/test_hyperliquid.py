"""Hyperliquid client (against recorded formats) and services/hyperliquid with a fake exchange."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import httpx
import pytest
from swarm_core.adapters.hyperliquid.client import HyperliquidClient, HyperliquidError, coin_of, round_price, round_size
from swarm_core.adapters.hyperliquid.signing import address_of, sign_action
from swarm_core.bus import streams as S
from swarm_core.risk.manual_pause import HYPERLIQUID, pause_key

from services.hyperliquid import main as M

KEY = "0x0123456789012345678901234567890123456789012345678901234567890123"
ADDR = "0x" + "ab" * 20


def test_signature_matches_official_sdk():
    # expected values: hyperliquid-python-sdk 0.24.1 sign_l1_action on the same action
    action = {"type": "order", "orders": [
        {"a": 4, "b": True, "p": "1670.1", "s": "0.0147", "r": False, "t": {"limit": {"tif": "Ioc"}}},
        {"a": 4, "b": False, "p": "1440", "s": "0.0147", "r": True,
         "t": {"trigger": {"isMarket": True, "triggerPx": "1600.5", "tpsl": "sl"}}}], "grouping": "normalTpsl"}
    assert sign_action(KEY, action, 1700000000000, 1700000010000, True) == {
        "r": "0xf1509b0e309b7ad2c15245f981342b569a6cd95a705658134db7b4c034a11225",
        "s": "0x59d0b365f1502653273867fd8e1803297c08a653ac293a4fd594ba2ccc15a8d7", "v": 27}
    assert sign_action(KEY, action | {"grouping": "na"}, 1700000000000, None, False) == {
        "r": "0x7765fa02323ad47c97fb2c174610616565383d19348c4b719591fba085b694b9",
        "s": "0x3fb90c92045d96c4cf83b4fb7f9d0ad8ce0b69d7a67b309e9720a0d8e94330d0", "v": 27}


def test_names_and_rounding():
    assert [coin_of(s) for s in ("BTCUSDT", "1000PEPEUSDT", "HYPEUSDT")] == ["BTC", "kPEPE", "HYPE"]
    assert round_price(D("98765.4"), 5) == D("98765")
    assert round_price(D("123456.7"), 5) == D("123457")
    assert round_price(D("1234.567"), 4) == D("1234.6") == round_price(D("1234.567"), 4)
    assert round_price(D("0.01234567"), 0) == D("0.012346")
    assert round_price(D("12.34567"), 2) == D("12.346")
    assert round_size(D("0.012399"), 4) == D("0.0123")


def test_refuses_main_wallet_key():
    with pytest.raises(ValueError, match="основного кошелька"):
        HyperliquidClient(address_of(KEY), KEY)


async def test_client_order_wire_and_errors():
    sent, reply = [], {"status": "ok", "response": {"type": "order", "data": {"statuses": [
        {"filled": {"totalSz": "0.01", "avgPx": "2001", "oid": 1}}, "waitingForTrigger", "waitingForTrigger"]}}}

    def handler(req):
        sent.append(json.loads(req.content))
        return httpx.Response(200, json=reply)

    http = httpx.AsyncClient(base_url="https://x", transport=httpx.MockTransport(handler))
    c = HyperliquidClient(ADDR, KEY, http=http)
    c.assets = {"ETH": {"index": 1, "szDecimals": 4, "maxLeverage": 25}}
    assert await c.market("ETH", True, D("0.0100"), D("2000"), stop=D("1950"), take=D("2100")) == (D("0.01"), D("2001"))
    a = sent[0]["action"]
    assert a["grouping"] == "normalTpsl" and a["orders"][0] == {
        "a": 1, "b": True, "p": "2020", "s": "0.01", "r": False, "t": {"limit": {"tif": "Ioc"}}}
    assert a["orders"][1] == {"a": 1, "b": False, "p": "1755", "s": "0.01", "r": True,
                              "t": {"trigger": {"isMarket": True, "triggerPx": "1950", "tpsl": "sl"}}}
    reply["response"]["data"]["statuses"] = [{"error": "Order must have minimum value of $10."}]
    with pytest.raises(HyperliquidError, match="minimum value"):
        await c.market("ETH", True, D("0.001"), D("2000"))


@pytest.mark.parametrize("mode,equity,available", [
    ("disabled", "95", "80"), ("default", "95", "80"), ("unifiedAccount", "100", "90")])
async def test_client_equity_by_account_mode(mode, equity, available):
    replies = {"clearinghouseState": {"marginSummary": {"accountValue": "95"}, "withdrawable": "80", "assetPositions": [
                   {"position": {"coin": "ETH", "szi": "-0.01", "unrealizedPnl": "3"}}]},
               "userAbstraction": mode,
               "spotClearinghouseState": {"balances": [{"coin": "USDC", "total": "100", "hold": "10"}]}}
    http = httpx.AsyncClient(base_url="https://x", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json=replies[json.loads(r.content)["type"]])))
    acc = await HyperliquidClient(ADDR, http=http).account()
    assert (acc["equity"], acc["available"]) == (D(equity), D(available)) and list(acc["positions"]) == ["ETH"]


def test_entry_size():
    # 1% of 100 at a 2% stop: about 46 USDC; far stop or tiny risk falls under the 10 USDC minimum
    q, why = M.entry_size(D(100), D(1), D(100), D(98), D(200), 2)
    assert q == D("0.46") and not why
    assert M.entry_size(D(100), D(1), D(100), D(88), D(200), 2)[0] == 0
    assert "минимума" in M.entry_size(D(100), D("0.25"), D(100), D(97), D(200), 2)[1]
    assert M.entry_size(D(100), D(1), D(100), D("99.5"), D(50), 2)[0] == D("0.5")  # capped by notional room
    assert "объёма" in M.entry_size(D(100), D(1), D(100), D(98), D(5), 2)[1]
    assert M.entry_size(D(100), D(1), D(100), None, D(200), 2) == (0, "у сделки нет стопа")


# ---- service ---------------------------------------------------------------------------


class FakeRedis:
    def __init__(self):
        self.kv, self.h, self.lists = {}, {}, {}

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v):
        self.kv[k] = v if isinstance(v, bytes) else str(v).encode()

    async def hgetall(self, k):
        return {a.encode(): b for a, b in self.h.get(k, {}).items()}

    async def hget(self, k, f):
        return self.h.get(k, {}).get(f)

    async def hset(self, k, f, v):
        self.h.setdefault(k, {})[f] = v if isinstance(v, bytes) else str(v).encode()

    async def delete(self, k):
        self.kv.pop(k, None)

    async def hdel(self, k, f):
        self.h.get(k, {}).pop(f, None)

    async def lpush(self, k, v):
        self.lists.setdefault(k, []).insert(0, v)

    async def ltrim(self, k, a, b):
        pass

    async def lrange(self, k, a, b):
        return self.lists.get(k, [])[a:b + 1]


class FakeBus:
    def __init__(self):
        self.r = FakeRedis()

    async def set_json(self, k, v, ex=None):
        await self.r.set(k, S.dumps(v))

    async def get_json(self, k):
        raw = await self.r.get(k)
        return S.loads(raw) if raw else None


class FakeExchange:
    def __init__(self):
        self.agent = "0xagent"
        self.assets = {"SOL": {"index": 5, "szDecimals": 2, "maxLeverage": 20}}
        self.equity, self.mid = D(100), D(100)
        self.pos: dict[str, D] = {}
        self.trig: list[dict] = []
        self.orders: list[tuple] = []
        self.attach, self.trigger_error, self.fail = True, None, None
        self.oid = 0

    async def load_assets(self):
        pass

    async def agent_until(self):
        return None

    async def mids(self):
        return {"SOL": self.mid}

    async def account(self):
        return {"equity": self.equity, "available": self.equity, "upnl": D(0), "mode": "disabled", "positions": {
            c: {"coin": c, "szi": str(s), "positionValue": str(abs(s) * self.mid), "entryPx": "100",
                "unrealizedPnl": "0"} for c, s in self.pos.items() if s}}

    async def triggers(self):
        return {"SOL": [dict(t) for t in self.trig]} if self.trig else {}

    async def set_leverage(self, coin, lev):
        pass

    def _add(self, buy, size, px, kind):
        self.oid += 1
        self.trig.append({"oid": self.oid, "kind": kind, "px": px, "size": size, "side": "B" if buy else "A"})

    async def market(self, coin, buy, size, mid, reduce_only=False, stop=None, take=None):
        if self.fail:
            raise self.fail
        self.orders.append((buy, size, reduce_only))
        self.pos[coin] = self.pos.get(coin, D(0)) + (size if buy else -size)
        if not reduce_only and self.attach:
            self._add(not buy, size, stop, "sl")
            if take:
                self._add(not buy, size, take, "tp")
        return size, mid

    async def place_trigger(self, coin, buy, size, px, kind):
        if self.trigger_error:
            raise HyperliquidError(self.trigger_error)
        self._add(buy, size, px, kind)

    async def cancel(self, coin, oids):
        self.trig = [t for t in self.trig if t["oid"] not in oids]

    async def fills(self, start):
        return [{"coin": "SOL", "closedPnl": "0", "fee": "0.02", "px": "100", "sz": "0.46", "dir": "Open Long"},
                {"coin": "SOL", "closedPnl": "0.92", "fee": "0.02", "px": "102", "sz": "0.46", "dir": "Close Long"}]


def row(age_s=5, sl="98", tp="106", side="buy"):
    return SimpleNamespace(id=uuid.uuid4(), symbol="SOLUSDT", side=side, venue="bybit", avg_entry=D(100),
                           stop_loss=D(sl) if sl else None, take_profit=D(tp), decision_id=None, source="test",
                           opened_at=datetime.now(UTC) - timedelta(seconds=age_s))


@pytest.fixture
async def svc(monkeypatch):
    f = M.HyperliquidFollower.__new__(M.HyperliquidFollower)
    f.cfg = SimpleNamespace(hl_enabled=True, hl_live_orders=True, hl_testnet=False, hl_address=None, hl_agent_key=None,
                            hl_leverage=3, hl_test_deposit=D(100), hl_risk_pct=D(1), hl_max_positions=3,
                            hl_max_notional=D(2),
                            hl_daily_loss_pct=D(5), hl_max_loss_pct=D(20), hl_entry_window_s=120,
                            symbols=["SOLUSDT", "TAOUSDT"])
    f.env, f.stop_seen = f.cfg, None
    f.bus, f.client = FakeBus(), FakeExchange()
    f.address, f.public, f.switch = ADDR, "pub", {}
    f.leverage, f.backoff, f.last_error, f.assets_at, f.agent_until = {}, {}, None, -1e9, None
    f.main, f.rows, f.kill = {"positions": {}}, {}, False
    f.told = {}

    async def main_account():
        return f.main, f.rows

    async def kill(bus):
        return {"on": f.kill}

    monkeypatch.setattr(f, "main_account", main_account)
    monkeypatch.setattr(M, "get_kill_switch", kill)
    await f.bus.r.set(M.SINCE, (datetime.now(UTC) - timedelta(hours=1)).isoformat())

    def main(r, qty="50"):
        f.rows = {"bybit:SOLUSDT": r} if r else {}
        f.main["positions"] = {"bybit:SOLUSDT": {"qty": qty}} if r else {}

    f.set_main = main
    return f


async def age(f, s=60):
    """Pretend the copied trade was opened ``s`` seconds ago."""
    t = S.loads(await f.bus.r.hget(M.TRADES, "SOLUSDT"))
    t["opened_at"] = (datetime.now(UTC) - timedelta(seconds=s)).isoformat()
    await f.bus.r.hset(M.TRADES, "SOLUSDT", S.dumps(t))


async def test_open_move_reduce_close_settle(svc):
    r = row()
    svc.set_main(r)
    await svc.sync()
    ex = svc.client
    assert ex.orders == [(True, D("0.46"), False)] and [t["px"] for t in ex.trig] == [D(98), D(106)]
    await svc.sync()
    assert len(ex.orders) == 1 and len(ex.trig) == 2  # nothing to do
    r.stop_loss = D("99")  # the swarm trails its stop
    await svc.sync()
    assert sorted((t["kind"], t["px"]) for t in ex.trig) == [("sl", D(99)), ("tp", D(106))]
    svc.set_main(r, "25")  # half closed
    await svc.sync()
    assert ex.orders[-1] == (False, D("0.23"), True) and ex.pos["SOL"] == D("0.23")
    svc.set_main(None)
    await svc.sync()
    assert ex.orders[-1] == (False, D("0.23"), True) and ex.pos["SOL"] == 0
    await age(svc)
    await svc.sync()
    assert ex.trig == [] and not svc.bus.r.h[M.TRADES]  # leftovers can't hit the next position
    done = S.loads(svc.bus.r.lists[M.CLOSED][0])
    assert D(done["pnl"]) == D("0.88") and D(done["exit_price"]) == 102


async def test_dry_run_sends_nothing(svc):
    svc.cfg.hl_live_orders = False
    svc.set_main(row())
    await svc.sync()
    await svc.sync()
    st = await svc.bus.get_json(M.STATUS)
    assert not svc.client.orders and len(st["actions"]) == 1 and "46.00" in st["actions"][0]["detail"]
    assert st["missing"] == ["TAOUSDT"]


@pytest.mark.parametrize(("params", "qty"), [({"hl_risk_mult": 0.25, "risk_mult": 0.1}, "0.11"), (None, "0.46"),
                                             ({"risk_mult": 0.25}, "0.46"), ({"hl_risk_mult": 3}, "0.46"),
                                             ({"hl_risk_mult": 0}, None)])
async def test_strategy_can_trade_at_a_share_of_the_risk(svc, params, qty):
    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def scalar(self, q):
            return params

    svc.Session = Session
    r = row()
    r.decision_id = uuid.uuid4()
    svc.set_main(r)
    await svc.sync()
    assert svc.client.orders == ([(True, D(qty), False)] if qty else [])


@pytest.mark.parametrize("change", ["old", "kill", "paused", "day", "small", "past_stop", "foreign"])
async def test_not_opened(svc, change):
    svc.set_main(row(age_s=300 if change == "old" else 5, sl="85" if change == "small" else "98"))
    if change == "kill":
        svc.kill = True
    elif change == "paused":
        await svc.bus.r.set(M.PAUSED, "1")
    elif change == "day":
        await svc.bus.set_json(M.DAY, {"day": datetime.now(UTC).date().isoformat(), "start": "106"})
    elif change == "past_stop":
        svc.client.mid = D("97.9")
    elif change == "foreign":
        svc.client.pos["SOL"] = D("1")
    await svc.sync()
    assert not svc.client.orders


async def test_stopped_out_trade_is_not_reopened(svc):
    svc.set_main(row())
    await svc.sync()
    svc.client.pos, svc.client.trig = {}, []
    await age(svc)
    await svc.sync()
    await svc.sync()
    assert len(svc.client.orders) == 1


async def test_missing_stop_is_placed_or_position_closed(svc):
    svc.client.attach = False
    svc.set_main(row())
    await svc.sync()
    assert {t["kind"] for t in svc.client.trig} == {"sl", "tp"}
    svc.client.trig, svc.client.trigger_error = [], "Invalid TP/SL price."
    await svc.sync()
    assert svc.client.orders[-1][2] is True and svc.client.pos["SOL"] == 0


async def test_total_loss_closes_all_and_stops_for_good(svc):
    r = row()
    svc.set_main(r)
    await svc.sync()
    svc.client.equity = D("79")
    await svc.sync()
    assert svc.client.pos["SOL"] == 0
    svc.client.equity = D("100")
    svc.set_main(row())
    await svc.sync()
    assert len(svc.client.orders) == 2 and (await svc.bus.get_json(M.STATUS))["halt"]


async def test_lost_reply_keeps_the_trade_known(svc):
    svc.client.fail = httpx.ReadTimeout("x")
    svc.set_main(row())
    await svc.sync()
    assert "SOLUSDT" in svc.bus.r.h[M.TRADES]  # it may have filled: the next pass finds out
    svc.client.fail, svc.backoff = None, {}
    svc.client.pos["SOL"] = D("0.46")
    await svc.sync()
    assert {t["kind"] for t in svc.client.trig} == {"sl", "tp"}


async def test_usdc_left_on_spot_is_explained(svc):
    async def account():
        zero = {"equity": D(0), "available": D(0), "upnl": D(0)}
        return zero | {"mode": "default", "positions": {}, "idle_spot": D(110)}

    svc.client.account = account
    svc.set_main(row())
    await svc.sync()
    st = await svc.bus.get_json(M.STATUS)
    assert not svc.client.orders and "110.00 USDC лежат на Spot" in st["error"] and not st["halt"]


async def test_exchange_refusal_leaves_no_trade(svc):
    svc.client.fail = HyperliquidError("Insufficient margin to place order.")
    svc.set_main(row())
    await svc.sync()
    assert not svc.bus.r.h[M.TRADES] and "margin" in (await svc.bus.get_json(M.STATUS))["error"]


# ---- key saved in «Настройки профиля» ----------------------------------------------------


def test_liquidation_stays_behind_the_stop():
    assert M.safe_leverage(D("0.03"), 5, 40) == 5
    assert M.safe_leverage(D("0.06"), 5, 5) == 5  # liquidation 9.1% away
    assert M.safe_leverage(D("0.10"), 5, 10) == 4
    assert M.safe_leverage(D("0.10"), 5, 5) == 3
    assert M.safe_leverage(D("0.9"), 5, 5) == 1


async def test_size_is_cut_to_the_free_margin(svc):
    acc = svc.client.account

    async def busy():
        return await acc() | {"available": D(10)}

    svc.client.account = busy
    svc.set_main(row())
    await svc.sync()
    assert svc.client.pos["SOL"] == D("0.28")  # 10 x 0.95 x 3


async def test_manual_close_on_demo_keeps_the_trade(svc):
    r = row()
    svc.set_main(r)
    await svc.sync()
    mark = {"at": (datetime.now(UTC) + timedelta(seconds=1)).isoformat(), "source": "manual:close", "fraction": None}
    await svc.bus.r.hset(S.MANUAL_EXITS, "bybit:SOLUSDT", S.dumps(mark))
    svc.set_main(None)
    await svc.sync()
    await svc.sync()
    assert svc.client.pos["SOL"] > 0 and {t["px"] for t in svc.client.trig} == {D(98), D(106)}
    p = (await svc.bus.get_json(M.STATUS))["positions"][0]
    assert p["manual"] and p["managed"] and D(p["stop_loss"]) == 98
    svc.client.trig = [t for t in svc.client.trig if t["kind"] != "sl"]  # its own stop is still looked after
    await svc.sync()
    assert {t["kind"] for t in svc.client.trig} == {"sl", "tp"}
    svc.client.equity = D(79)  # the total limit still closes it
    await svc.sync()
    assert svc.client.pos["SOL"] == 0


async def test_older_manual_mark_does_not_count(svc):
    mark = {"at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(), "source": "manual:close", "fraction": None}
    await svc.bus.r.hset(S.MANUAL_EXITS, "bybit:SOLUSDT", S.dumps(mark))
    svc.set_main(row())
    await svc.sync()
    svc.set_main(None)
    await svc.sync()
    assert svc.client.pos["SOL"] == 0


async def test_commands_from_the_terminal(svc):
    cmd = {"symbol": "SOLUSDT"}
    assert not (await svc.command(cmd | {"op": "close"}))["ok"]
    r = row()
    svc.set_main(r)
    await svc.sync()
    size = svc.client.pos["SOL"]
    assert not (await svc.command(cmd | {"op": "protect", "stop_loss": "101"}))["ok"]
    assert (await svc.command(cmd | {"op": "protect", "stop_loss": "99"}))["ok"]
    r.stop_loss = D(97)  # the main stop moves: this trade no longer follows it
    await svc.sync()
    assert {t["px"] for t in svc.client.trig} == {D(99), D(106)}
    assert not (await svc.command(cmd | {"op": "close", "fraction": "0.1"}))["ok"]
    assert (await svc.command(cmd | {"op": "close", "fraction": "0.5"}))["ok"]
    assert 0 < svc.client.pos["SOL"] < size
    await svc.sync()
    assert svc.client.pos["SOL"] > 0
    assert (await svc.command(cmd | {"op": "close"}))["ok"] and svc.client.pos["SOL"] == 0
    svc.client.pos["SOL"] = D(1)
    await svc.bus.r.hdel(M.TRADES, "SOLUSDT")
    assert "не рой" in (await svc.command(cmd | {"op": "close"}))["error"]


async def test_coin_closed_by_hand_is_not_opened_for_4h(svc):
    svc.set_main(row())
    await svc.sync()
    assert (await svc.command({"symbol": "SOLUSDT", "op": "close"}))["ok"]
    await svc.bus.r.hdel(M.TRADES, "SOLUSDT")
    n = len(svc.client.orders)
    svc.set_main(row())  # a new demo trade on the same coin
    await svc.sync()
    st = await svc.bus.get_json(M.STATUS)
    assert len(svc.client.orders) == n and "закрыли вручную" in st["actions"][0]["detail"]
    await svc.bus.r.delete(pause_key(HYPERLIQUID, "SOLUSDT"))  # 4 h later
    svc.set_main(row())
    await svc.sync()
    assert len(svc.client.orders) > n


async def test_refused_stop_leaves_the_old_one(svc):
    svc.set_main(row())
    await svc.sync()
    svc.client.trigger_error = "Invalid TP/SL price"
    assert not (await svc.command({"op": "protect", "symbol": "SOLUSDT", "stop_loss": "99"}))["ok"]
    assert {t["px"] for t in svc.client.trig} == {D(98), D(106)}
    assert not S.loads(await svc.bus.r.hget(M.TRADES, "SOLUSDT")).get("manual")


@pytest.fixture
def saved(svc, tmp_path, monkeypatch):
    """``svc`` that loads its account for real; ``saved.state`` is what the profile stored."""
    f = svc
    f.private, f.public = M.seal_pair(tmp_path / "seal.key")
    assert M.seal_pair(tmp_path / "seal.key") == (f.private, f.public)  # kept across restarts
    assert (tmp_path / "seal.key").stat().st_mode & 0o777 == 0o600
    f.client, f.account_raw, f.account_at, f.state = None, "unread", -1e9, {}
    f.live_state = {}

    class NoDb:
        async def __aenter__(self):
            return None

        async def __aexit__(self, *a):
            return None

    async def get_state(s, key):
        return f.state if key == M.ACCOUNT else f.live_state

    async def load():
        f.account_at = -1e9
        return await f.load_account()

    f.Session = NoDb
    f.load = load
    monkeypatch.setattr(M, "get_state", get_state)
    return f


def sealed(f, address=ADDR, key=KEY):
    return {"address": address, "agent": address_of(key), "sealed": M.keybox.seal(f.public, M.SEAL_OWNER, {"key": key})}


async def test_saved_key_is_opened_and_limits_restart_for_the_real_account(saved):
    f = saved
    f.cfg.hl_live_orders = False
    assert await f.load() and f.client.agent is None and f.address is None  # assumed deposit
    await f.bus.r.set(M.BASE, "100")
    f.state = sealed(f)
    assert KEY[2:] not in json.dumps(f.state)
    assert await f.load() and f.client.agent == address_of(KEY) and f.client.address == ADDR
    assert await f.bus.r.get(M.BASE) is None
    await f.bus.r.set(M.BASE, "110")
    f.state = sealed(f, key="0x" + "11" * 32)  # the key is replaced, the wallet stays
    assert await f.load() and f.client.agent == address_of("0x" + "11" * 32)
    assert await f.bus.r.get(M.BASE) == b"110"
    await f.bus.r.hset(M.TRADES, "SOLUSDT", "{}")
    f.state = sealed(f, address="0x" + "cd" * 20)
    assert not await f.load() and "прежнем кошельке" in f.last_error


async def test_live_needs_a_wallet_and_a_broken_seal_is_reported(saved):
    assert not await saved.load() and "подключите кошелёк" in saved.last_error
    saved.state = sealed(saved) | {"sealed": "v1.AAAA"}
    assert not await saved.load() and "введите его ещё раз" in saved.last_error


async def test_switch_in_the_profile_is_for_one_wallet(saved):
    f = saved
    f.cfg.hl_live_orders = False
    f.live_state = {"on": True, "address": ADDR}
    assert await f.load() and not f.live  # no wallet yet
    f.state = sealed(f)
    assert await f.load() and f.live
    f.live_state = {"on": False, "address": ADDR}
    assert await f.load() and not f.live
    f.live_state, f.state = {"on": True, "address": ADDR}, sealed(f, address="0x" + "cd" * 20)
    assert await f.load() and not f.live  # another wallet: switch it on again


async def test_switched_off_still_closes_open_trades(svc):
    svc.set_main(row())
    await svc.sync()
    assert svc.client.pos["SOL"] > 0
    svc.cfg.hl_live_orders = False
    svc.set_main(None)
    await svc.sync()
    assert svc.client.pos["SOL"] == 0 and svc.client.orders[-1][2]


@pytest.mark.parametrize("st,body,code", [
    ({"ok": True, "address": ADDR, "agent": "0xa"}, {"live": True}, None),
    ({"ok": True, "address": None, "agent": None}, {"live": True}, 409),
    ({"ok": False, "address": ADDR, "agent": "0xa", "error": "нет связи"}, {"live": True}, 409),
    ({"ok": True, "address": ADDR, "agent": "0xa"}, {"live": "yes"}, 422),
    ({}, {"live": False}, None)])
async def test_gateway_live_switch(monkeypatch, st, body, code):
    from fastapi import HTTPException

    from services.gateway import main as G

    stored = {}

    class Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        def add(self, row):
            stored["audit"] = row

        async def commit(self):
            pass

    async def put_state(s, k, v):
        stored[k] = v

    async def status(k):
        return st

    monkeypatch.setattr(G, "Session", Db)
    monkeypatch.setattr(G, "put_state", put_state)
    monkeypatch.setattr(G, "bus", SimpleNamespace(get_json=status))
    if code:
        with pytest.raises(HTTPException) as e:
            await G.hyperliquid_live(body)
        assert e.value.status_code == code and not stored
    else:
        assert await G.hyperliquid_live(body) == {"live": body["live"]}
        assert stored["hl:live"] == {"on": body["live"], "address": st.get("address")} and stored["audit"]


@pytest.mark.parametrize("manual", [False, True])
async def test_stop_all_closes_every_trade_opened_before_it(svc, manual):
    r = row()
    svc.set_main(r)
    await svc.sync()
    if manual:  # its pair on demo was closed by hand, so it lives apart
        await svc.bus.r.hset(S.MANUAL_EXITS, "bybit:SOLUSDT", S.dumps({"at": datetime.now(UTC).isoformat()}))
        svc.set_main(None)
        await svc.sync()
    svc.client.pos["TAO"] = D(1)  # opened on the exchange by the person: not the swarm's
    svc.backoff["SOLUSDT"] = 1e18
    await svc.bus.r.set(S.STOP_ALL, datetime.now(UTC).isoformat())
    svc.client.fail = HyperliquidError("busy")
    await svc.sync()
    assert svc.client.pos["SOL"] != 0
    svc.client.fail, svc.backoff = None, {}  # after the pause it is tried again
    await svc.sync()
    assert svc.client.pos == {"SOL": 0, "TAO": 1} and "Стоп всё" in S.loads(svc.bus.r.lists[M.ACTIONS][0])["detail"]
    await age(svc, 120)
    await svc.sync()
    svc.set_main(row())  # trading resumed: a newer trade is opened and stays
    await svc.sync()
    await svc.sync()
    assert svc.client.pos["SOL"] != 0


GOOD = {"risk_pct": "4", "daily_loss_pct": 25, "max_loss_pct": "25", "max_positions": 4, "max_notional": "4"}


@pytest.mark.parametrize("change,equity,code", [
    ({}, "100", None), ({"risk_pct": "2,5"}, "100", None), ({"risk_pct": "11"}, "100", 422),
    ({"risk_pct": "nan"}, "100", 422), ({"max_positions": "2.5"}, "100", 422), ({"max_notional": None}, "100", 422),
    ({"daily_loss_pct": 30}, "100", 422),  # above the total limit
    ({}, "75", 409),  # the total limit is already reached: it would close everything
    ({}, None, 409)])
async def test_gateway_limits(monkeypatch, change, equity, code):
    from fastapi import HTTPException

    from services.gateway import main as G

    stored = {}

    class Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        def add(self, row):
            stored["audit"] = row

        async def commit(self):
            pass

    async def put_state(s, k, v):
        stored[k] = v

    async def status(k):
        return {"ok": equity is not None, "base": "100", "equity": equity, "address": ADDR, "risk_pct": "6"}

    monkeypatch.setattr(G, "Session", Db)
    monkeypatch.setattr(G, "put_state", put_state)
    monkeypatch.setattr(G, "bus", SimpleNamespace(get_json=status))
    if code:
        with pytest.raises(HTTPException) as e:
            await G.hyperliquid_limits(GOOD | change)
        assert e.value.status_code == code and not stored
    else:
        got = await G.hyperliquid_limits(GOOD | change)
        assert stored["hl:limits"] == got and got["risk_pct"] == ("2.5" if change else "4")
        assert stored["audit"].before["risk_pct"] == "6"


async def test_profile_limits_size_new_trades_only(svc):
    from swarm_core.config.settings import Settings

    env = Settings(_env_file=None, hl_enabled=True, hl_live_orders=True, hl_risk_pct=D(1), symbols=["SOLUSDT"])
    svc.cfg = svc.env = env
    svc.set_main(row())
    await svc.sync()
    before = (list(svc.client.orders), dict(svc.client.pos), list(svc.client.trig))
    svc.set_limits(GOOD)
    assert (svc.cfg.hl_risk_pct, svc.cfg.hl_max_positions, svc.cfg.hl_leverage) == (D(4), 4, 5)
    await svc.sync()
    assert (svc.client.orders, svc.client.pos, svc.client.trig) == before  # the open trade is not touched
    st = await svc.bus.get_json(M.STATUS)
    assert (st["risk_pct"], st["max_notional"], st["floor"]) == ("4", "4", "75.00")
    svc.set_limits({"risk_pct": "bad"})
    assert svc.cfg.hl_risk_pct == 4  # unreadable: the working ones stay
    svc.set_limits(None)
    assert svc.cfg == env


async def test_gateway_seals_the_key(monkeypatch):
    from fastapi import HTTPException

    from services.gateway import main as G

    stored, private_public = {}, M.keybox.new_pair()

    class Db:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        def add(self, row):
            stored["audit"] = row

        async def commit(self):
            pass

    async def put_state(s, k, v):
        stored[k] = v

    async def status(k):
        return {"seal_key": private_public[1]}

    monkeypatch.setattr(G, "Session", Db)
    monkeypatch.setattr(G, "put_state", put_state)
    monkeypatch.setattr(G, "bus", SimpleNamespace(get_json=status))
    out = await G.hyperliquid_account_save({"address": ADDR.upper().replace("0X", "0x"), "key": KEY[2:]})
    assert out == {"address": ADDR, "agent": address_of(KEY)}
    assert KEY[2:] not in str(stored["hl:account"]) + str(stored["audit"].after)
    assert M.keybox.unseal(private_public[0], "hyperliquid", stored["hl:account"]["sealed"]) == {"key": KEY[2:]}
    for bad in ({"address": "0x1", "key": KEY}, {"address": ADDR, "key": "word " * 12}, {"address": ADDR, "key": "zz"},
                {"address": ADDR, "key": "0" * 64}, {"address": address_of(KEY), "key": KEY}):
        with pytest.raises(HTTPException) as e:
            await G.hyperliquid_account_save(bad)
        assert e.value.status_code == 422 and bad["key"] not in e.value.detail


async def test_writes_down_once_why_a_main_trade_was_not_copied(svc):
    svc.kill = True
    r = row()
    svc.set_main(r)
    await svc.sync()
    await svc.sync()
    skips = [S.loads(x) for x in svc.bus.r.lists[M.SKIPS]]
    assert not svc.client.orders and [x["main_id"] for x in skips] == [str(r.id)] and "Стоп всё" in skips[0]["reason"]
    svc.kill = False  # still fresh: it is copied after all
    await svc.sync()
    assert svc.client.pos["SOL"] > 0 and len(svc.bus.r.lists[M.SKIPS]) == 1


# ---- a take too small for an order on the exchange -----------------------------------------


@pytest.fixture
async def far(svc):
    """A copied short of 46 USDC whose take at 20 would be an order of 9.2 USDC. -> (service, main row)"""
    r = row(sl="102", tp="20", side="sell")
    svc.set_main(r, "-50")
    await svc.sync()
    return svc, r


def levels(f):
    return sorted((t["kind"], t["px"]) for t in f.client.trig)


async def position(f):
    return (await f.bus.get_json(M.STATUS))["positions"][0]


async def test_far_take_opens_with_the_stop_only(far):
    f, _ = far
    for _ in range(3):
        await f.sync()
    assert f.client.orders == [(False, D("0.46"), False)] and levels(f) == [("sl", D(102))]
    assert not f.bus.r.lists.get(M.SKIPS) and "закроет рой" in S.loads(f.bus.r.lists[M.ACTIONS][0])["detail"]
    p = await position(f)
    assert p["take_held"] and D(p["take_profit"]) == 20 and D(p["stop_loss"]) == 102


async def test_far_take_closes_with_the_main_trade(far):
    f, _ = far
    f.set_main(None)
    await f.sync()
    assert f.client.pos["SOL"] == 0 and f.client.orders[-1] == (True, D("0.46"), True)


@pytest.mark.parametrize("manual", [False, True])
async def test_far_take_is_closed_by_the_service_at_its_price(far, manual):
    f, _ = far
    if manual:  # lives apart from demo: nothing else would close it in profit
        assert (await f.command({"op": "protect", "symbol": "SOLUSDT", "take_profit": "21"}))["ok"]
        assert "закроет рой" in S.loads(f.bus.r.lists[M.ACTIONS][0])["detail"]
        f.set_main(None)
    f.client.mid = D("21.5")
    await f.sync()
    assert f.client.pos["SOL"] < 0 and levels(f) == [("sl", D(102))]
    f.client.mid = D("20")
    await f.sync()
    assert f.client.pos["SOL"] == 0 and "дошла до тейка" in S.loads(f.bus.r.lists[M.ACTIONS][0])["detail"]


async def test_take_goes_on_the_exchange_when_it_gets_near_and_off_when_it_leaves(far):
    f, r = far
    r.take_profit = D(60)
    await f.sync()
    await f.sync()  # the status shows the orders read at the start of a pass
    assert levels(f) == [("sl", D(102)), ("tp", D(60))] and not (await position(f))["take_held"]
    r.take_profit = D(20)  # the old order must not close the trade too early
    await f.sync()
    assert levels(f) == [("sl", D(102))]


async def test_far_take_still_needs_a_stop(far):
    f, _ = far
    f.client.trig = []
    await f.sync()
    assert levels(f) == [("sl", D(102))]
    f.client.trig, f.client.trigger_error = [], "Invalid TP/SL price."
    await f.sync()
    assert f.client.pos["SOL"] == 0


async def test_refused_small_close_keeps_the_stop_and_is_tried_again(far):
    f, _ = far
    f.set_main(None)
    f.client.fail = HyperliquidError("Order must have minimum value of $10.")
    await f.sync()
    assert levels(f) == [("sl", D(102))] and "minimum value" in (await f.bus.get_json(M.STATUS))["error"]
    f.client.fail, f.backoff = None, {}
    await f.sync()
    assert f.client.pos["SOL"] == 0


def test_skip_reason_names_the_price_that_is_too_small():
    # a long with a far stop: over the minimum at the entry, under it at the stop, which must stand on the exchange
    q, why = M.entry_size(D(100), D(1), D(100), D("91.3"), D(200), 2)
    assert q == 0 and why == "меньше минимума биржи 10 USDC: вышло 11.00 USDC, по цене стопа 10.04"
