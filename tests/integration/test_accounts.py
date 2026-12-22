"""Public site accounts against a real Postgres. The point of most tests: a registered user, or nobody at all,
never passes the check that guards the owner's dashboard."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import create_async_engine
from swarm_core.accounts import demo_key, keybox
from swarm_core.config.settings import get_settings
from swarm_core.db.models import (
    Base,
    DecisionRow,
    SiteCode,
    SiteDemoAccount,
    SiteSession,
    SiteTrade,
    SiteUser,
    StrategyRow,
    SystemState,
)

from tests.integration.conftest import TEST_DB

PW = "long enough password"
PRIVATE, PUBLIC = keybox.new_pair()
TABLES = [m.__table__ for m in (SiteUser, SiteCode, SiteSession, SiteDemoAccount, SiteTrade,
                                DecisionRow, StrategyRow, SystemState)]


@pytest.fixture
async def site(tmp_path, monkeypatch):
    eng = create_async_engine(TEST_DB)
    try:
        async with eng.begin() as c:
            await c.run_sync(lambda x: Base.metadata.create_all(x, tables=TABLES))
            await c.execute(text("TRUNCATE site_users, site_codes, strategies, decisions, system_state CASCADE"))
    except OSError:
        pytest.skip("postgres not running")
    f = tmp_path / "secret.json"
    f.write_text(json.dumps({"user": "boss", "salt": "00" * 16, "session_key": "cd" * 32,
                             "hash": hashlib.scrypt(b"owner pass", salt=bytes(16), n=2**14, r=8, p=1).hex()}))
    from services.accounts import main as m

    cfg = get_settings().model_copy(update={
        "database_url": TEST_DB, "login_config": str(f), "signup_open": True, "smtp_host": "smtp.test",
        "smtp_from": "bot@test.org", "site_keys_public": PUBLIC, "site_server_ip": "5.6.7.8",
        "site_trading": True})
    monkeypatch.setattr(m, "get_settings", lambda: cfg)
    box: list[tuple[str, str, str]] = []
    monkeypatch.setattr(m.mail, "send", lambda _cfg, to, subject, body: box.append((to, subject, body)))

    class Site:
        app, mails, engine, settings, mod = m.app, box, eng, cfg, m

        def browser(self, ip="1.1.1.1"):
            return httpx.AsyncClient(transport=httpx.ASGITransport(app=m.app), base_url="https://site.test",
                                     headers={"x-forwarded-for": ip})

        async def code(self) -> str:
            while m.app.state.bg:
                await asyncio.gather(*m.app.state.bg)
            return re.search(r"\b\d{6}\b", box[-1][1]).group()

        async def signup(self, b, email="ann@mail.com", pw=PW):
            r = await b.post("/auth/signup", json=form(email, pw))
            assert r.status_code == 200, r.text
            return r.json()["id"]

        async def register(self, b, email="ann@mail.com", pw=PW):
            cid = await self.signup(b, email, pw)
            r = await b.post("/auth/verify", json={"id": cid, "code": await self.code()})
            assert r.status_code == 200, r.text

    async with m.app.router.lifespan_context(m.app):
        yield Site()
    await eng.dispose()


def form(email="ann@mail.com", pw=PW, **kw):
    return {"email": email, "password": pw, "adult_and_terms": True, "demo_risk": True, **kw}


async def access(b, uri="/api/v1/positions"):
    return (await b.get("/auth/check", headers={"x-forwarded-uri": uri})).status_code


async def test_only_the_owner_reaches_the_dashboard(site):
    async with site.browser() as anon, site.browser() as user, site.browser() as boss:
        await site.register(user)
        r = await boss.post("/auth/login", json={"login": "Boss", "password": "owner pass"})
        assert r.json() == {"home": "/"}
        for uri in ("/", "/api/v1/positions", "/ws", "/api/v1/system/stop-all", "/anything", "//", "/?x=/welcome"):
            assert await access(anon, uri) != 200
            assert await access(user, uri) != 200
            assert await access(boss, uri) == 200
        r = await anon.get("/auth/check", headers={"x-forwarded-uri": "/"})
        assert (r.status_code, r.headers["location"]) == (302, "/welcome")
        r = await user.get("/auth/check", headers={"x-forwarded-uri": "/"})
        assert (r.status_code, r.headers["location"]) == (302, "/profile")


async def test_signup_flow_and_session(site):
    async with site.browser() as b:
        cid = await site.signup(b, " Ann@Mail.com ")
        code = await site.code()
        assert site.mails[-1][0] == "ann@mail.com"
        assert (await b.get("/auth/me")).status_code == 401  # no account before the code
        wrong = f"{(int(code) + 1) % 1_000_000:06d}"
        assert (await b.post("/auth/verify", json={"id": cid, "code": wrong})).status_code == 400
        r = await b.post("/auth/verify", json={"id": cid, "code": code})
        cookie = next(c for c in r.headers.get_list("set-cookie") if c.startswith("swarm_user="))
        assert all(x in cookie for x in ("HttpOnly", "Secure", "SameSite=lax"))
        assert (await b.get("/auth/me")).json()["email"] == "ann@mail.com"
        assert (await b.post("/auth/verify", json={"id": cid, "code": code})).status_code == 410  # one use
        token = b.cookies["swarm_user"]
        await b.post("/auth/logout")
        b.cookies.set("swarm_user", token)
        assert (await b.get("/auth/me")).status_code == 401  # logout ends it on the server too
    async with site.browser() as b:
        r = await b.post("/auth/login", json={"login": "ANN@mail.com", "password": PW})
        assert r.json() == {"home": "/profile"}


async def test_code_allows_five_guesses_even_after_resend(site):
    async with site.browser() as b:
        cid = await site.signup(b)
        code = await site.code()
        wrong = f"{(int(code) + 1) % 1_000_000:06d}"
        assert (await b.post("/auth/resend", json={"id": cid})).status_code == 429  # once a minute
        for _ in range(4):
            assert (await b.post("/auth/verify", json={"id": cid, "code": wrong})).status_code == 400
        async with site.engine.begin() as c:
            await c.execute(update(SiteCode).values(sent_at=text("now() - interval '2 minutes'")))
        assert (await b.post("/auth/resend", json={"id": cid})).status_code == 200
        new = await site.code()
        bad = f"{(int(new) + 1) % 1_000_000:06d}"
        assert (await b.post("/auth/verify", json={"id": cid, "code": bad})).status_code == 400
        assert (await b.post("/auth/verify", json={"id": cid, "code": new})).status_code == 410


async def test_expired_code(site):
    async with site.browser() as b:
        cid = await site.signup(b)
        async with site.engine.begin() as c:
            await c.execute(update(SiteCode).values(expires_at=text("now() - interval '1 second'")))
        assert (await b.post("/auth/verify", json={"id": cid, "code": await site.code()})).status_code == 410


async def test_strangers_signup_cannot_plant_a_password(site):
    """Someone starts a sign-up with Ann's address; Ann's own code still activates Ann's password."""
    async with site.browser("6.6.6.6") as eve, site.browser() as ann:
        await site.signup(eve, pw="planted by eve")
        await site.code()
        await site.register(ann)
        login = {"login": "ann@mail.com"}
        assert (await eve.post("/auth/login", json={**login, "password": "planted by eve"})).status_code == 401
        assert (await ann.post("/auth/login", json={**login, "password": PW})).status_code == 200


