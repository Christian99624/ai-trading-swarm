"""Accounts for the public site: sign-up with an e-mailed code, login, and the access check for Caddy.

Two kinds of visitor can be logged in:
* owner: the person who runs the swarm. Only the owner gets the dashboard, /api and /ws.
* user: someone who registered. They get their profile (/auth/me) and nothing of the owner's data.

Caddy asks /auth/check before it proxies anything private (forward_auth). It answers 200 to the owner only.
"""

from __future__ import annotations

import asyncio
import hmac
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Annotated, Literal

import structlog
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from swarm_core.accounts import demo_key, keybox, mail, strategies
from swarm_core.accounts import security as sec
from swarm_core.config.settings import get_settings
from swarm_core.db.models import SiteCode, SiteDemoAccount, SiteSession, SiteTrade, SiteUser
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.log import setup_logging
from swarm_core.notify.store import get_state, put_state

log = structlog.get_logger("accounts")

OWNER_COOKIE, USER_COOKIE = "swarm_session", "swarm_user"
TTL = 30 * 86400
CODE_TTL = timedelta(minutes=15)
CODE_TRIES = 5
RESEND_S = 60
OWNER_AVATAR = "site:owner_avatar"  # system_state: the owner has no row in site_users


def now() -> datetime:
    return datetime.now(UTC)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging("accounts")
    cfg = get_settings()
    s = app.state
    s.cfg, s.owner = cfg, sec.Owner(cfg.login_config)
    engine = make_engine(cfg.database_url)
    s.db = make_sessionmaker(engine)
    s.hashing = asyncio.Semaphore(2)  # password hashing is heavy on purpose: trading keeps the CPU
    s.login_fails = sec.Limiter(10, 900)
    s.mails_ip = sec.Limiter(10, 3600)
    s.mails_to = sec.Limiter(5, 3600)
    s.mails_all = sec.Limiter(200, 86400)
    s.catalog = (0.0, {})  # the swarm's strategies, read at most once a minute
    s.rating = (0.0, [])  # the same for everyone, computed at most once a minute
    s.key_checks = sec.Limiter(10, 3600)
    s.bg = set()
    log.info("accounts_up", owner=bool(s.owner.cfg), signup=signup_open(cfg))
    yield
    await engine.dispose()


