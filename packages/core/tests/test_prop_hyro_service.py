"""services/prop_hyro against a fake HyroTrader Bybit demo sub-account and an in-memory Redis."""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from swarm_core.bus import streams as S
from swarm_core.prop.hyro import Challenge, make_rules
from swarm_core.risk.manual_pause import HYRO, pause_key, pause_reason

from services.prop_hyro import main as M


class FakeRedis:
    def __init__(self):
        self.kv, self.sets, self.hashes, self.lists = {}, {}, {}, {}

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v, ex=None):
        self.kv[k] = v if isinstance(v, bytes) else str(v).encode()

    async def delete(self, k):
        self.kv.pop(k, None)

    async def smembers(self, k):
        return {x.encode() for x in self.sets.get(k, set())}

    async def sadd(self, k, *v):
        self.sets.setdefault(k, set()).update(v)

    async def scard(self, k):
        return len(self.sets.get(k, set()))

    async def srem(self, k, v):
        self.sets.get(k, set()).discard(v)

    async def hgetall(self, k):
        return {a.encode(): b.encode() for a, b in self.hashes.get(k, {}).items()}

    async def hget(self, k, f):
        v = self.hashes.get(k, {}).get(f)
        return v.encode() if v is not None else None

    async def hset(self, k, f, v):
        self.hashes.setdefault(k, {})[f] = v.decode() if isinstance(v, bytes) else str(v)

    async def hdel(self, k, f):
        self.hashes.get(k, {}).pop(f, None)

    async def lpush(self, k, v):
        self.lists.setdefault(k, []).insert(0, v)

    async def ltrim(self, k, a, b):
        self.lists[k] = self.lists.get(k, [])[a:b + 1]

    async def lset(self, k, i, v):
        self.lists[k][i] = v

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


class FakeProp:
    """HyroTrader Bybit demo sub-account."""

    def __init__(self, equity=D("10000")):
        self.equity = equity
        self.pos: dict[str, dict] = {}
        self.orders: list[tuple] = []

    async def wallet(self):
        return {"equity": self.equity, "available": self.equity, "upnl": D(0)}

    async def positions(self):
        return [{"symbol": s, "side": p["side"], "size": str(p["size"]), "avgPrice": "100", "markPrice": "100",
                 "positionValue": str(p["size"] * 100), "unrealisedPnl": "0",
                 "stopLoss": str(p.get("sl") or ""), "takeProfit": str(p.get("tp") or "")}
                for s, p in self.pos.items() if p["size"] > 0]

    async def instrument(self, sym):
        return {"lotSizeFilter": {"qtyStep": "0.01", "minOrderQty": "0.01"}}

    async def turnover_24h(self, sym):
        return D("1e9")

    async def set_leverage(self, *a):
        pass

    async def market(self, sym, side, qty, reduce_only, link, stop_loss=None, take_profit=None):
        self.orders.append((sym, side, qty, reduce_only, stop_loss, take_profit))
        p = self.pos.get(sym)
        if reduce_only:
            p["size"] -= qty
        else:
            self.pos[sym] = {"side": side, "size": (p["size"] if p else D(0)) + qty, "sl": stop_loss,
                             "tp": take_profit}
        return "oid"

    async def closed_pnl(self, sym, limit=10, start_ms=None):
        return [r for r in getattr(self, "closed", []) if sym is None or r["symbol"] == sym]

    async def trading_stop(self, sym, sl, tp):
        self.pos[sym]["sl"], self.pos[sym]["tp"] = sl, tp


def row(sym="SOLUSDT", side="buy", entry="100", sl="98", tp="106", age_s=5):
    return SimpleNamespace(decision_id=None, symbol=sym, side=side, venue="bybit", avg_entry=D(entry), stop_loss=D(sl),
                           take_profit=D(tp), opened_at=datetime.now(UTC) - timedelta(seconds=age_s),
                           id=uuid.uuid4())


