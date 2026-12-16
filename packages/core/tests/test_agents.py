import math
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from swarm_core.agents.base import AgentContext, AgentOpinion, Levels, NewsItem, Stance
from swarm_core.agents.engine import consensus, run_pipeline
from swarm_core.agents.entry import EntryAgent
from swarm_core.agents.exit import ExitAgent
from swarm_core.agents.hedge import HedgeAgent
from swarm_core.agents.llm import LLMClient, cost_usd
from swarm_core.agents.news import NewsAgent, keyword_relevance
from swarm_core.agents.registry import build_agents
from swarm_core.agents.risk_manager import RiskManagerAgent
from swarm_core.agents.scalper import ScalperAgent
from swarm_core.agents.strategy import StrategyAgent
from swarm_core.indicators.ta import Bar, Level, MarketState, Regime
from swarm_core.news.feeds import parse_rss


def bars_from(closes, spread=1.0, step=300, vol=10.0):
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i else c
        out.append(Bar(ts=i * step, open=o, high=max(o, c) + spread, low=min(o, c) - spread, close=c, volume=vol))
    return out


def state(regime, levels=(), close=100.0):
    return MarketState(close=close, ema_fast=close, ema_slow=close, atr=1, atr_pct=0.01, atr_pct_rank=0.5,
                       atr_vs_median=1, adx=30, regime=regime, levels=list(levels))


def ctx_for(btc, now, bars=None, **kw):
    return AgentContext(venue="binance", symbol="BTCUSDT", timeframe="5m", now=now, instrument=btc,
                        bars={"5m": bars or []}, equity=D("10000"), **kw)


def op(agent, stance, conf=1.0, **kw):
    return AgentOpinion(agent=agent, stance=stance, confidence=conf, rationale="t", **kw)


LV = Levels(entry=D("100"), stop_loss=D("98"), take_profit=D("104"))


# ---- decision engine ---------------------------------------------------------------

def test_consensus_block_wins():
    d = consensus([op("market_analyst", Stance.LONG), op("entry", Stance.LONG, levels=LV),
                   op("news", Stance.BLOCK)], D("0.001"))
    assert d.status == "no_trade" and "news" in d.summary


def test_consensus_analyst_against():
    d = consensus([op("market_analyst", Stance.SHORT), op("entry", Stance.LONG, levels=LV)], D("0.001"))
    assert d.status == "no_trade"


def test_consensus_weak_score():
    d = consensus([op("market_analyst", Stance.NEUTRAL), op("entry", Stance.LONG, 0.6, levels=LV),
                   op("scalper", Stance.SHORT, 0.5), op("risk_manager", Stance.INFO, data={"qty": "1"})], D("0.001"))
    assert d.status == "no_trade" and "консенсус" in d.summary


def test_consensus_proposes_with_size_multipliers():
    ops = [op("market_analyst", Stance.LONG, 0.8), op("entry", Stance.LONG, 0.6, levels=LV, strategy="breakout"),
           op("scalper", Stance.LONG, 0.5), op("news", Stance.NEUTRAL, 0.5),
           op("hedge", Stance.INFO, data={"size_mult": 0.5}), op("strategy", Stance.INFO, data={"size_mult": 1.2}),
           op("risk_manager", Stance.INFO, data={"qty": "0.050"})]
    d = consensus(ops, D("0.001"))
    assert d.status == "proposed" and d.side is Stance.LONG
    assert d.qty == D("0.030")
    assert math.isclose(sum(d.votes.values()), 0.35 * 0.8 + 0.35 * 0.6 + 0.2 * 0.5)


async def test_pipeline_stops_without_setup(btc, now):
    agents = build_agents(None)
    c = ctx_for(btc, now, bars_from([100.0] * 80))
    ops = await run_pipeline(agents, c)
    assert [o.agent for o in ops] == ["market_analyst", "entry"]
    assert consensus(ops, btc.lot_size).status == "no_trade"


async def test_agent_error_becomes_neutral(btc, now):
    class Broken(EntryAgent):
        async def evaluate(self, ctx):
            raise RuntimeError("boom")
    o = await Broken().run(ctx_for(btc, now))
    assert o.stance is Stance.NEUTRAL and "boom" in o.error


# ---- entry -------------------------------------------------------------------------