app = FastAPI(title="Swarm accounts", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(HTTPException)
async def _http_error(_: Request, e: HTTPException) -> JSONResponse:
    return JSONResponse({"detail": e.detail}, e.status_code, headers={"Cache-Control": "no-store"})


async def session(request: Request):
    async with request.app.state.db() as s:
        yield s


DB = Annotated[AsyncSession, Depends(session)]


def signup_open(cfg) -> bool:
    return cfg.signup_open and mail.configured(cfg)


def client_ip(r: Request) -> str:
    # Caddy sets X-Forwarded-For itself and drops what the client sent
    return r.headers.get("x-forwarded-for", "?").split(",")[-1].strip()


async def hashed(request: Request, fn, *args):
    async with request.app.state.hashing:
        return await asyncio.to_thread(fn, *args)


async def current_user(request: Request, db: AsyncSession) -> SiteUser | None:
    token = request.cookies.get(USER_COOKIE)
    if not token:
        return None
    return await db.scalar(select(SiteUser).join(SiteSession, SiteSession.user_id == SiteUser.id).where(
        SiteSession.token_hash == sec.token_hash(token), SiteSession.expires_at > now()))


async def need_user(request: Request, db: DB) -> SiteUser:
    if not (u := await current_user(request, db)):
        raise HTTPException(401, "Войдите в аккаунт")
    return u


User = Annotated[SiteUser, Depends(need_user)]


def set_cookie(resp: Response, name: str, value: str) -> None:
    resp.set_cookie(name, value, max_age=TTL, path="/", secure=True, httponly=True, samesite="lax")


async def start_session(db: AsyncSession, resp: Response, user_id: uuid.UUID) -> None:
    token = secrets.token_urlsafe(32)
    await db.execute(delete(SiteSession).where(SiteSession.expires_at < now()))
    db.add(SiteSession(token_hash=sec.token_hash(token), user_id=user_id, expires_at=now() + timedelta(seconds=TTL)))
    await db.commit()
    set_cookie(resp, USER_COOKIE, token)
    # a browser is either the owner or a user, never both
    resp.delete_cookie(OWNER_COOKIE, path="/")


# ---- access check -------------------------------------------------------------------


@app.get("/auth/check")
async def check(request: Request) -> Response:
    """200 only for the owner. The owner's check never touches the database."""
    if request.app.state.owner.cookie_ok(request.cookies.get(OWNER_COOKIE)):
        return Response(status_code=200)
    if request.headers.get("x-forwarded-uri", "/").split("?")[0] == "/":
        async with request.app.state.db() as db:
            user = await current_user(request, db)
        return RedirectResponse("/profile" if user else "/welcome", 302, headers={"Cache-Control": "no-store"})
    return JSONResponse({"detail": "login required"}, 401, headers={"Cache-Control": "no-store"})


# ---- sign-up and password reset ------------------------------------------------------


Password = Annotated[str, Field(min_length=sec.MIN_PASSWORD, max_length=sec.MAX_PASSWORD)]
Code = Annotated[str, Field(pattern=r"^\d{6}$")]


class SignupIn(BaseModel):
    email: str = Field(max_length=300)
    password: Password
    adult_and_terms: bool
    demo_risk: bool


class EmailIn(BaseModel):
    email: str = Field(max_length=300)


class VerifyIn(BaseModel):
    id: uuid.UUID
    code: Code


class ResetIn(VerifyIn):
    password: Password


def _email(raw: str) -> str:
    if not (e := sec.norm_email(raw)):
        raise HTTPException(422, "Проверьте адрес почты")
    return e


def _mail_limits(request: Request, email: str) -> None:
    s, ip = request.app.state, client_ip(request)
    if s.mails_ip.blocked(ip) or s.mails_to.blocked(email) or s.mails_all.blocked("all"):
        raise HTTPException(429, "Слишком много писем. Попробуйте через час.")
    s.mails_ip.hit(ip)
    s.mails_to.hit(email)
    s.mails_all.hit("all")


def _send(request: Request, to: str, subject: str, text: str) -> None:
    """In the background: the reply takes the same time whether or not the address has an account."""
    s = request.app.state

    async def job() -> None:
        try:
            await asyncio.to_thread(mail.send, s.cfg, to, subject, text)
        except Exception as e:
            log.error("mail_failed", error=type(e).__name__)

    t = asyncio.create_task(job())
    s.bg.add(t)
    t.add_done_callback(s.bg.discard)


def _send_code(request: Request, kind: str, email: str, code: str) -> None:
    what = "подтвердить почту" if kind == "signup" else "задать новый пароль"
    _send(request, email, f"{code} — код Swarm Trading",
          f"Ваш код, чтобы {what}: {code}\n\nОн действует 15 минут. Если вы ничего не запрашивали, "
          "просто удалите это письмо.\n")


async def _new_code(db: AsyncSession, kind: str, email: str, password_hash: str | None) -> tuple[SiteCode, str]:
    await db.execute(delete(SiteCode).where(SiteCode.expires_at < now()))
    cid, code = uuid.uuid4(), sec.new_code()
    row = SiteCode(id=cid, kind=kind, email=email, password_hash=password_hash, attempts=0,
                   code_hash=sec.code_hash(str(cid), code), sent_at=now(), expires_at=now() + CODE_TTL)
    db.add(row)
    await db.commit()
    return row, code


async def _take_code(db: AsyncSession, kind: str, body: VerifyIn) -> SiteCode:
    """Uses up one attempt first (atomically, so parallel guesses all count), then compares."""
    row = await db.scalar(update(SiteCode).where(
        SiteCode.id == body.id, SiteCode.kind == kind, SiteCode.expires_at > now(), SiteCode.attempts < CODE_TRIES,
    ).values(attempts=SiteCode.attempts + 1).returning(SiteCode))
    await db.commit()
    if row is None:
        raise HTTPException(410, "Код больше не действует. Запросите новый.")
    if not hmac.compare_digest(row.code_hash, sec.code_hash(str(body.id), body.code)):
        raise HTTPException(400, "Неверный код")
    return row


def _need_mail(request: Request) -> None:
    if not mail.configured(request.app.state.cfg):
        raise HTTPException(503, "Почта пока не подключена")


@app.get("/auth/config")
async def config(request: Request) -> dict:
    return {"signup_open": signup_open(request.app.state.cfg)}


@app.post("/auth/signup")
async def signup(body: SignupIn, request: Request, db: DB) -> dict:
    if not signup_open(request.app.state.cfg):
        raise HTTPException(403, "Регистрация пока закрыта")
    if not (body.adult_and_terms and body.demo_risk):
        raise HTTPException(422, "Отметьте оба пункта")
    email = _email(body.email)
    _mail_limits(request, email)
    pw = await hashed(request, sec.hash_password, body.password)
    row, code = await _new_code(db, "signup", email, pw)
    if await db.scalar(select(SiteUser.id).where(SiteUser.email == email)):
        # same answer as for a new address; the owner of the mailbox learns why no code came
        _send(request, email, "У вас уже есть аккаунт Swarm Trading",
              "Кто-то пытался зарегистрироваться с этой почтой, но аккаунт уже есть. Войдите с паролем или "
              "нажмите «Забыли пароль?» на странице входа.\n")
    else:
        _send_code(request, "signup", email, code)
    return {"id": str(row.id), "resend_s": RESEND_S}


@app.post("/auth/resend")
async def resend(body: dict, request: Request, db: DB) -> dict:
    _need_mail(request)
    try:
        cid = uuid.UUID(str(body.get("id")))
    except ValueError:
        raise HTTPException(422, "Нет такого запроса") from None
    row = await db.scalar(select(SiteCode).where(SiteCode.id == cid, SiteCode.expires_at > now()).with_for_update())
    if row is None or row.attempts >= CODE_TRIES:
        raise HTTPException(410, "Начните заново")
    if (now() - row.sent_at).total_seconds() < RESEND_S:
        raise HTTPException(429, "Письмо уже отправлено, подождите минуту")
    _mail_limits(request, row.email)
    # attempts are kept: asking for a new code does not buy more guesses
    code = sec.new_code()
    row.code_hash, row.sent_at, row.expires_at = sec.code_hash(str(cid), code), now(), now() + CODE_TTL
    kind, email = row.kind, row.email
    await db.commit()
    exists = bool(await db.scalar(select(SiteUser.id).where(SiteUser.email == email)))
    if exists == (kind == "reset"):
        _send_code(request, kind, email, code)
    return {"resend_s": RESEND_S}


@app.post("/auth/verify")
async def verify(body: VerifyIn, request: Request, response: Response, db: DB) -> dict:
    row = await _take_code(db, "signup", body)
    user = SiteUser(id=uuid.uuid4(), email=row.email, password_hash=row.password_hash, terms_accepted_at=now())
    db.add(user)
    await db.execute(delete(SiteCode).where(SiteCode.email == row.email, SiteCode.kind == "signup"))
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Аккаунт с этой почтой уже есть. Войдите.") from None
    await start_session(db, response, user.id)
    log.info("signup", user=str(user.id))
    return {"ok": True}


@app.post("/auth/reset")
async def reset(body: EmailIn, request: Request, db: DB) -> dict:
    _need_mail(request)
    email = _email(body.email)
    _mail_limits(request, email)
    row, code = await _new_code(db, "reset", email, None)
    if await db.scalar(select(SiteUser.id).where(SiteUser.email == email)):
        _send_code(request, "reset", email, code)
    return {"id": str(row.id), "resend_s": RESEND_S}


@app.post("/auth/reset/confirm")
async def reset_confirm(body: ResetIn, request: Request, response: Response, db: DB) -> dict:
    row = await _take_code(db, "reset", body)
    user = await db.scalar(select(SiteUser).where(SiteUser.email == row.email))
    if user is None:
        raise HTTPException(400, "Неверный код")
    user.password_hash = await hashed(request, sec.hash_password, body.password)
    await db.execute(delete(SiteCode).where(SiteCode.email == row.email))
    await db.execute(delete(SiteSession).where(SiteSession.user_id == user.id))
    await start_session(db, response, user.id)
    return {"ok": True}


# ---- login and profile -----------------------------------------------------------------


class LoginIn(BaseModel):
    login: str = Field(max_length=300)
    password: str = Field(max_length=sec.MAX_PASSWORD)


@app.post("/auth/login")
async def login(body: LoginIn, request: Request, response: Response) -> dict:
    """One form for both: the owner signs in with their name, users with their e-mail."""
    s, ip, name = request.app.state, client_ip(request), body.login.strip().lower()
    keys = (f"ip:{ip}", f"login:{ip}:{name}")
    if any(s.login_fails.blocked(k) for k in keys):
        raise HTTPException(429, "Слишком много попыток. Подождите 15 минут.")
    for k in keys:  # counted before the slow check, so parallel guesses can't slip past
        s.login_fails.hit(k)
    if s.owner.is_user(name):
        ok, home = await hashed(request, s.owner.password_ok, body.password), "/"
        if ok:
            set_cookie(response, OWNER_COOKIE, s.owner.cookie(TTL))
            response.delete_cookie(USER_COOKIE, path="/")
    else:
        async with s.db() as db:
            user = await db.scalar(select(SiteUser).where(SiteUser.email == name))
            ok = await hashed(request, sec.check_password, body.password, user.password_hash if user else None)
            home = "/profile"
            if ok:
                await start_session(db, response, user.id)
    log.info("login", ok=ok, owner=home == "/", ip=ip)
    if not ok:
        raise HTTPException(401, "Неверная почта или пароль")
    for k in keys:  # only this attempt is forgiven: a good login must not reset the count of wrong ones
        s.login_fails.undo(k)
    return {"home": home}


@app.post("/auth/logout")
async def logout(request: Request, response: Response, db: DB) -> dict:
    if token := request.cookies.get(USER_COOKIE):
        await db.execute(delete(SiteSession).where(SiteSession.token_hash == sec.token_hash(token)))
        await db.commit()
    response.delete_cookie(USER_COOKIE, path="/")
    response.delete_cookie(OWNER_COOKIE, path="/")
    return {"ok": True}


@app.get("/logout")
async def logout_link(request: Request, db: DB) -> Response:
    """The address the old login page used."""
    r = RedirectResponse("/login", 302, headers={"Cache-Control": "no-store"})
    await logout(request, r, db)
    return r


@app.get("/auth/me")
async def me(request: Request, response: Response, db: DB) -> dict:
    response.headers["Cache-Control"] = "no-store"
    owner = request.app.state.owner
    if owner.cookie_ok(request.cookies.get(OWNER_COOKIE)):
        return {"role": "owner", "name": owner.cfg["user"], "avatar": await get_state(db, OWNER_AVATAR)}
    user = await need_user(request, db)
    return {"role": "user", "name": user.email, "email": user.email, "created_at": user.created_at.isoformat(),
            "avatar": user.avatar}


class AvatarIn(BaseModel):
    """What apps/terminal/components/Avatar.tsx can draw."""

    color: Literal["blue", "violet", "pink", "red", "orange", "green", "teal", "slate"]
    icon: Literal["letter", "swarm", "trend", "candles", "bolt", "shield", "target", "star", "diamond", "moon"]


@app.post("/auth/avatar")
async def set_avatar(body: AvatarIn, request: Request, db: DB) -> dict:
    avatar = body.model_dump()
    if request.app.state.owner.cookie_ok(request.cookies.get(OWNER_COOKIE)):
        await put_state(db, OWNER_AVATAR, avatar)
    else:
        (await need_user(request, db)).avatar = avatar
    await db.commit()
    return {"avatar": avatar}


# ---- the user's Bybit demo account ---------------------------------------------------------


class DemoIn(BaseModel):
    name: str = Field(default="", max_length=40)
    api_key: str = Field(max_length=100)
    api_secret: str = Field(max_length=200)


TRADER_SILENT = timedelta(minutes=2)


class TradingIn(BaseModel):
    on: bool
    risk_pct: Literal["0.25", "0.5", "1"]  # of equity, lost if one trade hits its stop
    daily_loss_pct: Literal["2", "3", "5"]


class StrategiesIn(BaseModel):
    codes: Annotated[list[Annotated[str, Field(max_length=64)]], Field(min_length=1, max_length=100)] | None


async def _catalog(db: AsyncSession) -> dict[str, dict]:
    at, items = app.state.catalog
    if not at or time.monotonic() - at > 60:
        items = await strategies.catalog(db)
        app.state.catalog = (time.monotonic(), items)
    return items


class ConnectIn(BaseModel):
    code: str = Field(max_length=64)
    on: bool


@app.get("/auth/strategies")
async def strategy_rating(request: Request, response: Response, db: DB) -> dict:
    """Return and drawdown of each strategy, for signed-in users; the owner sees the same page."""
    response.headers["Cache-Control"] = "no-store"
    s = request.app.state
    if not s.owner.cookie_ok(request.cookies.get(OWNER_COOKIE)):
        await need_user(request, db)
    at, items = s.rating
    if not at or time.monotonic() - at > 60:
        items = await strategies.rating(db)
        s.rating = (time.monotonic(), items)
    return {"days": strategies.DAYS, "min_trades": strategies.MIN_TRADES, "risk_pct": strategies.RISK_PCT,
            "strategies": items}


async def _demo(cfg, db: AsyncSession, row: SiteDemoAccount | None) -> dict:
    out: dict = {"available": bool(cfg.site_keys_public), "server_ip": cfg.site_server_ip or None, "account": None}
    if row is None:
        return out
    out["account"] = {
        "name": row.name, "key_hint": row.key_hint, "equity": f"{row.equity:.2f}", "ip_bound": row.ip_bound,
        "key_expires_at": row.key_expires_at and row.key_expires_at.isoformat(),
        "checked_at": row.checked_at.isoformat(), "trading": await _trading(cfg, db, row)}
    return out


async def _active_trades(db: AsyncSession, row: SiteDemoAccount) -> int:
    return await db.scalar(select(func.count(SiteTrade.id)).where(
        SiteTrade.user_id == row.user_id, SiteTrade.bybit_uid == row.bybit_uid,
        SiteTrade.status.in_(("pending", "open", "closing"))))


async def _trading(cfg, db: AsyncSession, row: SiteDemoAccount) -> dict:
    """What services/site_trader last saw on the account, and the swarm's latest trades there."""
    st = row.state or {}
    mine = select(SiteTrade).where(SiteTrade.user_id == row.user_id, SiteTrade.bybit_uid == row.bybit_uid)
    active = await _active_trades(db, row)
    rows = await db.scalars(mine.where(SiteTrade.status.in_(("closed", "skipped", "failed")))
                            .order_by(SiteTrade.opened_at.desc()).limit(10))
    # the trader must have been here lately if there is something to do; a request it hasn't seen yet counts from now
    seen = [datetime.fromisoformat(st["updated"])] if st.get("updated") else []
    if asked := row.stop_at or (row.trading_since if row.trading else None):
        seen.append(asked)
    busy = row.trading or row.stop_at is not None or bool(active)
    known = await _catalog(db)
    day_start = Decimal(st["day_start"]) if st.get("day") == now().date().isoformat() else None
    return {
        "available": cfg.site_trading, "on": row.trading, "stopping": row.stop_at is not None,
        "strategies": list(known.values()),
        # a chosen strategy the swarm has switched off since then stays chosen, but has nothing to repeat
        "chosen": None if row.strategies is None else [c for c in row.strategies if c in known],
        "risk_pct": f"{row.risk_pct.normalize():f}", "daily_loss_pct": f"{row.daily_loss_pct.normalize():f}",
        "stale": busy and (not seen or max(seen) < now() - TRADER_SILENT),
        "active": active, "error": st.get("error") if busy else None, "paused": bool(st.get("paused")),
        "limit_hit": bool(st.get("limit_hit")) and day_start is not None,
        "equity": st.get("equity") if busy else None,
        "day_pnl": str(Decimal(st["equity"]) - day_start) if busy and day_start is not None else None,
        "positions": st.get("positions", []) if active else [],
        "trades": [{"id": str(t.id), "symbol": t.symbol, "side": t.side, "status": t.status, "note": t.note,
                    "strategy": known.get(t.strategy, {}).get("name"),
                    "at": (t.closed_at or t.opened_at).isoformat(),
                    "pnl": None if t.realized_pnl is None else f"{t.realized_pnl:.2f}"} for t in rows]}


@app.get("/auth/demo")
async def demo_status(user: User, request: Request, response: Response, db: DB) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return await _demo(request.app.state.cfg, db, await db.get(SiteDemoAccount, user.id))


@app.post("/auth/demo")
async def demo_connect(body: DemoIn, user: User, request: Request, db: DB) -> dict:
    """Checks the key on Bybit, then stores it sealed. A failed check keeps the previous key."""
    s, uid = request.app.state, user.id
    if not s.cfg.site_keys_public:
        raise HTTPException(503, "Подключение пока закрыто")
    key, secret = body.api_key.strip(), body.api_secret.strip()
    if not (key.isascii() and key.isalnum() and secret.isascii() and secret.isalnum()):
        raise HTTPException(422, "Скопируйте ключ и секрет из Bybit целиком, без пробелов")
    if s.key_checks.blocked(str(uid)):
        raise HTTPException(429, "Слишком много проверок. Попробуйте через час.")
    s.key_checks.hit(str(uid))
    await db.commit()  # don't hold a database connection while Bybit answers
    try:
        info = await demo_key.check(key, secret)
    except demo_key.KeyRejected as e:
        raise HTTPException(400, str(e)) from None
    except demo_key.BybitUnavailable as e:
        log.warning("key_check_failed", reason=str(e))
        raise HTTPException(502, "Bybit сейчас не отвечает. Попробуйте позже.") from None
    row = await db.get(SiteDemoAccount, uid, with_for_update=True) or SiteDemoAccount(user_id=uid)
    if row.bybit_uid != info.uid:  # another account: trading there needs the user's own yes
        if row.bybit_uid and await _active_trades(db, row):
            raise HTTPException(409, "Это другой демо-счёт, а на прежнем открыты сделки роя. "
                                     "Сначала нажмите «Стоп всё».")
        row.trading, row.trading_since, row.stop_at, row.state = False, None, None, {}
    row.name = body.name.strip() or "Мой демо-счёт"
    row.key_hint = f"{key[:4]}…{key[-2:]}"
    row.sealed = keybox.seal(s.cfg.site_keys_public, str(uid), {"key": key, "secret": secret})
    row.bybit_uid, row.equity = info.uid, info.equity
    row.ip_bound, row.key_expires_at, row.checked_at = info.ip_bound, info.expires_at, now()
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, "Этот демо-счёт уже подключён к другому аккаунту") from None
    log.info("demo_connected", user=str(uid))
    await db.refresh(row)
    return await _demo(s.cfg, db, row)


