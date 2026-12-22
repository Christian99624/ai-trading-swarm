"""Repeats the main account's trades on site users' own Bybit **demo** accounts.

* Off unless ``SITE_TRADING=true``. Needs the private key that opens the stored API keys (accounts/keybox.py).
* Every few seconds, for each user who switched trading on: follow the trades opened there (close with the main
  position, take over partial closes and SL/TP changes) and open the main account's new positions, sized by the
  user's own risk (accounts/sizing.py). Only positions the main account opened after the user switched trading on
  and less than ``ENTRY_WINDOW_S`` ago are repeated, and only the swarm's own decisions of the strategies the user
  chose: positions the owner opened by hand are not.
* A coin where the user already has a position is left alone; only this service's own trades are ever closed.
* «Стоп всё» (``stop_at``) works even when Redis or the main account's data is unavailable.
* Users are independent: an error on one account is shown to that user and doesn't hold up the others.
* Only ``api-demo.bybit.com`` is reachable (``BybitDemoClient``).

Run: python -m services.site_trader.main
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

import httpx
import structlog
from cryptography.exceptions import InvalidTag
from sqlalchemy import or_, select, update
from swarm_core.accounts import keybox, sizing
from swarm_core.accounts.demo_key import MESSAGES
from swarm_core.adapters.bybit.demo import BybitDemoClient, BybitDemoError
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.models import DecisionRow, PositionRow, SiteDemoAccount, SiteTrade
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.log import setup_logging
from swarm_core.prop.hyro import position_risk
from swarm_core.risk.state import get_kill_switch

log = structlog.get_logger("site_trader")

D = Decimal
POLL_S = 4
ENTRY_WINDOW_S = 120
ERROR_BACKOFF_S = 30
SETTLE_S = 15  # a fresh order may not be in Bybit's lists yet
GIVE_UP_S = 60  # this long without a trace on Bybit: the order or position is really not there
PNL_WAIT = timedelta(minutes=10)
PARALLEL = 8
ACTIVE = ("pending", "open", "closing")
DUPLICATE_LINK = 110072
NOT_MODIFIED = 34040
ERRORS = MESSAGES | {
    10001: "Bybit отклонил запрос. Проверьте, что на демо-счёте включён односторонний режим позиций (One-Way).",
    110007: "На демо-счёте не хватает свободных средств.",
}


def now() -> datetime:
    return datetime.now(UTC)


def dec(v: Any) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else Decimal(0)


def error_text(e: Exception) -> str:
    if isinstance(e, BybitDemoError):
        return ERRORS.get(e.code) or f"Bybit ответил ошибкой {e.code}."
    if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 401:
        return MESSAGES[10003]
    if isinstance(e, httpx.HTTPError):
        return "Bybit сейчас не отвечает."
    if isinstance(e, InvalidTag):  # sealed for another key pair
        return "Сохранённый ключ не открывается. Замените ключ в профиле."
    return "Внутренняя ошибка. Мы уже повторяем попытку."


@dataclass
class Main:
    """The main account's side of one pass."""

    rows: dict[uuid.UUID, PositionRow] = field(default_factory=dict)  # open now, or followed by some user
    strategy: dict[uuid.UUID, str | None] = field(default_factory=dict)  # decision id -> strategy code
    allow_open: bool = False