async def test_entry_trend_pullback_long(btc, now):
    closes = [100 + i * 0.5 for i in range(70)]  # steady uptrend
    closes += [134.0, 133.0, 132.0, 131.5]  # pullback toward EMA21
    closes += [134.5]  # strong close above prior high
    bars = bars_from(closes, spread=0.4)
    c = ctx_for(btc, now, bars)
    c.states["1h"] = state(Regime.TREND_UP, [Level(150.0, "resistance", 3)])
    o = await EntryAgent().run(c)
    assert o.stance is Stance.LONG and o.strategy == "trend_pullback"
    assert o.levels.stop_loss < o.levels.entry < o.levels.take_profit
    assert o.levels.rr >= D("1.5")


async def test_entry_range_reversion_short(btc, now):
    closes = [100 + 2 * math.sin(i / 3) for i in range(70)]
    bars = bars_from(closes, spread=0.3)
    last = Bar(ts=70 * 300, open=101.5, high=104.2, low=101.0, close=101.3, volume=10)  # rejection wick
    bars.append(last)
    c = ctx_for(btc, now, bars)
    c.states["1h"] = state(Regime.RANGE, [Level(96.0, "support", 3), Level(104.0, "resistance", 3)])
    o = await EntryAgent().run(c)
    assert o.stance is Stance.SHORT and o.strategy == "range_reversion"
    assert o.levels.stop_loss > D("104")


# ---- risk manager ------------------------------------------------------------------

async def test_risk_manager_sizes_and_vetoes(btc, now):
    bars = bars_from([100 + math.sin(i) for i in range(60)], spread=1.0)
    c = ctx_for(btc, now, bars)
    c.opinions["entry"] = op("entry", Stance.LONG, levels=Levels(entry=D("100"), stop_loss=D("97"),
                                                                    take_profit=D("106")))
    o = await RiskManagerAgent().run(c)
    assert o.stance is Stance.INFO and D(o.data["qty"]) == D("33.333")  # 100 USD / 3 per unit
    c.derivatives = {"funding_rate": "0.002"}  # longs pay 0.2%
    assert (await RiskManagerAgent().run(c)).stance is Stance.BLOCK
    c.derivatives = None
    c.liquidations = {"sell": D("5000000")}
    assert (await RiskManagerAgent().run(c)).stance is Stance.BLOCK


# ---- scalper / hedge / strategy ----------------------------------------------------

async def test_scalper_reads_flow(btc, book, now):
    c = ctx_for(btc, now, book=book, book_age_s=0.5,
                flow=[{"delta": 5, "buy_volume": 8, "sell_volume": 3, "cvd": i * 5} for i in range(5)])
    o = await ScalperAgent().run(c)
    assert o.stance in (Stance.LONG, Stance.NEUTRAL)
    assert o.data["delta_3m"] == 15
    c.book_age_s = 30
    assert (await ScalperAgent().run(c)).confidence == 0


async def test_hedge_blocks_same_instrument_and_halves_correlated(btc, now):
    closes = [100 + i + math.sin(i) for i in range(120)]
    c = ctx_for(btc, now, positions=[{"key": "binance:BTCUSDT", "qty": "0.1"}])
    c.bars["1h"] = bars_from(closes)
    c.opinions["entry"] = op("entry", Stance.LONG, levels=LV)
    assert (await HedgeAgent().run(c)).stance is Stance.BLOCK
    c.positions = [{"key": "binance:ETHUSDT", "qty": "1"}]
    c.peer_closes = {"ETHUSDT": [x * 0.05 for x in closes]}
    o = await HedgeAgent().run(c)
    assert o.data["size_mult"] == 0.5
    c.positions = [{"key": "binance:ETHUSDT", "qty": "-1"}]
    o = await HedgeAgent().run(c)
    assert o.data["size_mult"] == 1.0 and o.data["hedges_existing"]


async def test_strategy_agent_blocks_losing(btc, now):
    c = ctx_for(btc, now)
    c.opinions["entry"] = op("entry", Stance.LONG, levels=LV, strategy="breakout")
    c.strategy_stats = {"breakout": {"enabled": True, "trades": 25, "avg_r": -0.3, "winrate": 0.3}}
    o = await StrategyAgent().run(c)
    assert o.stance is Stance.BLOCK and o.data["disable"]
    c.strategy_stats = {"breakout": {"enabled": True, "trades": 12, "avg_r": 0.3, "winrate": 0.55}}
    assert (await StrategyAgent().run(c)).data["size_mult"] == 1.3


