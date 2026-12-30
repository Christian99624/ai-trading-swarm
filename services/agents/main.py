"""Agents service: the AI Orchestrator.

On every closed candle of ``AGENT_TIMEFRAME`` for each configured symbol it builds a context from
real market data (Postgres + Redis), runs the agent pipeline, applies the Decision Engine consensus
and records the full trace (decision, one step per agent, agent messages). A positive decision becomes
a trade proposal that is either sent to the Risk Engine at once (approval "auto") or waits for the
user (approval "manual", Semi-Auto). Orders always go through the independent Risk Engine.

The Exit Agent manages positions the agents opened: breakeven, trailing stop, regime and time exits.

Run: python -m services.agents.main
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any

import httpx
import structlog
from sqlalchemy import desc, func, select, update
from sqlalchemy.dialects.postgresql import insert
from swarm_core import stall
from swarm_core.adapters.base import MarketDataAdapter
from swarm_core.adapters.binance.client import BinanceFutures
from swarm_core.adapters.bybit.client import BybitLinear
from swarm_core.agents.base import AgentContext, AgentOpinion, NewsItem, Stance
from swarm_core.agents.engine import consensus, run_pipeline
from swarm_core.agents.entry import WIDE_SETUPS
from swarm_core.agents.exit import near_target
from swarm_core.agents.llm import LLMClient
from swarm_core.agents.portfolio import SAME_SIDE_GAP_S
from swarm_core.agents.positioning import OI_CHANGE_ROWS, PERIOD, POS_WINDOW, latest, positioning_z, to_period
from swarm_core.agents.registry import ORCHESTRATOR, build_agents
from swarm_core.bus import streams as S
from swarm_core.bus.streams import Bus
from swarm_core.config.settings import Settings, get_settings
from swarm_core.db.models import (
    Account,
    AgentMessageRow,
    AgentRow,
    AuditLogRow,
    CandleRow,
    DecisionRow,
    DecisionStepRow,
    DerivativesMetricRow,
    FlowBarRow,
    LiquidationRow,
    OrderRow,
    PositioningRow,
    PositionRow,
    RiskLimitsRow,
    StrategyRow,
    TradeProposalRow,
)
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.domain.models import Instrument, OrderBook, OrderRequest, OrderType, Side
from swarm_core.indicators.ta import Bar
from swarm_core.lab import builder as lab_builder
from swarm_core.lab import live as lab_live
from swarm_core.lab import live_set
from swarm_core.lab import quality as lab_quality
from swarm_core.lab import search as lab_search
from swarm_core.lab.strategies import REGISTRY as LAB_REGISTRY
from swarm_core.log import setup_logging
from swarm_core.ml import live_filter as ml_filter
from swarm_core.news.feeds import FeedPoller
from swarm_core.risk.manual_pause import MAIN, pause_reason
from swarm_core.risk.share import decision_share, open_risk
from swarm_core.risk.state import get_kill_switch

log = structlog.get_logger("agents")
GROUP = "agents"
CONTEXT_BARS = 300
POSITIONING_KEEP_S = 60
LAB_RETRY_S = 60
LIMIT_MAX_DISTANCE = 0.009  # lab limit orders farther from the price are not sent (risk engine: 1% of mid)
RECONCILE_EVERY = 40  # housekeeping rounds of 15 s: every 10 minutes
RECONCILE_LOOKBACK = timedelta(days=14)
STUCK_SUBMITTED = timedelta(hours=24)  # a submitted order with no order row and no position after this
ML_FILTER_LOG = "ml:filter:log"  # newest first, last 5000 scored signals
LAB_5M_DAYS = 20  # 5m history for lab strategies below 1h: 5760 bars; sa_msb_ob_cf needs 14 days of ADR
BTC = "BTCUSDT"  # the market leader for the Portfolio Agent
EARLY_RETRY = timedelta(minutes=2)  # an early take that did not shrink the position by then is sent again
STOPS_WINDOW_H = 6  # recent losing stops the Strategy Agent looks at
STRATEGIES = {
    "trend_pullback": "Откат по тренду к EMA21",
    "range_reversion": "Отбой от границы диапазона",
    "breakout": "Пробой уровня с объёмом",
    "liquidation_fade": "Отскок после каскада ликвидаций",
    "funding_reversal": "Разворот при экстремальном фандинге",
    "session_breakout": "Пробой диапазона открытия сессии",
    "vwap_reversion": "Возврат к дневному VWAP",
}
NO_LLM = {"scalper", "risk_manager"}  # by design: these never call the LLM
LAB_ADAPTERS: dict[str, type[MarketDataAdapter]] = {"binance": BinanceFutures, "bybit": BybitLinear}


def pending_ttl(valid_until: str | None, now: datetime | None = None) -> int:
    """Seconds to remember a sent order: an hour, or until an hour after a resting limit order's end (a 4h
    strategy's limit rests up to 8 hours; a fill after the key expired would go unmanaged)."""
    if valid_until is None:
        return 3600
    left = (datetime.fromisoformat(valid_until) - (now or datetime.now(UTC))).total_seconds()
    return max(3600, int(left) + 3600)


def entry_qty(order: OrderRow | None, pos: PositionRow) -> Decimal:
    """Size the trade was opened with. After a partial close the position row holds only what was left of it, and R
    counted from that comes out too high."""
    return max((order.filled_qty if order is not None else None) or Decimal(0), pos.qty)


def early_part(cfg: Settings, strategy: str | None) -> Decimal:
    """Share of a new trade of this strategy to close early; 1 = the whole trade."""
    return cfg.early_take_part if cfg.early_take_scope == "all" or strategy in WIDE_SETUPS else Decimal(0)


def early_done(m: dict[str, Any], qty: Decimal, now: datetime) -> bool:
    """The early take was sent: the position is smaller than at that moment, or the order is still on its way."""
    sent = m.get("early_sent")
    if not sent:
        return False
    return qty < Decimal(sent["qty"]) or now - datetime.fromisoformat(sent["at"]) < EARLY_RETRY


def _f(x: Decimal | None) -> float:
    return float(x) if x is not None else 0.0


