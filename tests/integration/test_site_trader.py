"""services/site_trader against a fake Bybit demo account; needs Postgres. docs/accounts.md"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from swarm_core.accounts import keybox
from swarm_core.adapters.bybit.demo import BybitDemoError
from swarm_core.db.models import (
    Account,
    Base,
    DecisionRow,
    PositionRow,
    SiteCode,
    SiteDemoAccount,
    SiteSession,
    SiteTrade,
    SiteUser,
)

from services.site_trader import main as M
from tests.integration.conftest import TEST_DB

TABLES = [m.__table__ for m in (Account, DecisionRow, PositionRow, SiteUser, SiteCode, SiteSession, SiteDemoAccount,
                                SiteTrade)]
PRIVATE, PUBLIC = keybox.new_pair()


class FakeBybit:
    """One user's demo account. Orders fill at once at `price`."""

    def __init__(self, equity="10000"):
        self.equity, self.price = D(equity), D("100")
        self.pos: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self.pnl: list[dict] = []
        self.stops: list[tuple] = []
        self.fail: Exception | None = None  # every call
        self.lose_answer = False  # the order arrives, its answer doesn't
        self.refuse: Exception | None = None  # new orders

    async def close(self):
        pass

    def _up(self):
        if self.fail:
            raise self.fail

    async def wallet(self):
        self._up()
        return {"equity": self.equity, "available": self.equity, "upnl": D(0)}

    async def positions(self):
        self._up()
        return [{"symbol": s, "side": p["side"], "size": str(p["size"]), "avgPrice": str(p["entry"]),
                 "markPrice": str(self.price), "unrealisedPnl": "0", "stopLoss": str(p["sl"] or ""),
                 "takeProfit": str(p["tp"] or "")} for s, p in self.pos.items()]

    async def instrument(self, sym):
        return {"lotSizeFilter": {"qtyStep": "0.1", "minOrderQty": "0.1", "minNotionalValue": "5"},
                "priceFilter": {"tickSize": "0.01"}}

    async def _call(self, method, path, params=None):
        assert (method, path) == ("GET", "/v5/market/tickers")
        return {"list": [{"lastPrice": str(self.price)}]}

    async def set_leverage(self, *a):
        pass

    async def market(self, sym, side, qty, reduce_only, link, stop_loss=None, take_profit=None):
        self._up()
        assert len(link) <= 36
        if link in self.orders:
            raise BybitDemoError("/v5/order/create", M.DUPLICATE_LINK, "duplicate")
        if self.refuse:
            raise self.refuse
        self.orders[link] = {"orderStatus": "Filled", "cumExecQty": str(qty), "avgPrice": str(self.price),
                             "sym": sym, "side": side, "reduce": reduce_only}
        if reduce_only:
            self.reduce(sym, qty)
        else:
            self.pos[sym] = {"side": side, "size": qty, "entry": self.price, "sl": stop_loss, "tp": take_profit}
        if self.lose_answer:
            raise httpx.ReadTimeout("lost")
        return "oid"

    def reduce(self, sym, qty):
        p = self.pos[sym]
        qty = min(qty, p["size"])
        self.pnl.append({"createdTime": str(int(time.time() * 1000)), "closedSize": str(qty),
                         "cumEntryValue": str(qty * p["entry"]), "cumExitValue": str(qty * self.price),
                         "openFee": "1", "closeFee": "1"})
        p["size"] -= qty
        if p["size"] == 0:
            del self.pos[sym]

    async def order(self, sym, link):
        return self.orders.get(link)

    async def closed_pnl(self, sym, limit=10):
        return self.pnl

    async def trading_stop(self, sym, sl, tp):
        self.stops.append((sym, sl, tp))
        self.pos[sym]["sl"], self.pos[sym]["tp"] = sl, tp


