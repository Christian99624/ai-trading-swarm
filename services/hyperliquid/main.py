"""Hyperliquid account: repeats the swarm's trades with **real money** on a small deposit. docs/hyperliquid.md

* Off unless ``HL_ENABLED=true``. Orders are sent only with ``HL_LIVE_ORDERS=true``; until then everything is computed
  from live Hyperliquid prices and shown in the terminal. Without a wallet address a test deposit is assumed.
* Its own risk: every trade is sized from the distance to its stop so that it loses ``HL_RISK_PCT`` % of this account,
  whatever the main account risks. ``hl_risk_mult`` in a strategy's params trades that strategy at a share of it (e.g.
  0.25 for a trial). A trade under Hyperliquid's 10 USDC minimum is skipped, never rounded up.
* Only trades the main account opened less than ``HL_ENTRY_WINDOW_S`` ago are copied, and only positions this service
  opened are touched. It follows partial and full closes and stop / take moves, but not adds.
* Every position must have its stop on the exchange: a missing one is placed again on each pass, and if that fails the
  position is closed.
* A take order that would be under the exchange minimum (a take far below a short's entry) is not sent: the trade opens
  with its stop only, and this service closes it when the price gets to the take or the main trade ends.
* Daily loss limit: no new trades until 00:00 UTC. Total loss limit: everything closed, trading stops for good
  (until ``hl:halt`` is deleted).

Run: python -m services.hyperliquid.main
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import structlog
from sqlalchemy import select
from swarm_core import stall
from swarm_core.accounts import keybox
from swarm_core.accounts.hl_limits import LIMITS, MARGIN_USE, as_settings, parse_limits
from swarm_core.adapters.hyperliquid import HyperliquidClient, HyperliquidError
from swarm_core.adapters.hyperliquid.client import coin_of, round_price, round_size
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.models import DecisionRow, PositionRow, StrategyRow
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.demo.follower import paper_net_by_symbol
from swarm_core.log import setup_logging
from swarm_core.notify.store import get_state
from swarm_core.risk.manual_pause import HYPERLIQUID, pause_reason, start_pause
from swarm_core.risk.share import decision_share
from swarm_core.risk.state import get_kill_switch

log = structlog.get_logger("hyperliquid")

STATUS = "hl:status"
ACCOUNT = "hl:account"  # system_state: {"address", "agent", "sealed"} saved in «Настройки профиля»
LIVE = "hl:live"  # system_state: {"on", "address"}: real orders, switched by the person in the profile
SEAL_OWNER = "hyperliquid"  # bound to the sealed key, see accounts/keybox.py
FOR = "hl:for"  # address the limits below were counted for ("" = the assumed deposit)
SINCE = "hl:since"
TRADES = "hl:open_trades"  # hash symbol -> JSON of the trade this service opened (written before the order is sent)
CLOSED = "hl:closed"  # list, newest first
ACTIONS = "hl:actions"  # list, newest first
SKIPS = "hl:skips"  # list, newest first: main trades not copied here and why, for «Счета»
SEEN = "hl:seen"  # hash symbol -> main position already handled, so it is opened or skipped once
DAY = "hl:day"  # JSON {"day", "start"}
BASE = "hl:base"  # equity the total loss limit counts from (first seen)
HALT = "hl:halt"  # JSON {"reason", "at"}: total loss limit hit
PAUSED = "hl:paused"
MIN_NOTIONAL = Decimal("10.5")  # exchange minimum 10 USDC, with room for price moves
ROUND_TRIP_COST = Decimal("0.0015")  # 2 x 0.045% taker fee + slippage
COMMANDS = "hl:commands"  # list: {"id", "op", "symbol", "ts", ...} pushed by the gateway, answered on hl:cmd:<id>
COMMAND_STALE_S = 15
ERROR_BACKOFF_S = 60
ASSETS_EVERY_S = 3600
ACCOUNT_EVERY_S = 5
LIQ_ROOM = Decimal("1.5")
D0 = Decimal(0)


def _d(v: Any) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else D0


def seal_pair(path: Path) -> tuple[str, str]:
    """(private, public) that seals the API-wallet key. Made on first start; only this service mounts the file."""
    if not path.exists():
        private, public = keybox.new_pair()
        tmp = path.with_suffix(".new")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(f"{private}\n{public}\n")
        tmp.rename(path)
    private, public = path.read_text().split()
    return private, public


def safe_leverage(stop_distance: Decimal, top: int, coin_max: int) -> int:
    """Highest isolated leverage up to ``top`` whose liquidation is at least LIQ_ROOM times further than the stop.

    ``stop_distance`` is a share of the price. Maintenance margin is half the initial margin at the coin's maximum
    leverage; a short liquidates sooner than a long, so its distance is the one used."""
    maintenance = 1 / (2 * Decimal(coin_max))
    for lev in range(min(top, coin_max), 1, -1):
        if (1 + 1 / Decimal(lev)) / (1 + maintenance) - 1 >= stop_distance * LIQ_ROOM:
            return lev
    return 1


def take_fits(size: Decimal, take: Decimal) -> bool:
    """A resting take is an order of its own and needs the exchange minimum at its price."""
    return abs(size) * take >= MIN_NOTIONAL


def entry_size(equity: Decimal, risk_pct: Decimal, price: Decimal, stop: Decimal | None, room: Decimal,
               sz_decimals: int) -> tuple[Decimal, str]:
    """Size that loses ``risk_pct`` % of equity at the stop, costs included, within ``room`` of notional.

    -> (size, reason it is zero)."""
    if stop is None or stop <= 0 or stop == price:
        return D0, "у сделки нет стопа"
    qty = equity * risk_pct / 100 / (abs(price - stop) + price * ROUND_TRIP_COST)
    capped = qty * price > room
    qty = round_size(min(qty, max(room, D0) / price), sz_decimals)
    # the stop is an order too and must always stand on the exchange; a take under the minimum does not (take_fits)
    if qty * min(price, stop) < MIN_NOTIONAL:
        why = "нет свободного объёма" if capped else "меньше минимума биржи 10 USDC"
        at_stop = f", по цене стопа {qty * stop:.2f}" if qty * price >= MIN_NOTIONAL else ""
        return D0, f"{why}: вышло {qty * price:.2f} USDC{at_stop}"
    return qty, ""


class HyperliquidFollower:
    def __init__(self) -> None:
        self.cfg = self.env = get_settings()  # cfg = env with the limits saved in the profile over it
        self.bus = Bus(self.cfg.redis_url)
        self.Session = make_sessionmaker(make_engine(self.cfg.database_url))
        self.client: HyperliquidClient | None = None
        self.address: str | None = None
        self.switch: dict[str, Any] = {}
        self.lock = asyncio.Lock()  # a sync pass and a command from the terminal never overlap
        self.cmd_task: asyncio.Task[None] | None = None
        self.private = self.public = ""
        self.account_raw: Any = "unread"
        self.account_at = -1e9
        self.leverage: dict[str, int] = {}  # coin -> leverage set on the exchange
        self.backoff: dict[str, float] = {}
        self.told: dict[str, tuple[str, str]] = {}  # symbol -> (main position, reason) of the last skip written down
        self.last_error: str | None = None
        self.stop_seen: datetime | None = None
        self.assets_at = -1e9
        self.agent_until: int | None = None

    @property
    def live(self) -> bool:
        """Real orders. The profile's switch counts only for the wallet it was turned on for."""
        on = self.switch.get("on") is True and bool(self.address) and self.switch.get("address") == self.address
        return self.cfg.hl_live_orders or on

    def set_limits(self, raw: dict[str, Any] | None) -> None:
        """Limits from the profile. They size new trades only; open ones keep their size, stop and take."""
        try:
            new = as_settings(parse_limits(raw), self.env.hl_leverage) if raw else {}
        except ValueError as e:  # the gateway checks them too: keep what works
            log.error("hl_limits_bad", error=str(e))
            return
        cfg = self.env.model_copy(update=new) if new else self.env
        if cfg != self.cfg:
            log.info("hl_limits", **{k: str(v) for k, v in new.items()})
            self.cfg = cfg

    async def load_account(self) -> bool:
        """Address and API-wallet key from «Настройки профиля», else from .env. False: nothing to run with."""
        t = asyncio.get_running_loop().time()
        if t - self.account_at < ACCOUNT_EVERY_S:
            return self.client is not None
        self.account_at = t
        async with self.Session() as s:
            raw = await get_state(s, ACCOUNT) or {}
            self.switch = await get_state(s, LIVE) or {}
            self.set_limits(await get_state(s, LIMITS))
        if raw == self.account_raw:
            return self.client is not None
        old, self.client, c = self.client, None, self.cfg
        if old:
            await old.http.aclose()
        address, key = c.hl_address, c.hl_agent_key
        try:
            if raw.get("address"):
                address, key = raw["address"], keybox.unseal(self.private, SEAL_OWNER, raw["sealed"])["key"]
            if c.hl_live_orders and not (address and key):
                raise ValueError("для реальных ордеров подключите кошелёк в настройках профиля")
            client = HyperliquidClient(address or "0x" + "0" * 40, key, c.hl_testnet)
        except Exception as e:  # never show the key: eth-account puts it into some error texts
            ours = type(e) is ValueError and "кошел" in str(e)
            self.last_error = str(e) if ours else "ключ API-кошелька не читается: введите его ещё раз"
            self.account_raw = raw
            return False
        who = (address or "").lower()
        before = await self.bus.r.get(FOR)
        if before is None or before.decode() != who:
            if await self.bus.r.hgetall(TRADES):
                self.last_error = "на прежнем кошельке есть открытые сделки роя: сначала закройте их"
                return False  # not remembered: tried again until they are gone
            for k in (BASE, DAY, HALT):  # another account: its limits start from its own equity
                await self.bus.r.delete(k)
            await self.bus.r.set(FOR, who)
        self.client, self.address, self.account_raw = client, address, raw
        self.leverage, self.backoff, self.assets_at, self.agent_until = {}, {}, -1e9, None
        self.last_error = None
        return True

    async def status(self, **kw: Any) -> None:
        c = self.cfg
        await self.bus.set_json(STATUS, {
            "enabled": c.hl_enabled, "live": self.live, "testnet": c.hl_testnet, "address": self.address or None,
            "seal_key": self.public or None,
            "risk_pct": str(c.hl_risk_pct), "updated": datetime.now(UTC).isoformat()} | kw)

    async def record(self, kind: str, symbol: str, side: str, qty: Decimal, ok: bool, detail: str) -> None:
        e = {"ts": datetime.now(UTC).isoformat(), "kind": kind, "symbol": symbol, "side": side, "qty": str(qty),
             "ok": ok, "detail": detail[:200]}
        await self.bus.r.lpush(ACTIONS, S.dumps(e))
        await self.bus.r.ltrim(ACTIONS, 0, 99)
        (log.info if ok else log.warning)("hl_action", **e)

    async def skip(self, sym: str, row: PositionRow, why: str) -> None:
        """Why a main trade has no copy here, kept by its id: written once while the reason stays the same."""
        if self.told.get(sym) == (str(row.id), why):
            return
        self.told[sym] = (str(row.id), why)
        await self.bus.r.lpush(SKIPS, S.dumps({"main_id": str(row.id), "symbol": sym, "reason": why[:200],
                                               "ts": datetime.now(UTC).isoformat()}))
        await self.bus.r.ltrim(SKIPS, 0, 299)

    # ---- inputs ----------------------------------------------------------------------

    async def main_account(self) -> tuple[dict[str, Any] | None, dict[str, PositionRow]]:
        acc = await self.bus.r.get(S.DEFAULT_ACCOUNT)
        if not acc:
            return None, {}
        state = await self.bus.get_json(S.portfolio_key(acc.decode()))
        async with self.Session() as s:
            rows = (await s.scalars(select(PositionRow).where(
                PositionRow.account_id == uuid.UUID(acc.decode()), PositionRow.closed_at.is_(None)))).all()
        return state, {f"{r.venue}:{r.symbol}": r for r in rows}

    async def risk_share(self, row: PositionRow) -> Decimal:
        """Share of HL_RISK_PCT for this trade: the share the main account's decision was sized with (trial, weak test,
        agent setups, similar open trades), and at most ``hl_risk_mult`` in the strategy's params. It can only lower
        the risk set in the profile."""
        if row.decision_id is None:
            return Decimal(1)
        async with self.Session() as s:
            decided = await decision_share(s, row.decision_id)
            params = await s.scalar(select(StrategyRow.params)
                                    .join(DecisionRow, DecisionRow.strategy_code == StrategyRow.code)
                                    .where(DecisionRow.id == row.decision_id))
        share = (params or {}).get("hl_risk_mult")
        return decided if share is None else min(max(_d(share), D0), decided)

    async def account(self) -> dict[str, Any]:
        assert self.client
        if not self.address:
            eq = self.cfg.hl_test_deposit
            return {"equity": eq, "available": eq, "upnl": D0, "positions": {}, "mode": "test"}
        return await self.client.account()

    async def since(self) -> datetime:
        raw = await self.bus.r.get(SINCE)
        if raw is None:
            now = datetime.now(UTC)
            await self.bus.r.set(SINCE, now.isoformat())
            return now
        return datetime.fromisoformat(raw.decode())

    async def limits(self, equity: Decimal, now: datetime) -> dict[str, Any]:
        """Day start, daily and total floors; sets the permanent halt at the total one."""
        c, day = self.cfg, now.date().isoformat()
        st = await self.bus.get_json(DAY)
        if not st or st.get("day") != day or (_d(st["start"]) <= 0 < equity):
            st = {"day": day, "start": str(equity)}
            await self.bus.set_json(DAY, st)
        raw = await self.bus.r.get(BASE)
        base = _d(raw.decode()) if raw else D0
        if base <= 0 and equity > 0:
            base = equity
            await self.bus.r.set(BASE, str(equity))
        start = _d(st["start"])
        day_floor, floor = start * (1 - c.hl_daily_loss_pct / 100), base * (1 - c.hl_max_loss_pct / 100)
        halt = await self.bus.get_json(HALT)
        if not halt and 0 < equity <= floor:
            halt = {"at": now.isoformat(),
                    "reason": f"убыток {c.hl_max_loss_pct}% от стартовых {base:.2f} USDC: торговля остановлена"}
            await self.bus.set_json(HALT, halt)
        stop = await self.bus.r.get(S.STOP_ALL)
        return {"stop_all": datetime.fromisoformat(stop.decode()) if stop else None,
                "day_start": start, "day_floor": day_floor, "base": base, "floor": floor, "halt": halt or None,
                "day_hit": start > 0 and equity <= day_floor}

    # ---- one pass ----------------------------------------------------------------------

    async def sync(self) -> None:
        assert self.client
        c, cl = self.cfg, self.client
        loop_t, now = asyncio.get_running_loop().time(), datetime.now(UTC)
        if loop_t - self.assets_at > ASSETS_EVERY_S:
            await cl.load_assets()
            if cl.agent:  # also in check mode: a wrong or expired key shows up before real orders
                self.agent_until = await cl.agent_until()
            self.assets_at = loop_t
        mids = await cl.mids()
        acc = await self.account()
        pos, equity = acc["positions"], acc["equity"]
        triggers = await cl.triggers() if self.address else {}
        lim = await self.limits(equity, now)
        trades = {k.decode(): S.loads(v) for k, v in (await self.bus.r.hgetall(TRADES)).items()}

        state, rows = await self.main_account()
        if state is None:
            await self.status(ok=False, error="основной счёт ещё не опубликован")
            return
        since = await self.since()
        net = paper_net_by_symbol(state.get("positions", {}), {k for k, r in rows.items() if r.opened_at >= since})

        if lim["stop_all"] != self.stop_seen:  # don't wait out a pause left by an earlier error
            self.stop_seen = lim["stop_all"]
            self.backoff.clear()
        for sym, t in trades.items():
            if self.backoff.get(sym, 0) > loop_t:
                continue
            try:
                await self.follow(sym, t, net.get(sym, D0), self._row(sym, rows), pos, triggers, mids, lim, now)
            except Exception as e:
                self._failed(sym, e, loop_t)

        kill = (await get_kill_switch(self.bus))["on"]
        paused = await self.bus.r.get(PAUSED) == b"1"
        blocked = "включён «Стоп всё»" if kill else "новые сделки на Hyperliquid были выключены вами" if paused \
            else lim["halt"]["reason"] if lim["halt"] else "достигнут дневной лимит убытка" if lim["day_hit"] \
            else "на счёте не было USDC для фьючерсов" if equity <= 0 else ""
        for sym in sorted(set(net) & set(c.symbols)):
            if net[sym] == 0 or sym in trades or self.backoff.get(sym, 0) > loop_t:
                continue
            row = self._row(sym, rows)
            if row is None or (row.side == "buy") != (net[sym] > 0) \
                    or (now - row.opened_at).total_seconds() > c.hl_entry_window_s:
                continue
            seen = await self.bus.r.hget(SEEN, sym)
            if seen and seen.decode() == str(row.id):
                continue
            if blocked:  # tried again on the next pass, while the trade is still fresh
                await self.skip(sym, row, blocked)
                continue
            try:
                await self.open(sym, net[sym], row, acc, mids)
            except Exception as e:
                self._failed(sym, e, loop_t)

        if all(v <= loop_t for v in self.backoff.values()):
            self.last_error = None
        if equity <= 0 and acc.get("idle_spot", D0) > 0:
            self.last_error = f"{acc['idle_spot']:.2f} USDC лежат на Spot: переведите их на Perps"
        elif equity <= 0:
            self.last_error = "на счёте нет USDC для фьючерсов"
        await self.publish(acc, lim, kill, paused, mids, triggers)

    def _failed(self, sym: str, e: Exception, loop_t: float) -> None:
        self.backoff[sym] = loop_t + ERROR_BACKOFF_S
        self.last_error = f"{sym}: {e}"
        log.error("hl_sync_failed", symbol=sym, error=str(e))

    @staticmethod
    def _row(sym: str, rows: dict[str, PositionRow]) -> PositionRow | None:
        cand = [r for r in rows.values() if r.symbol == sym]
        return max(cand, key=lambda r: r.opened_at) if cand else None

    async def open(self, sym: str, net: Decimal, row: PositionRow, acc: dict[str, Any],
                   mids: dict[str, Decimal]) -> None:
        assert self.client
        equity, pos = acc["equity"], acc["positions"]
        c, coin = self.cfg, coin_of(sym)
        buy = net > 0
        side = "Buy" if buy else "Sell"
        mid, asset = mids.get(coin), self.client.assets.get(coin)
        stop, take = row.stop_loss, row.take_profit
        qty, why, lev = D0, "", 1
        if pause := await pause_reason(self.bus, HYPERLIQUID, sym):
            why = pause
        elif asset is None or not mid:
            why = "этой монеты нет на Hyperliquid"
        elif coin in pos:
            why = "по этой монете уже есть позиция, открытая вручную"
        elif len(pos) >= c.hl_max_positions:
            why = f"уже открыто {len(pos)} позиций"
        elif stop and (mid <= stop if buy else mid >= stop):
            why = "цена уже за стопом"
        elif take and (mid >= take if buy else mid <= take):
            why = "цена уже за тейком"
        else:
            gross = sum((_d(p["positionValue"]) for p in pos.values()), D0)
            if stop:
                lev = safe_leverage(abs(mid - stop) / mid, c.hl_leverage, int(asset["maxLeverage"]))
            room = min(equity * c.hl_max_notional - gross, acc["available"] * MARGIN_USE * lev)
            risk = c.hl_risk_pct * await self.risk_share(row)
            qty, why = entry_size(equity, risk, mid, stop, room, asset["szDecimals"])
        await self.bus.r.hset(SEEN, sym, str(row.id))  # one attempt per main trade
        if qty <= 0:
            await self.record("skip", sym, side, D0, True, why)
            await self.skip(sym, row, why)
            return
        assert mid is not None
        if not self.live:
            await self.record("open", sym, side, qty, True, f"проверка без ордеров: {qty * mid:.2f} USDC")
            await self.skip(sym, row, "реальные ордера были выключены")
            return
        held = bool(take) and not take_fits(qty, take)
        t = {"symbol": sym, "side": "buy" if buy else "sell", "qty": str(qty), "entry": str(mid),
             "main_id": str(row.id), "ratio": str(qty / abs(net)), "stop": str(stop), "take": str(take or ""),
             "venue": row.venue, "opened_at": datetime.now(UTC).isoformat(),
             "decision_id": str(row.decision_id) if row.decision_id else None, "strategy": row.source}
        if self.leverage.get(coin) != lev:
            await self.client.set_leverage(coin, lev)
            self.leverage[coin] = lev
        await self.bus.r.hset(TRADES, sym, S.dumps(t))  # before the order: a lost reply must not orphan a position
        try:
            filled, px = await self.client.market(coin, buy, qty, mid, stop=stop, take=None if held else take)
        except Exception as e:
            await self.record("open", sym, side, qty, False, str(e))
            await self.skip(sym, row, f"биржа не приняла ордер: {e}")
            if isinstance(e, HyperliquidError):  # the exchange answered: nothing was opened
                await self.bus.r.hdel(TRADES, sym)
            raise
        t |= {"qty": str(filled), "entry": str(px), "ratio": str(filled / abs(net))}
        await self.bus.r.hset(TRADES, sym, S.dumps(t))
        await self.record("open", sym, side, filled, True, f"{filled * px:.2f} USDC по {px}"
                          + (", тейк слишком мал для биржи: закроет рой" if held else ""))
        pos[coin] = {"coin": coin, "szi": str(filled if buy else -filled), "positionValue": str(filled * px)}
        acc["available"] -= filled * px / lev
        await self.protect(sym, coin, filled if buy else -filled, row, (await self.client.triggers()).get(coin, []), px)

    async def follow(self, sym: str, t: dict[str, Any], net: Decimal, row: PositionRow | None, pos: dict[str, dict],
                     triggers: dict[str, list[dict]], mids: dict[str, Decimal], lim: dict[str, Any],
                     now: datetime) -> None:
        """One trade this service opened: close, reduce or move its stop / take after the main account."""
        assert self.client
        if not self.client.agent:  # with real orders switched off, trades already open are still looked after
            return
        coin = coin_of(sym)
        size = _d(pos[coin]["szi"]) if coin in pos else D0
        trig = triggers.get(coin, [])
        if size == 0:
            if (now - datetime.fromisoformat(t["opened_at"])).total_seconds() < 15:
                return  # a just sent order may not be visible yet
            if trig:
                await self.client.cancel(coin, [o["oid"] for o in trig])  # must not hit the next position
            await self.settle(sym, coin, t, now)
            return
        long, mid = size > 0, mids[coin]
        if long != (t["side"] == "buy"):
            raise HyperliquidError("позицию перевернули вручную: сервис её не трогает")
        stopped = lim["stop_all"] and datetime.fromisoformat(t["opened_at"]) < lim["stop_all"]
        if lim["halt"] or stopped:  # also trades living apart from the main account
            why = "«Стоп всё»" if stopped else lim["halt"]["reason"]
            await self.close(sym, coin, size, mid, abs(size), why)
            pos.pop(coin)
            return
        if not t.get("manual") and await self.closed_by_hand(t):
            own = {o["kind"]: str(o["px"]) for o in trig}  # what stands on the exchange now
            t |= {"manual": True, "stop": own.get("sl") or t.get("stop"), "take": own.get("tp") or t.get("take")}
            await self.bus.r.hset(TRADES, sym, S.dumps(t))
            await self.record("manual", sym, "", abs(size), True, "демо закрыли вручную: дальше сделка живёт отдельно")
        if t.get("manual"):
            if not await self.take_reached(sym, coin, size, self._own_levels(t).take_profit, trig, mid):
                await self.protect(sym, coin, size, self._own_levels(t), trig, mid)
            return
        if row is None or str(row.id) != t["main_id"] or net == 0:
            await self.close(sym, coin, size, mid, abs(size), "основная сделка закрыта")
            pos.pop(coin)
            return
        now_levels = {"stop": str(row.stop_loss or ""), "take": str(row.take_profit or "")}
        if any(t.get(k) != v for k, v in now_levels.items()):
            t |= now_levels
            await self.bus.r.hset(TRADES, sym, S.dumps(t))
        if await self.take_reached(sym, coin, size, row.take_profit, trig, mid):
            return
        dec = self.client.assets[coin]["szDecimals"]
        cut = round_size(abs(size) - abs(net) * _d(t["ratio"]), dec)
        left = abs(size) - cut
        if cut * mid >= MIN_NOTIONAL and left * mid >= MIN_NOTIONAL and cut >= abs(size) * Decimal("0.1"):
            await self.close(sym, coin, size, mid, cut, "основная сделка закрыта частично")
            size = left if long else -left
        await self.protect(sym, coin, size, row, trig, mid)

    async def closed_by_hand(self, t: dict[str, Any]) -> bool:
        """The person closed the main position, or part of it, after this trade was copied. A strategy's own exit,
        a stop or a take leaves no mark."""
        raw = await self.bus.r.hget(S.MANUAL_EXITS, f"{t.get('venue', 'bybit')}:{t['symbol']}")
        return bool(raw) and datetime.fromisoformat(S.loads(raw)["at"]) > datetime.fromisoformat(t["opened_at"])

    @staticmethod
    def _own_levels(t: dict[str, Any]) -> SimpleNamespace:
        return SimpleNamespace(stop_loss=_d(t.get("stop")) or None, take_profit=_d(t.get("take")) or None)

    async def close(self, sym: str, coin: str, size: Decimal, mid: Decimal, qty: Decimal, why: str) -> None:
        assert self.client
        side = "Sell" if size > 0 else "Buy"
        kind = "close" if qty == abs(size) else "reduce"
        try:
            filled, px = await self.client.market(coin, size < 0, qty, mid, reduce_only=True)
        except Exception as e:
            await self.record(kind, sym, side, qty, False, str(e))
            raise
        await self.record(kind, sym, side, filled, True, f"по {px}: {why}")

    async def take_reached(self, sym: str, coin: str, size: Decimal, take: Decimal | None, trig: list[dict],
                           mid: Decimal) -> bool:
        """Close a trade whose take is not on the exchange once the price is there."""
        if not take or any(o["kind"] == "tp" for o in trig) or (mid < take if size > 0 else mid > take):
            return False
        await self.close(sym, coin, size, mid, abs(size), "дошла до тейка")
        return True

    async def protect(self, sym: str, coin: str, size: Decimal, row: PositionRow | SimpleNamespace,
                      trig: list[dict], mid: Decimal) -> None:
        """Keep exactly one stop and one take for the whole position at the levels of ``row``; a take too small for an
        order is left to ``take_reached``."""
        assert self.client
        dec, buy = self.client.assets[coin]["szDecimals"], size < 0
        for kind, want in (("sl", row.stop_loss), ("tp", row.take_profit)):
            have = [o for o in trig if o["kind"] == kind]
            if not want:
                if kind == "sl" and not have:
                    await self.close(sym, coin, size, mid, abs(size), "у сделки нет стопа")
                    return
                continue
            px = round_price(want, dec)
            good = [o for o in have if o["px"] == px and o["size"] >= abs(size) and (o["side"] == "B") == buy]
            if not good and not (kind == "tp" and not take_fits(size, px)):
                try:
                    await self.client.place_trigger(coin, buy, abs(size), px, kind)
                except HyperliquidError as e:
                    await self.record("protect", sym, "", abs(size), False, f"{kind} {px}: {e}")
                    if kind == "sl" and not have:  # no stop on the exchange: never leave it like that
                        await self.close(sym, coin, size, mid, abs(size), "стоп не принят биржей")
                        return
                    continue
            old = [o["oid"] for o in have if o not in good[:1]]
            if old:
                await self.client.cancel(coin, old)

    async def settle(self, sym: str, coin: str, t: dict[str, Any], now: datetime) -> None:
        """The position is gone (stop, take, close): result after fees from the account's fills."""
        assert self.client
        start = int(datetime.fromisoformat(t["opened_at"]).timestamp() * 1000) - 2000
        fills = [f for f in await self.client.fills(start) if f["coin"] == coin]
        if fills:  # none: the order never filled
            out = [f for f in fills if _d(f.get("closedPnl")) != 0 or str(f.get("dir", "")).startswith("Close")]
            sz = sum((_d(f["sz"]) for f in out), D0)
            t |= {"closed_at": now.isoformat(),
                  "pnl": str(sum((_d(f.get("closedPnl")) - _d(f.get("fee")) for f in fills), D0)),
                  "exit_price": str(sum((_d(f["px"]) * _d(f["sz"]) for f in out), D0) / sz) if sz else None}
            await self.bus.r.lpush(CLOSED, S.dumps(t))
            await self.bus.r.ltrim(CLOSED, 0, 499)
        await self.bus.r.hdel(TRADES, sym)

    async def publish(self, acc: dict[str, Any], lim: dict[str, Any], kill: bool, paused: bool,
                      mids: dict[str, Decimal], triggers: dict[str, list[dict]]) -> None:
        assert self.client
        c = self.cfg

        def level(coin: str, kind: str) -> str | None:
            return next((str(o["px"]) for o in triggers.get(coin, []) if o["kind"] == kind), None)

        mine = {coin_of(k.decode()): S.loads(v) for k, v in (await self.bus.r.hgetall(TRADES)).items()}

        def held(coin: str) -> str | None:
            """The take of a swarm trade that is not on the exchange."""
            take = _d(mine.get(coin, {}).get("take"))
            return None if not take or level(coin, "tp") else format(take.normalize(), "f")

        positions = [{"symbol": mine[k]["symbol"] if k in mine else k, "side": "Buy" if _d(p["szi"]) > 0 else "Sell",
                      "size": str(abs(_d(p["szi"]))), "avg_price": p.get("entryPx"), "value": p.get("positionValue"),
                      "unrealized_pnl": p.get("unrealizedPnl"), "managed": k in mine,
                      "manual": bool(mine.get(k, {}).get("manual")), "mark": str(mids[k]) if k in mids else None,
                      "stop_loss": level(k, "sl"), "take_profit": level(k, "tp") or held(k),
                      "take_held": bool(held(k))}
                     for k, p in acc["positions"].items()]
        await self.status(
            ok=True, error=self.last_error, equity=str(acc["equity"]), available=str(acc["available"]),
            unrealized_pnl=str(acc["upnl"]), mode=acc["mode"], positions=positions, kill_switch=kill, paused=paused,
            halt=lim["halt"],
            day={"start": str(lim["day_start"]), "floor": str(lim["day_floor"]), "hit": lim["day_hit"]},
            max_positions=c.hl_max_positions, max_notional=str(c.hl_max_notional),
            base=str(lim["base"]), floor=str(lim["floor"]), daily_loss_pct=str(c.hl_daily_loss_pct),
            max_loss_pct=str(c.hl_max_loss_pct), agent=self.client.agent, agent_until=self.agent_until,
            missing=[s for s in c.symbols if coin_of(s) not in self.client.assets],
            actions=[S.loads(x) for x in await self.bus.r.lrange(ACTIONS, 0, 19)])

    # ---- manual commands from the terminal -------------------------------------------

    async def commands(self) -> None:
        while True:
            try:
                got = await self.bus.r.blpop([COMMANDS], timeout=3)  # under the client's ~5 s socket timeout
                if got is None:
                    continue
                cmd = S.loads(got[1])
                if datetime.now(UTC).timestamp() - float(cmd.get("ts") or 0) > COMMAND_STALE_S:
                    log.warning("hl_command_stale", op=cmd.get("op"), symbol=cmd.get("symbol"))
                    continue
                async with self.lock:
                    try:
                        res = await self.command(cmd)
                    except Exception as e:
                        log.error("hl_command_failed", error=str(e))
                        res = {"ok": False, "error": str(e)[:200] or type(e).__name__}
                    if res["ok"]:
                        try:
                            await self.sync()  # fresh status for the answer
                        except Exception as e:  # the order is done all the same
                            log.warning("hl_refresh_failed", error=str(e))
                key = f"hl:cmd:{cmd['id']}"
                await self.bus.r.rpush(key, S.dumps(res))
                await self.bus.r.expire(key, 60)
            except Exception as e:  # Redis hiccup: keep listening
                log.error("hl_commands_loop", error=str(e))
                await asyncio.sleep(2)

    async def command(self, cmd: dict[str, Any]) -> dict[str, Any]:
        """Stop / take or a (partial) close by the person: from then on the trade lives apart from the main one."""
        def no(why: str) -> dict[str, Any]:
            return {"ok": False, "error": why}

        if self.client is None or not self.client.agent:
            return no("Hyperliquid не подключён")
        sym, op, coin = str(cmd["symbol"]), cmd["op"], coin_of(str(cmd["symbol"]))
        raw = await self.bus.r.hget(TRADES, sym)
        p = (await self.client.account())["positions"].get(coin)
        if p is None:
            return no("на Hyperliquid нет такой позиции")
        if raw is None:
            return no("эту позицию открыл не рой: управляйте ею на сайте Hyperliquid")
        t, size, mid = S.loads(raw), _d(p["szi"]), (await self.client.mids())[coin]
        long, dec = size > 0, self.client.assets[coin]["szDecimals"]
        if op == "protect":
            for k, kind, name in (("stop_loss", "sl", "стоп"), ("take_profit", "tp", "тейк")):
                if not cmd.get(k):
                    continue
                px = round_price(Decimal(str(cmd[k])), dec)
                if (px >= mid) if (kind == "sl") == long else (px <= mid):
                    return no(f"{name} должен быть по другую сторону от текущей цены {mid}")
                t["stop" if kind == "sl" else "take"] = str(px)
            trig = (await self.client.triggers()).get(coin, [])
            await self.protect(sym, coin, size, self._own_levels(t), trig, mid)
            have = {(o["kind"], o["px"]) for o in (await self.client.triggers()).get(coin, [])}
            for k, kind in (("stop", "sl"), ("take", "tp")):
                px = round_price(Decimal(t[k]), dec) if t.get(k) else None
                if px and (kind, px) not in have and (kind == "sl" or take_fits(size, px)):
                    return no("биржа не приняла уровень, прежний стоп и тейк остались")
            detail = f"вручную: стоп {t.get('stop') or '—'}, тейк {t.get('take') or '—'}"
            if t.get("take") and not any(kind == "tp" for kind, _ in have):
                detail += " (слишком мал для биржи: закроет рой)"
            await self.record("manual", sym, "", abs(size), True, detail)
        elif op == "close":
            fraction = Decimal(str(cmd.get("fraction") or "1"))
            part = abs(size) if fraction >= 1 else round_size(abs(size) * fraction, dec)
            if fraction < 1 and min(part, abs(size) - part) * mid < MIN_NOTIONAL:
                return no("слишком маленькая часть: и она, и остаток должны быть не меньше 10 USDC")
            await self.close(sym, coin, size, mid, part, "вручную")
            if fraction >= 1 and t.get("strategy") != "manual":
                await start_pause(self.bus, HYPERLIQUID, sym)
        else:
            return no(f"неизвестная команда {op}")
        await self.bus.r.hset(TRADES, sym, S.dumps(t | {"manual": True}))
        return {"ok": True, "status": "filled"}

    # ---- loop ------------------------------------------------------------------------

    async def idle(self, error: str) -> None:
        while True:
            await self.status(ok=False, error=error)
            await asyncio.sleep(30)

    async def run(self) -> None:
        c = self.cfg
        if not c.hl_enabled:
            log.info("hl_disabled")
            await self.idle("выключено (HL_ENABLED=false)")
        self.private, self.public = seal_pair(Path(c.hl_seal_file))
        log.info("hl_started", live=c.hl_live_orders, testnet=c.hl_testnet, risk_pct=str(c.hl_risk_pct))
        self.cmd_task = asyncio.create_task(self.commands())
        while True:
            try:
                if not await self.load_account():
                    await self.status(ok=False, error=self.last_error)
                    await asyncio.sleep(c.hl_poll_s)
                    continue
                async with self.lock:
                    await self.sync()
            except Exception as e:
                self.last_error = str(e) or type(e).__name__
                log.error("hl_loop_failed", error=self.last_error)
                await self.status(ok=False, error=self.last_error[:300])
                await asyncio.sleep(10)
            await asyncio.sleep(c.hl_poll_s)


def main() -> None:
    setup_logging("hyperliquid")
    stall.run(HyperliquidFollower().run())


if __name__ == "__main__":
    main()