def follower(monkeypatch, dry=False, **cfg):
    f = M.HyroFollower.__new__(M.HyroFollower)
    f.cfg = SimpleNamespace(hyro_enabled=True, hyro_dry_run=dry, hyro_program="two_step", hyro_size_mult=D("1"),
                            hyro_leverage=5, hyro_entry_window_s=120, symbols=["SOLUSDT", "BTCUSDT"], **cfg)
    f.bus, f.client = FakeBus(), FakeProp()
    f.rules = make_rules("two_step", D("10000"))
    f.challenge, f.config_at, f.days_at, f.results_at = Challenge(initial=D("10000")), 0.0, -1e9, -1e9

    async def no_config(loop_t):
        return None

    monkeypatch.setattr(f, "load_config", no_config)
    f.instr, f.turnover, f.leverage_set, f.backoff, f.skipped, f.last_error = {}, {}, set(), {}, {}, None
    f.told = {}
    f.main = {"equity": "50000", "positions": {}}
    f.rows = {}

    async def main_account():
        return f.main, f.rows

    async def no_kill(bus):
        return {"on": False}

    async def share(s, decision_id):
        return f.share

    f.share, f.Session = D(1), contextlib.nullcontext
    monkeypatch.setattr(M, "decision_share", share)
    monkeypatch.setattr(f, "main_account", main_account)
    monkeypatch.setattr(M, "get_kill_switch", no_kill)
    return f


async def start(f):
    await f.bus.r.set(M.SINCE, (datetime.now(UTC) - timedelta(hours=1)).isoformat())


@pytest.mark.asyncio
async def test_copies_main_trade_with_stop_scaled_to_challenge(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    # main: 50 SOL on a 50k account, stop 2 away = 100 USDT risk (0.2%); prop 10k -> 10 SOL, 20 USDT risk
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row()}
    await f.sync()
    assert f.client.orders == [("SOLUSDT", "Buy", D("10.00"), False, D("98"), D("106"))]
    st = await f.bus.get_json(M.STATUS)
    assert st["guard"] == "ok" and D(st["floors"]["daily"]) == D("9500")
    # main closes -> prop closes
    f.main["positions"], f.rows = {}, {}
    await f.sync()
    assert f.client.orders[-1][:4] == ("SOLUSDT", "Sell", D("10.00"), True)


@pytest.mark.asyncio
async def test_late_trades_are_not_copied(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row(age_s=600)}
    await f.sync()
    assert f.client.orders == []


@pytest.mark.asyncio
async def test_risk_cap_shrinks_big_trade(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    # main risks 5% (2,500 on 50k): prop would risk 500 -> capped at 1% = 100 USDT -> 50 SOL at 2 USDT stop
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "1250"}}
    f.rows = {"bybit:SOLUSDT": row()}
    await f.sync()
    assert f.client.orders[0][2] <= D("50")


@pytest.mark.asyncio
async def test_flatten_near_daily_floor_and_halt(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row()}
    await f.sync()
    f.client.equity = D("9540")  # 40 above the 9,500 daily floor (< 0.5% = 50)
    await f.sync()
    assert f.client.orders[-1][3] is True  # closed
    st = await f.bus.get_json(M.STATUS)
    assert st["halt"]["until"] and st["guard"] == "flatten"
    # a new main trade is not copied while halted
    f.client.equity = D("9700")
    f.main["positions"]["bybit:BTCUSDT"] = {"qty": "0.5"}
    f.rows["bybit:BTCUSDT"] = row("BTCUSDT", entry="100", sl="99")
    n = len(f.client.orders)
    await f.sync()
    assert len(f.client.orders) == n


@pytest.mark.asyncio
async def test_dry_run_sends_nothing(monkeypatch):
    f = follower(monkeypatch, dry=True)
    await start(f)
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row()}
    await f.sync()
    await f.sync()
    assert f.client.orders == []
    acts = [S.loads(x) for x in await f.bus.r.lrange(M.ACTIONS, 0, 9)]
    assert len(acts) == 1 and acts[0]["kind"] == "open"