@pytest.fixture
async def env(monkeypatch):
    eng = create_async_engine(TEST_DB)
    try:
        async with eng.begin() as c:
            await c.run_sync(lambda x: Base.metadata.create_all(x, tables=TABLES))
            await c.execute(text("TRUNCATE site_users, site_codes, positions, decisions, accounts CASCADE"))
    except OSError:
        pytest.skip("postgres not running")
    Session = async_sessionmaker(eng, expire_on_commit=False)

    class Env:
        kill = False
        redis_down = False
        account = uuid.uuid4()
        bybit: dict[str, FakeBybit] = {}

        async def user(self, name="ann", **kw):
            uid = uuid.uuid4()
            self.bybit[name] = FakeBybit()
            async with Session() as s:
                s.add(SiteUser(id=uid, email=f"{name}@mail.com", password_hash="x",
                               terms_accepted_at=datetime.now(UTC)))
                await s.flush()
                vals = {"trading": True, "trading_since": datetime.now(UTC) - timedelta(hours=1),
                        "risk_pct": D("1"), "daily_loss_pct": D(5), "state": {}} | kw
                s.add(SiteDemoAccount(user_id=uid, name=name, key_hint="x", bybit_uid=name, ip_bound=True,
                                      equity=D(1), checked_at=datetime.now(UTC),
                                      sealed=keybox.seal(PUBLIC, str(uid), {"key": name, "secret": "s"}), **vals))
                await s.commit()
            return uid

        async def main(self, sym="SOLUSDT", side="buy", qty="50", entry="100", sl="98", tp="106", age_s=5,
                       strategy="breakout"):
            """strategy=None: opened by the owner by hand."""
            d = DecisionRow(id=uuid.uuid4(), venue="bybit", symbol=sym, timeframe="5m", trigger_type="x",
                            trigger_payload={}, status="executed", strategy_code=strategy) if strategy else None
            r = PositionRow(id=uuid.uuid4(), account_id=self.account, venue="bybit", symbol=sym, side=side, qty=D(qty),
                            avg_entry=D(entry), stop_loss=sl and D(sl), take_profit=D(tp), realized_pnl=D(0),
                            fees=D(0), opened_at=datetime.now(UTC) - timedelta(seconds=age_s), source="x",
                            decision_id=d and d.id)
            async with Session() as s:
                if d:
                    s.add(d)
                s.add(r)
                await s.commit()
            return r.id

        async def set(self, model, key, value, **kw):
            async with Session() as s:
                await s.execute(update(model).where(key == value).values(**kw))
                await s.commit()

        async def trades(self, uid):
            async with Session() as s:
                return (await s.scalars(select(SiteTrade).where(SiteTrade.user_id == uid)
                                        .order_by(SiteTrade.opened_at))).all()

        async def acc(self, uid):
            async with Session() as s:
                return await s.get(SiteDemoAccount, uid)

        def trader(self):
            async def get(_key):
                if self.redis_down:
                    raise ConnectionError("redis")
                return str(self.account).encode()

            t = M.SiteTrader(None, PRIVATE, SimpleNamespace(r=SimpleNamespace(get=get)), Session)
            t.make_client = lambda key, secret: self.bybit[key]
            return t

    e = Env()
    e.bybit = {}

    async def kill(_bus):
        if e.redis_down:
            raise ConnectionError("redis")
        return {"on": e.kill}

    monkeypatch.setattr(M, "get_kill_switch", kill)
    async with Session() as s:
        s.add(Account(id=e.account, name="main", venue="bybit", mode="paper", starting_balance=D(1)))
        await s.commit()
    yield e
    await eng.dispose()


async def test_opens_by_own_risk_once_and_closes_with_main(env):
    ann = await env.user()
    bob = await env.user("bob", risk_pct=D("0.25"))
    src = await env.main()
    t = env.trader()
    for _ in range(3):
        await t.sync()
    await env.trader().sync()  # a restarted service
    a, b = env.bybit["ann"], env.bybit["bob"]
    assert len(a.orders) == len(b.orders) == 1
    # 1% of 10,000 over a 2.00 stop + 0.11 fees -> 47.3 SOL; bob risks a quarter of that
    assert (a.pos["SOLUSDT"]["size"], b.pos["SOLUSDT"]["size"]) == (D("47.3"), D("11.8"))
    assert (a.pos["SOLUSDT"]["sl"], a.pos["SOLUSDT"]["tp"]) == (D("98"), D("106"))
    st = (await env.acc(ann)).state
    assert st["error"] is None and st["positions"][0]["symbol"] == "SOLUSDT"

    a.price = b.price = D("103")
    await env.set(PositionRow, PositionRow.id, src, closed_at=datetime.now(UTC))
    await t.sync()
    await t.sync()
    assert not a.pos and not b.pos
    [x] = await env.trades(ann)
    assert (x.status, x.realized_pnl, x.exit_price) == ("closed", D("47.3") * 3 - 2, D(103))
    assert (await env.trades(bob))[0].status == "closed"