def _start(cfg, row: SiteDemoAccount) -> None:
    if not cfg.site_trading:
        raise HTTPException(503, "Торговля роя пока закрыта")
    if row.stop_at:
        raise HTTPException(409, "Рой ещё закрывает сделки. Попробуйте через минуту.")
    row.trading, row.trading_since = True, now()


@app.post("/auth/demo/trading")
async def demo_trading(body: TradingIn, user: User, request: Request, db: DB) -> dict:
    """Switches the swarm on the user's account on or off (open trades are still followed) and sets the risk."""
    cfg = request.app.state.cfg
    row = await db.get(SiteDemoAccount, user.id, with_for_update=True)
    if row is None:
        raise HTTPException(409, "Сначала подключите демо-счёт")
    if body.on and not row.trading:
        _start(cfg, row)
    row.trading, row.risk_pct, row.daily_loss_pct = body.on, Decimal(body.risk_pct), Decimal(body.daily_loss_pct)
    await db.commit()
    log.info("demo_trading", user=str(user.id), on=body.on, risk=body.risk_pct, daily=body.daily_loss_pct)
    return await _demo(cfg, db, row)


@app.post("/auth/demo/strategies")
async def demo_strategies(body: StrategiesIn, user: User, request: Request, db: DB) -> dict:
    """Which strategies of the swarm open trades on the user's account; null = all, also ones added later."""
    if body.codes is not None and not set(body.codes) <= set(await _catalog(db)):
        raise HTTPException(409, "Список стратегий изменился. Обновите страницу.")
    row = await db.get(SiteDemoAccount, user.id, with_for_update=True)
    if row is None:
        raise HTTPException(409, "Сначала подключите демо-счёт")
    row.strategies = body.codes and sorted(set(body.codes))
    await db.commit()
    log.info("demo_strategies", user=str(user.id), count=None if body.codes is None else len(row.strategies))
    return await _demo(request.app.state.cfg, db, row)