@pytest.mark.asyncio
async def test_manual_positions_left_alone(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    f.client.pos["BTCUSDT"] = {"side": "Buy", "size": D("1"), "sl": D("95")}
    await f.sync()
    assert f.client.orders == []


@pytest.mark.asyncio
async def test_paused_from_terminal_opens_nothing_but_still_closes(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row()}
    await f.sync()
    await f.bus.r.set(M.PAUSED, "1")
    f.main["positions"]["bybit:BTCUSDT"] = {"qty": "0.5"}
    f.rows["bybit:BTCUSDT"] = row("BTCUSDT", entry="100", sl="99")
    await f.sync()
    assert [o[0] for o in f.client.orders] == ["SOLUSDT"]
    del f.main["positions"]["bybit:SOLUSDT"], f.rows["bybit:SOLUSDT"]
    await f.sync()
    assert f.client.orders[-1][:4] == ("SOLUSDT", "Sell", D("10.00"), True)
    assert (await f.bus.get_json(M.STATUS))["paused"] is True


@pytest.mark.asyncio
async def test_trading_day_counts_closed_trades_the_hyrotrader_way(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row()}
    await f.sync()
    pr = (await f.bus.get_json(M.STATUS))["progress"]
    assert pr["days_traded"] == 0 and pr["min_days"] == 4 and D(pr["target_amount"]) == D("1000")  # opened only
    ms = int(datetime.now(UTC).timestamp() * 1000)
    day = datetime.now(UTC).date().isoformat()
    f.client.closed = [  # 10,000 initial: a day needs a closed trade worth >= 500 that moved >= 1%
        {"symbol": "BTCUSDT", "cumEntryValue": "400", "cumExitValue": "420", "updatedTime": str(ms)},  # too small
        {"symbol": "BTCUSDT", "cumEntryValue": "1000", "cumExitValue": "1005", "updatedTime": str(ms)},  # 0.5%
    ]
    f.days_at = -1e9
    await f.sync()
    await f.sync()
    assert (await f.bus.get_json(M.STATUS))["progress"]["days_traded"] == 0
    f.client.closed.append({"symbol": "LINKUSDT", "cumEntryValue": "1000", "cumExitValue": "988",
                            "updatedTime": str(ms)})
    f.days_at = -1e9
    await f.sync()
    await f.sync()  # progress is read at the start of a pass
    assert (await f.bus.get_json(M.STATUS))["progress"]["days_traded"] == 1
    assert await f.bus.r.smembers(M.DAYS) == {day.encode()}


@pytest.mark.asyncio
async def test_target_guard_halves_size_near_target(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    f.client.equity = D("10750")  # 75% of the 1,000 target, made over two days (40% one-day rule kept)
    await f.bus.r.hset(M.EOD, "2000-01-01", "10400")
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row()}
    await f.sync()
    assert f.client.orders[0][2] == D("5.00")  # 10 at full size
    assert (await f.bus.get_json(M.STATUS))["progress"]["risk_mult"] == "0.5"


async def test_own_risk_sizes_from_stop_and_keeps_share(monkeypatch):
    f = follower(monkeypatch)
    f.challenge = Challenge(initial=D("10000"), risk_pct=D("0.5"))
    await start(f)
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row()}  # entry 100, stop 98
    await f.sync()
    # 0.5% of 10,000 = 50 USDT at the stop; 2 + 0.11 fee per coin -> 23.69 (main share would give 10)
    assert f.client.orders[0][2] == D("23.69")
    f.rows["bybit:SOLUSDT"] = row(sl="100")  # stop moved to breakeven: the share stays fixed
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "25"}}
    await f.sync()
    assert f.client.orders[1][3] is True and f.client.pos["SOLUSDT"]["size"] == D("11.84")