async def test_only_new_trades_of_the_main_account(env):
    ann = await env.user(trading_since=datetime.now(UTC) - timedelta(seconds=30))
    await env.main(age_s=60)  # opened before the user switched trading on
    off = await env.user("off", trading=False)
    await env.main("BTCUSDT", age_s=5, sl=None)  # no stop
    await env.trader().sync()
    assert not env.bybit["ann"].orders and not env.bybit["off"].orders
    assert [(x.symbol, x.status) for x in await env.trades(ann)] == [("BTCUSDT", "skipped")]
    assert await env.trades(off) == []


async def test_stop_and_partial_close_follow_main(env):
    ann = await env.user()
    src = await env.main()
    t = env.trader()
    await t.sync()
    b = env.bybit["ann"]
    await env.set(PositionRow, PositionRow.id, src, stop_loss=D("100.123"), qty=D(25))
    await t.sync()
    await t.sync()
    assert b.stops == [("SOLUSDT", D("100.12"), D("106"))]
    assert b.pos["SOLUSDT"]["size"] == D("23.7")  # half of 47.3 taken off, once
    await env.set(PositionRow, PositionRow.id, src, stop_loss=None)
    await t.sync()
    assert b.pos["SOLUSDT"]["sl"] == D("100.12")  # a stop is never taken away
    assert (await env.trades(ann))[0].status == "open"


async def test_stop_all_closes_only_swarm_trades_even_without_redis(env):
    ann = await env.user()
    await env.main()
    t = env.trader()
    await t.sync()
    b = env.bybit["ann"]
    b.pos["ETHUSDT"] = {"side": "Buy", "size": D(1), "entry": D(100), "sl": None, "tp": None}  # the user's own
    env.redis_down = True
    await env.set(SiteDemoAccount, SiteDemoAccount.user_id, ann, trading=False, stop_at=datetime.now(UTC))
    await t.sync()
    await t.sync()
    assert set(b.pos) == {"ETHUSDT"}
    acc = await env.acc(ann)
    assert acc.stop_at is None and (await env.trades(ann))[0].note == "Стоп всё"
    env.redis_down = False
    await t.sync()
    assert len(b.orders) == 2


async def test_stop_all_does_not_wait_for_the_error_pause(env):
    ann = await env.user()
    await env.main()
    t = env.trader()
    await t.sync()
    b = env.bybit["ann"]
    b.fail = BybitDemoError("/x", 10003, "bad key")
    await t.sync()
    assert "Demo Trading" in (await env.acc(ann)).state["error"]
    b.fail = None
    await env.set(SiteDemoAccount, SiteDemoAccount.user_id, ann, trading=False, stop_at=datetime.now(UTC))
    await t.sync()
    assert not b.pos


async def test_stop_pressed_during_a_pass_blocks_the_order(env):
    ann = await env.user()
    await env.main()
    t = env.trader()
    b = env.bybit["ann"]

    async def slow(*a):
        await env.set(SiteDemoAccount, SiteDemoAccount.user_id, ann, trading=False, stop_at=datetime.now(UTC))

    b.set_leverage = slow
    await t.sync()
    assert not b.orders and await env.trades(ann) == []


async def test_lost_answer_is_looked_up_not_repeated(env):
    ann = await env.user()
    src = await env.main()
    t = env.trader()
    b = env.bybit["ann"]
    b.lose_answer = True
    await t.sync()
    assert (await env.trades(ann))[0].status == "pending"
    t.backoff.clear()
    await t.sync()
    [x] = await env.trades(ann)
    assert (x.status, len(b.orders)) == ("open", 1)
    # the same for the closing order
    await env.set(PositionRow, PositionRow.id, src, closed_at=datetime.now(UTC))
    await t.sync()
    t.backoff.clear()
    await t.sync()
    b.lose_answer = False
    await env.set(SiteTrade, SiteTrade.user_id, ann, opened_at=datetime.now(UTC) - timedelta(seconds=20))
    for _ in range(3):
        t.backoff.clear()
        await t.sync()
    assert (await env.trades(ann))[0].status == "closed" and len(b.orders) == 2


