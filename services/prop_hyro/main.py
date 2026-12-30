"""HyroTrader prop challenge: repeats the main account's trades on a HyroTrader Bybit **demo** sub-account.

* Off unless ``HYRO_ENABLED=true`` and the sub-account's own API key is set. ``HYRO_DRY_RUN=true`` (default):
  everything is computed and shown in the terminal, but no order is sent.
* Every few seconds: read the main account's open positions (whatever ``EXECUTION_MODE`` trades), read the prop
  sub-account, and open / resize / close prop positions so they follow the main ones, scaled so that a trade
  risks the same share of the challenge balance as it does of the main account.
* Every opening order passes the HyroTrader guard (``swarm_core.prop.hyro``): it carries its stop-loss, is
  shrunk or skipped to keep the daily / max drawdown floors, the margin and notional caps, the low-cap cap and
  our per-trade risk cap. Near a floor, every position the swarm opened on the prop account is closed and new
  trades stop until the daily reset (or for good, near the max-drawdown floor).
* Only trades the main account opened less than ``HYRO_ENTRY_WINDOW_S`` ago are copied: no late entries.
  Only positions this service opened are ever touched.
* Manual control from the terminal (``hyro:commands``, queued by the gateway): stop / take, partial or full close
  by market, auto-breakeven (``hyro:auto_be``). A coin changed by hand is "manual" (``hyro:manual``): from then on
  it lives on its own, the main account no longer moves its stop / take, resizes or closes it. Only the drawdown
  guard still closes it near a floor. When the prop position is gone, the coin follows the main account again.
* Only ``api-demo.bybit.com`` is reachable (``BybitDemoClient``). Status: Redis key ``hyro:status``.

Run: python -m services.prop_hyro.main
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import select
from swarm_core import stall
from swarm_core.adapters.bybit.demo import BybitDemoClient, BybitDemoError
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.models import PositionRow
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.demo.follower import Action, paper_net_by_symbol, plan, round_lot
from swarm_core.log import setup_logging
from swarm_core.notify.store import get_state
from swarm_core.prop.hyro import (
    HYRO_CONFIG,
    AccountCheck,
    Challenge,
    Rules,
    check_account,
    day_start,
    floors,
    make_rules,
    parse_challenge,
    position_risk,
    progress,
    risk_ratio,
    size_entry,
    trading_day,
)
from swarm_core.risk.manual_pause import HYRO, pause_reason, start_pause
from swarm_core.risk.share import decision_share
from swarm_core.risk.state import get_kill_switch

log = structlog.get_logger("prop_hyro")

STATUS = "hyro:status"
SINCE = "hyro:since"
MANAGED = "hyro:managed"  # set of symbols this service opened
LAST_MAIN = "hyro:last_main"  # hash symbol -> main net qty at last sync
PROTECT = "hyro:protect"  # hash symbol -> "sl|tp" last applied
ACTIONS = "hyro:actions"  # list, newest first
SKIPS = "hyro:skips"  # list, newest first: main trades not copied here and why, for «Счета»
DAY = "hyro:day"  # json {"day": iso start, "start": equity, "peak": equity}
HALT = "hyro:halt"  # json {"until": iso | null (for good), "reason": str}
DAYS = "hyro:days"  # set of UTC dates HyroTrader counts as trading days (closed trade >= 5% of balance, >= 1% move)
DAYS_SINCE = "hyro:days_since"  # ISO time the current phase's day count starts (set by the gateway on a new phase)
RESULTS_EVERY_S = 300
DAYS_EVERY_S = 300
OPEN_TRADES = "hyro:open_trades"  # hash symbol -> JSON of the prop trade in progress (for «Главная»)
CLOSED = "hyro:closed"  # list of finished prop trades, newest first (JSON)
CLOSED_KEEP = 500
SETTLE_S = 600  # Bybit's closed-pnl records can lag; after this a trade is closed without them
RATIO = "hyro:ratio"  # hash symbol -> prop/main qty fixed at the open when the prop has its own risk
EOD = "hyro:eod"  # hash UTC date -> last equity of that day (best-day / consistency check)
CONFIG_EVERY_S = 30
PAUSED = "hyro:paused"  # "1" = the person switched trading on the prop account off in the terminal
ERROR_BACKOFF_S = 60
COMMANDS = "hyro:commands"  # list of JSON commands from the gateway (manual control in the terminal)
MANUAL = "hyro:manual"  # hash symbol -> JSON {"stop_loss": str|null, "take_profit": str|null} set by hand
AUTO_BE = "hyro:auto_be"  # hash symbol -> JSON {"side", "trigger", "stop"} (gateway computes the stop)
MANUAL_EXIT_SEEN = "hyro:manual_exit_seen"  # hash symbol -> "at" of the last main-account manual exit acted on
STOP_SEEN = "hyro:stop_seen"  # the «Стоп всё» press (S.STOP_ALL) already carried out here
STOP_WINDOW_S = 900  # an older press is not carried out any more: the person has long seen what was left open
MANUAL_EXIT_WINDOW_S = 900  # an older mark is history, not a reason to detach a newer prop position
COMMAND_STALE_S = 30  # the gateway stops waiting after 20 s: older commands are dropped, not executed
TURNOVER_TTL_S = 600


def _d(v: Any) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else Decimal(0)


class HyroFollower:
    def __init__(self) -> None:
        self.cfg = get_settings()
        self.bus = Bus(self.cfg.redis_url)
        self.Session = make_sessionmaker(make_engine(self.cfg.database_url))
        self.client: BybitDemoClient | None = None
        self.rules: Rules | None = None
        self.instr: dict[str, dict[str, Decimal]] = {}
        self.turnover: dict[str, tuple[Decimal, float]] = {}
        self.leverage_set: set[str] = set()
        self.backoff: dict[str, float] = {}
        self.skipped: dict[str, str] = {}  # symbol -> main net the skip was for (record once)
        self.told: dict[str, tuple[str, str]] = {}  # symbol -> (main position, reason) of the last skip written down
        self.last_error: str | None = None
        self.challenge: Challenge | None = None
        self.config_at = -1e9
        self.lock = asyncio.Lock()  # one pass of sync() or one manual command at a time
        self.days_at = self.results_at = -1e9

    def default_challenge(self) -> Challenge:
        c = self.cfg
        return Challenge(program=c.hyro_program, initial=c.hyro_initial_balance, daily_pct=c.hyro_daily_dd,
                         max_pct=c.hyro_max_dd, daily_mode=c.hyro_daily_mode)

    def rules_for(self, ch: Challenge) -> Rules:
        c = self.cfg
        return make_rules(ch.program, ch.initial, ch.daily_pct, ch.max_pct, daily_mode=ch.daily_mode,
                          reset_hour_utc=c.hyro_reset_hour_utc, safety=c.hyro_safety, flatten=c.hyro_flatten,
                          risk_cap=c.hyro_risk_cap, leverage=c.hyro_leverage)

    async def load_config(self, loop_t: float) -> None:
        """Settings saved in «Настройки профиля» override the .env defaults (read every 30 s)."""
        if loop_t - self.config_at < CONFIG_EVERY_S and self.challenge is not None:
            return
        self.config_at = loop_t
        async with self.Session() as s:
            raw = await get_state(s, HYRO_CONFIG)
        try:
            ch = parse_challenge(raw or {}, self.default_challenge())
        except (ValueError, ArithmeticError) as e:
            self.last_error = f"настройки челленджа: {e}"
            return
        if ch != self.challenge:
            self.rules = self.rules_for(ch)
            if self.challenge is not None:
                log.info("hyro_config_changed", **{k: str(v) for k, v in ch.as_dict().items()})
            self.challenge = ch

    async def status(self, **kw: Any) -> None:
        base = {"enabled": self.cfg.hyro_enabled, "dry_run": self.cfg.hyro_dry_run, "program": self.cfg.hyro_program,
                "host": "api-demo.bybit.com", "updated": datetime.now(UTC).isoformat()}
        await self.bus.set_json(STATUS, base | kw)

    async def record(self, kind: str, symbol: str, side: str, qty: Decimal, ok: bool, detail: str) -> None:
        entry = {"ts": datetime.now(UTC).isoformat(), "kind": kind, "symbol": symbol, "side": side,
                 "qty": str(qty), "ok": ok, "detail": detail[:200]}
        await self.bus.r.lpush(ACTIONS, S.dumps(entry))
        await self.bus.r.ltrim(ACTIONS, 0, 99)
        (log.info if ok else log.warning)("hyro_action", **entry)

    async def skip(self, sym: str, row: PositionRow | None, why: str) -> None:
        """Why a main trade has no copy here, kept by its id: written once while the reason stays the same."""
        if row is None or self.told.get(sym) == (str(row.id), why):
            return
        self.told[sym] = (str(row.id), why)
        await self.bus.r.lpush(SKIPS, S.dumps({"main_id": str(row.id), "symbol": sym, "reason": why[:200],
                                               "ts": datetime.now(UTC).isoformat()}))
        await self.bus.r.ltrim(SKIPS, 0, 299)

    # ---- inputs ----------------------------------------------------------------------

    async def instrument(self, symbol: str) -> dict[str, Decimal] | None:
        if symbol not in self.instr:
            assert self.client
            i = await self.client.instrument(symbol)
            if i is None:
                return None
            self.instr[symbol] = {"lot": Decimal(i["lotSizeFilter"]["qtyStep"]),
                                  "min": Decimal(i["lotSizeFilter"]["minOrderQty"]),
                                  "tick": Decimal(i.get("priceFilter", {}).get("tickSize") or "0")}
        return self.instr[symbol]

    async def is_lowcap(self, symbol: str, now: float) -> bool:
        assert self.client and self.rules
        cached = self.turnover.get(symbol)
        if cached is None or now - cached[1] > TURNOVER_TTL_S:
            cached = (await self.client.turnover_24h(symbol), now)
            self.turnover[symbol] = cached
        return cached[0] < self.rules.lowcap_turnover

    async def main_account(self) -> tuple[dict[str, Any] | None, dict[str, PositionRow]]:
        acc = await self.bus.r.get(S.DEFAULT_ACCOUNT)
        if not acc:
            return None, {}
        state = await self.bus.get_json(S.portfolio_key(acc.decode()))
        async with self.Session() as s:
            rows = (await s.scalars(select(PositionRow).where(
                PositionRow.account_id == uuid.UUID(acc.decode()), PositionRow.closed_at.is_(None)))).all()
        return state, {f"{r.venue}:{r.symbol}": r for r in rows}

    async def since(self) -> datetime:
        raw = await self.bus.r.get(SINCE)
        if raw is None:
            now = datetime.now(UTC)
            await self.bus.r.set(SINCE, now.isoformat())
            return now
        return datetime.fromisoformat(raw.decode())

    async def day_figures(self, equity: Decimal, now: datetime) -> tuple[Decimal, Decimal, datetime]:
        assert self.rules
        start = day_start(now, self.rules.reset_hour_utc)
        st = await self.bus.get_json(DAY)
        if not st or st.get("day") != start.isoformat():
            st = {"day": start.isoformat(), "start": str(equity), "peak": str(equity)}
        st["peak"] = str(max(_d(st["peak"]), equity))
        await self.bus.set_json(DAY, st)
        return _d(st["start"]), _d(st["peak"]), start

    async def halt(self) -> dict[str, Any] | None:
        h = await self.bus.get_json(HALT)
        if h and h.get("until") and datetime.fromisoformat(h["until"]) <= datetime.now(UTC):
            await self.bus.r.delete(HALT)
            return None
        return h or None

    # ---- one pass ----------------------------------------------------------------------

    async def sync(self) -> None:
        assert self.client and self.rules
        loop_t = asyncio.get_running_loop().time()
        await self.load_config(loop_t)
        r = self.rules
        now = datetime.now(UTC)
        wallet = await self.client.wallet()
        equity = wallet["equity"]
        await self.bus.r.hset(EOD, now.date().isoformat(), str(equity))
        d_start, d_peak, d0 = await self.day_figures(equity, now)
        fl = floors(r, d_start, d_peak)
        prop = {p["symbol"]: p for p in await self.client.positions()}
        await self.settle(prop, now)
        await self.fill_results(loop_t, now)
        await self.auto_breakeven(prop)
        await self.scan_days(loop_t, now)

        open_risk = gross = lowcap_val = Decimal(0)
        for sym, p in prop.items():
            val, mark = _d(p.get("positionValue")), _d(p.get("markPrice"))
            open_risk += position_risk(p["side"] == "Buy", _d(p["size"]), mark, _d(p.get("stopLoss")) or None)
            gross += val
            if await self.is_lowcap(sym, loop_t):
                lowcap_val += val
        acc = check_account(r, equity, fl, open_risk)
        managed = {m.decode() for m in await self.bus.r.smembers(MANAGED)}
        manual = await self.manual()
        for sym in set(manual) - set(prop):  # position gone (closed by hand, its stop or take): back to normal
            await self.bus.r.hdel(MANUAL, sym)
            manual.pop(sym)
        await self.detach_manual_exits(prop, managed, manual, now)

        halt = await self.halt()
        if acc.state == "flatten":
            for_good = equity <= fl.max + r.flatten * r.initial
            until = None if for_good else (d0 + timedelta(days=1)).isoformat()
            halt = {"until": until, "reason": acc.reason, "at": now.isoformat()}
            await self.bus.set_json(HALT, halt)
            for sym in sorted((managed | set(manual)) & set(prop)):
                p = prop[sym]
                await self.execute(Action("close", sym, "Sell" if p["side"] == "Buy" else "Buy", _d(p["size"]), True),
                                   detail="защита просадки")
            if not self.cfg.hyro_dry_run:
                prop = {p["symbol"]: p for p in await self.client.positions()}

        if await self.stop_all(prop, managed | set(manual), now):
            prop = {p["symbol"]: p for p in await self.client.positions()}

        state, rows = await self.main_account()
        if state is None:
            await self.status(ok=False, error="основной счёт ещё не опубликован")
            return
        since = await self.since()
        eligible = {k for k, row in rows.items() if row.opened_at >= since}
        main_net = paper_net_by_symbol(state.get("positions", {}), eligible)
        last_main = {k.decode(): Decimal(v.decode()) for k, v in (await self.bus.r.hgetall(LAST_MAIN)).items()}
        main_eq = _d(state.get("equity"))
        prog = await self.progress(equity)
        guard_mult = Decimal(prog["risk_mult"]) if prog else Decimal(1)
        ratio = (r.initial / main_eq * self.cfg.hyro_size_mult * guard_mult) if main_eq > 0 else Decimal(0)
        kill = (await get_kill_switch(self.bus))["on"]
        paused = await self.bus.r.get(PAUSED) == b"1"
        blocked = "включён «Стоп всё»" if kill else "новые сделки на пропе были выключены вами" if paused \
            else halt["reason"] if halt else acc.reason if acc.state != "ok" \
            else prog["risk_reason"] if prog and guard_mult <= 0 else ""
        allow_open = not blocked

        for sym in sorted((set(main_net) & set(self.cfg.symbols)) | managed):
            if self.backoff.get(sym, 0) > loop_t or sym in manual:  # manual: lives on its own
                continue
            p = prop.get(sym)
            size = _d(p["size"]) * (1 if p and p["side"] == "Buy" else -1) if p else Decimal(0)
            net = main_net.get(sym, Decimal(0))
            inst = await self.instrument(sym)
            if inst is None:
                continue
            row = self._main_row(sym, net, rows)
            fresh = row is not None and (now - row.opened_at).total_seconds() <= self.cfg.hyro_entry_window_s
            sym_ratio = await self.symbol_ratio(sym, net, size, row, equity, ratio, guard_mult)
            may_open = allow_open and (fresh or size != 0)
            if blocked and fresh and size == 0 and net != 0 and sym not in managed:
                await self.skip(sym, row, blocked)
            if may_open and size == 0 and net != 0 and (pause := await pause_reason(self.bus, HYRO, sym)):
                may_open = False
                if sym not in managed:
                    await self.skip(sym, row, pause)
                if sym not in managed and self.skipped.get(sym) != str(net):
                    self.skipped[sym] = str(net)
                    await self.record("skip", sym, "Buy" if net > 0 else "Sell", Decimal(0), True, pause)
            actions = plan(sym, net, last_main.get(sym), size, sym in managed, sym_ratio, inst["lot"], inst["min"],
                           may_open)
            if may_open and fresh and net != 0 and sym not in managed and not actions:
                await self.skip(sym, row, "по этой монете на пропе уже есть позиция, открытая не роем" if size != 0
                                else "объём меньше минимального на Bybit")
            try:
                opened = False
                for a in actions:
                    if a.kind in ("open", "add"):
                        a = await self.guard(a, row, acc, gross, lowcap_val, loop_t, inst, net)
                        if a is None:
                            continue
                        gross += a.qty * (row.avg_entry if row else Decimal(0))
                        opened = opened or a.kind == "open"
                    await self.execute(a, stop=row.stop_loss if row else None,
                                       take=row.take_profit if row else None, row=row)
                if net == 0:
                    self.skipped.pop(sym, None)
                    await self.bus.r.srem(MANAGED, sym)
                    await self.bus.r.hdel(LAST_MAIN, sym)
                    await self.bus.r.hdel(PROTECT, sym)
                    await self.bus.r.hdel(RATIO, sym)
                    await self.bus.r.hdel(MANUAL, sym)
                    await self.bus.r.hdel(AUTO_BE, sym)
                elif sym in managed or opened:
                    await self.bus.r.hset(LAST_MAIN, sym, str(net))
                    if opened:
                        await self.bus.r.hset(RATIO, sym, str(sym_ratio))
                    if size != 0 or opened:
                        await self.protect(sym, row)
            except Exception as e:  # keep following the other coins
                self.backoff[sym] = loop_t + ERROR_BACKOFF_S
                self.last_error = f"{sym}: {e}"
                log.error("hyro_sync_failed", symbol=sym, error=str(e))

        positions = await self.position_view(prop)
        actions = [S.loads(x) for x in await self.bus.r.lrange(ACTIONS, 0, 19)]
        await self.status(
            ok=True, error=self.last_error, since=since.isoformat(), kill_switch=kill, halt=halt, paused=paused,
            equity=str(equity), available=str(wallet["available"]), unrealized_pnl=str(wallet["upnl"]),
            ratio=str(round(ratio, 6)), guard=acc.state, guard_reason=acc.reason,
            rules={"initial": str(r.initial), "daily_pct": str(r.daily_pct), "max_pct": str(r.max_pct),
                   "daily_mode": r.daily_mode, "reset_hour_utc": r.reset_hour_utc, "safety": str(r.safety),
                   "flatten": str(r.flatten), "risk_cap": str(r.risk_cap), "max_notional": str(r.max_notional)},
            day={"start": str(d_start), "peak": str(d_peak), "reset_at": (d0 + timedelta(days=1)).isoformat()},
            floors={"daily": str(fl.daily), "max": str(fl.max), "nearest": str(fl.nearest)},
            open_risk=str(open_risk), room=str(acc.room), gross_notional=str(gross),
            positions=positions, actions=actions, challenge=self.challenge.as_dict() if self.challenge else None,
            progress=prog)

    async def stop_all(self, prop: dict[str, dict], ours: set[str], now: datetime) -> bool:
        """«Стоп всё» closes every trade of ours that was open when it was pressed, also those changed by hand or
        detached from the main account (their coins stay out of all other following). Tried again until they are gone.
        -> something was sent."""
        raw = await self.bus.r.get(S.STOP_ALL)
        if raw is None or raw == await self.bus.r.get(STOP_SEEN):
            return False
        at = datetime.fromisoformat(raw.decode())
        opened = {k.decode(): S.loads(v)["opened_at"] for k, v in (await self.bus.r.hgetall(OPEN_TRADES)).items()}
        todo = [] if (now - at).total_seconds() > STOP_WINDOW_S else [
            s for s in sorted(ours & set(prop)) if s not in opened or datetime.fromisoformat(opened[s]) < at]
        for sym in todo:
            p = prop[sym]
            try:
                await self.execute(Action("close", sym, "Sell" if p["side"] == "Buy" else "Buy", _d(p["size"]), True),
                                   detail="«Стоп всё»")
            except Exception as e:  # close the other coins; this one on the next pass
                self.last_error = f"{sym}: {e}"
                log.error("hyro_stop_all_failed", symbol=sym, error=str(e))
        if not todo or self.cfg.hyro_dry_run:
            await self.bus.r.set(STOP_SEEN, raw)
        return bool(todo)

    async def position_view(self, prop: dict[str, dict]) -> list[dict[str, Any]]:
        managed = {m.decode() for m in await self.bus.r.smembers(MANAGED)}
        manual = await self.manual()
        auto = {k.decode(): S.loads(v) for k, v in (await self.bus.r.hgetall(AUTO_BE)).items()}
        return [{"symbol": p["symbol"], "side": p["side"], "size": p["size"], "avg_price": p.get("avgPrice"),
                 "mark": p.get("markPrice"), "unrealized_pnl": p.get("unrealisedPnl"),
                 "stop_loss": p.get("stopLoss") or None, "take_profit": p.get("takeProfit") or None,
                 "managed": p["symbol"] in managed, "manual": p["symbol"] in manual,
                 "auto_breakeven": ({"trigger": auto[p["symbol"]]["trigger"], "stop": auto[p["symbol"]]["stop"]}
                                    if p["symbol"] in auto else None)} for p in prop.values()]

    async def manual(self) -> dict[str, dict[str, Any]]:
        return {k.decode(): S.loads(v) for k, v in (await self.bus.r.hgetall(MANUAL)).items()}

    async def auto_breakeven(self, prop: dict[str, dict]) -> None:
        """Rules set in the terminal: once the mark reaches the trigger, the stop goes to breakeven (once)."""
        assert self.client
        for k, v in (await self.bus.r.hgetall(AUTO_BE)).items():
            sym, rule = k.decode(), S.loads(v)
            p = prop.get(sym)
            if p is None or p["side"] != rule["side"]:
                await self.bus.r.hdel(AUTO_BE, sym)
                continue
            long, mark = p["side"] == "Buy", _d(p.get("markPrice"))
            trigger, stop = Decimal(rule["trigger"]), Decimal(rule["stop"])
            if mark <= 0 or (long and mark < trigger) or (not long and mark > trigger):
                continue
            sl = _d(p.get("stopLoss")) or None
            tighter = sl is None or (stop > sl if long else stop < sl)
            valid = stop < mark if long else stop > mark
            if tighter and valid and not self.cfg.hyro_dry_run:
                tp = _d(p.get("takeProfit")) or None
                try:
                    await self.client.trading_stop(sym, stop, tp)
                except BybitDemoError as e:
                    await self.record("auto_be", sym, p["side"], _d(p["size"]), False, str(e))
                    continue
                await self.set_manual(sym, stop_loss=stop)
                p["stopLoss"] = str(stop)
                await self.record("auto_be", sym, p["side"], _d(p["size"]), True, f"стоп в безубыток {stop}")
            await self.bus.r.hdel(AUTO_BE, sym)

    async def detach_manual_exits(self, prop: dict[str, dict], managed: set[str], manual: dict[str, Any],
                                  now: datetime) -> None:
        """The person closed or cut a main-account position by hand: the prop copy stays open on its own.

        It keeps its stop and take, only the drawdown guard can close it, and normal following resumes once it is
        gone. Strategy exits, stops and takes of the main account are not marked and are still copied."""
        for field, raw in (await self.bus.r.hgetall(S.MANUAL_EXITS)).items():
            venue, _, sym = (field.decode() if isinstance(field, bytes) else field).partition(":")
            if venue != "bybit" or sym not in managed or sym not in prop or sym in manual:
                continue
            mark = S.loads(raw)
            at = str(mark.get("at") or "")
            seen = await self.bus.r.hget(MANUAL_EXIT_SEEN, sym)
            try:
                age = (now - datetime.fromisoformat(at)).total_seconds()
            except ValueError:
                continue
            if age > MANUAL_EXIT_WINDOW_S or (seen is not None and seen.decode() >= at):
                continue
            p = prop[sym]
            sl, tp = _d(p.get("stopLoss")) or None, _d(p.get("takeProfit")) or None
            await self.set_manual(sym, stop_loss=sl, take_profit=tp)
            manual[sym] = {"stop_loss": str(sl) if sl else None, "take_profit": str(tp) if tp else None}
            await self.bus.r.hset(MANUAL_EXIT_SEEN, sym, at)
            part = f"{float(mark['fraction']) * 100:.0f}%" if mark.get("fraction") else "полностью"
            await self.record("detach", sym, p["side"], _d(p["size"]), True,
                              f"на основном счёте закрыто вручную ({part}): на пропе позиция остаётся со своими "
                              f"стопом {sl or '—'} и тейком {tp or '—'}")

    async def set_manual(self, sym: str, **levels: Decimal | None) -> None:
        raw = await self.bus.r.hget(MANUAL, sym)
        m = S.loads(raw) if raw else {"stop_loss": None, "take_profit": None}
        m.update({k: str(v) for k, v in levels.items() if v is not None})
        await self.bus.r.hset(MANUAL, sym, S.dumps(m))

    # ---- manual commands from the terminal ---------------------------------------------

    async def commands(self) -> None:
        while True:
            try:
                got = await self.bus.r.blpop([COMMANDS], timeout=3)  # under the client's ~5 s socket timeout
                if got is None:
                    continue
                cmd = S.loads(got[1])
                if datetime.now(UTC).timestamp() - float(cmd.get("ts") or 0) > COMMAND_STALE_S:
                    log.warning("hyro_command_stale", **{k: str(v) for k, v in cmd.items()})
                    continue
                async with self.lock:
                    try:
                        res = await self.command(cmd)
                    except BybitDemoError as e:
                        res = {"ok": False, "error": f"Bybit: {e.msg}"}
                    except Exception as e:
                        log.error("hyro_command_failed", error=str(e))
                        res = {"ok": False, "error": str(e)[:200]}
                key = f"hyro:cmd:{cmd['id']}"
                await self.bus.r.rpush(key, S.dumps(res))
                await self.bus.r.expire(key, 60)
            except Exception as e:  # Redis hiccup: keep listening
                log.error("hyro_commands_loop", error=str(e))
                await asyncio.sleep(2)

    async def command(self, cmd: dict[str, Any]) -> dict[str, Any]:
        assert self.client
        if self.cfg.hyro_dry_run:
            return {"ok": False, "error": "проп-счёт в режиме проверки: ордера не отправляются"}
        sym, op = str(cmd["symbol"]), cmd["op"]
        prop = {p["symbol"]: p for p in await self.client.positions()}
        if op == "open":
            return await self.open_manual(cmd, prop)
        p = prop.get(sym)
        if p is None:
            return {"ok": False, "error": "на проп-счёте нет такой позиции"}
        long, size, mark = p["side"] == "Buy", _d(p["size"]), _d(p.get("markPrice"))
        if op == "protect":
            sl = Decimal(cmd["stop_loss"]) if cmd.get("stop_loss") else None
            tp = Decimal(cmd["take_profit"]) if cmd.get("take_profit") else None
            if sl is not None and mark > 0 and (sl >= mark if long else sl <= mark):
                return {"ok": False, "error": "стоп должен быть на убыточной стороне от текущей цены"}
            if tp is not None and mark > 0 and (tp <= mark if long else tp >= mark):
                return {"ok": False, "error": "тейк должен быть на прибыльной стороне от текущей цены"}
            new_sl = sl if sl is not None else (_d(p.get("stopLoss")) or None)
            new_tp = tp if tp is not None else (_d(p.get("takeProfit")) or None)
            await self.client.trading_stop(sym, new_sl, new_tp)
            await self.set_manual(sym, stop_loss=sl, take_profit=tp)
            await self.bus.r.hset(PROTECT, sym, f"{new_sl or ''}|{new_tp or ''}")
            await self.record("manual", sym, p["side"], size, True,
                              f"вручную: стоп {new_sl or '—'}, тейк {new_tp or '—'}")
            p["stopLoss"], p["takeProfit"] = str(new_sl or ""), str(new_tp or "")
        elif op == "close":
            fraction = Decimal(str(cmd.get("fraction") or "1"))
            inst = await self.instrument(sym)
            if inst is None:
                return {"ok": False, "error": "монета неизвестна"}
            part = size if fraction >= 1 else round_lot(size * fraction, inst["lot"])
            if fraction < 1 and (part <= 0 or part < inst["min"] or size - part < inst["min"]):
                return {"ok": False, "error": f"слишком маленькая часть: {part} (минимум {inst['min']}, остаток тоже)"}
            side = "Sell" if long else "Buy"
            oid = await self.client.market(sym, side, part, True, f"ats-hyro-manual-{uuid.uuid4().hex[:16]}")
            pct = "" if fraction >= 1 else f" {int(fraction * 100)}%"
            await self.record("close" if fraction >= 1 else "reduce", sym, side, part, True,
                              f"ордер {oid} вручную{pct}")
            if fraction < 1:
                await self.set_manual(sym)
            else:
                raw = await self.bus.r.hget(OPEN_TRADES, sym)
                managed = {m.decode() for m in await self.bus.r.smembers(MANAGED)}
                # the swarm's trade, not one opened by hand (no journal entry: a restart right after the open)
                if S.loads(raw).get("strategy") != "manual" if raw else sym in managed:
                    await start_pause(self.bus, HYRO, sym)
        else:
            return {"ok": False, "error": f"неизвестная команда {op}"}
        await self.refresh_positions()
        return {"ok": True, "status": "filled"}

    async def open_manual(self, cmd: dict[str, Any], prop: dict[str, dict]) -> dict[str, Any]:
        """A trade opened by hand on the prop account only: market, with its stop, through the drawdown guard.

        It is "manual" from the start, so the main account never resizes, moves or closes it."""
        assert self.client and self.rules
        r, sym = self.rules, str(cmd["symbol"])
        side = "Buy" if cmd.get("side") == "buy" else "Sell"
        qty, stop = Decimal(str(cmd["qty"])), Decimal(str(cmd["stop_loss"]))
        take = Decimal(str(cmd["take_profit"])) if cmd.get("take_profit") else None
        if sym not in self.cfg.symbols:
            return {"ok": False, "error": "этой монеты нет в списке торговли"}
        if sym in prop:
            return {"ok": False, "error": "по этой монете на пропе уже есть позиция"}
        if (await get_kill_switch(self.bus))["on"]:
            return {"ok": False, "error": "включён «Стоп всё»: новые сделки не открываются"}
        halt = await self.halt()
        if halt:
            return {"ok": False, "error": f"проп остановлен защитой просадки: {halt.get('reason', '')}"}
        mk = await self.bus.get_json(S.mark_key("bybit", sym))
        mark = _d(mk.get("mark_price")) if mk else Decimal(0)
        if mark <= 0:
            return {"ok": False, "error": "нет текущей цены"}
        long = side == "Buy"
        if stop >= mark if long else stop <= mark:
            return {"ok": False, "error": "стоп должен быть на убыточной стороне от текущей цены"}
        if take is not None and (take <= mark if long else take >= mark):
            return {"ok": False, "error": "тейк должен быть на прибыльной стороне от текущей цены"}
        inst = await self.instrument(sym)
        if inst is None:
            return {"ok": False, "error": "монета неизвестна"}
        loop_t = asyncio.get_running_loop().time()
        wallet = await self.client.wallet()
        equity = wallet["equity"]
        d_start, d_peak, _ = await self.day_figures(equity, datetime.now(UTC))
        fl = floors(r, d_start, d_peak)
        open_risk = gross = lowcap_val = Decimal(0)
        for s2, q in prop.items():
            val = _d(q.get("positionValue"))
            open_risk += position_risk(q["side"] == "Buy", _d(q["size"]), _d(q.get("markPrice")),
                                       _d(q.get("stopLoss")) or None)
            gross += val
            if await self.is_lowcap(s2, loop_t):
                lowcap_val += val
        acc = check_account(r, equity, fl, open_risk)
        dec = size_entry(r, acc, qty, mark, stop, gross, await self.is_lowcap(sym, loop_t), lowcap_val,
                         inst["lot"], inst["min"])
        if dec.qty <= 0:
            return {"ok": False, "error": dec.reason or "объём меньше минимального"}
        if sym not in self.leverage_set:
            await self.client.set_leverage(sym, self.cfg.hyro_leverage)
            self.leverage_set.add(sym)
        oid = await self.client.market(sym, side, dec.qty, False, f"ats-hyro-hand-{uuid.uuid4().hex[:16]}",
                                       stop_loss=stop, take_profit=take)
        await self.record("open", sym, side, dec.qty, True, f"ордер {oid} вручную")
        await self.set_manual(sym, stop_loss=stop, take_profit=take)
        t = {"symbol": sym, "side": "buy" if long else "sell", "qty": str(dec.qty), "entry": str(mark),
             "opened_at": datetime.now(UTC).isoformat(), "position_id": None, "decision_id": None,
             "strategy": "manual"}
        await self.bus.r.hset(OPEN_TRADES, sym, S.dumps(t))
        await self.refresh_positions()
        return {"ok": True, "status": "filled", "filled_qty": str(dec.qty), "avg_price": str(mark),
                "reduced": dec.reason or None}

    async def refresh_positions(self) -> None:
        """Show the result in the terminal right away instead of after the next pass."""
        assert self.client
        st = await self.bus.get_json(STATUS)
        if not st:
            return
        prop = {p["symbol"]: p for p in await self.client.positions()}
        st["positions"] = await self.position_view(prop)
        st["actions"] = [S.loads(x) for x in await self.bus.r.lrange(ACTIONS, 0, 19)]
        await self.bus.set_json(STATUS, st)

    async def symbol_ratio(self, sym: str, net: Decimal, size: Decimal, row: PositionRow | None, equity: Decimal,
                           ratio: Decimal, guard_mult: Decimal) -> Decimal:
        """Prop/main size for one coin: the main account's share, or the prop's own risk from the stop distance.

        With its own risk the share is fixed when the prop position opens (a stop later moved to breakeven
        must not blow the size up), and partial closes on the main account keep that share."""
        risk = self.challenge.risk_pct if self.challenge else None
        if risk is None or net == 0:
            return ratio
        if size == 0 or (size > 0) != (net > 0):
            own = None
            if row:
                async with self.Session() as s:
                    share = await decision_share(s, row.decision_id)  # trial, weak test, similar open trades
                own = risk_ratio(equity, risk * share, row.avg_entry, row.stop_loss, net) if share > 0 else None
            return own * guard_mult if own is not None else ratio
        saved = await self.bus.r.hget(RATIO, sym)
        return Decimal(saved.decode()) if saved else ratio

    async def progress(self, equity: Decimal) -> dict[str, Any] | None:
        if self.challenge is None:
            return None
        days = await self.bus.r.scard(DAYS)
        eod = {k.decode(): Decimal(v.decode()) for k, v in (await self.bus.r.hgetall(EOD)).items()}
        return progress(self.challenge, equity, days, eod)

    @staticmethod
    def _main_row(sym: str, net: Decimal, rows: dict[str, PositionRow]) -> PositionRow | None:
        cand = [x for x in rows.values() if x.symbol == sym and (x.side == "buy") == (net > 0)]
        return max(cand, key=lambda x: x.opened_at) if cand and net != 0 else None

    async def guard(self, a: Action, row: PositionRow | None, acc: AccountCheck, gross: Decimal,
                    lowcap_val: Decimal, loop_t: float, inst: dict[str, Decimal], net: Decimal) -> Action | None:
        assert self.rules
        price = row.avg_entry if row else Decimal(0)
        dec = size_entry(self.rules, acc, a.qty, price, row.stop_loss if row else None, gross,
                         await self.is_lowcap(a.symbol, loop_t), lowcap_val, inst["lot"], inst["min"])
        if dec.qty <= 0:
            if a.kind == "open":
                await self.skip(a.symbol, row, dec.reason)
            if self.skipped.get(a.symbol) != str(net):
                self.skipped[a.symbol] = str(net)
                await self.record("skip", a.symbol, a.side, a.qty, True, dec.reason)
            return None
        if dec.reason:
            log.info("hyro_reduced", symbol=a.symbol, wanted=str(a.qty), qty=str(dec.qty), why=dec.reason)
        return Action(a.kind, a.symbol, a.side, dec.qty, a.reduce_only)

    async def execute(self, a: Action, stop: Decimal | None = None, take: Decimal | None = None,
                      detail: str = "", row: PositionRow | None = None) -> None:
        assert self.client
        if self.cfg.hyro_dry_run:
            key = f"{a.kind}:{a.side}:{a.qty}"
            if self.skipped.get(f"dry:{a.symbol}") != key:
                self.skipped[f"dry:{a.symbol}"] = key
                await self.record(a.kind, a.symbol, a.side, a.qty, True, f"проверка без ордеров {detail}".strip())
                if a.kind == "open":
                    await self.skip(a.symbol, row, "проп был в режиме проверки, без ордеров")
            return
        if not a.reduce_only and a.symbol not in self.leverage_set:
            await self.client.set_leverage(a.symbol, self.cfg.hyro_leverage)
            self.leverage_set.add(a.symbol)
        try:
            oid = await self.client.market(a.symbol, a.side, a.qty, a.reduce_only,
                                           f"ats-hyro-{a.kind}-{uuid.uuid4().hex[:16]}",
                                           stop_loss=None if a.reduce_only else stop,
                                           take_profit=None if a.reduce_only else take)
        except Exception as e:
            await self.record(a.kind, a.symbol, a.side, a.qty, False, str(e))
            if a.kind == "open":
                await self.skip(a.symbol, row, f"биржа не приняла ордер: {e}")
            raise
        await self.record(a.kind, a.symbol, a.side, a.qty, True, f"ордер {oid} {detail}".strip())
        if a.kind == "open":
            await self.bus.r.sadd(MANAGED, a.symbol)
            await self.bus.r.hset(PROTECT, a.symbol, f"{stop or ''}|{take or ''}")
        await self.journal(a, row)

    async def journal(self, a: Action, row: PositionRow | None) -> None:
        """Keep the prop's own trade list: which main position (and decision) each one follows."""
        if a.kind == "open":
            t = {"symbol": a.symbol, "side": "buy" if a.side == "Buy" else "sell", "qty": str(a.qty),
                 "entry": str(row.avg_entry) if row else None, "opened_at": datetime.now(UTC).isoformat(),
                 "position_id": str(row.id) if row else None,
                 "decision_id": str(row.decision_id) if row and getattr(row, "decision_id", None) else None,
                 "strategy": getattr(row, "source", None) if row else None}
            await self.bus.r.hset(OPEN_TRADES, a.symbol, S.dumps(t))
        elif a.kind == "add":
            raw = await self.bus.r.hget(OPEN_TRADES, a.symbol)
            if raw:
                t = S.loads(raw)
                t["qty"] = str(Decimal(t["qty"]) + a.qty)
                await self.bus.r.hset(OPEN_TRADES, a.symbol, S.dumps(t))

    async def scan_days(self, loop_t: float, now: datetime) -> None:
        """Trading days the HyroTrader way, from Bybit's closed-pnl list of the whole sub-account (manual trades too).

        Bybit keeps that list for 7 days without a start time, so the scan runs every few minutes; counted days
        stay in the set until a new phase clears it."""
        if loop_t - self.days_at < DAYS_EVERY_S or self.challenge is None:
            return
        assert self.client
        raw = await self.bus.r.get(DAYS_SINCE)
        since = datetime.fromisoformat(raw.decode()) if raw else await self.since()
        start = max(since, now - timedelta(days=7) + timedelta(minutes=5))
        try:
            recs = await self.client.closed_pnl(None, 100, int(start.timestamp() * 1000))
        except Exception as e:  # next pass tries again
            log.warning("hyro_days_scan_failed", error=str(e))
            return
        self.days_at = loop_t
        days = {d for r in recs if int(r.get("updatedTime") or 0) >= since.timestamp() * 1000
                and (d := trading_day(r, self.challenge.initial))}
        if days:
            await self.bus.r.sadd(DAYS, *sorted(days))

    @staticmethod
    def trade_result(t: dict[str, Any], recs: list[dict[str, Any]]) -> dict[str, str | None]:
        """Result after fees and average exit price from Bybit's closed-pnl records of one trade."""
        size = sum((_d(r.get("closedSize")) for r in recs), Decimal(0))
        if size <= 0:
            return {"pnl": None, "exit_price": None}
        sign = 1 if t["side"] == "buy" else -1
        pnl = sum((sign * (_d(r.get("cumExitValue")) - _d(r.get("cumEntryValue")))
                   - _d(r.get("openFee")) - _d(r.get("closeFee")) for r in recs), Decimal(0))
        return {"pnl": str(pnl),
                "exit_price": str(sum((_d(r.get("cumExitValue")) for r in recs), Decimal(0)) / size)}

    async def fill_results(self, loop_t: float, now: datetime) -> None:
        """Finished trades whose record came later than SETTLE_S: look again until Bybit's 7 days are over."""
        if loop_t - self.results_at < RESULTS_EVERY_S:
            return
        assert self.client
        self.results_at = loop_t
        for i, raw in enumerate(await self.bus.r.lrange(CLOSED, 0, CLOSED_KEEP - 1)):
            t = S.loads(raw)
            closed = datetime.fromisoformat(t["closed_at"])
            if t.get("pnl") is not None or now - closed > timedelta(days=7):
                continue
            since = datetime.fromisoformat(t["opened_at"]).timestamp() * 1000 - 2000
            try:
                recs = [r for r in await self.client.closed_pnl(t["symbol"], 50)
                        if since <= int(r.get("createdTime") or 0) <= closed.timestamp() * 1000]
            except Exception as e:  # next round
                log.warning("hyro_closed_pnl_failed", symbol=t["symbol"], error=str(e))
                continue
            if (res := self.trade_result(t, recs))["pnl"] is not None:
                await self.bus.r.lset(CLOSED, i, S.dumps(t | res))  # only this loop pushes to the list
                log.info("hyro_result_filled", symbol=t["symbol"], pnl=res["pnl"])

    async def settle(self, prop: dict[str, dict], now: datetime) -> None:
        """A journaled trade whose prop position is gone is closed: result after fees from Bybit's records."""
        assert self.client
        for k, v in (await self.bus.r.hgetall(OPEN_TRADES)).items():
            sym = k.decode()
            if sym in prop:
                continue
            t = S.loads(v)
            gone = datetime.fromisoformat(t.get("gone_at") or now.isoformat())
            since = datetime.fromisoformat(t["opened_at"]).timestamp() * 1000 - 2000
            try:
                recs = [r for r in await self.client.closed_pnl(sym, 50) if int(r.get("createdTime") or 0) >= since]
            except Exception as e:  # try again next pass
                log.warning("hyro_closed_pnl_failed", symbol=sym, error=str(e))
                recs = []
            size = sum((_d(r.get("closedSize")) for r in recs), Decimal(0))
            if size < Decimal(t["qty"]) and (now - gone).total_seconds() < SETTLE_S:
                if "gone_at" not in t:
                    t["gone_at"] = now.isoformat()
                    await self.bus.r.hset(OPEN_TRADES, sym, S.dumps(t))
                continue
            t |= self.trade_result(t, recs)
            t.pop("gone_at", None)
            t["closed_at"] = now.isoformat()
            await self.bus.r.lpush(CLOSED, S.dumps(t))
            await self.bus.r.ltrim(CLOSED, 0, CLOSED_KEEP - 1)
            await self.bus.r.hdel(OPEN_TRADES, sym)

    async def protect(self, sym: str, row: PositionRow | None) -> None:
        """Copy the main position's SL/TP (trailing moves, edits on the chart) to the prop position."""
        assert self.client
        if row is None or self.cfg.hyro_dry_run:
            return
        sl, tp = row.stop_loss, row.take_profit
        want = f"{sl or ''}|{tp or ''}"
        have = await self.bus.r.hget(PROTECT, sym)
        if have is not None and have.decode() == want:
            return
        try:
            await self.client.trading_stop(sym, sl, tp)
        except BybitDemoError as e:
            log.warning("hyro_protect_failed", symbol=sym, error=str(e))
            self.last_error = f"{sym} SL/TP: {e.msg}"
        await self.bus.r.hset(PROTECT, sym, want)

    # ---- loop ------------------------------------------------------------------------

    async def idle(self, error: str) -> None:
        while True:
            await self.status(ok=False, error=error)
            await asyncio.sleep(30)

    async def run(self) -> None:
        c = self.cfg
        if not c.hyro_enabled:
            log.info("hyro_disabled")
            await self.idle("выключено (HYRO_ENABLED=false)")
        if c.live_trading_enabled:
            raise SystemExit("LIVE_TRADING_ENABLED must stay false")
        try:
            await self.load_config(asyncio.get_running_loop().time())
            if self.challenge is None:
                raise ValueError(self.last_error or "настройки челленджа не заданы")
            self.client = BybitDemoClient(c.hyro_api_key or "", c.hyro_api_secret or "")
        except ValueError as e:
            await self.idle(str(e))
        if c.bybit_demo_api_key and c.hyro_api_key == c.bybit_demo_api_key:
            await self.idle("ключ HyroTrader совпадает с ключом основного демо-счёта: нужен отдельный субсчёт")
        log.info("hyro_started", program=c.hyro_program, initial=str(c.hyro_initial_balance), dry_run=c.hyro_dry_run)
        self.cmd_task = asyncio.create_task(self.commands())
        while True:
            try:
                async with self.lock:
                    await self.sync()
            except Exception as e:
                log.error("hyro_loop_failed", error=str(e))
                await self.status(ok=False, error=str(e)[:300])
                await asyncio.sleep(10)
            await asyncio.sleep(c.hyro_poll_s)


def main() -> None:
    setup_logging("prop_hyro")
    stall.run(HyroFollower().run())


if __name__ == "__main__":
    main()