async def test_own_risk_is_cut_by_the_share_of_the_decision(monkeypatch):
    f = follower(monkeypatch)
    f.challenge, f.share = Challenge(initial=D("10000"), risk_pct=D("0.5")), D("0.25")  # a strategy on trial
    await start(f)
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row()}
    await f.sync()
    assert f.client.orders[0][2] == D("5.92")


async def test_main_share_when_risk_not_set(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row()}
    await f.sync()
    assert f.client.orders[0][2] == D("10.00")


async def test_journal_links_decision_and_books_result(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    r = row()
    r.decision_id, r.source = uuid.uuid4(), "trend_pullback"
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": r}
    await f.sync()
    t = M.S.loads(await f.bus.r.hget(M.OPEN_TRADES, "SOLUSDT"))
    assert t["decision_id"] == str(r.decision_id) and D(t["qty"]) == 10 and t["strategy"] == "trend_pullback"
    # the prop stop fired on Bybit; its record arrives a pass later
    f.client.pos["SOLUSDT"]["size"] = D(0)
    await f.sync()
    assert await f.bus.r.hget(M.OPEN_TRADES, "SOLUSDT") is not None
    now_ms = int(datetime.now(UTC).timestamp() * 1000)
    f.client.closed = [{"symbol": "SOLUSDT", "closedSize": "10", "cumEntryValue": "1000", "cumExitValue": "980",
                        "openFee": "0.55", "closeFee": "0.54", "createdTime": str(now_ms)}]
    await f.sync()
    assert await f.bus.r.hget(M.OPEN_TRADES, "SOLUSDT") is None
    done = M.S.loads((await f.bus.r.lrange(M.CLOSED, 0, 0))[0])
    assert D(done["pnl"]) == D("-21.09") and D(done["exit_price"]) == D("98") and done["decision_id"]


async def open_sol(f):
    await start(f)
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "50"}}
    f.rows = {"bybit:SOLUSDT": row()}
    await f.sync()
    assert f.client.pos["SOLUSDT"]["size"] == D("10.00")