# ---- exit --------------------------------------------------------------------------

def managed(now, **kw):
    return {"side": "buy", "entry": "100", "initial_stop": "98", "stop_loss": "98",
            "opened_at": (now - timedelta(minutes=30)).isoformat()} | kw


async def test_exit_breakeven_and_trail(btc, now):
    c = ctx_for(btc, now, bars_from([100 + i * 0.01 for i in range(59)] + [102.2], spread=0.2),
                managed=managed(now))
    o = await ExitAgent().run(c)
    assert o.data["action"] == "move_stop" and D(o.data["stop_loss"]) == D("100.1")
    c.bars["5m"] = bars_from([100 + i * 0.01 for i in range(59)] + [104.0], spread=0.2)
    o = await ExitAgent().run(c)
    assert o.data["action"] == "move_stop" and D(o.data["stop_loss"]) > D("100.1")


async def test_exit_time_stop(btc, now):
    c = ctx_for(btc, now, bars_from([100.0] * 60), managed=managed(now, opened_at=(now - timedelta(hours=5))
                                                                   .isoformat()))
    o = await ExitAgent().run(c)
    assert o.data["action"] == "close" and o.data["reason"] == "time_stop"


# ---- news --------------------------------------------------------------------------

RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>Major exchange hack drains bitcoin hot wallet</title><link>https://x/1</link>
<pubDate>Tue, 15 Dec 2026 11:50:00 GMT</pubDate></item>
<item><title>Solana validators upgrade client</title><link>https://x/2</link>
<pubDate>Tue, 15 Dec 2026 09:00:00 GMT</pubDate></item>
</channel></rss>"""


def test_parse_rss_and_keywords():
    items = parse_rss("t", RSS)
    assert len(items) == 2 and items[0].ts == datetime(2026, 12, 15, 11, 50, tzinfo=UTC)
    assert keyword_relevance(items[0], "BTCUSDT") == (True, True)
    assert keyword_relevance(items[1], "BTCUSDT") == (False, False)


async def test_news_blocks_fresh_high_impact(btc, now):
    c = ctx_for(btc, now, news=parse_rss("t", RSS))
    o = await NewsAgent(None).run(c)
    assert o.stance is Stance.BLOCK and "hack" in o.rationale
    c.news = [NewsItem(ts=now - timedelta(hours=1), source="t", title="Bitcoin hack fears fade", url="")]
    assert (await NewsAgent(None).run(c)).stance is not Stance.BLOCK
    c.news = []
    assert (await NewsAgent(None).run(c)).confidence == 0


# ---- llm ---------------------------------------------------------------------------

def test_llm_cost():
    assert cost_usd("claude-opus-5-5", 1_000_000, 100_000) == D("6")


async def test_llm_disabled_without_key():
    class R:
        async def get(self, k):
            return None
    llm = LLMClient(R(), None, "claude-opus-5-5", D("5"))
    assert not llm.configured
    assert await llm.structured("news", "s", "p", type(None)) is None  # type: ignore[arg-type]


@pytest.fixture
def anyio_backend():
    return "asyncio"


# ---- new strategies ----------------------------------------------------------------

def _day_bars(closes, start=86400 * 20000, spread=0.3, vol=10.0):
    return [Bar(ts=b.ts + start, open=b.open, high=b.high, low=b.low, close=b.close, volume=b.volume)
            for b in bars_from(closes, spread=spread, vol=vol)]


async def test_entry_liquidation_fade_long(btc, now):
    closes = [100 - i * 0.1 for i in range(70)]  # sell-off into a cascade
    bars = bars_from(closes, spread=0.3)
    low = min(b.low for b in bars)
    bars.append(Bar(ts=70 * 300, open=93.0, high=93.4, low=low - 1.0, close=93.3, volume=40))  # absorption wick
    c = ctx_for(btc, now, bars, liquidations={"sell": D("3000000")})
    c.states["1h"] = state(Regime.TREND_DOWN, [Level(99.0, "resistance", 3)])
    o = await EntryAgent().run(c)
    assert o.stance is Stance.LONG and o.strategy == "liquidation_fade"
    assert o.levels.stop_loss < D(str(low - 1.0))
    c.opinions["entry"] = o
    rm = await RiskManagerAgent().run(c)  # the cascade check does not veto the fade itself
    assert next(x for x in rm.data["checks"] if x["rule"] == "liquidation_cascade")["passed"]


async def test_entry_funding_reversal_short(btc, now):
    closes = [100.0] * 60 + [100 + i * 1.0 for i in range(1, 11)]  # sharp rally, stretched from EMA21
    bars = bars_from(closes, spread=0.3)
    bars.append(Bar(ts=71 * 300, open=110.2, high=111.0, low=108.0, close=108.2, volume=10))  # bearish reversal
    c = ctx_for(btc, now, bars, derivatives={"funding_rate": "0.0008"})
    c.states["1h"] = state(Regime.RANGE, [Level(100.0, "support", 3)])
    o = await EntryAgent().run(c)
    assert o.stance is Stance.SHORT and o.strategy == "funding_reversal"
    assert o.levels.stop_loss > D("111")
    c.derivatives = {"funding_rate": "0.0001"}
    assert (await EntryAgent().run(c)).strategy != "funding_reversal"
    c.derivatives = {"funding_rate": "0.0008", "funding_avg": 0.0002}  # one venue only: not a crowd extreme
    assert (await EntryAgent().run(c)).strategy != "funding_reversal"


async def test_entry_session_breakout_london(btc, now):
    # 5m bars from 00:00 UTC; London opens 07:00 = bar 84, opening range is bars 84..89
    closes = [100 + 0.2 * math.sin(i / 2) for i in range(95)]
    bars = _day_bars(closes, spread=0.2)
    day = bars[0].ts
    bars.append(Bar(ts=day + 95 * 300, open=100.1, high=101.6, low=100.0, close=101.5, volume=30))
    c = ctx_for(btc, now, bars)
    c.states["1h"] = state(Regime.RANGE, [Level(110.0, "resistance", 3)])
    o = await EntryAgent().run(c)
    assert o.stance is Stance.LONG and o.strategy == "session_breakout"
    assert "Лондон" in o.rationale


async def test_entry_vwap_reversion_long(btc, now):
    closes = [100 + 1.5 * math.sin(i / 2) for i in range(70)]
    bars = _day_bars(closes, spread=0.2)
    bars.append(Bar(ts=bars[-1].ts + 300, open=97.8, high=98.2, low=97.5, close=98.0, volume=10))  # wick below band
    c = ctx_for(btc, now, bars)
    c.states["1h"] = state(Regime.RANGE)
    o = await EntryAgent().run(c)
    assert o.stance is Stance.LONG and o.strategy == "vwap_reversion"
    assert o.levels.take_profit > o.levels.entry


# ---- news feed poller ---------------------------------------------------------------

POLL_RSS = (b'<rss><channel><item><title>BTC ETF inflows</title><link>https://x/1</link>'
       b'<pubDate>Tue, 15 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>')


async def test_feed_poller_backs_off_on_429_and_keeps_headlines():
    import httpx
    from swarm_core.news.feeds import BACKOFF_START_S, FeedPoller

    calls = {"n": 0}
    mode = {"status": 200}

    def handler(req):
        calls["n"] += 1
        if mode["status"] == 429:
            return httpx.Response(429, headers={"Retry-After": "1200"})
        return httpx.Response(200, content=POLL_RSS, headers={"ETag": "v1"})

    now = {"t": 1000.0}
    p = FeedPoller({"coindesk": "https://feed/rss"}, clock=lambda: now["t"])
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        items, failed = await p.poll(c)
        assert len(items) == 1 and not failed
        mode["status"] = 429
        items, failed = await p.poll(c)
        assert failed == ["coindesk"] and len(items) == 1  # cached headline survives the throttle
        n = calls["n"]
        now["t"] += BACKOFF_START_S  # still inside Retry-After (1200 s): no request goes out
        items, failed = await p.poll(c)
        assert calls["n"] == n and failed == ["coindesk"] and len(items) == 1
        mode["status"] = 200
        now["t"] += 1200
        items, failed = await p.poll(c)
        assert calls["n"] == n + 1 and not failed and p.state["coindesk"].backoff_s == 0