class AgentsService:
    def __init__(self) -> None:
        self.cfg = get_settings()
        self.bus = Bus(self.cfg.redis_url)
        self.Session = make_sessionmaker(make_engine(self.cfg.database_url))
        self.llm = LLMClient(self.bus.r, self.cfg.anthropic_api_key, self.cfg.llm_model,
                             self.cfg.llm_daily_budget_usd, self.cfg.llm_effort)
        self.agents = build_agents(self.llm)
        self._lab_hist: dict[str, tuple[Any, Any, int]] = {}  # 1h: (hour, candles, days asked for)
        self._lab_5m: dict[str, Any] = {}
        self._lab_failed: dict[str, datetime] = {}  # last failed history request per symbol
        self._lab_known: set[str] | None = None  # live lab set of the previous decision, to log changes
        self._positioning: dict[str, tuple[int, datetime, dict[str, Any] | None]] = {}
        self._lab_beat: dict[str, int] = {}  # what every lab strategy did since the last heartbeat
        self._lab_beat_at: datetime | None = None
        self._lab_round: dict[str, int] | None = None  # what the lab did inside the current decision, for the journal
        self._lab_adapter: MarketDataAdapter | None = None
        self.news: list[NewsItem] = []
        self.venue = self.cfg.agent_venue if self.cfg.agent_venue in self.cfg.venues else self.cfg.venues[0]
        self.lock = asyncio.Lock()  # one decision or exit action at a time keeps portfolio views consistent

    # ---- setup ------------------------------------------------------------------------

    async def bootstrap(self) -> None:
        async with self.Session() as s:
            for code, a in self.agents.items():
                await s.execute(insert(AgentRow).values(
                    code=code, name=a.name, role=a.role, llm_enabled=a.uses_llm and code not in NO_LLM,
                    model_name=self.cfg.llm_model).on_conflict_do_nothing())
            await s.execute(insert(AgentRow).values(code=ORCHESTRATOR["code"], name=ORCHESTRATOR["name"],
                                                    role=ORCHESTRATOR["role"]).on_conflict_do_nothing())
            for code, name in STRATEGIES.items():
                await s.execute(insert(StrategyRow).values(code=code, name=name).on_conflict_do_nothing())
            await live_set.seed(s, self.cfg)
            await s.commit()
        r = self.bus.r
        await r.set(S.AGENTS_ENABLED, "1" if self.cfg.agents_enabled else "0", nx=True)
        await r.set(S.AGENTS_APPROVAL, self.cfg.agents_approval, nx=True)
        log.info("agents_ready", venue=self.venue, timeframe=self.cfg.agent_timeframe,
                 llm=self.llm.configured, model=self.cfg.llm_model)

    async def enabled(self) -> bool:
        return (await self.bus.r.get(S.AGENTS_ENABLED)) == b"1"

    async def approval(self) -> str:
        v = await self.bus.r.get(S.AGENTS_APPROVAL)
        return v.decode() if v else "manual"

    async def enabled_agents(self) -> dict[str, Any]:
        async with self.Session() as s:
            off = set((await s.scalars(select(AgentRow.code).where(AgentRow.is_enabled.is_(False)))).all())
        off.discard("risk_manager")  # the risk veto cannot be switched off
        return {c: a for c, a in self.agents.items() if c not in off}

    # ---- context ----------------------------------------------------------------------

    async def bars(self, s, symbol: str, tf: str, n: int = CONTEXT_BARS) -> list[Bar]:
        c = CandleRow
        rows = (await s.execute(select(c.ts, c.open, c.high, c.low, c.close, c.volume, c.buy_volume).where(
            c.venue == self.venue, c.symbol == symbol, c.timeframe == tf).order_by(desc(c.ts)).limit(n))).all()
        return [Bar(ts=int(r.ts.timestamp()), open=float(r.open), high=float(r.high), low=float(r.low),
                    close=float(r.close), volume=float(r.volume),
                    buy_volume=float(r.buy_volume) if r.buy_volume is not None else None) for r in reversed(rows)]

    async def portfolio(self) -> dict[str, Any] | None:
        acc = await self.bus.r.get(S.DEFAULT_ACCOUNT)
        return await self.bus.get_json(S.portfolio_key(acc.decode())) if acc else None

    async def risk_per_trade(self, account_id: str | None) -> Decimal:
        if account_id:
            async with self.Session() as s:
                row = await s.get(RiskLimitsRow, uuid.UUID(account_id))
            if row is not None:
                return row.risk_per_trade
        return self.cfg.risk_per_trade

    async def strategy_stats(self, s) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for st in (await s.scalars(select(StrategyRow))).all():
            out[st.code] = {"enabled": st.is_enabled, "disabled_reason": st.disabled_reason, "trades": 0,
                            "avg_r": 0.0, "winrate": 0.0}
        # results count from the start of the current account (challenge): older trades ran under other rules
        acc = await self.bus.r.get(S.DEFAULT_ACCOUNT)
        account = await s.get(Account, uuid.UUID(acc.decode())) if acc else None
        since = account.created_at if account else datetime(2000, 1, 1, tzinfo=UTC)
        q = (select(DecisionRow.strategy_code, func.count(), func.avg(DecisionRow.r_multiple))
             .where(DecisionRow.r_multiple.is_not(None), DecisionRow.ts >= since).group_by(DecisionRow.strategy_code))
        for code, n, avg_r in (await s.execute(q)).all():
            if code in out:
                out[code]["trades"] = n
                out[code]["avg_r"] = float(avg_r or 0)
        wins = (select(DecisionRow.strategy_code, func.count())
                .where(DecisionRow.r_multiple > 0, DecisionRow.ts >= since)
                .group_by(DecisionRow.strategy_code))
        for code, w in (await s.execute(wins)).all():
            if code in out and out[code]["trades"]:
                out[code]["winrate"] = w / out[code]["trades"]
        return out

    async def recent_stops(self, s, now: datetime) -> list[dict[str, Any]]:
        rows = (await s.scalars(select(PositionRow).where(
            PositionRow.venue == self.venue, PositionRow.closed_at >= now - timedelta(hours=STOPS_WINDOW_H),
            PositionRow.close_reason.like("stop_loss%"), PositionRow.realized_pnl < PositionRow.fees)
            .order_by(desc(PositionRow.closed_at)))).all()
        return [{"symbol": p.symbol, "side": "long" if p.side == "buy" else "short",
                 "age_s": (now - p.closed_at).total_seconds()} for p in rows]

    async def last_entries(self, s, now: datetime, account_id: str) -> dict[str, float]:
        """Seconds since the swarm's latest entry on this account per side, within the pause of the Portfolio Agent."""
        rows = (await s.execute(select(PositionRow.side, func.max(PositionRow.opened_at)).where(
            PositionRow.account_id == uuid.UUID(account_id), PositionRow.venue == self.venue,
            PositionRow.source.like("agent:%"),
            PositionRow.opened_at >= now - timedelta(seconds=SAME_SIDE_GAP_S)).group_by(PositionRow.side))).all()
        return {"long" if side == "buy" else "short": (now - at).total_seconds() for side, at in rows}

    async def inflight(self, positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Orders sent but not yet in the portfolio, as positions: decisions on one 5m close run a second apart,
        before the fills reach the portfolio, so without them the Hedge Agent let three correlated breakouts
        through on the same bar (17.12 17:10 and 18.12 21:55, all six stopped out)."""
        held = {p["key"] for p in positions}
        out = []
        async for raw in self.bus.r.scan_iter(match="agents:pending:*"):
            m = await self.bus.get_json(raw.decode())
            if m is None or m.get("venue") != self.venue:
                continue
            key = f"{m['venue']}:{m['symbol']}"
            if key not in held:
                held.add(key)
                out.append({"key": key, "qty": "1" if m.get("side") == "buy" else "-1", "inflight": True}
                           | ({"risk": float(m["risk_share"])} if m.get("risk_share") else {}))
        return out

    async def add_open_risk(self, s, positions: list[dict[str, Any]], account_id: str, equity: Decimal,
                            risk: Decimal) -> None:
        """What every open position still loses at its stop, in units of the risk per trade (Hedge Agent). A stop moved
        to breakeven leaves nothing to lose, so such a position no longer makes the next trade smaller."""
        rows = {f"{r.venue}:{r.symbol}": r for r in (await s.scalars(select(PositionRow).where(
            PositionRow.account_id == uuid.UUID(account_id), PositionRow.closed_at.is_(None)))).all()}
        for p in positions:
            r = rows.get(p["key"])
            if r is None or p.get("inflight"):
                continue
            locked = r.stop_loss is not None and (r.stop_loss >= r.avg_entry if r.side == "buy"
                                                  else r.stop_loss <= r.avg_entry)
            p["risk"] = 0.0 if locked else open_risk(r.avg_entry, r.stop_loss, r.qty, equity * risk)

    async def context(self, symbol: str, now: datetime) -> AgentContext | None:
        raw = await self.bus.get_json(f"md:instrument:{self.venue}:{symbol}")
        if raw is None:
            return None
        inst = Instrument.model_validate(raw)
        tf = self.cfg.agent_timeframe
        pf = await self.portfolio()
        positions = [{"key": k, **v} for k, v in (pf or {}).get("positions", {}).items()]
        positions += await self.inflight(positions)
        async with self.Session() as s:
            bars = {t: await self.bars(s, symbol, t) for t in dict.fromkeys((tf, "15m", "1h"))}
            flow = (await s.scalars(select(FlowBarRow).where(
                FlowBarRow.venue == self.venue, FlowBarRow.symbol == symbol)
                .order_by(desc(FlowBarRow.ts)).limit(10))).all()
            # liquidations from every connected venue: one exchange alone misses most of a cascade
            liq_rows = (await s.execute(select(LiquidationRow.side, func.sum(LiquidationRow.price * LiquidationRow.qty))
                                        .where(LiquidationRow.venue.in_(self.cfg.venues),
                                               LiquidationRow.symbol == symbol,
                                               LiquidationRow.ts >= now - timedelta(minutes=15))
                                        .group_by(LiquidationRow.side))).all()
            memory = await self.memory_cases(s)
            peers: dict[str, list[float]] = {}
            for p in positions:
                psym = p["key"].split(":", 1)[1]
                if psym != symbol and psym not in peers:
                    peers[psym] = [b.close for b in await self.bars(s, psym, "1h", 101)]
            stats = await self.strategy_stats(s)
            stops = await self.recent_stops(s, now)
            entries = await self.last_entries(s, now, pf["account_id"]) if pf else {}
            positioning = await self.positioning(s, symbol, now)
            risk = await self.risk_per_trade(pf["account_id"] if pf else None)
            if pf:
                await self.add_open_risk(s, positions, pf["account_id"], Decimal(pf["equity"]), risk)
            risk_shares = await lab_quality.shares(s, self.cfg)
        book_raw = await self.bus.get_json(S.book_key(self.venue, symbol))
        book = OrderBook.model_validate(book_raw) if book_raw else None
        return AgentContext(
            venue=self.venue, symbol=symbol, timeframe=tf, now=now, instrument=inst, bars=bars,
            book=book, book_age_s=(now - book.ts).total_seconds() if book else None,
            derivatives=await self.derivatives(symbol),
            flow=[{"delta": f.delta, "buy_volume": f.buy_volume, "sell_volume": f.sell_volume, "cvd": f.cvd}
                  for f in reversed(flow)],
            liquidations={side: Decimal(v or 0) for side, v in liq_rows},
            equity=Decimal(pf["equity"]) if pf else Decimal(0), positions=positions, peer_closes=peers,
            news=self.news, risk_per_trade=risk, risk_shares=risk_shares,
            strategy_stats=stats, memory=memory, recent_stops=stops, last_entry_s=entries,
            setup_risk_mult=self.cfg.setup_risk_mult, setup_risk=self.cfg.setup_risk,
            setup_max_cost_r=self.cfg.setup_max_cost_r,
            htf=await self.htf_trend(symbol, now),
            btc_trend=await self.htf_trend(BTC, now) if BTC in self.cfg.symbols else None,
            positioning=positioning,
        )

    async def positioning(self, s, symbol: str, now: datetime) -> dict[str, Any] | None:
        """Three days of rows for a value that changes every 15 minutes: open positions ask for it every 15 s, so an
        answer is kept for POSITIONING_KEEP_S, but never into the next period."""
        slot = int(now.timestamp()) // 900
        kept = self._positioning.get(symbol)
        if kept is None or kept[0] != slot or not 0 <= (now - kept[1]).total_seconds() < POSITIONING_KEEP_S:
            kept = self._positioning[symbol] = (slot, now, await self.read_positioning(s, symbol, now))
        return kept[2]

    async def read_positioning(self, s, symbol: str, now: datetime) -> dict[str, Any] | None:
        """Latest crowd / top-trader / open-interest z-scores on 15m periods, from the trading venue's rows (the
        history check ran on the same venue's data; Bybit publishes no top-trader ratio, so that one stays empty)."""
        import pandas as pd

        venue = self.venue
        period = pd.Timedelta(PERIOD)
        since = now - period * (POS_WINDOW + OI_CHANGE_ROWS + 2)
        rows = (await s.execute(select(PositioningRow.ts, PositioningRow.ls_account, PositioningRow.ls_top_position,
                                       PositioningRow.taker_buy_sell)
                                .where(PositioningRow.venue == venue, PositioningRow.symbol == symbol,
                                       PositioningRow.ts >= since)
                                .order_by(PositioningRow.ts))).all()
        if not rows:
            return None
        df = pd.DataFrame(rows, columns=["ts", "ls", "top", "taker"]).set_index("ts").astype(float)
        df.index = pd.DatetimeIndex(df.index)
        df = to_period(df)
        df = df[df.index + period <= now]  # whole periods only
        if df.empty:
            return None
        oi_rows = (await s.execute(select(DerivativesMetricRow.ts, DerivativesMetricRow.open_interest)
                                   .where(DerivativesMetricRow.venue == venue, DerivativesMetricRow.symbol == symbol,
                                          DerivativesMetricRow.ts >= since,
                                          DerivativesMetricRow.open_interest.is_not(None))
                                   .order_by(DerivativesMetricRow.ts))).all()
        oi = None
        if oi_rows:
            o = pd.Series([float(v) for _, v in oi_rows], index=pd.DatetimeIndex([t for t, _ in oi_rows]))
            # open interest at the end of each period; more than 15 min stale counts as unknown
            oi = o.reindex(df.index + period, method="ffill", tolerance=period).set_axis(df.index)
        top = df["top"] if df["top"].notna().any() else None
        taker = df["taker"] if df["taker"].notna().any() else None
        return latest(positioning_z(df["ls"], top, oi, taker)) | {"venue": venue}

    async def derivatives(self, symbol: str) -> dict[str, Any] | None:
        """Trading venue's mark/funding snapshot plus funding on every venue and their average."""
        own = await self.bus.get_json(S.mark_key(self.venue, symbol))
        by_venue: dict[str, float] = {}
        for v in self.cfg.venues:
            snap = own if v == self.venue else await self.bus.get_json(S.mark_key(v, symbol))
            if snap and snap.get("funding_rate") is not None:
                by_venue[v] = float(snap["funding_rate"])
        if own is None and not by_venue:
            return None
        out = dict(own or {})
        out["funding_by_venue"] = by_venue
        if by_venue:
            out["funding_avg"] = sum(by_venue.values()) / len(by_venue)
        return out

    async def memory_cases(self, s, limit: int = 1000) -> list[tuple[dict[str, Any], float]]:
        """Feature snapshots of closed agent trades with their R, newest first."""
        rows = (await s.execute(
            select(DecisionStepRow.output["data"]["features"], DecisionRow.r_multiple)
            .join(DecisionRow, DecisionRow.id == DecisionStepRow.decision_id)
            .where(DecisionStepRow.agent_code == "strategy", DecisionRow.r_multiple.is_not(None))
            .order_by(desc(DecisionRow.closed_at)).limit(limit))).all()
        return [(f, float(r)) for f, r in rows if f]

    # ---- strategy lab -----------------------------------------------------------------

    async def lab_history(self, symbol: str, now: datetime, days: int = 0) -> Any:
        """1h candles from the venue's REST API (the database keeps only a short backfill), cached per hour."""
        import pandas as pd

        hour = pd.Timestamp(now).floor("h")
        cached = self._lab_hist.get(symbol)
        if cached is not None and cached[0] == hour and cached[2] >= days:
            return cached[1]
        days = max(days, self.cfg.lab_history_days, cached[2] if cached else 0)
        failed = self._lab_failed.get(symbol)
        if failed is not None and now - failed < timedelta(seconds=LAB_RETRY_S):
            return cached[1] if cached else None  # no timeout for every question of one decision
        start = pd.Timestamp(now - timedelta(days=days))
        try:
            df = None
            if cached is not None and cached[2] >= days and len(cached[1]) > 3:
                # only the new hours: every coin asking for its whole history at once hits the venue's rate limit
                old = cached[1].iloc[:-2]
                new = await self.lab_fetch(symbol, "1h", cached[1].index[-2].to_pydatetime())
                if len(new) and new.index[0] <= old.index[-1] + pd.Timedelta(hours=1):
                    df = pd.concat([old, new[new.index > old.index[-1]]])
                # otherwise the new bars do not join the old ones: load everything again
            if df is None:
                df = await self.lab_fetch(symbol, "1h", start.to_pydatetime())
            df = df[df.index >= start]
        except Exception as e:  # venue hiccup: no lab signal this cycle
            self._lab_failed[symbol] = now
            log.warning("lab_history_failed", symbol=symbol, error=str(e))
            return cached[1] if cached else None
        if len(df) and df.index[-1] + pd.Timedelta(hours=1) >= hour:  # the just-closed hour is in
            self._lab_hist[symbol] = (hour, df, days)
        return df

    async def lab_fetch(self, symbol: str, tf: str, start: datetime) -> Any:
        if self._lab_adapter is None:
            self._lab_adapter = LAB_ADAPTERS[self.venue]()
        rows = await self._lab_adapter.candles(symbol, tf, start)
        return lab_live.bars_to_frame([Bar(ts=int(c.ts.timestamp()), open=float(c.open), high=float(c.high),
                                           low=float(c.low), close=float(c.close), volume=float(c.volume),
                                           buy_volume=float(c.buy_volume) if c.buy_volume is not None else None)
                                       for c in rows])

    async def lab_history_5m(self, symbol: str, now: datetime, bars: list[Bar]) -> Any:
        """5m candles: REST history once, then the database bars of every decision on top. The bar that has just
        closed is in the database first. Any hole in the series means a new REST request."""
        import pandas as pd

        key = f"{symbol}:5m"
        step = pd.Timedelta(minutes=5)
        fresh = lab_live.bars_to_frame(bars)
        old = self._lab_5m.get(symbol)
        start = pd.Timestamp(now) - pd.Timedelta(days=LAB_5M_DAYS)

        def join(a: Any, b: Any) -> Any:
            df = pd.concat([a, b]) if len(b) else a
            df = df[~df.index.duplicated(keep="last")].sort_index()
            return df[df.index >= start]

        def fresh_enough(df: Any) -> bool:
            return len(df) > 1 and pd.Timestamp(now) - df.index[-1] < 3 * step

        def gapless(df: Any) -> bool:
            return bool((df.index[1:] - df.index[:-1] == step).all())

        df = join(old, fresh) if old is not None else None
        if df is None or not fresh_enough(df) or not gapless(df):
            failed = self._lab_failed.get(key)
            if failed is not None and now - failed < timedelta(seconds=LAB_RETRY_S):
                self.lab_note("no_history_5m")
                return old if old is not None and fresh_enough(old) else None
            try:
                df = join(await self.lab_fetch(symbol, "5m", now - timedelta(days=LAB_5M_DAYS)), fresh)
            except Exception as e:  # venue hiccup: no signal this cycle
                self._lab_failed[key] = now
                log.warning("lab_history_failed", symbol=symbol, timeframe="5m", error=str(e))
                self.lab_note("no_history_5m")
                return None
            df, added = lab_live.fill_gaps(df, step)
            if added:  # the venue never printed these bars: flat bars instead of dropping the whole series
                log.info("lab_history_gaps", symbol=symbol, timeframe="5m", filled=added)
            if not fresh_enough(df):
                self._lab_failed[key] = now
                log.warning("lab_history_stale", symbol=symbol, timeframe="5m",
                            last=str(df.index[-1]) if len(df) else None)
                self.lab_note("no_history_5m")
                return None
        self._lab_5m[symbol] = df
        return df

    def lab_note(self, what: str, code: str | None = None) -> None:
        k = f"{code}:{what}" if code else what
        self._lab_beat[k] = self._lab_beat.get(k, 0) + 1
        if self._lab_round is not None:
            self._lab_round[k] = self._lab_round.get(k, 0) + 1

    async def lab_heartbeat(self, now: datetime) -> None:
        """Hourly: how often each lab strategy was asked, held, fired or was skipped, and why. A strategy that only
        holds is waiting for its setup; one that has no history or keeps being skipped is not working."""
        if self._lab_beat_at is None:
            self._lab_beat_at = now
            return
        if now - self._lab_beat_at < timedelta(hours=1):
            return
        beat, self._lab_beat, self._lab_beat_at = self._lab_beat, {}, now
        log.info("lab_heartbeat", **{k.replace(":", "__"): v for k, v in sorted(beat.items())})
        await self.bus.r.set("lab:heartbeat", json.dumps({"ts": now.isoformat(), "counts": beat}), ex=7 * 86400)
        await self.bus.publish(S.AGENT_ACTIONS, {"ts": now.isoformat(), "counts": beat}, kind="lab_heartbeat")

    async def lab_frames(self, code: str, tf: str, symbol: str, now: datetime) -> dict[str, Any] | None:
        """Extra history a strategy needs beyond its base candles: daily candles from 1h history for the SMA100
        filter of a _trend strategy below 1h. {} when nothing extra is needed, None when the history is missing."""
        if not live_set.daily_frames(LAB_REGISTRY[code], tf):
            return {}
        from swarm_core.lab.data import resample

        h1 = await self.lab_history(symbol, now, live_set.TREND_DAYS)
        if h1 is None or h1.empty:
            return None
        return {"1d": resample(h1, "1d")}

    async def lab_base(self, code: str, tf: str, symbol: str, now: datetime, bars: list[Bar]) -> tuple[Any, str]:
        base_tf = live_set.base_tf(tf)
        if base_tf == "5m":
            return await self.lab_history_5m(symbol, now, bars), base_tf
        days = live_set.history_days(LAB_REGISTRY[code], tf, self.cfg.lab_history_days)
        return await self.lab_history(symbol, now, days), base_tf

    @staticmethod
    def lab_strategy(code: str, tf: str) -> Any:
        strat = LAB_REGISTRY[code]()
        strat.timeframe = tf  # the timeframe it passed the lab on, the same switch the backtest uses
        return strat

    async def lab_set(self) -> dict[str, dict[str, Any]]:
        """Live lab strategies as the dashboard left them, read for every decision."""
        async with self.Session() as s:
            live = {c: e for c, e in (await live_set.entries(s, self.cfg)).items() if e["enabled"]}
        if self._lab_known is None or self._lab_known != set(live):
            known = self._lab_known or set()
            log.info("lab_set", strategies=sorted(live), added=sorted(set(live) - known),
                     removed=sorted(known - set(live)))
            self._lab_known = set(live)
        return live

    async def htf_trend(self, symbol: str, now: datetime) -> dict[str, float] | None:
        """Daily and 4h trend on closed bars; None (no trend trades) when history is short or stale."""
        import pandas as pd

        base = await self.lab_history(symbol, now)
        if base is None or base.empty or pd.Timestamp(now) - base.index[-1] > pd.Timedelta(hours=3):
            return None
        return lab_live.htf_trend(base, pd.Timestamp(now))

    async def lab_signals(self, symbol: str, now: datetime, equity: float, risk: float,
                          price: float | None = None, bars: list[Bar] | None = None) -> list[dict[str, Any]]:
        """Signals of the enabled lab strategies whose bar has just closed; each strategy bar fires once."""
        entries = {c: e for c, e in (await self.lab_set()).items() if symbol in e["symbols"]}
        live = {c: e["timeframe"] for c, e in entries.items()}
        import pandas as pd

        out = []
        for code, tf in live.items():
            base, base_tf = await self.lab_base(code, tf, symbol, now, bars or [])
            frames = await self.lab_frames(code, tf, symbol, now)
            if base is None or base.empty or frames is None:
                self.lab_note("no_history", code)
                continue
            self.lab_note("asked", code)
            try:
                sig = lab_live.evaluate(self.lab_strategy(code, tf), base, base_tf, pd.Timestamp(now), equity, risk,
                                        frames=frames)
            except Exception as e:  # one broken strategy must not stop the decisions of the others
                log.error("lab_strategy_failed", strategy=code, symbol=symbol, error=str(e))
                self.lab_note("failed", code)
                continue
            if sig.signal.value == "HOLD" or sig.bar_time is None:
                self.lab_note("hold", code)
                continue
            limit = sig.order_kind == "limit"
            if not limit and price is not None and lab_live.drifted(sig, price):
                self.lab_note("skip_drifted", code)
                continue  # not marked as fired: it counts again if the price comes back while the bar is the last one
            if limit and price is not None and abs(float(sig.entry) - price) / price > LIMIT_MAX_DISTANCE:
                self.lab_note("skip_limit_far", code)
                continue  # cannot fill within one 5m bar, and the Risk Engine refuses limits over 1% from the market
            fired = f"lab:fired:{code}:{self.venue}:{symbol}"
            if await self.bus.r.get(fired) == sig.bar_time.encode():
                self.lab_note("already_fired", code)
                continue
            d = sig.as_dict() | {"risk_mult": float(entries[code].get("risk_mult") or 1.0)}
            if ml_filter.applies(code):
                h1 = await self.lab_history(symbol, now, ml_filter.HISTORY_DAYS)
                res = ml_filter.score(h1, pd.Timestamp(now), code, 1 if sig.signal.value == "LONG" else -1,
                                      float(sig.entry), float(sig.stop_loss))
                await self.ml_log(code, symbol, sig, res)
                if not res.take:
                    await self.bus.r.set(fired, sig.bar_time, ex=14 * 86400)
                    self.lab_note("skip_ml_filter", code)
                    continue
                d["ml_filter"] = res.as_dict()
                d["reason"] = f"{sig.reason}; {res.reason}"
            await self.bus.r.set(fired, sig.bar_time, ex=14 * 86400)
            self.lab_note("signal", code)
            out.append(d)
        return out

    async def ml_log(self, code: str, symbol: str, sig: Any, res: Any) -> None:
        """Every scored signal, taken or skipped: the record to compare the filter with what the market did."""
        rec = {"ts": datetime.now(UTC).isoformat(), "strategy": code, "venue": self.venue, "symbol": symbol,
               "side": sig.signal.value, "kind": sig.order_kind, "entry": sig.entry, "stop_loss": sig.stop_loss,
               "take_profit": sig.take_profit, "bar_time": sig.bar_time} | res.as_dict()
        log.info("ml_filter", **rec)
        await self.bus.r.lpush(ML_FILTER_LOG, json.dumps(rec))
        await self.bus.r.ltrim(ML_FILTER_LOG, 0, 4999)

    async def lab_exit(self, m: dict[str, Any], now: datetime, bars: list[Bar] | None = None) -> dict[str, Any]:
        import pandas as pd

        code = m["strategy"].split(":", 1)[1]
        if code not in LAB_REGISTRY and code.startswith((lab_builder.PREFIX, lab_search.PREFIX)):
            async with self.Session() as s:  # not read since the restart
                await (lab_builder if code.startswith(lab_builder.PREFIX) else lab_search).sync(s)
        if code not in LAB_REGISTRY:
            return {"action": "hold", "reason": "стратегия не найдена"}
        tf = m.get("lab_timeframe") or LAB_REGISTRY[code].timeframe
        base, base_tf = await self.lab_base(code, tf, m["symbol"], now, bars or [])
        frames = await self.lab_frames(code, tf, m["symbol"], now)
        if base is None or base.empty or frames is None:
            return {"action": "hold", "reason": "нет истории"}
        return lab_live.manage(self.lab_strategy(code, tf), base, base_tf, pd.Timestamp(now),
                               1 if m["side"] == "buy" else -1, float(m["entry"]), pd.Timestamp(m["opened_at"]),
                               frames=frames)

    # ---- decisions --------------------------------------------------------------------

    async def decide(self, symbol: str, trigger: dict[str, Any]) -> None:
        if not await self.enabled():
            return
        if (await get_kill_switch(self.bus))["on"]:
            return  # kill switch stops new decisions; the Exit Agent keeps managing open positions
        now = datetime.now(UTC)
        async with self.lock:
            ctx = await self.context(symbol, now)
            if ctx is None:
                log.warning("no_instrument", venue=self.venue, symbol=symbol)
                return
            if await self.bus.r.exists(S.managed_key(self.venue, symbol)):
                return  # the Exit Agent owns this symbol until its position closes
            self._lab_round = {}
            try:
                ctx.lab = {"signals": await self.lab_signals(symbol, now, float(ctx.equity),
                                                             float(ctx.risk_per_trade), ctx.last_close(),
                                                             ctx.bars.get("5m"))}
                lab_round = self._lab_round
            finally:
                self._lab_round = None
            ops = await run_pipeline(await self.enabled_agents(), ctx)
            d = consensus(ops, ctx.instrument.lot_size, self.cfg.consensus_threshold,
                          lab_standalone=self.cfg.lab_mode == "standalone")
            if d.status == "proposed" and (pause := await pause_reason(self.bus, MAIN, symbol)):
                d = replace(d, status="no_trade", summary=f"{pause}. Был бы {d.summary}")
            rm = next((o for o in ops if o.agent == "risk_manager" and "share" in o.data), None)
            if rm is not None and d.status == "proposed":
                # stored with the decision: Hyperliquid and the prop account size their copies by it
                rm.data["risk_share"] = str(round(Decimal(rm.data["share"]) * d.size_mult, 4))
            if d.levels and early_part(self.cfg, d.strategy) >= 1:
                d = replace(d, levels=near_target(d.levels, self.cfg.early_take_r, ctx.instrument.tick_size))
            decision_id = uuid.uuid4()
            proposal: TradeProposalRow | None = None
            async with self.Session() as s:
                row = DecisionRow(id=decision_id, ts=now, venue=self.venue, symbol=symbol,
                                  timeframe=ctx.timeframe, trigger_type="candle_close", trigger_payload=trigger,
                                  status=d.status, final_side=d.side.value if d.side else None,
                                  final_confidence=Decimal(str(round(d.confidence, 4))), summary=d.summary,
                                  strategy_code=d.strategy)
                s.add(row)
                await s.flush()
                self._add_steps(s, decision_id, ops, d.votes)
                if d.status == "proposed" and d.levels and d.side:
                    proposal = TradeProposalRow(
                        decision_id=decision_id, venue=self.venue, symbol=symbol,
                        side="buy" if d.side is Stance.LONG else "sell", entry=d.levels.entry,
                        stop_loss=d.levels.stop_loss, take_profit=d.levels.take_profit, qty=d.qty,
                        rr=d.levels.rr.quantize(Decimal("0.0001")), strategy_code=d.strategy or "",
                        status="awaiting_user", expires_at=now + timedelta(seconds=self.cfg.proposal_ttl_s),
                        client_order_id=f"ats-{uuid.uuid4().hex[:24]}")
                    s.add(proposal)
                    row.client_order_id = proposal.client_order_id
                strat = next((o for o in ops if o.agent == "strategy" and o.data.get("disable")), None)
                if strat:
                    await s.execute(update(StrategyRow).where(StrategyRow.code == strat.data["strategy"])
                                    .values(is_enabled=False, disabled_reason=strat.rationale))
                    s.add(AuditLogRow(actor="agent:strategy", action="strategy_disable",
                                      target=strat.data["strategy"], before={}, after={"reason": strat.rationale}))
                await s.commit()
            lab_sig = next((((o.data or {}).get("lab") or {}) for o in ops if o.agent == "entry"), {})
            if proposal is not None and lab_sig.get("order_kind") == "limit" and lab_sig.get("valid_until"):
                await self.bus.set_json(f"agents:limit:{proposal.client_order_id}",
                                        {"price": str(proposal.entry), "valid_until": lab_sig["valid_until"]},
                                        ex=3600)
            await self.bus.publish(S.AGENT_ACTIONS, self._decision_event(row, ops, d.votes, proposal, lab_round),
                                   kind="decision", maxlen=20_000)
            log.info("decision", symbol=symbol, status=d.status, summary=d.summary)
            if proposal is not None:
                if await self.approval() == "auto":
                    await self.submit(proposal.id, actor="agent:orchestrator")
                else:
                    await self.bus.publish(S.AGENT_ACTIONS, self._proposal_dict(proposal), kind="proposal")

    def _add_steps(self, s, decision_id: uuid.UUID, ops: list[AgentOpinion], votes: dict[str, float]) -> None:
        for i, o in enumerate(ops):
            s.add(DecisionStepRow(
                decision_id=decision_id, agent_code=o.agent, step_order=i, stance=o.stance.value,
                confidence=Decimal(str(o.confidence)), rationale=o.rationale,
                output={"data": o.data, "levels": o.levels.model_dump(mode="json") if o.levels else None,
                        "strategy": o.strategy, "vote": votes.get(o.agent)},
                latency_ms=o.latency_ms, llm_model=o.llm.model if o.llm else None,
                llm_input_tokens=o.llm.input_tokens if o.llm else 0,
                llm_output_tokens=o.llm.output_tokens if o.llm else 0,
                llm_cost_usd=o.llm.cost_usd if o.llm else Decimal(0), error=o.error))
            s.add(AgentMessageRow(decision_id=decision_id, from_agent=o.agent, to_agent="orchestrator",
                                  kind="opinion", content={"stance": o.stance.value, "confidence": o.confidence,
                                                           "rationale": o.rationale}))

    @staticmethod
    def _proposal_dict(p: TradeProposalRow) -> dict[str, Any]:
        return {"id": str(p.id), "decision_id": str(p.decision_id), "venue": p.venue, "symbol": p.symbol,
                "side": p.side, "entry": str(p.entry), "stop_loss": str(p.stop_loss),
                "take_profit": str(p.take_profit), "qty": str(p.qty), "rr": str(p.rr),
                "strategy": p.strategy_code, "status": p.status, "expires_at": p.expires_at.isoformat(),
                "client_order_id": p.client_order_id}

    def _decision_event(self, row: DecisionRow, ops: list[AgentOpinion], votes: dict[str, float],
                        p: TradeProposalRow | None, lab: dict[str, int] | None = None) -> dict[str, Any]:
        """`lab`: what every lab strategy did on this symbol in this decision ({"code:hold": 1, ...}), so the
        journal can show that the lab strategies are checked even when none of them fires."""
        return {"lab": lab or {}, "id": str(row.id), "ts": row.ts.isoformat(), "venue": row.venue, "symbol": row.symbol,
                "timeframe": row.timeframe, "status": row.status, "side": row.final_side,
                "confidence": float(row.final_confidence or 0), "summary": row.summary, "strategy": row.strategy_code,
                "steps": [{"agent": o.agent, "stance": o.stance.value, "confidence": o.confidence,
                           "rationale": o.rationale, "vote": votes.get(o.agent), "latency_ms": o.latency_ms,
                           "error": o.error} for o in ops],
                "proposal": self._proposal_dict(p) if p else None}

    async def submit(self, proposal_id: uuid.UUID, actor: str) -> None:
        async with self.Session() as s:
            p = await s.get(TradeProposalRow, proposal_id)
            if p is None or p.status != "awaiting_user":
                return
            if p.expires_at < datetime.now(UTC):
                p.status = "expired"
                await s.execute(update(DecisionRow).where(DecisionRow.id == p.decision_id).values(status="expired"))
                await s.commit()
                await self.bus.publish(S.AGENT_ACTIONS, self._proposal_dict(p), kind="proposal")
                return
            acc = await self.bus.r.get(S.DEFAULT_ACCOUNT)
            if acc is None:
                log.error("no_account")
                return
            lim = await self.bus.get_json(f"agents:limit:{p.client_order_id}")
            if lim is not None and datetime.fromisoformat(lim["valid_until"]) <= datetime.now(UTC):
                lim, p.status = None, "expired"  # the bar the limit order was meant for is over
                await s.execute(update(DecisionRow).where(DecisionRow.id == p.decision_id).values(status="expired"))
                await s.commit()
                await self.bus.publish(S.AGENT_ACTIONS, self._proposal_dict(p), kind="proposal")
                return
            order = OrderRequest(client_order_id=p.client_order_id, account_id=uuid.UUID(acc.decode()),
                                 venue=p.venue, symbol=p.symbol, side=Side(p.side),
                                 type=OrderType.LIMIT if lim else OrderType.MARKET,
                                 price=Decimal(lim["price"]) if lim else None,
                                 expires_at=datetime.fromisoformat(lim["valid_until"]) if lim else None,
                                 qty=p.qty, stop_loss=p.stop_loss, take_profit=p.take_profit,
                                 source="agent:orchestrator", decision_id=p.decision_id)
            p.status = "submitted"
            await s.execute(update(DecisionRow).where(DecisionRow.id == p.decision_id).values(status="submitted"))
            s.add(AuditLogRow(actor=actor, action="proposal_submit", target=str(p.id), before={},
                              after={"client_order_id": p.client_order_id}))
            s.add(AgentMessageRow(decision_id=p.decision_id, from_agent="orchestrator", to_agent="risk_engine",
                                  kind="order_request", content=order.model_dump(mode="json")))
            await s.commit()
            live = await live_set.entries(s, self.cfg) if (p.strategy_code or "").startswith("lab:") else {}
            share = await decision_share(s, p.decision_id)
            lab_tf = live.get((p.strategy_code or "").removeprefix("lab:"), {}).get("timeframe")
            # remember what we sent; the position becomes "managed" once the fill event arrives
            await self.bus.set_json(f"agents:pending:{p.client_order_id}", {
                "decision_id": str(p.decision_id), "venue": p.venue, "symbol": p.symbol, "side": p.side,
                "initial_stop": str(p.stop_loss), "take_profit": str(p.take_profit), "strategy": p.strategy_code,
                "lab_timeframe": lab_tf, "risk_share": str(share),
            }, ex=pending_ttl(lim["valid_until"] if lim else None))
            await self.bus.publish(S.ORDER_REQUESTS, order, kind="order")
            await self.bus.publish(S.AGENT_ACTIONS, self._proposal_dict(p), kind="proposal")

    async def reject(self, proposal_id: uuid.UUID, actor: str, reason: str) -> None:
        async with self.Session() as s:
            p = await s.get(TradeProposalRow, proposal_id)
            if p is None or p.status != "awaiting_user":
                return
            p.status = "rejected"
            await s.execute(update(DecisionRow).where(DecisionRow.id == p.decision_id).values(status="rejected"))
            s.add(AuditLogRow(actor=actor, action="proposal_reject", target=str(p.id), before={},
                              after={"reason": reason}))
            await s.commit()
        await self.bus.publish(S.AGENT_ACTIONS, self._proposal_dict(p), kind="proposal")

    async def on_order_event(self, ev: dict[str, Any]) -> None:
        coid = ev.get("client_order_id", "")
        meta = await self.bus.get_json(f"agents:pending:{coid}")
        if meta is None:
            return
        status = ev.get("status")
        if status in ("filled", "partially_filled") and ev.get("avg_price"):
            managed = meta | {"entry": ev["avg_price"], "stop_loss": meta["initial_stop"],
                              "opened_at": datetime.now(UTC).isoformat(), "client_order_id": coid}
            part = early_part(self.cfg, meta["strategy"])
            if 0 < part < 1:
                managed["early_take"] = {"r": str(self.cfg.early_take_r), "part": str(part)}
            elif part >= 1:
                managed["fixed_target"] = True  # the near target is the plan, not a trade of the old rules
            await self.bus.set_json(S.managed_key(meta["venue"], meta["symbol"]), managed)
            await self._set_decision(meta["decision_id"], "executed")
            await self.bus.r.delete(f"agents:pending:{coid}")
            await self.bus.publish(S.AGENT_ACTIONS, {"decision_id": meta["decision_id"], "symbol": meta["symbol"],
                                                     "venue": meta["venue"], "side": meta["side"],
                                                     "price": ev["avg_price"], "agent": "entry",
                                                     "ts": datetime.now(UTC).isoformat()}, kind="entry")
        elif status == "rejected":
            await self._set_decision(meta["decision_id"], "rejected", f"Risk Engine: {ev.get('reason')}")
            await self.bus.r.delete(f"agents:pending:{coid}")
        elif status == "canceled":  # a limit order whose bar ended without a fill
            await self._set_decision(meta["decision_id"], "expired", "лимитный ордер не исполнился")
            await self.bus.r.delete(f"agents:pending:{coid}")

    async def _set_decision(self, decision_id: str, status: str, note: str | None = None) -> None:
        async with self.Session() as s:
            row = await s.get(DecisionRow, uuid.UUID(decision_id))
            if row is None:
                return
            row.status = status
            if note:
                row.summary = f"{row.summary} | {note}"
            await s.commit()
        await self.bus.publish(S.AGENT_ACTIONS, {"id": decision_id, "status": status, "note": note},
                               kind="decision_status")

    # ---- exit management ------------------------------------------------------------

    async def manage_positions(self) -> None:
        pf = await self.portfolio()
        open_keys = set((pf or {}).get("positions", {}))
        async for raw in self.bus.r.scan_iter(match="agents:managed:*"):
            key = raw.decode()
            m = await self.bus.get_json(key)
            if m is None:
                continue
            pos_key = f"{m['venue']}:{m['symbol']}"
            if pos_key not in open_keys:
                await self.finalize(key, m)
            else:
                await self.exit_step(key, m)

    async def exit_step(self, key: str, m: dict[str, Any]) -> None:
        now = datetime.now(UTC)
        async with self.lock:
            # read again under the lock: another pass may have sent the early take while this one was waiting
            m = await self.bus.get_json(key)
            if m is None:
                return
            ctx = await self.context(m["symbol"], now)
            if ctx is None:
                return
            async with self.Session() as s:
                prow = await s.scalar(select(PositionRow).where(
                    PositionRow.venue == m["venue"], PositionRow.symbol == m["symbol"],
                    PositionRow.closed_at.is_(None)))
            if prow is None:
                return
            ctx.managed = m | {"stop_loss": str(prow.stop_loss) if prow.stop_loss is not None else None,
                               "early_done": early_done(m, prow.qty, now)}
            if str(m.get("strategy", "")).startswith("lab:"):
                ctx.lab = {"exit": await self.lab_exit(m, now, ctx.bars.get("5m"))}
            o = await self.agents["exit"].run(ctx)
            action = o.data.get("action")
            if action == "move_stop":
                new = Decimal(o.data["stop_loss"])
                async with self.Session() as s:
                    row = await s.get(PositionRow, prow.id)
                    before = str(row.stop_loss)
                    row.stop_loss = new
                    s.add(AuditLogRow(actor="agent:exit", action="position_protect", target=str(row.id),
                                      before={"stop_loss": before}, after={"stop_loss": str(new)}))
                    s.add(AgentMessageRow(decision_id=uuid.UUID(m["decision_id"]), from_agent="exit",
                                          to_agent="execution", kind="move_stop",
                                          content={"stop_loss": str(new), "rationale": o.rationale}))
                    await s.commit()
                await self.bus.set_json(key, m | {"stop_loss": str(new)})
            elif action in ("close", "reduce"):
                acc = await self.bus.r.get(S.DEFAULT_ACCOUNT)
                if acc is None:
                    return
                qty = prow.qty
                if action == "reduce":
                    lot, least = ctx.instrument.lot_size, ctx.instrument.min_qty
                    qty = (prow.qty * Decimal(o.data["part"]) / lot).to_integral_value(ROUND_DOWN) * lot
                    if qty <= 0 or qty < least or prow.qty - qty < least:
                        return  # too small to split: the whole position runs to its target
                    # written before the order goes: this runs again within a second, on the next coin's candle
                    await self.bus.set_json(key, m | {"early_sent": {"at": now.isoformat(), "qty": str(prow.qty)}})
                order = OrderRequest(account_id=uuid.UUID(acc.decode()), venue=m["venue"], symbol=m["symbol"],
                                     side=Side.SELL if prow.side == "buy" else Side.BUY, type=OrderType.MARKET,
                                     qty=qty, reduce_only=True, source="agent:exit",
                                     decision_id=uuid.UUID(m["decision_id"]))
                async with self.Session() as s:
                    s.add(AgentMessageRow(decision_id=uuid.UUID(m["decision_id"]), from_agent="exit",
                                          to_agent="risk_engine", kind=action,
                                          content={"reason": o.data.get("reason"), "rationale": o.rationale}))
                    await s.commit()
                await self.bus.publish(S.ORDER_REQUESTS, order, kind="order")
            if action in ("move_stop", "close", "reduce"):
                await self.bus.publish(S.AGENT_ACTIONS, {
                    "decision_id": m["decision_id"], "venue": m["venue"], "symbol": m["symbol"], "agent": "exit",
                    "action": action, "rationale": o.rationale, "data": o.data, "ts": now.isoformat()}, kind="exit")

    async def finalize(self, key: str, m: dict[str, Any]) -> None:
        """The managed position closed (stop, target, exit or manual): book the result for the stats."""
        opened = datetime.fromisoformat(m["opened_at"])
        async with self.Session() as s:
            prow = await s.scalar(select(PositionRow).where(
                PositionRow.venue == m["venue"], PositionRow.symbol == m["symbol"],
                PositionRow.closed_at.is_not(None), PositionRow.opened_at >= opened - timedelta(seconds=5))
                .order_by(desc(PositionRow.closed_at)).limit(1))
            if prow is None:
                if datetime.now(UTC) - opened > timedelta(minutes=5):
                    await self.bus.r.delete(key)  # never filled into a position; stop tracking
                return
            net = prow.realized_pnl - prow.fees
            order = await s.scalar(select(OrderRow).where(OrderRow.client_order_id == m.get("client_order_id")))
            risk = abs(Decimal(m["entry"]) - Decimal(m["initial_stop"])) * entry_qty(order, prow)
            r_mult = (net / risk).quantize(Decimal("0.0001")) if risk else Decimal(0)
            await s.execute(update(DecisionRow).where(DecisionRow.id == uuid.UUID(m["decision_id"])).values(
                closed_at=prow.closed_at, realized_pnl=net, r_multiple=r_mult, status="closed"))
            await s.commit()
        await self.bus.r.delete(key)
        await self.bus.publish(S.AGENT_ACTIONS, {
            "decision_id": m["decision_id"], "venue": m["venue"], "symbol": m["symbol"], "agent": "exit",
            "action": "closed", "net_pnl": str(net), "r_multiple": str(r_mult), "reason": prow.close_reason,
            "price": str(prow.exit_price) if prow.exit_price is not None else None,
            "ts": datetime.now(UTC).isoformat()}, kind="exit")
        log.info("managed_closed", symbol=m["symbol"], net=str(net), r=str(r_mult))

    async def expire_proposals(self) -> None:
        now = datetime.now(UTC)
        async with self.Session() as s:
            rows = (await s.scalars(select(TradeProposalRow).where(
                TradeProposalRow.status == "awaiting_user", TradeProposalRow.expires_at < now))).all()
            for p in rows:
                p.status = "expired"
                await s.execute(update(DecisionRow).where(DecisionRow.id == p.decision_id).values(status="expired"))
            await s.commit()
        for p in rows:
            await self.bus.publish(S.AGENT_ACTIONS, self._proposal_dict(p), kind="proposal")

    # ---- loops ------------------------------------------------------------------------

    async def consume(self) -> None:
        streams = [S.MD_CANDLES, S.ORDER_EVENTS, S.AGENT_COMMANDS]
        async for stream, msg_id, kind, data in self.bus.consume(streams, GROUP, "agents-1"):
            try:
                if stream == S.MD_CANDLES:
                    if (data.get("closed") and data.get("timeframe") == self.cfg.agent_timeframe
                            and data.get("venue") == self.venue and data.get("symbol") in self.cfg.symbols):
                        trig = {"ts": data["ts"], "close": data["close"]}
                        await self.decide(data["symbol"], trig)
                        await self.manage_positions()
                elif stream == S.ORDER_EVENTS:
                    await self.on_order_event(data)
                elif stream == S.AGENT_COMMANDS:
                    actor = data.get("actor", "user")
                    if kind == "confirm":
                        await self.submit(uuid.UUID(data["proposal_id"]), actor)
                    elif kind == "reject":
                        await self.reject(uuid.UUID(data["proposal_id"]), actor, data.get("reason", ""))
            except Exception as e:
                log.error("agents_handling_failed", stream=stream, error=f"{type(e).__name__}: {e}")
            finally:
                await self.bus.ack(stream, GROUP, msg_id)

    async def housekeeping(self) -> None:
        n = 0
        while True:
            await asyncio.sleep(15)
            try:
                await self.expire_proposals()
                await self.manage_positions()
                if n % RECONCILE_EVERY == 0:
                    await self.reconcile_decisions()
                await self.lab_heartbeat(datetime.now(UTC))
            except Exception as e:
                log.error("housekeeping_failed", error=str(e))
            n += 1

    async def reconcile_decisions(self, now: datetime | None = None) -> dict[str, int]:
        """Bring decision statuses in line with positions and orders when an event was missed: a fill after the
        pending key expired, a second decision on a coin that replaced the managed key, a limit order that ended
        without its event. Positions carry the decision id of the order that opened them."""
        now = now or datetime.now(UTC)
        done = {"closed": 0, "adopted": 0, "expired": 0}
        async with self.Session() as s:
            rows = (await s.scalars(select(DecisionRow).where(
                DecisionRow.status.in_(("submitted", "executed")), DecisionRow.closed_at.is_(None),
                DecisionRow.ts >= now - RECONCILE_LOOKBACK))).all()
            for d in rows:
                prow = await s.scalar(select(PositionRow).where(PositionRow.decision_id == d.id)
                                      .order_by(desc(PositionRow.opened_at)).limit(1))
                order = await s.scalar(select(OrderRow).where(OrderRow.client_order_id == d.client_order_id)) \
                    if d.client_order_id else None
                key = S.managed_key(d.venue, d.symbol)
                m = await self.bus.get_json(key)
                mine = m is not None and m.get("decision_id") == str(d.id)
                if prow is not None and prow.closed_at is not None and not mine:
                    stop = order.stop_loss if order is not None else None
                    net = prow.realized_pnl - prow.fees
                    risk = abs(prow.avg_entry - stop) * entry_qty(order, prow) if stop is not None else Decimal(0)
                    d.status, d.closed_at, d.realized_pnl = "closed", prow.closed_at, net
                    d.r_multiple = (net / risk).quantize(Decimal("0.0001")) if risk else None
                    done["closed"] += 1
                elif prow is not None and prow.closed_at is None and m is None:
                    # filled while nobody was listening: manage it like any agent position
                    lab_tf = None
                    if (d.strategy_code or "").startswith("lab:"):
                        live = await live_set.entries(s, self.cfg)
                        lab_tf = live.get(d.strategy_code.removeprefix("lab:"), {}).get("timeframe")
                    stop = order.stop_loss if order is not None and order.stop_loss is not None else prow.stop_loss
                    await self.bus.set_json(key, {
                        "decision_id": str(d.id), "venue": d.venue, "symbol": d.symbol, "side": prow.side,
                        "initial_stop": str(stop), "stop_loss": str(prow.stop_loss or stop),
                        "take_profit": str(prow.take_profit), "strategy": d.strategy_code, "lab_timeframe": lab_tf,
                        "entry": str(prow.avg_entry), "opened_at": prow.opened_at.isoformat(),
                        "client_order_id": d.client_order_id})
                    d.status = "executed"
                    done["adopted"] += 1
                elif prow is None and d.status == "submitted" and (
                        (order is not None and order.status in ("rejected", "canceled", "expired"))
                        or (order is None and now - d.ts > STUCK_SUBMITTED)):
                    d.status = "rejected" if order is not None and order.status == "rejected" else "expired"
                    done["expired"] += 1
            await s.commit()
        if any(done.values()):
            log.info("decisions_reconciled", **done)
        return done

    async def news_loop(self) -> None:
        poller = FeedPoller()
        async with httpx.AsyncClient() as client:
            while True:
                items, failed = await poller.poll(client)
                if items:
                    self.news = items[:200]
                await self.bus.set_json(S.NEWS_LATEST, {
                    "ts": datetime.now(UTC).isoformat(), "failed": failed,
                    "items": [{"ts": n.ts.isoformat(), "source": n.source, "title": n.title, "url": n.url}
                              for n in self.news[:50]]})
                await asyncio.sleep(self.cfg.news_poll_s)

    async def run(self) -> None:
        await self.bootstrap()
        await asyncio.gather(self.consume(), self.housekeeping(), self.news_loop())


def main() -> None:
    setup_logging("agents")
    stall.run(AgentsService().run())


if __name__ == "__main__":
    main()