async def test_coin_changed_by_hand_no_longer_follows_main_levels(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    res = await f.command({"id": "1", "op": "protect", "symbol": "SOLUSDT", "stop_loss": "99"})
    assert res["ok"] and f.client.pos["SOLUSDT"]["sl"] == D("99") and f.client.pos["SOLUSDT"]["tp"] == D("106")
    f.rows["bybit:SOLUSDT"] = row(sl="98.5", tp="107")  # trailing on the main account
    await f.sync()
    # the coin lives on its own now: neither the stop nor the take follow the main account
    assert f.client.pos["SOLUSDT"]["sl"] == D("99") and f.client.pos["SOLUSDT"]["tp"] == D("106")
    st = await f.bus.get_json(M.STATUS)
    assert st["positions"][0]["manual"] is True


async def test_stop_on_wrong_side_rejected(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    res = await f.command({"id": "1", "op": "protect", "symbol": "SOLUSDT", "stop_loss": "101"})
    assert not res["ok"] and f.client.pos["SOLUSDT"]["sl"] == D("98")


async def test_partial_close_by_hand_detaches_from_main(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    res = await f.command({"id": "1", "op": "close", "symbol": "SOLUSDT", "fraction": "0.5"})
    assert res["ok"] and f.client.pos["SOLUSDT"]["size"] == D("5.00")
    await f.sync()  # not topped back up
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "25"}}  # main closes half: not repeated on a manual coin
    await f.sync()
    assert f.client.pos["SOLUSDT"]["size"] == D("5.00")
    f.main["positions"], f.rows = {}, {}  # main closes: the prop position stays open
    await f.sync()
    assert f.client.pos["SOLUSDT"]["size"] == D("5.00") and await f.bus.r.hget(M.MANUAL, "SOLUSDT") is not None
    # closed by hand later: back to normal, nothing reopened
    assert (await f.command({"id": "2", "op": "close", "symbol": "SOLUSDT", "fraction": "1"}))["ok"]
    await f.sync()
    assert await f.bus.r.hget(M.MANUAL, "SOLUSDT") is None and b"SOLUSDT" not in await f.bus.r.smembers(M.MANAGED)
    assert f.client.pos["SOLUSDT"]["size"] == 0


async def test_drawdown_guard_still_closes_coin_changed_by_hand(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    assert (await f.command({"id": "1", "op": "protect", "symbol": "SOLUSDT", "stop_loss": "99"}))["ok"]
    await f.bus.r.srem(M.MANAGED, "SOLUSDT")  # even if the swarm no longer counts it as its own
    f.client.equity = D("9540")
    await f.sync()
    assert f.client.pos["SOLUSDT"]["size"] == 0


async def test_full_close_by_hand_is_not_reopened(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    assert (await f.command({"id": "1", "op": "close", "symbol": "SOLUSDT", "fraction": "1"}))["ok"]
    await f.sync()
    assert "SOLUSDT" not in {p["symbol"] for p in await f.client.positions()}
    assert len(f.client.orders) == 2


async def test_too_small_part_rejected(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    f.client.pos["SOLUSDT"]["size"] = D("0.03")
    res = await f.command({"id": "1", "op": "close", "symbol": "SOLUSDT", "fraction": "0.25"})
    assert not res["ok"] and len(f.client.orders) == 1


async def test_auto_breakeven_on_prop(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    await f.bus.r.hset(M.AUTO_BE, "SOLUSDT", M.S.dumps({"side": "Buy", "trigger": "101", "stop": "99.5"}))
    await f.sync()  # mark 100 < trigger 101: waits
    assert f.client.pos["SOLUSDT"]["sl"] == D("98")
    assert (await f.bus.get_json(M.STATUS))["positions"][0]["auto_breakeven"]["trigger"] == "101"
    await f.bus.r.hset(M.AUTO_BE, "SOLUSDT", M.S.dumps({"side": "Buy", "trigger": "100", "stop": "99.5"}))
    await f.sync()
    assert f.client.pos["SOLUSDT"]["sl"] == D("99.5") and await f.bus.r.hget(M.AUTO_BE, "SOLUSDT") is None
    await f.sync()  # the main account's stop (98) does not undo it
    assert f.client.pos["SOLUSDT"]["sl"] == D("99.5")


async def test_order_by_hand_on_prop_only(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    await f.bus.set_json(M.S.mark_key("bybit", "BTCUSDT"), {"mark_price": "100"})
    cmd = {"id": "1", "op": "open", "symbol": "BTCUSDT", "side": "buy", "qty": "5", "stop_loss": "98",
           "take_profit": "106"}
    res = await f.command(cmd)
    assert res["ok"] and f.client.orders == [("BTCUSDT", "Buy", D("5"), False, D("98"), D("106"))]
    assert await f.bus.r.hget(M.MANUAL, "BTCUSDT") is not None
    t = M.S.loads(await f.bus.r.hget(M.OPEN_TRADES, "BTCUSDT"))
    assert t["strategy"] == "manual" and t["qty"] == "5"
    # the main account knows nothing about it: a sync pass leaves it alone
    await f.sync()
    assert len(f.client.orders) == 1 and f.client.pos["BTCUSDT"]["size"] == D("5")
    # a second order on the same coin, a stop on the wrong side, or too much risk are refused / shrunk
    assert not (await f.command(cmd))["ok"]
    bad = cmd | {"symbol": "SOLUSDT", "stop_loss": "101"}
    await f.bus.set_json(M.S.mark_key("bybit", "SOLUSDT"), {"mark_price": "100"})
    assert "стоп" in (await f.command(bad))["error"]
    big = cmd | {"symbol": "SOLUSDT", "qty": "1000"}  # 2,000 USDT at the stop: capped at 1% = 100 USDT
    res = await f.command(big)
    assert res["ok"] and D(res["filled_qty"]) <= D("50") and res["reduced"]


def manual_exit(fraction=None, age_s=1):
    at = (datetime.now(UTC) - timedelta(seconds=age_s)).isoformat()
    return M.S.dumps({"at": at, "source": "manual:close", "fraction": fraction})


async def test_main_closed_by_hand_leaves_prop_open_with_its_levels(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    # the person closes the main position in the terminal: the gateway marks it, then the position goes
    await f.bus.r.hset(M.S.MANUAL_EXITS, "bybit:SOLUSDT", manual_exit())
    f.main["positions"], f.rows = {}, {}
    await f.sync()
    p = f.client.pos["SOLUSDT"]
    assert p["size"] == D("10.00") and p["sl"] == D("98") and p["tp"] == D("106")
    assert await f.bus.r.hget(M.MANUAL, "SOLUSDT") is not None
    acts = [M.S.loads(a) for a in await f.bus.r.lrange(M.ACTIONS, 0, 19)]
    assert acts[0]["kind"] == "detach" and "вручную" in acts[0]["detail"]
    # the drawdown guard still sees and closes it
    f.client.equity = D("9540")
    await f.sync()
    assert f.client.pos["SOLUSDT"]["size"] == 0


async def test_main_cut_by_hand_is_not_repeated_on_prop(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    await f.bus.r.hset(M.S.MANUAL_EXITS, "bybit:SOLUSDT", manual_exit("0.5"))
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "25"}}
    await f.sync()
    assert f.client.pos["SOLUSDT"]["size"] == D("10.00")


async def test_coin_closed_by_hand_on_prop_is_not_opened_for_4h(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    await f.command({"id": "1", "op": "close", "symbol": "SOLUSDT", "fraction": "0.5"})
    assert await pause_reason(f.bus, HYRO, "SOLUSDT") is None  # a part is not the whole trade
    await f.command({"id": "2", "op": "close", "symbol": "SOLUSDT", "fraction": "1"})
    f.main["positions"], f.rows = {}, {}
    await f.sync()
    n = len(f.client.orders)
    f.main["positions"] = {"bybit:SOLUSDT": {"qty": "-50"}}
    f.rows = {"bybit:SOLUSDT": row(side="sell", sl="102", tp="94")}
    await f.sync()
    await f.sync()
    assert len(f.client.orders) == n  # the other side waits too
    skips = [a for a in map(M.S.loads, await f.bus.r.lrange(M.ACTIONS, 0, 19)) if a["kind"] == "skip"]
    assert len(skips) == 1 and "закрыли вручную" in skips[0]["detail"]
    later = datetime.now(UTC) + timedelta(hours=4, seconds=1)
    assert await pause_reason(f.bus, HYRO, "SOLUSDT", later) is None


async def test_closing_own_manual_prop_trade_starts_no_pause(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    t = M.S.loads(await f.bus.r.hget(M.OPEN_TRADES, "SOLUSDT")) | {"strategy": "manual"}
    await f.bus.r.hset(M.OPEN_TRADES, "SOLUSDT", M.S.dumps(t))
    await f.command({"id": "1", "op": "close", "symbol": "SOLUSDT", "fraction": "1"})
    assert await pause_reason(f.bus, HYRO, "SOLUSDT") is None


async def test_pause_without_a_journal_entry(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    await f.bus.r.hdel(M.OPEN_TRADES, "SOLUSDT")  # the service restarted between the order and its journal entry
    await f.command({"id": "1", "op": "close", "symbol": "SOLUSDT", "fraction": "1"})
    assert await pause_reason(f.bus, HYRO, "SOLUSDT")


async def test_strategy_exit_on_prop_starts_no_pause(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    f.main["positions"], f.rows = {}, {}
    await f.sync()
    assert f.client.pos["SOLUSDT"]["size"] == 0 and await pause_reason(f.bus, HYRO, "SOLUSDT") is None


async def test_strategy_exit_and_old_marks_still_close_prop(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    # an old mark (a manual close of an earlier trade) does not count
    await f.bus.r.hset(M.S.MANUAL_EXITS, "bybit:SOLUSDT", manual_exit(age_s=M.MANUAL_EXIT_WINDOW_S + 60))
    f.main["positions"], f.rows = {}, {}  # the swarm's own exit
    await f.sync()
    assert f.client.pos["SOLUSDT"]["size"] == 0


async def test_mark_already_acted_on_does_not_detach_the_next_trade(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    mark = manual_exit()
    await f.bus.r.hset(M.S.MANUAL_EXITS, "bybit:SOLUSDT", mark)
    await f.sync()
    assert await f.bus.r.hget(M.MANUAL, "SOLUSDT") is not None
    await f.command({"id": "1", "op": "close", "symbol": "SOLUSDT", "fraction": "1"})
    f.main["positions"], f.rows = {}, {}
    await f.sync()
    await f.bus.r.delete(pause_key(HYRO, "SOLUSDT"))  # as if the 4 h pause after the manual close were over
    await open_sol(f)  # next trade on the same coin within the window: follows the main account normally
    assert await f.bus.r.hget(M.MANUAL, "SOLUSDT") is None
    f.main["positions"], f.rows = {}, {}
    await f.sync()
    assert f.client.pos["SOLUSDT"]["size"] == 0


async def stop_all(f, age_s=0):
    await f.bus.r.set(M.S.STOP_ALL, (datetime.now(UTC) - timedelta(seconds=age_s)).isoformat())


async def test_stop_all_closes_detached_and_hand_opened_trades(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    await f.bus.r.hset(M.S.MANUAL_EXITS, "bybit:SOLUSDT", manual_exit())
    f.main["positions"], f.rows = {}, {}
    await f.sync()  # an ordinary close by hand on demo: the prop copy stays
    await f.bus.set_json(M.S.mark_key("bybit", "BTCUSDT"), {"mark_price": "100"})
    hand = {"id": "1", "op": "open", "symbol": "BTCUSDT", "side": "buy", "qty": "5", "stop_loss": "98"}
    assert (await f.command(hand))["ok"]
    f.client.pos["ETHUSDT"] = {"side": "Buy", "size": D(1)}  # opened on the exchange itself: not ours
    assert f.client.pos["SOLUSDT"]["size"] > 0

    await stop_all(f)
    ok, fail = f.client.market, {"SOLUSDT"}

    async def flaky(sym, *a, **kw):
        if sym in fail:
            raise RuntimeError("busy")
        return await ok(sym, *a, **kw)

    f.client.market = flaky
    await f.sync()
    assert f.client.pos["BTCUSDT"]["size"] == 0 and f.client.pos["SOLUSDT"]["size"] > 0
    fail.clear()
    await f.sync()  # tried again
    assert f.client.pos["SOLUSDT"]["size"] == 0 and f.client.pos["ETHUSDT"]["size"] == 1
    await f.sync()
    # trading resumed: the next trade by hand stays, the press is used up
    assert (await f.command(hand))["ok"]
    n = len(f.client.orders)
    await f.sync()
    assert len(f.client.orders) == n and f.client.pos["BTCUSDT"]["size"] == 5


async def test_stop_all_long_ago_is_not_carried_out(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    await f.command({"id": "1", "op": "protect", "symbol": "SOLUSDT", "stop_loss": "97"})
    t = M.S.loads(await f.bus.r.hget(M.OPEN_TRADES, "SOLUSDT"))
    t["opened_at"] = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    await f.bus.r.hset(M.OPEN_TRADES, "SOLUSDT", M.S.dumps(t))
    await stop_all(f, M.STOP_WINDOW_S + 60)
    await f.sync()
    assert f.client.pos["SOLUSDT"]["size"] > 0


async def test_late_closed_pnl_record_still_gives_the_result(monkeypatch):
    f = follower(monkeypatch)
    now = datetime.now(UTC)
    opened, closed = now - timedelta(hours=5), now - timedelta(hours=2)

    def finished(sym, pnl=None):
        return M.S.dumps({"symbol": sym, "side": "sell", "qty": "10", "opened_at": opened.isoformat(),
                          "closed_at": closed.isoformat(), "pnl": pnl, "exit_price": None})

    def rec(sym, created, exit_value):
        return {"symbol": sym, "closedSize": "10", "cumEntryValue": "100", "cumExitValue": exit_value, "openFee": "1",
                "closeFee": "1", "createdTime": str(int(created.timestamp() * 1000))}

    f.bus.r.lists[M.CLOSED] = [finished("SOLUSDT"), finished("BTCUSDT", "5")]
    await f.sync()  # Bybit has no record yet
    assert M.S.loads(f.bus.r.lists[M.CLOSED][0])["pnl"] is None
    f.client.closed = [rec("SOLUSDT", opened, "110"), rec("BTCUSDT", opened, "110"),
                       rec("SOLUSDT", closed + timedelta(minutes=5), "500")]  # the next trade of the same coin
    f.results_at = -1e9
    await f.sync()
    sol, btc = (M.S.loads(x) for x in f.bus.r.lists[M.CLOSED])
    assert (sol["pnl"], sol["exit_price"], btc["pnl"]) == ("-12", "11", "5")


async def why_not(f):
    return [(x["main_id"], x["reason"]) for x in map(M.S.loads, await f.bus.r.lrange(M.SKIPS, 0, 19))]


async def test_writes_down_once_why_a_main_trade_was_not_copied(monkeypatch):
    f = follower(monkeypatch)
    await start(f)
    await f.bus.r.set(M.PAUSED, "1")
    r = row()
    f.main["positions"], f.rows = {"bybit:SOLUSDT": {"qty": "50"}}, {"bybit:SOLUSDT": r}
    await f.sync()
    await f.sync()
    assert not f.client.orders
    assert await why_not(f) == [(str(r.id), "новые сделки на пропе были выключены вами")]
    old = row(age_s=600)  # opened long before: it was never about to be copied now
    f.rows = {"bybit:SOLUSDT": old}
    await f.sync()
    assert len(await why_not(f)) == 1
    await f.bus.r.set(M.PAUSED, "0")
    small = row()
    f.main["positions"], f.rows = {"bybit:SOLUSDT": {"qty": "0.0001"}}, {"bybit:SOLUSDT": small}
    await f.sync()
    assert (await why_not(f))[0] == (str(small.id), "объём меньше минимального на Bybit")


async def test_a_copied_trade_leaves_no_reason(monkeypatch):
    f = follower(monkeypatch)
    await open_sol(f)
    await f.sync()
    assert await why_not(f) == []


@pytest.mark.asyncio
async def test_a_lost_link_leaves_no_error_after_recovery(monkeypatch):
    f = M.HyroFollower.__new__(M.HyroFollower)
    f.cfg = SimpleNamespace(hyro_enabled=True, live_trading_enabled=False, hyro_api_key="k", hyro_api_secret="s",
                            bybit_demo_api_key=None, hyro_program="two_step", hyro_initial_balance=D(5000),
                            hyro_dry_run=False, hyro_poll_s=3)
    f.challenge, f.last_error, f.lock = object(), None, asyncio.Lock()
    seen, passes = [], []

    async def nothing(*_):
        pass

    async def status(**kw):
        seen.append(kw)

    async def sync():
        passes.append(1)
        if len(passes) == 1:
            raise RuntimeError("10016 Internal System Error")
        if len(passes) == 3:
            raise asyncio.CancelledError
        await status(ok=True, error=f.last_error)

    f.load_config, f.commands, f.status, f.sync = nothing, nothing, status, sync
    monkeypatch.setattr(M.asyncio, "sleep", nothing)
    with pytest.raises(asyncio.CancelledError):
        await f.run()
    assert seen == [{"ok": False, "error": "10016 Internal System Error"}, {"ok": True, "error": None}]