async def test_existing_address_looks_the_same_from_outside(site):
    async with site.browser() as ann, site.browser("2.2.2.2") as b:
        await site.register(ann)
        a, c = [await b.post("/auth/signup", json=form(e)) for e in ("ann@mail.com", "new@mail.com")]
        assert a.status_code == c.status_code == 200 and a.json().keys() == c.json().keys()
        await site.code()
        assert any(to == "ann@mail.com" and "уже есть" in subj for to, subj, _ in site.mails)
        n = len(site.mails)
        assert (await b.post("/auth/reset", json={"email": "nobody@mail.com"})).status_code == 200
        assert len(site.mails) == n


async def test_reset_password_logs_out_everywhere(site):
    async with site.browser() as old, site.browser("3.3.3.3") as b:
        await site.register(old)
        cid = (await b.post("/auth/reset", json={"email": "ann@mail.com"})).json()["id"]
        code = await site.code()
        # a reset code is not a sign-up code
        assert (await b.post("/auth/verify", json={"id": cid, "code": code})).status_code == 410
        r = await b.post("/auth/reset/confirm", json={"id": cid, "code": code, "password": "another password"})
        assert r.status_code == 200
        assert (await old.get("/auth/me")).status_code == 401
        assert (await b.get("/auth/me")).status_code == 200


