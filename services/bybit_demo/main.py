"""Bybit demo follower: mirrors the paper account onto a Bybit **demo trading** account (virtual money).

* Off unless ``BYBIT_DEMO_ENABLED=true`` and demo API keys are set. Only api-demo.bybit.com is ever called.
* Every few seconds: read the paper portfolio + open paper positions, read the demo positions, and open /
  resize / close demo positions so they follow the paper ones (scaled to the demo balance).
* Stop-loss / take-profit of each paper position are set on the demo position on the exchange side, so the
  demo account is protected even if the swarm is down; trailing-stop moves by the Exit agent are copied.
* Only paper positions opened after the follower was first switched on are copied (BYBIT_DEMO_COPY_EXISTING
  to change that), and only demo positions the follower opened itself are ever closed.
* Status for the terminal is published to Redis key ``bybitdemo:status``.

Run: python -m services.bybit_demo.main
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import select
from swarm_core.adapters.bybit.demo import BybitDemoClient, BybitDemoError
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import get_settings
from swarm_core.db.models import PositionRow
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.demo.follower import Action, paper_net_by_symbol, plan
from swarm_core.log import setup_logging
from swarm_core.risk.state import get_kill_switch

log = structlog.get_logger("bybit_demo")

STATUS = "bybitdemo:status"
SINCE = "bybitdemo:since"
MANAGED = "bybitdemo:managed"  # set of symbols
LAST_PAPER = "bybitdemo:last_paper"  # hash symbol -> paper net qty at last sync
PROTECT = "bybitdemo:protect"  # hash symbol -> "sl|tp" last applied
ACTIONS = "bybitdemo:actions"  # list, newest first
ERROR_BACKOFF_S = 60


def _d(v: Any) -> Decimal:
    return Decimal(str(v)) if v not in (None, "") else Decimal(0)


class DemoFollower:
    def __init__(self) -> None:
        self.cfg = get_settings()
        self.bus = Bus(self.cfg.redis_url)
        self.Session = make_sessionmaker(make_engine(self.cfg.database_url))
        self.client: BybitDemoClient | None = None
        self.instr: dict[str, dict[str, Decimal]] = {}
        self.leverage_set: set[str] = set()
        self.backoff: dict[str, float] = {}
        self.wallet: dict[str, Decimal] = {}
        self.wallet_at = 0.0
        self.last_error: str | None = None

    async def status(self, **kw: Any) -> None:
        base = {"enabled": self.cfg.bybit_demo_enabled, "host": "api-demo.bybit.com",
                "updated": datetime.now(UTC).isoformat(), "size_mult": str(self.cfg.bybit_demo_size_mult),
                "leverage": self.cfg.bybit_demo_leverage}
        await self.bus.set_json(STATUS, base | kw)

    async def record(self, a: Action, ok: bool, detail: str) -> None:
        entry = {"ts": datetime.now(UTC).isoformat(), "kind": a.kind, "symbol": a.symbol, "side": a.side,
                 "qty": str(a.qty), "ok": ok, "detail": detail[:200]}
        await self.bus.r.lpush(ACTIONS, S.dumps(entry))
        await self.bus.r.ltrim(ACTIONS, 0, 99)
        (log.info if ok else log.warning)("demo_action", **entry)

    # ---- inputs ----------------------------------------------------------------------

    async def instrument(self, symbol: str) -> dict[str, Decimal] | None:
        if symbol not in self.instr:
            assert self.client
            i = await self.client.instrument(symbol)
            if i is None:
                return None
            self.instr[symbol] = {"lot": Decimal(i["lotSizeFilter"]["qtyStep"]),
                                  "min": Decimal(i["lotSizeFilter"]["minOrderQty"])}
        return self.instr[symbol]

    async def paper(self) -> tuple[dict[str, Any] | None, dict[str, PositionRow]]:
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

    # ---- one reconciliation pass -------------------------------------------------------

    async def sync(self) -> None:
        assert self.client
        loop_t = asyncio.get_running_loop().time()
        if loop_t - self.wallet_at > 15 or not self.wallet:
            self.wallet, self.wallet_at = await self.client.wallet(), loop_t
        state, rows = await self.paper()
        if state is None:
            await self.status(ok=False, error="paper account not published yet")
            return
        since = await self.since()
        eligible = {k for k, r in rows.items() if self.cfg.bybit_demo_copy_existing or r.opened_at >= since}
        paper_net = paper_net_by_symbol(state.get("positions", {}), eligible)
        demo = {p["symbol"]: p for p in await self.client.positions()}
        managed = {m.decode() for m in await self.bus.r.smembers(MANAGED)}
        last_paper = {k.decode(): Decimal(v.decode()) for k, v in (await self.bus.r.hgetall(LAST_PAPER)).items()}
        paper_eq = _d(state.get("equity"))
        ratio = (self.wallet["equity"] / paper_eq * self.cfg.bybit_demo_size_mult) if paper_eq > 0 else Decimal(0)
        allow_open = not (await get_kill_switch(self.bus))["on"]
        allowed = set(self.cfg.symbols)

        acted = False
        for sym in sorted((set(paper_net) & allowed) | managed):
            if self.backoff.get(sym, 0) > loop_t:
                continue
            d = demo.get(sym)
            size = _d(d["size"]) * (1 if d and d["side"] == "Buy" else -1) if d else Decimal(0)
            net = paper_net.get(sym, Decimal(0))
            inst = await self.instrument(sym)
            if inst is None:
                continue
            actions = plan(sym, net, last_paper.get(sym), size, sym in managed, ratio, inst["lot"], inst["min"],
                           allow_open)
            try:
                for a in actions:
                    acted = True
                    await self.execute(a)
                if net == 0:
                    await self.bus.r.srem(MANAGED, sym)
                    await self.bus.r.hdel(LAST_PAPER, sym)
                    await self.bus.r.hdel(PROTECT, sym)
                elif sym in managed or any(a.kind == "open" for a in actions):
                    await self.bus.r.hset(LAST_PAPER, sym, str(net))
                    if any(a.kind == "open" for a in actions):
                        await self.bus.r.hdel(PROTECT, sym)
                    if size != 0 or actions:
                        await self.protect(sym, net, rows)
            except Exception as e:  # keep following the other coins
                self.backoff[sym] = loop_t + ERROR_BACKOFF_S
                self.last_error = f"{sym}: {e}"
                log.error("demo_sync_failed", symbol=sym, error=str(e))

        if acted:
            demo = {p["symbol"]: p for p in await self.client.positions()}
        managed = {m.decode() for m in await self.bus.r.smembers(MANAGED)}
        positions = [{"symbol": p["symbol"], "side": p["side"], "size": p["size"], "avg_price": p.get("avgPrice"),
                      "mark": p.get("markPrice"), "unrealized_pnl": p.get("unrealisedPnl"),
                      "stop_loss": p.get("stopLoss") or None, "take_profit": p.get("takeProfit") or None,
                      "managed": p["symbol"] in managed} for p in demo.values()]
        actions = [S.loads(x) for x in await self.bus.r.lrange(ACTIONS, 0, 19)]
        await self.status(ok=True, error=self.last_error, since=since.isoformat(),
                          equity=str(self.wallet["equity"]), available=str(self.wallet["available"]),
                          unrealized_pnl=str(self.wallet["upnl"]), ratio=str(round(ratio, 4)),
                          kill_switch=not allow_open, positions=positions, actions=actions)

    async def execute(self, a: Action) -> None:
        assert self.client
        if not a.reduce_only and a.symbol not in self.leverage_set:
            await self.client.set_leverage(a.symbol, self.cfg.bybit_demo_leverage)
            self.leverage_set.add(a.symbol)
        try:
            oid = await self.client.market(a.symbol, a.side, a.qty, a.reduce_only,
                                           f"ats-demo-{a.kind}-{uuid.uuid4().hex[:16]}")
        except Exception as e:
            await self.record(a, False, str(e))
            raise
        await self.record(a, True, f"order {oid}")
        if a.kind == "open":
            await self.bus.r.sadd(MANAGED, a.symbol)

    async def protect(self, sym: str, net: Decimal, rows: dict[str, PositionRow]) -> None:
        """Copy SL/TP of the paper position (same direction) to the demo position, when they changed."""
        assert self.client
        cand = [r for r in rows.values() if r.symbol == sym and (r.side == "buy") == (net > 0)]
        if not cand:
            return
        r = max(cand, key=lambda x: x.opened_at)
        want = f"{r.stop_loss or ''}|{r.take_profit or ''}"
        have = await self.bus.r.hget(PROTECT, sym)
        if have is not None and have.decode() == want:
            return
        try:
            await self.client.trading_stop(sym, r.stop_loss, r.take_profit)
            log.info("demo_protect", symbol=sym, stop_loss=str(r.stop_loss), take_profit=str(r.take_profit))
        except BybitDemoError as e:
            # e.g. 34040 "not modified", or the stop is already beyond the Bybit price; don't retry every pass
            log.warning("demo_protect_failed", symbol=sym, error=str(e))
            self.last_error = f"{sym} SL/TP: {e.msg}"
        await self.bus.r.hset(PROTECT, sym, want)

    # ---- loop ------------------------------------------------------------------------

    async def run(self) -> None:
        if self.cfg.execution_mode != "paper":
            log.info("follower_off_direct_execution")
            while True:  # the execution service itself trades the demo account; copying would double every trade
                await self.bus.set_json(STATUS, {"enabled": False, "ok": True, "direct": True,
                                                 "error": None, "updated": datetime.now(UTC).isoformat()})
                await asyncio.sleep(30)
        if not self.cfg.bybit_demo_enabled:
            log.info("bybit_demo_disabled")
            while True:
                await self.status(ok=False, error="disabled (BYBIT_DEMO_ENABLED=false)")
                await asyncio.sleep(30)
        if self.cfg.live_trading_enabled:
            raise SystemExit("LIVE_TRADING_ENABLED must stay false")
        try:
            self.client = BybitDemoClient(self.cfg.bybit_demo_api_key or "", self.cfg.bybit_demo_api_secret or "")
        except ValueError as e:
            while True:
                await self.status(ok=False, error=str(e))
                await asyncio.sleep(30)
        log.info("bybit_demo_started", size_mult=str(self.cfg.bybit_demo_size_mult))
        while True:
            try:
                await self.sync()
            except Exception as e:
                self.last_error = str(e)
                log.error("demo_loop_failed", error=str(e))
                await self.status(ok=False, error=str(e)[:300])
                await asyncio.sleep(10)
            await asyncio.sleep(self.cfg.bybit_demo_poll_s)


def main() -> None:
    setup_logging("bybit_demo")
    asyncio.run(DemoFollower().run())


if __name__ == "__main__":
    main()