async def test_closed_on_bybit_by_stop_loss(env):
    ann = await env.user()
    await env.main()
    t = env.trader()
    await t.sync()
    b = env.bybit["ann"]
    b.price = D(98)
    b.reduce("SOLUSDT", D("47.3"))
    await env.set(SiteTrade, SiteTrade.user_id, ann, opened_at=datetime.now(UTC) - timedelta(seconds=20))
    b.pnl[0]["createdTime"] = str(int(time.time() * 1000))
    await t.sync()
    [x] = await env.trades(ann)
    assert (x.status, x.realized_pnl) == ("closed", D("47.3") * -2 - 2)
    await t.sync()
    assert len(b.orders) == 1  # main is still open: no second entry


async def test_an_empty_answer_does_not_lose_a_trade(env):
    ann = await env.user()
    await env.main()
    t = env.trader()
    await t.sync()
    b = env.bybit["ann"]
    await env.set(SiteTrade, SiteTrade.user_id, ann, opened_at=datetime.now(UTC) - timedelta(seconds=20))
    keep, b.pos = b.pos, {}
    await t.sync()
    b.pos = keep
    await t.sync()
    [x] = await env.trades(ann)
    assert (x.status, x.closed_at) == ("open", None)


async def test_user_position_on_the_coin_is_left_alone(env):
    ann = await env.user()
    b = env.bybit["ann"]
    b.pos["SOLUSDT"] = {"side": "Sell", "size": D(3), "entry": D(100), "sl": None, "tp": None}
    src = await env.main()
    t = env.trader()
    await t.sync()
    await env.set(PositionRow, PositionRow.id, src, closed_at=datetime.now(UTC))
    await t.sync()
    assert not b.orders and b.pos["SOLUSDT"]["size"] == 3
    assert (await env.trades(ann))[0].status == "skipped"


async def test_one_broken_account_does_not_stop_the_others(env):
    ann = await env.user()
    await env.user("bob")
    env.bybit["ann"].fail = httpx.ConnectError("x")
    await env.main()
    await env.trader().sync()
    assert env.bybit["bob"].pos and (await env.acc(ann)).state["error"] == "Bybit сейчас не отвечает."


async def test_owner_kill_switch_and_daily_limit_block_new_trades(env):
    ann = await env.user()
    env.kill = True
    await env.main()
    t = env.trader()
    await t.sync()
    assert not env.bybit["ann"].orders and (await env.acc(ann)).state["paused"]
    env.kill = False
    env.bybit["ann"].equity = D("9500")  # -5% since the start of the day
    await t.sync()
    assert not env.bybit["ann"].orders and (await env.acc(ann)).state["limit_hit"]
    assert (await env.trades(ann))[0].note == "дневной лимит потерь"


async def test_refused_order_is_shown_and_not_repeated(env):
    ann = await env.user()
    env.bybit["ann"].refuse = BybitDemoError("/v5/order/create", 110007, "x")
    await env.main()
    t = env.trader()
    await t.sync()
    await t.sync()
    [x] = await env.trades(ann)
    assert (x.status, x.note) == ("failed", "На демо-счёте не хватает свободных средств.")


async def test_only_the_chosen_strategies_and_never_manual_trades(env):
    ann = await env.user(strategies=["breakout"])
    await env.user("bob")
    await env.main("SOLUSDT", strategy="breakout")
    await env.main("LTCUSDT", strategy="trend_pullback")
    await env.main("BTCUSDT", strategy=None)
    t = env.trader()
    await t.sync()
    assert set(env.bybit["ann"].pos) == {"SOLUSDT"} and set(env.bybit["bob"].pos) == {"SOLUSDT", "LTCUSDT"}
    assert [x.strategy for x in await env.trades(ann)] == ["breakout"]
    # giving a strategy up doesn't abandon its open trade
    await env.set(SiteDemoAccount, SiteDemoAccount.user_id, ann, strategies=["trend_pullback"])
    src = (await env.trades(ann))[0].source_id
    await env.set(PositionRow, PositionRow.id, src, closed_at=datetime.now(UTC))
    await t.sync()
    assert "SOLUSDT" not in env.bybit["ann"].pos