async def test_change_password_and_delete(site):
    async with site.browser() as b, site.browser() as phone:
        await site.register(b)
        await phone.post("/auth/login", json={"login": "ann@mail.com", "password": PW})
        bad = {"current": "nope", "password": "another password"}
        assert (await b.post("/auth/password", json=bad)).status_code == 400
        assert (await b.post("/auth/password", json={**bad, "current": PW})).status_code == 200
        assert (await b.get("/auth/me")).status_code == 200
        assert (await phone.get("/auth/me")).status_code == 401
        assert (await b.post("/auth/delete", json={"current": "another password"})).status_code == 200
        assert (await b.get("/auth/me")).status_code == 401
        r = await b.post("/auth/login", json={"login": "ann@mail.com", "password": "another password"})
        assert r.status_code == 401


async def test_login_limit_is_not_reset_by_a_good_login(site):
    async with site.browser() as b, site.browser("9.9.9.9") as other:
        await site.register(b)
        good, bad = {"login": "ann@mail.com", "password": PW}, {"login": "boss", "password": "guess"}
        for i in range(10):
            assert (await b.post("/auth/login", json=bad)).status_code == 401
            if i == 5:
                assert (await b.post("/auth/login", json=good)).status_code == 200
        assert (await b.post("/auth/login", json={"login": "boss", "password": "owner pass"})).status_code == 429
        assert (await other.post("/auth/login", json={"login": "boss", "password": "owner pass"})).status_code == 200


async def test_signup_closed_by_default_and_without_mail(site):
    async with site.browser() as b:
        for change in ({"signup_open": False}, {"smtp_host": None}):
            site.app.state.cfg = site.settings.model_copy(update=change)
            assert (await b.get("/auth/config")).json() == {"signup_open": False}
            assert (await b.post("/auth/signup", json=form())).status_code == 403
        assert site.mails == []


@pytest.mark.parametrize("change", [{"email": "nope"}, {"password": "short"}, {"adult_and_terms": False},
                                    {"demo_risk": False}])
async def test_signup_rejects_bad_form(site, change):
    async with site.browser() as b:
        assert (await b.post("/auth/signup", json=form() | change)).status_code == 422
        assert site.mails == []


async def test_mail_limit_per_address(site):
    for i in range(5):
        async with site.browser(f"4.4.4.{i}") as b:
            await site.signup(b)
    async with site.browser("4.4.4.9") as b:
        assert (await b.post("/auth/signup", json=form())).status_code == 429


async def test_me_tells_owner_from_user(site):
    async with site.browser() as boss, site.browser() as ann:
        await site.register(ann)
        await boss.post("/auth/login", json={"login": "boss", "password": "owner pass"})
        assert (await boss.get("/auth/me")).json() == {"role": "owner", "name": "boss", "avatar": None}
        me = (await ann.get("/auth/me")).json()
        assert (me["role"], me["name"]) == ("user", "ann@mail.com")
        assert (await boss.get("/auth/demo")).status_code == 401


KEY = {"name": "", "api_key": " AbcdKeyKeyKeyZr ", "api_secret": "VerySecretValue123"}


@pytest.fixture
def bybit(monkeypatch):
    """What Bybit answers: a DemoKeyInfo or an exception."""
    state = {"answer": demo_key.DemoKeyInfo("77", demo_key.Decimal("50000"), True, None)}

    async def check(key, secret, http=None):
        if isinstance(state["answer"], Exception):
            raise state["answer"]
        return state["answer"]

    monkeypatch.setattr(demo_key, "check", check)
    return state