@app.post("/auth/demo/strategy")
async def demo_strategy(body: ConnectIn, user: User, request: Request, db: DB) -> dict:
    """One button in the rating. Connecting while trading is off starts it with this strategy alone, whatever was
    ticked before. Disconnecting the last one switches new trades off; open trades are followed to the end."""
    cfg = request.app.state.cfg
    known = await _catalog(db)
    if body.on and body.code not in known:
        raise HTTPException(409, "Эта стратегия больше не торгует. Обновите страницу.")
    row = await db.get(SiteDemoAccount, user.id, with_for_update=True)
    if row is None:
        raise HTTPException(409, "Сначала подключите демо-счёт")
    if body.on and not row.trading:
        _start(cfg, row)
        row.strategies = [body.code]
    elif body.on and row.strategies is not None:
        row.strategies = sorted({*row.strategies, body.code})
    elif not body.on:
        left = [c for c in (known if row.strategies is None else row.strategies) if c != body.code]
        if any(c in known for c in left):
            row.strategies = sorted(left)
        else:
            row.trading = False
    await db.commit()
    log.info("demo_strategy", user=str(user.id), code=body.code, on=body.on)
    return await _demo(cfg, db, row)


@app.post("/auth/demo/stop")
async def demo_stop(user: User, request: Request, db: DB) -> dict:
    """«Стоп всё»: no new trades, and site_trader closes every trade the swarm opened on this account."""
    row = await db.get(SiteDemoAccount, user.id, with_for_update=True)
    if row is None:
        raise HTTPException(409, "Сначала подключите демо-счёт")
    row.trading, row.stop_at = False, now()
    await db.commit()
    log.info("demo_stop", user=str(user.id))
    return await _demo(request.app.state.cfg, db, row)