class SiteTrader:
    def __init__(self, cfg, private_key: str, bus, Session) -> None:
        self.cfg, self.private, self.bus, self.Session = cfg, private_key, bus, Session
        self.clients: dict[uuid.UUID, tuple[str, BybitDemoClient]] = {}
        self.instr: dict[str, sizing.Instrument] = {}
        self.backoff: dict[uuid.UUID, tuple[float, Any]] = {}
        self.leverage_set: set[tuple[str, str]] = set()
        self.gate = asyncio.Semaphore(PARALLEL)

    # ---- inputs ----------------------------------------------------------------------

    def make_client(self, key: str, secret: str) -> BybitDemoClient:
        return BybitDemoClient(key, secret)

    async def client(self, acc: SiteDemoAccount) -> BybitDemoClient:
        have = self.clients.get(acc.user_id)
        if have and have[0] == acc.sealed:
            return have[1]
        await self.forget(acc.user_id)
        k = keybox.unseal(self.private, str(acc.user_id), acc.sealed)
        c = self.make_client(k["key"], k["secret"])
        self.clients[acc.user_id] = (acc.sealed, c)
        return c

    async def forget(self, user_id: uuid.UUID) -> None:
        if old := self.clients.pop(user_id, None):
            await old[1].close()

    async def main_account(self, followed: set[uuid.UUID]) -> Main:
        """Raises nothing: without Redis no trade is opened, but followed trades can still be closed."""
        m, account = Main(), None
        try:
            m.allow_open = not (await get_kill_switch(self.bus))["on"]
            raw = await self.bus.r.get(S.DEFAULT_ACCOUNT)
            account = uuid.UUID(raw.decode()) if raw else None
        except Exception as e:
            m.allow_open = False
            log.error("main_account_unavailable", error=str(e))
        want = [PositionRow.id.in_(followed)]
        if account:
            want.append((PositionRow.account_id == account) & PositionRow.closed_at.is_(None))
        async with self.Session() as s:
            m.rows = {r.id: r for r in await s.scalars(select(PositionRow).where(or_(*want)))}
            made = [r.decision_id for r in m.rows.values() if r.closed_at is None and r.decision_id]
            m.strategy = {i: code for i, code in await s.execute(
                select(DecisionRow.id, DecisionRow.strategy_code).where(DecisionRow.id.in_(made)))}
        return m

    async def instrument(self, c: BybitDemoClient, symbol: str) -> sizing.Instrument:
        if symbol not in self.instr:
            i = await c.instrument(symbol)
            if i is None:
                raise ValueError(f"unknown instrument {symbol}")
            lot = i["lotSizeFilter"]
            self.instr[symbol] = sizing.Instrument(
                D(lot["qtyStep"]), D(lot["minOrderQty"]), dec(lot.get("maxMktOrderQty")) or D("1e12"),
                dec(lot.get("minNotionalValue")), D(i["priceFilter"]["tickSize"]))
        return self.instr[symbol]

    # ---- one pass --------------------------------------------------------------------

    async def sync(self) -> None:
        async with self.Session() as s:
            busy = select(SiteTrade.user_id).where(or_(
                SiteTrade.status.in_(ACTIVE),
                (SiteTrade.status == "closed") & SiteTrade.realized_pnl.is_(None)
                & (SiteTrade.closed_at > now() - PNL_WAIT)))
            accs = (await s.scalars(select(SiteDemoAccount).where(or_(
                SiteDemoAccount.trading, SiteDemoAccount.stop_at.is_not(None),
                SiteDemoAccount.user_id.in_(busy))))).all()
            followed = set(await s.scalars(select(SiteTrade.source_id).where(SiteTrade.status.in_(ACTIVE)))) \
                if accs else set()
        for gone in set(self.clients) - {a.user_id for a in accs}:
            await self.forget(gone)
        if not accs:
            return
        main = await self.main_account(followed)
        await asyncio.gather(*(self.guarded(a, main) for a in accs))

    async def guarded(self, acc: SiteDemoAccount, main: Main) -> None:
        t = asyncio.get_running_loop().time()
        now_set = (acc.stop_at, acc.sealed)
        until, was_set = self.backoff.get(acc.user_id, (0, None))
        if until > t and was_set == now_set:  # a new «Стоп всё» or a new key doesn't wait
            return
        async with self.gate:
            try:
                state = await asyncio.wait_for(self.user_pass(acc, main), 60)
                self.backoff.pop(acc.user_id, None)
            except Exception as e:
                log.error("user_sync_failed", user=str(acc.user_id), error=f"{type(e).__name__}: {e}"[:300])
                self.backoff[acc.user_id] = (t + ERROR_BACKOFF_S, now_set)
                state = acc.state | {"error": error_text(e)}
            try:
                await self.save(acc, state=state | {"updated": now().isoformat()})
            except Exception as e:
                log.error("state_not_saved", user=str(acc.user_id), error=str(e)[:300])

    async def save(self, acc: SiteDemoAccount, **values: Any) -> None:
        async with self.Session() as s:
            await s.execute(update(SiteDemoAccount).where(
                SiteDemoAccount.user_id == acc.user_id, SiteDemoAccount.bybit_uid == acc.bybit_uid).values(**values))
            await s.commit()

    async def user_pass(self, acc: SiteDemoAccount, main: Main) -> dict[str, Any]:
        c = await self.client(acc)
        async with self.Session() as s:
            trades = (await s.scalars(select(SiteTrade).where(
                SiteTrade.user_id == acc.user_id, SiteTrade.bybit_uid == acc.bybit_uid, or_(
                    SiteTrade.status.in_(ACTIVE),
                    (SiteTrade.status == "closed") & SiteTrade.realized_pnl.is_(None)
                    & (SiteTrade.closed_at > now() - PNL_WAIT))))).all()
            wallet = await c.wallet()
            pos = {p["symbol"]: p for p in await c.positions()}
            problem: Exception | None = None
            ours = {t.symbol for t in trades if t.status in ACTIVE}  # also if closed just now: `pos` is older
            for t in trades:
                try:
                    await self.follow(c, acc, t, pos.get(t.symbol), main.rows.get(t.source_id))
                except Exception as e:  # keep looking after the other trades
                    problem = e
                    log.error("trade_failed", user=str(acc.user_id), trade=str(t.id), symbol=t.symbol,
                              error=f"{type(e).__name__}: {e}"[:300])
                await s.commit()

        active = [t for t in trades if t.status in ACTIVE]
        if acc.stop_at and not active:
            async with self.Session() as s:  # only the request we have just carried out, not a newer one
                await s.execute(update(SiteDemoAccount).where(
                    SiteDemoAccount.user_id == acc.user_id, SiteDemoAccount.stop_at == acc.stop_at)
                    .values(stop_at=None))
                await s.commit()

        today = now().date().isoformat()
        day_start = dec(acc.state.get("day_start")) if acc.state.get("day") == today else wallet["equity"]
        risk = gross = D(0)
        shown = []
        for t in active:
            p = pos.get(t.symbol)
            if p is None:
                continue
            mark = dec(p.get("markPrice"))
            risk += position_risk(t.side == "buy", t.qty, mark, dec(p.get("stopLoss")) or t.stop_loss)
            gross += t.qty * mark
            shown.append({"symbol": t.symbol, "side": t.side, "qty": f"{t.qty.normalize():f}",
                          "entry": p.get("avgPrice"), "mark": p.get("markPrice"), "upnl": p.get("unrealisedPnl"),
                          "stop_loss": p.get("stopLoss") or None, "take_profit": p.get("takeProfit") or None})
        room = sizing.Room(wallet["equity"], wallet["available"], day_start, acc.daily_loss_pct, risk, gross)
        if acc.trading and not acc.stop_at and main.allow_open and problem is None:
            await self.open_new(c, acc, main, pos, ours, room)
        return {"day": today, "day_start": str(day_start), "equity": str(wallet["equity"]),
                "limit_hit": room.equity <= day_start * (1 - acc.daily_loss_pct / 100),
                "positions": shown, "paused": not main.allow_open, "error": error_text(problem) if problem else None}

    # ---- trades that exist -----------------------------------------------------------

    async def follow(self, c: BybitDemoClient, acc: SiteDemoAccount, t: SiteTrade, p: dict[str, Any] | None,
                     src: PositionRow | None) -> None:
        age = (now() - t.opened_at).total_seconds()
        if p is not None and p["side"].lower() != t.side:
            p = None  # the user turned the position round: ours is gone
        if t.status == "closed":
            await self.book_pnl(c, t)
            return
        if t.status == "pending":  # the answer to the opening order was lost
            o = await c.order(t.symbol, f"o{t.id.hex}")
            if o and dec(o.get("cumExecQty")) > 0:
                t.status, t.qty, t.entry_price = "open", dec(o["cumExecQty"]), dec(o.get("avgPrice")) or None
            elif (o is None and age > GIVE_UP_S) or (
                    o and o.get("orderStatus") in ("Rejected", "Cancelled", "Deactivated")):
                t.status, t.note = "failed", "ордер не исполнился"
            return
        if t.status == "closing":
            o = await c.order(t.symbol, self.close_link(t))
            done = dec(o.get("cumExecQty")) if o else D(0)
            if p is None or done >= t.qty:
                t.status = "closed"
                await self.book_pnl(c, t)
            elif (now() - t.closed_at).total_seconds() > SETTLE_S:  # not (fully) filled: send the rest again
                t.status, t.closed_at, t.qty, t.close_try = "open", None, t.qty - done, t.close_try + 1
            return
        if p is None:
            # stop-loss, take-profit or the user closed it on Bybit; believe one empty answer only with a record
            if age > SETTLE_S:
                t.closed_at = t.closed_at or now()
                if await self.book_pnl(c, t) or (now() - t.closed_at).total_seconds() > GIVE_UP_S:
                    t.status = "closed"
            return
        t.closed_at = None
        t.qty = min(t.qty, dec(p["size"]))
        if t.entry_price is None:
            t.entry_price = dec(p.get("avgPrice")) or None
        if acc.stop_at or (src is not None and src.closed_at is not None):
            await self.send(c, t, t.qty, self.close_link(t))
            t.status, t.closed_at, t.note = "closing", now(), "Стоп всё" if acc.stop_at else ""
            log.info("site_close", user=str(acc.user_id), symbol=t.symbol, stop=bool(acc.stop_at))
        elif src is not None:
            await self.mirror(c, t, src)

    async def mirror(self, c: BybitDemoClient, t: SiteTrade, src: PositionRow) -> None:
        inst = await self.instrument(c, t.symbol)
        if src.qty < t.source_qty:  # the swarm took part of the position off
            cut = sizing.floor_lot(t.qty * (1 - src.qty / t.source_qty), inst.lot)
            if inst.min_qty <= cut < t.qty:
                await self.send(c, t, cut, "r" + uuid.uuid5(t.id, str(src.qty.normalize())).hex)
                t.qty, t.source_qty = t.qty - cut, src.qty
        # never take a stop away; a missing one on the main account keeps ours
        sl, tp = self.tick(src.stop_loss, inst) or t.stop_loss, self.tick(src.take_profit, inst)
        if (sl, tp) != (t.stop_loss, t.take_profit):
            try:
                await c.trading_stop(t.symbol, sl, tp)
            except BybitDemoError as e:
                if e.code != NOT_MODIFIED:
                    raise
            t.stop_loss, t.take_profit = sl, tp

    @staticmethod
    def tick(price: Decimal | None, inst: sizing.Instrument) -> Decimal | None:
        return (price / inst.tick).to_integral_value(rounding=ROUND_HALF_UP) * inst.tick if price else None

    @staticmethod
    def close_link(t: SiteTrade) -> str:
        return f"c{t.close_try}-{t.id.hex}"

    async def send(self, c: BybitDemoClient, t: SiteTrade, qty: Decimal, link: str) -> None:
        """Reduce-only order against our trade. With the fixed link id a repeat after a crash is no second order."""
        try:
            await c.market(t.symbol, "Sell" if t.side == "buy" else "Buy", qty, True, link)
        except BybitDemoError as e:
            if e.code != DUPLICATE_LINK:
                raise

    async def book_pnl(self, c: BybitDemoClient, t: SiteTrade) -> bool:
        """Result after fees from Bybit's own records; they can appear a few seconds late."""
        since = t.opened_at.timestamp() * 1000 - 2000
        recs = [r for r in await c.closed_pnl(t.symbol, 50) if int(r.get("createdTime") or 0) >= since]
        size = sum((dec(r["closedSize"]) for r in recs), D(0))
        if size < t.qty:
            return False
        sign = 1 if t.side == "buy" else -1
        t.realized_pnl = sum((sign * (dec(r["cumExitValue"]) - dec(r["cumEntryValue"]))
                              - dec(r.get("openFee")) - dec(r.get("closeFee")) for r in recs), D(0))
        t.exit_price = sum((dec(r["cumExitValue"]) for r in recs), D(0)) / size
        return True

    # ---- new trades ------------------------------------------------------------------

    async def open_new(self, c: BybitDemoClient, acc: SiteDemoAccount, main: Main, pos: dict[str, Any],
                       ours: set[str], room: sizing.Room) -> None:
        fresh = [r for r in main.rows.values() if r.closed_at is None and r.opened_at >= acc.trading_since
                 and (now() - r.opened_at).total_seconds() <= ENTRY_WINDOW_S and r.decision_id in main.strategy
                 and (acc.strategies is None or main.strategy[r.decision_id] in acc.strategies)]
        if not fresh:
            return
        async with self.Session() as s:
            known = set(await s.scalars(select(SiteTrade.source_id).where(
                SiteTrade.user_id == acc.user_id, SiteTrade.bybit_uid == acc.bybit_uid,
                SiteTrade.source_id.in_([r.id for r in fresh]))))
        for r in sorted(fresh, key=lambda x: x.opened_at):
            if r.id in known or r.symbol in ours:
                continue
            inst = await self.instrument(c, r.symbol)
            res = await c._call("GET", "/v5/market/tickers", {"category": "linear", "symbol": r.symbol})
            price = dec((res.get("list") or [{}])[0].get("lastPrice"))
            long = r.side == "buy"
            sl, tp = self.tick(r.stop_loss, inst), self.tick(r.take_profit, inst)
            qty, why = (D(0), "по этой монете у вас уже есть позиция") if r.symbol in pos else \
                sizing.size(room, acc.risk_pct, long, r.avg_entry, sl, tp, price, inst)
            t = SiteTrade(id=uuid.uuid4(), user_id=acc.user_id, bybit_uid=acc.bybit_uid, source_id=r.id,
                          strategy=main.strategy[r.decision_id], symbol=r.symbol, side=r.side,
                          status="pending" if qty else "skipped", note=why, qty=qty,
                          source_qty=r.qty, stop_loss=sl, take_profit=tp, close_try=0, opened_at=now())
            if not qty:
                async with self.Session() as s:
                    s.add(t)
                    await s.commit()
                continue
            if (acc.bybit_uid, r.symbol) not in self.leverage_set:
                await c.set_leverage(r.symbol, sizing.LEVERAGE)
                self.leverage_set.add((acc.bybit_uid, r.symbol))
            if not await self.place(c, acc, t):
                return
            ours.add(r.symbol)
            loss = qty * max(abs(price - sl), abs(r.avg_entry - sl))
            room = sizing.Room(room.equity, room.available - qty * price / sizing.LEVERAGE, room.day_start,
                               room.daily_loss_pct, room.open_risk + loss, room.gross + qty * price)

    async def place(self, c: BybitDemoClient, acc: SiteDemoAccount, t: SiteTrade) -> bool:
        async with self.Session() as s:
            # the user may have pressed «Стоп всё» or changed the key since this pass began
            still = await s.scalar(select(SiteDemoAccount.user_id).where(
                SiteDemoAccount.user_id == acc.user_id, SiteDemoAccount.sealed == acc.sealed,
                SiteDemoAccount.trading, SiteDemoAccount.stop_at.is_(None)))
            if still is None:
                return False
            s.add(t)
            await s.commit()
            try:
                await c.market(t.symbol, "Buy" if t.side == "buy" else "Sell", t.qty, False, f"o{t.id.hex}",
                               stop_loss=t.stop_loss, take_profit=t.take_profit)
                t.status = "open"
                log.info("site_open", user=str(acc.user_id), symbol=t.symbol, side=t.side, qty=str(t.qty))
            except BybitDemoError as e:
                if e.code != DUPLICATE_LINK:
                    t.status, t.note = "failed", error_text(e)
                log.warning("site_open_failed", user=str(acc.user_id), symbol=t.symbol, error=str(e)[:300])
            # any other error: the order may have arrived, so the trade stays "pending" and is looked up
            await s.commit()
        return True


async def run() -> None:
    cfg = get_settings()
    if cfg.live_trading_enabled:
        raise SystemExit("LIVE_TRADING_ENABLED must stay false")
    if not cfg.site_trading:
        log.info("site_trading_off")
        await asyncio.Event().wait()
    private = Path(cfg.site_keys_private_file or "").read_text().strip()
    t = SiteTrader(cfg, private, Bus(cfg.redis_url), make_sessionmaker(make_engine(cfg.database_url)))
    log.info("site_trader_started")
    while True:
        try:
            await t.sync()
        except Exception as e:
            log.error("pass_failed", error=f"{type(e).__name__}: {e}"[:300])
        await asyncio.sleep(POLL_S)


if __name__ == "__main__":
    setup_logging("site_trader")
    asyncio.run(run())