async def test_connect_demo_key(site, bybit):
    async with site.browser() as anon, site.browser() as b:
        assert (await anon.post("/auth/demo", json=KEY)).status_code == 401
        await site.register(b)
        assert (await b.get("/auth/demo")).json() == {"available": True, "server_ip": "5.6.7.8", "account": None}
        r = await b.post("/auth/demo", json=KEY)
        assert r.status_code == 200 and "VerySecret" not in r.text and "KeyKey" not in r.text
        acc = (await b.get("/auth/demo")).json()["account"]
        assert (acc["name"], acc["key_hint"], acc["equity"]) == ("Мой демо-счёт", "Abcd…Zr", "50000.00")
        async with site.engine.connect() as c:
            row = (await c.execute(select(SiteDemoAccount.__table__))).mappings().one()
        assert "VerySecret" not in str(dict(row)) and "KeyKey" not in str(dict(row))
        assert keybox.unseal(PRIVATE, str(row["user_id"]), row["sealed"]) == {
            "key": "AbcdKeyKeyKeyZr", "secret": "VerySecretValue123"}

        bybit["answer"] = demo_key.KeyRejected("Срок истёк")
        r = await b.post("/auth/demo", json=KEY | {"api_key": "OtherKey00"})
        assert (r.status_code, r.json()["detail"]) == (400, "Срок истёк")
        bybit["answer"] = demo_key.BybitUnavailable("x")
        assert (await b.post("/auth/demo", json=KEY)).status_code == 502
        assert (await b.get("/auth/demo")).json()["account"] == acc  # the working key stays

        assert (await b.post("/auth/demo/delete")).json()["account"] is None
        assert (await b.get("/auth/demo")).json()["account"] is None


async def test_demo_accounts_are_separate(site, bybit):
    async with site.browser() as ann, site.browser("2.2.2.2") as bob:
        await site.register(ann)
        await site.register(bob, "bob@mail.com")
        await ann.post("/auth/demo", json=KEY)
        assert (await bob.get("/auth/demo")).json()["account"] is None
        assert (await bob.post("/auth/demo", json=KEY)).status_code == 409  # one Bybit account, one user
        await bob.post("/auth/demo/delete")
        assert (await ann.get("/auth/demo")).json()["account"]
        await ann.post("/auth/delete", json={"current": PW})
        assert (await bob.post("/auth/demo", json=KEY)).status_code == 200  # the key went with the account


async def test_key_form_limits(site, bybit):
    async with site.browser() as b:
        await site.register(b)
        for bad in ("", "with space", "ключ", "a\nb"):
            assert (await b.post("/auth/demo", json=KEY | {"api_key": bad})).status_code == 422
        for _ in range(10):
            assert (await b.post("/auth/demo", json=KEY)).status_code == 200
        assert (await b.post("/auth/demo", json=KEY)).status_code == 429
        site.app.state.cfg = site.settings.model_copy(update={"site_keys_public": None})
        assert (await b.post("/auth/demo", json=KEY)).status_code == 503


ON = {"on": True, "risk_pct": "0.5", "daily_loss_pct": "3"}


async def test_trading_switch_and_stop_all(site, bybit):
    async with site.browser() as b:
        await site.register(b)
        assert (await b.post("/auth/demo/trading", json=ON)).status_code == 409  # no account yet
        await b.post("/auth/demo", json=KEY)
        t = (await b.get("/auth/demo")).json()["account"]["trading"]
        assert (t["on"], t["risk_pct"], t["daily_loss_pct"], t["stale"]) == (False, "0.5", "3", False)
        assert (await b.post("/auth/demo/trading", json=ON | {"risk_pct": "50"})).status_code == 422
        t = (await b.post("/auth/demo/trading", json=ON | {"risk_pct": "1"})).json()["account"]["trading"]
        assert (t["on"], t["risk_pct"], t["stopping"], t["equity"]) == (True, "1", False, None)

        t = (await b.post("/auth/demo/stop")).json()["account"]["trading"]
        assert (t["on"], t["stopping"]) == (False, True)
        assert (await b.post("/auth/demo/trading", json=ON)).status_code == 409  # still closing
        async with site.engine.begin() as c:
            await c.execute(update(SiteDemoAccount).values(stop_at=text("now() - interval '5 minutes'")))
        assert (await b.get("/auth/demo")).json()["account"]["trading"]["stale"]  # nobody carried it out

        site.app.state.cfg = site.settings.model_copy(update={"site_trading": False})
        async with site.engine.begin() as c:
            await c.execute(update(SiteDemoAccount).values(stop_at=None))
        assert (await b.post("/auth/demo/trading", json=ON)).status_code == 503
        assert (await b.post("/auth/demo/stop")).status_code == 200  # stopping always works