@app.post("/auth/demo/delete")
async def demo_disconnect(user: User, request: Request, db: DB) -> dict:
    await db.execute(delete(SiteDemoAccount).where(SiteDemoAccount.user_id == user.id))
    await db.commit()
    return await _demo(request.app.state.cfg, db, None)


class PasswordIn(BaseModel):
    current: str = Field(max_length=sec.MAX_PASSWORD)
    password: Password


class DeleteIn(BaseModel):
    current: str = Field(max_length=sec.MAX_PASSWORD)


async def _confirm_password(request: Request, user: SiteUser, pw: str) -> None:
    fails, key = request.app.state.login_fails, f"user:{user.id}"
    if fails.blocked(key):
        raise HTTPException(429, "Слишком много попыток. Подождите 15 минут.")
    fails.hit(key)
    if not await hashed(request, sec.check_password, pw, user.password_hash):
        raise HTTPException(400, "Текущий пароль не подходит")
    fails.undo(key)


@app.post("/auth/password")
async def change_password(body: PasswordIn, user: User, request: Request, response: Response, db: DB) -> dict:
    await _confirm_password(request, user, body.current)
    user.password_hash = await hashed(request, sec.hash_password, body.password)
    await db.execute(delete(SiteSession).where(SiteSession.user_id == user.id))  # log out everywhere else
    await start_session(db, response, user.id)
    return {"ok": True}


@app.post("/auth/delete")
async def delete_account(body: DeleteIn, user: User, request: Request, response: Response, db: DB) -> dict:
    await _confirm_password(request, user, body.current)
    await db.execute(delete(SiteCode).where(SiteCode.email == user.email))
    await db.execute(delete(SiteUser).where(SiteUser.id == user.id))  # sessions go with it
    await db.commit()
    response.delete_cookie(USER_COOKIE, path="/")
    log.info("account_deleted", user=str(user.id))
    return {"ok": True}