async def test_new_bybit_account_starts_with_trading_off(site, bybit):
    async with site.browser() as b:
        await site.register(b)
        await b.post("/auth/demo", json=KEY)
        await b.post("/auth/demo/trading", json=ON)
        assert (await b.post("/auth/demo", json=KEY)).json()["account"]["trading"]["on"]  # new key, same account
        bybit["answer"] = demo_key.DemoKeyInfo("78", demo_key.Decimal("50000"), True, None)
        assert not (await b.post("/auth/demo", json=KEY)).json()["account"]["trading"]["on"]


async def test_trading_needs_a_user_session(site):
    async with site.browser() as anon:
        assert (await anon.post("/auth/demo/trading", json=ON)).status_code == 401
        assert (await anon.post("/auth/demo/stop")).status_code == 401


async def test_choose_strategies(site, bybit):
    async with site.engine.begin() as c:
        await c.execute(StrategyRow.__table__.insert(), [
            {"code": "breakout", "name": "Breakout", "is_enabled": True, "params": {}, "weight": 1},
            {"code": "trend_pullback", "name": "x", "is_enabled": False, "params": {}, "weight": 1},
            {"code": "lab:a", "name": "Lab A", "is_enabled": True, "params": {"live": True}, "weight": 1},
            {"code": "lab:b", "name": "Lab B", "is_enabled": True, "params": {"live": False}, "weight": 1},
            {"code": "lab:cb_12ab34cd", "name": "secret plan", "is_enabled": True, "params": {"live": True},
             "weight": 1}])
        await c.execute(DecisionRow.__table__.insert(), [
            {"id": uuid.uuid4(), "venue": "bybit", "symbol": "S", "timeframe": "5m", "trigger_type": "x",
             "trigger_payload": {}, "status": "closed", "strategy_code": "breakout", "r_multiple": r,
             "closed_at": datetime.now(UTC)} for r in (2, -1)])
    async with site.browser() as b:
        await site.register(b)
        assert (await b.post("/auth/demo/strategies", json={"codes": None})).status_code == 409
        r = await b.post("/auth/demo", json=KEY)
        t = r.json()["account"]["trading"]
        assert "secret plan" not in r.text and t["chosen"] is None
        assert [(x["name"], x["trades"], x["wins"], x["r"]) for x in t["strategies"]] == [
            ("Пробой уровня", 2, 1, 1.0), ("Lab A", 0, 0, 0.0), ("Авторская стратегия 34cd", 0, 0, 0.0)]
        for bad, code in (([], 422), (["lab:b"], 409), (["nope"], 409)):
            assert (await b.post("/auth/demo/strategies", json={"codes": bad})).status_code == code
        t = (await b.post("/auth/demo/strategies", json={"codes": ["lab:a", "lab:a"]})).json()["account"]["trading"]
        assert t["chosen"] == ["lab:a"]
        t = (await b.post("/auth/demo/strategies", json={"codes": None})).json()["account"]["trading"]
        assert t["chosen"] is None


async def test_rating(site, bybit):
    t0 = datetime.now(UTC) - timedelta(days=5)
    old = datetime.now(UTC) - timedelta(days=40)
    async with site.engine.begin() as c:
        await c.execute(StrategyRow.__table__.insert(), [
            {"code": "breakout", "name": "Breakout", "is_enabled": True, "params": {}, "weight": 1},
            {"code": "lab:js_donchian_stop", "name": "Donchian", "is_enabled": True,
             "params": {"live": True, "timeframe": "4h"}, "weight": 1},
            {"code": "lab:cb_12ab34cd", "name": "secret plan", "is_enabled": True, "params": {"live": True},
             "weight": 1}])
        await c.execute(DecisionRow.__table__.insert(), [
            {"id": uuid.uuid4(), "venue": "bybit", "symbol": "S", "timeframe": "5m", "trigger_type": "x",
             "trigger_payload": {}, "status": "closed", "strategy_code": "breakout", "r_multiple": r, "closed_at": at}
            # stored out of order: the drawdown must follow the closing time
            for r, at in ((-1.5, t0 + timedelta(hours=3)), (2, t0), (-1, t0 + timedelta(hours=1)),
                          (0.5, t0 + timedelta(hours=2)), (50, old))])
    async with site.browser() as b, site.browser() as boss, site.browser() as anon:
        assert (await anon.get("/auth/strategies")).status_code == 401
        await boss.post("/auth/login", json={"login": "boss", "password": "owner pass"})
        assert (await boss.get("/auth/strategies")).status_code == 200
        await site.register(b)
        r = await b.get("/auth/strategies")
        assert "secret plan" not in r.text
        got = {x["code"]: x for x in r.json()["strategies"]}
        assert got["breakout"]["demo"] == {"trades": 4, "wins": 2, "return_pct": 0.0, "drawdown_pct": 2.0}
        assert got["breakout"]["history"]["year_pct"] < 0  # tested in the lab as ag_breakout
        don = got["lab:js_donchian_stop"]
        assert (don["timeframe"], don["sides"]) == ("4h", "long")  # its 4h test, not the native 6h one
        assert don["history"]["drawdown_pct"] == 18.4 and don["demo"]["trades"] == 0
        assert got["lab:cb_12ab34cd"]["history"] is None


async def test_connect_a_strategy_with_one_button(site, bybit):
    async with site.engine.begin() as c:
        await c.execute(StrategyRow.__table__.insert(), [
            {"code": x, "name": x, "is_enabled": x != "off", "params": {}, "weight": 1}
            for x in ("a", "b", "c", "off")])
    async with site.browser() as b:
        await site.register(b)

        async def press(code, on, status=200):
            r = await b.post("/auth/demo/strategy", json={"code": code, "on": on})
            assert r.status_code == status, r.text
            if status == 200:
                t = r.json()["account"]["trading"]
                return t["on"], t["chosen"]

        await press("a", True, 409)  # no demo account yet
        await b.post("/auth/demo", json=KEY)
        await press("off", True, 409)
        await b.post("/auth/demo/strategies", json={"codes": ["b", "c"]})
        assert await press("a", True) == (True, ["a"])  # trading was off: only what the button said
        assert await press("b", True) == (True, ["a", "b"])
        assert await press("a", False) == (True, ["b"])
        assert await press("b", False) == (False, ["b"])  # the last one: no new trades
        await b.post("/auth/demo/strategies", json={"codes": None})
        await b.post("/auth/demo/trading", json={"on": True, "risk_pct": "0.5", "daily_loss_pct": "3"})
        assert await press("a", True) == (True, None)  # all of them already
        assert await press("a", False) == (True, ["b", "c"])
        await b.post("/auth/demo/stop")
        await press("a", True, 409)  # still closing
        site.app.state.cfg = site.settings.model_copy(update={"site_trading": False})
        await press("a", True, 503)


async def test_avatar_is_kept_per_account(site):
    look, other = {"color": "violet", "icon": "bolt"}, {"color": "green", "icon": "letter"}
    async with site.browser() as anon, site.browser() as ann, site.browser() as boss:
        assert (await anon.post("/auth/avatar", json=look)).status_code == 401
        await site.register(ann)
        await boss.post("/auth/login", json={"login": "boss", "password": "owner pass"})
        assert (await ann.post("/auth/avatar", json=look)).json() == {"avatar": look}
        assert (await boss.get("/auth/me")).json()["avatar"] is None
        assert (await boss.post("/auth/avatar", json=other)).status_code == 200
        assert (await ann.get("/auth/me")).json()["avatar"] == look
        assert (await boss.get("/auth/me")).json()["avatar"] == other
        for bad in ({"color": "url(x)", "icon": "bolt"}, {"color": "blue", "icon": "<svg>"}, {"color": "blue"}):
            assert (await ann.post("/auth/avatar", json=bad)).status_code == 422
