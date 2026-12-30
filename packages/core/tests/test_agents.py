import math
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from swarm_core.agents.base import AgentContext, AgentOpinion, Levels, NewsItem, Stance
from swarm_core.agents.engine import consensus, run_pipeline
from swarm_core.agents.entry import EntryAgent
from swarm_core.agents.exit import ExitAgent, near_target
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


HTF_UP = {"day_close": 110.0, "day_sma100": 100.0, "h4_close": 110.0, "h4_ema55": 100.0}
HTF_DOWN = {"day_close": 90.0, "day_sma100": 100.0, "h4_close": 90.0, "h4_ema55": 100.0}


def state(regime, levels=(), close=100.0, ema_fast=None):
    return MarketState(close=close, ema_fast=close if ema_fast is None else ema_fast, ema_slow=close, atr=1,
                       atr_pct=0.01, atr_pct_rank=0.5, atr_vs_median=1, adx=30, regime=regime, levels=list(levels))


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
    def ctx(m5=Regime.TREND_UP, htf=HTF_UP, m15_fast=130.0):
        c = ctx_for(btc, now, bars, htf=htf)
        c.states["1h"] = state(Regime.TREND_UP, [Level(150.0, "resistance", 3)], close=134.0, ema_fast=130.0)
        c.states["15m"] = state(Regime.TREND_UP, close=134.0, ema_fast=m15_fast)
        c.states["5m"] = state(m5, close=134.5)
        return c

    o = await EntryAgent().run(ctx())
    assert o.stance is Stance.LONG and o.strategy == "trend_pullback"
    assert o.levels.entry - o.levels.stop_loss >= D("2")  # at least 2 ATR of the 1h bar (ATR = 1)
    assert 4.9 < o.levels.rr < 5.1
    c = ctx()
    c.opinions["entry"] = o
    c.setup_risk_mult = D("0.25")
    rm = await RiskManagerAgent().run(c)
    assert rm.stance is Stance.INFO and rm.data["risk_usd"] == "25.00"
    c.setup_risk = {"trend_pullback": D("0.1")}  # a weak setup trades at the minimum risk
    assert (await RiskManagerAgent().run(c)).data["risk_usd"] == "10.00"
    c.setup_risk = {"breakout": D("0.1")}  # other setups keep the common share
    assert (await RiskManagerAgent().run(c)).data["risk_usd"] == "25.00"
    c.setup_max_cost_r = {"trend_pullback": D("0.25")}  # stop of >= 2 ATR: costs are a small share
    assert (await RiskManagerAgent().run(c)).stance is Stance.INFO
    c.setup_max_cost_r = {"trend_pullback": D("0.0001")}  # costs above the cap -> no trade
    vetoed = await RiskManagerAgent().run(c)
    assert vetoed.stance is Stance.BLOCK and any(x["rule"] == "cost_to_risk" and not x["passed"]
                                                 for x in vetoed.data["checks"])
    # 2026-12-16: lagging 1h/15m trend while a faster or a slower timeframe already disagrees
    for bad in (ctx(m5=Regime.TREND_DOWN), ctx(htf=HTF_DOWN), ctx(htf=None), ctx(m15_fast=135.0)):
        assert (await EntryAgent().run(bad)).strategy != "trend_pullback"


async def test_entry_breakout_has_a_wide_stop_and_a_far_target(btc, now):
    """Until 22.12.2026 the stop sat 0.5 ATR of a 5m bar behind the level and lost on every coin of the history."""
    up = bars_from([100 + 0.1 * math.sin(i) for i in range(70)], spread=0.1)
    up.append(Bar(ts=70 * 300, open=100.1, high=100.9, low=100.0, close=100.8, volume=40))
    down = bars_from([100 + 0.1 * math.sin(i) for i in range(70)], spread=0.1)
    down.append(Bar(ts=70 * 300, open=99.9, high=100.0, low=99.1, close=99.2, volume=40))
    for bars, level, side in ((up, 100.5, 1), (down, 99.5, -1)):
        c = ctx_for(btc, now, bars)
        c.states["1h"] = state(Regime.RANGE, [Level(level, "resistance", 3)])
        o = await EntryAgent().run(c)
        assert o.strategy == "breakout" and o.stance is (Stance.LONG if side > 0 else Stance.SHORT)
        assert side * (o.levels.entry - o.levels.stop_loss) == pytest.approx(D(2), abs=D("0.2"))  # 2 ATR of the 1h bar
        assert 4.9 < o.levels.rr < 5.1
        c.opinions["entry"] = o
        rm = await RiskManagerAgent().run(c)
        assert next(x for x in rm.data["checks"] if x["rule"] == "stop_distance")["passed"]


async def test_entry_wide_short_keeps_its_target_above_zero(btc, now):
    bars = bars_from([100 + 0.1 * math.sin(i) for i in range(70)], spread=0.1)
    bars.append(Bar(ts=70 * 300, open=99.9, high=100.0, low=99.1, close=99.2, volume=40))
    c = ctx_for(btc, now, bars)
    # a crash: 2 ATR is a quarter of the price, five times that is more than all of it
    c.states["1h"] = replace(state(Regime.RANGE, [Level(99.5, "support", 3)]), atr=12)
    o = await EntryAgent().run(c)
    assert o.stance is Stance.SHORT and o.levels.take_profit == pytest.approx(D("14.88"), abs=D("0.1"))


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
    assert o.stance is Stance.INFO and D(o.data["qty"]) == D("31.847")  # 100 USD / (3 stop + 0.14 fees and slippage)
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
    assert (await HedgeAgent().run(c)).stance is Stance.BLOCK  # an agent setup never doubles a correlated bet
    c.opinions["entry"] = op("entry", Stance.LONG, levels=LV, strategy="lab:js_donchian_stop")
    o = await HedgeAgent().run(c)
    assert 0.7 < o.data["size_mult"] < 0.72  # as much risk open in the same move: 1 / sqrt(1 + 1)
    c.positions = [{"key": "binance:ETHUSDT", "qty": "1", "risk": 0.25}]
    assert 0.89 < (await HedgeAgent().run(c)).data["size_mult"] < 0.9
    c.positions = [{"key": "binance:ETHUSDT", "qty": "1", "risk": 0.0}]  # its stop is at breakeven
    assert (await HedgeAgent().run(c)).data["size_mult"] == 1.0
    c.positions = [{"key": "binance:ETHUSDT", "qty": "-1"}]
    o = await HedgeAgent().run(c)
    assert o.data["size_mult"] == 1.0 and o.data["hedges_existing"]


async def test_strategy_agent_leaves_lab_strategies_to_their_test(btc, now):
    c = ctx_for(btc, now)
    c.opinions["entry"] = op("entry", Stance.LONG, levels=LV, strategy="lab:js_donchian_stop")
    c.strategy_stats = {"lab:js_donchian_stop": {"enabled": True, "trades": 25, "avg_r": -0.3, "winrate": 0.2}}
    o = await StrategyAgent().run(c)
    assert o.stance is Stance.INFO and o.data["size_mult"] == 1.0 and "disable" not in o.data


async def test_strategy_agent_blocks_losing(btc, now):
    c = ctx_for(btc, now)
    c.opinions["entry"] = op("entry", Stance.LONG, levels=LV, strategy="breakout")
    c.strategy_stats = {"breakout": {"enabled": True, "trades": 25, "avg_r": -0.3, "winrate": 0.3}}
    o = await StrategyAgent().run(c)
    assert o.stance is Stance.BLOCK and o.data["disable"]
    c.strategy_stats = {"breakout": {"enabled": True, "trades": 12, "avg_r": 0.3, "winrate": 0.55}}
    assert (await StrategyAgent().run(c)).data["size_mult"] == 1.3


async def test_stop_cooldown_for_agent_setups_only(btc, now):
    c = ctx_for(btc, now)
    c.opinions["entry"] = op("entry", Stance.SHORT, levels=LV, strategy="liquidation_fade")
    c.recent_stops = [{"symbol": "BTCUSDT", "side": "short", "age_s": 300}]  # BTC short stopped 5 min ago
    assert (await StrategyAgent().run(c)).stance is Stance.BLOCK
    c.recent_stops = [{"symbol": "BTCUSDT", "side": "long", "age_s": 300}]
    assert (await StrategyAgent().run(c)).stance is Stance.INFO
    c.recent_stops = [{"symbol": s, "side": "short", "age_s": 3 * 3600} for s in ("SOLUSDT", "ETHUSDT")]
    assert (await StrategyAgent().run(c)).stance is Stance.BLOCK  # the market runs over this side
    c.opinions["entry"] = op("entry", Stance.SHORT, levels=LV, strategy="lab:js_dual_thrust")
    assert (await StrategyAgent().run(c)).stance is Stance.INFO


async def test_risk_manager_accepts_wide_lab_stop(btc, now):
    bars = bars_from([100 + 0.1 * math.sin(i) for i in range(60)], spread=0.1)  # 5m ATR is tiny
    c = ctx_for(btc, now, bars)
    lv = Levels(entry=D("100"), stop_loss=D("90"), take_profit=D("200"))
    c.opinions["entry"] = op("entry", Stance.LONG, levels=lv, strategy="lab:js_turtle_trend")
    assert (await RiskManagerAgent().run(c)).stance is Stance.INFO
    c.opinions["entry"] = op("entry", Stance.LONG, levels=lv, strategy="trend_pullback")
    assert (await RiskManagerAgent().run(c)).stance is Stance.BLOCK


async def test_lab_short_target_stays_positive(btc, now):
    c = ctx_for(btc, now, bars_from([659.0] * 70))
    c.states["1h"] = state(Regime.TREND_DOWN)
    c.lab = {"signals": [{"strategy": "js_turtle_trend", "signal": "SHORT", "entry": 652.0, "stop_loss": 842.0,
                          "take_profit": -1248.0, "target_is_runner": True}]}
    o = await EntryAgent().run(c)  # ZECUSDT 2026-12-17: Bybit answered "take_profit_x invalid"
    assert o.stance is Stance.SHORT and D("80") < o.levels.take_profit < D("110") and o.levels.rr > D("2.5")


def test_good_streak_never_exceeds_risk_budget():
    ops = [op("market_analyst", Stance.LONG), op("entry", Stance.LONG, levels=LV, strategy="trend_pullback"),
           op("strategy", Stance.INFO, data={"size_mult": 1.4}),
           op("risk_manager", Stance.INFO, data={"qty": "0.050"})]
    assert consensus(ops, D("0.001")).qty == D("0.050")


# ---- exit --------------------------------------------------------------------------

def managed(now, **kw):
    return {"side": "buy", "entry": "100", "initial_stop": "98", "stop_loss": "98",
            "opened_at": (now - timedelta(minutes=30)).isoformat()} | kw


async def test_exit_breakeven_and_trail(btc, now):
    c = ctx_for(btc, now, bars_from([100 + i * 0.01 for i in range(59)] + [102.2], spread=0.2),
                managed=managed(now))
    o = await ExitAgent().run(c)
    fee, be = btc.fee_taker, D(o.data["stop_loss"])
    assert o.data["action"] == "move_stop" and D(100) < be < D("100.3")
    assert be * (1 - fee - D("0.0002")) - D(100) * (1 + fee) >= 0  # both fees and slippage are paid
    c.managed = managed(now, stop_loss=str(be))
    assert (await ExitAgent().run(c)).data["action"] == "hold"  # sent once
    c.managed = managed(now)
    c.bars["5m"] = bars_from([100 + i * 0.01 for i in range(59)] + [104.0], spread=0.2)
    o = await ExitAgent().run(c)
    assert o.data["action"] == "move_stop" and D(o.data["stop_loss"]) > D("100.1")


def exit_case(btc, now, close, entry, stop, **kw):
    """XRP-like prices: a coarse tick and a stop closer than the round-trip costs would like."""
    inst = btc.model_copy(update={"tick_size": D("0.0001"), "fee_taker": D("0.00055")})
    c = ctx_for(btc, now, bars_from([float(entry)] * 59 + [close], spread=0.0004),
                managed=managed(now, entry=entry, initial_stop=stop, **{"stop_loss": stop} | kw))
    c.instrument = inst
    return c


async def test_exit_breakeven_pays_the_fees_and_is_sent_once(btc, now):
    # 17.12 XRP: the stop went to 0.7735 again and again, and closing there lost 25 USD in fees
    c = exit_case(btc, now, 0.7765, "0.7734", "0.771")
    o = await ExitAgent().run(c)
    assert o.data["action"] == "move_stop" and D(o.data["stop_loss"]) == D("0.7745")
    c.managed["stop_loss"] = "0.774500000000"
    assert (await ExitAgent().run(c)).data["action"] == "hold"
    c = exit_case(btc, now, 0.7703, "0.7734", "0.7758", side="sell")
    o = await ExitAgent().run(c)
    assert o.data["action"] == "move_stop" and D(o.data["stop_loss"]) == D("0.7723")


async def test_exit_keeps_the_stop_when_breakeven_is_beyond_the_price(btc, now):
    c = exit_case(btc, now, 0.7742, "0.7734", "0.7727")  # +1.1R, but that does not cover the costs yet
    assert (await ExitAgent().run(c)).data["action"] == "hold"


async def test_exit_trail_moves_in_steps_and_never_back(btc, now):
    c = exit_case(btc, now, 0.79, "0.7734", "0.769")
    first = D((await ExitAgent().run(c)).data["stop_loss"])
    assert first > D("0.7745")
    for cur, action in ((first, "hold"), (first - D("0.0001"), "hold"), (first - D("0.001"), "move_stop"),
                        (first + D("0.001"), "hold")):
        c.managed["stop_loss"] = str(cur)
        assert (await ExitAgent().run(c)).data["action"] == action, cur


async def test_exit_holds_a_breakout_only_when_it_was_opened_with_the_far_target(btc, now):
    bars = bars_from([100 + i * 0.01 for i in range(59)] + [104.0], spread=0.2)
    for tp, action in (("110", "hold"), ("104.5", "move_stop")):  # the second one was opened under the old rules
        c = ctx_for(btc, now, bars, managed=managed(now, strategy="breakout", take_profit=tp))
        assert (await ExitAgent().run(c)).data["action"] == action, tp


@pytest.mark.parametrize("strategy", ["trend_pullback", "lab:donchian_breakout", "range_reversion"])
async def test_exit_takes_part_early_once(btc, now, strategy):
    early = {"early_take": {"r": "2", "part": "0.5"}, "strategy": strategy, "take_profit": "110"}
    flat = [100 + i * 0.01 for i in range(59)]
    c = ctx_for(btc, now, bars_from(flat + [104.1], spread=0.2), managed=managed(now, **early))
    o = await ExitAgent().run(c)
    assert (o.data["action"], o.data["part"]) == ("reduce", "0.5")
    # already sent; opened before the rule; its own target is as close
    for kw in ({"early_done": True}, {"early_take": None}, {"take_profit": "104.1"}):
        c.managed = managed(now, **early | kw)
        assert (await ExitAgent().run(c)).data["action"] != "reduce", kw
    c.managed = managed(now, **early)
    c.bars["5m"] = bars_from(flat + [103.9], spread=0.2)
    assert (await ExitAgent().run(c)).data["action"] != "reduce"


async def test_lab_exit_signal_wins_over_the_early_take(btc, now):
    c = ctx_for(btc, now, bars_from([100.0] * 59 + [105.0], spread=0.2), managed=managed(
        now, strategy="lab:turtle", take_profit="120", early_take={"r": "2", "part": "0.5"}))
    c.lab = {"exit": {"action": "close", "reason": "сигнал выхода стратегии"}}
    assert (await ExitAgent().run(c)).data["action"] == "close"


def test_near_target_moves_only_farther_targets():
    lv = Levels(entry=D("100"), stop_loss=D("98.03"), take_profit=D("110"))
    assert near_target(lv, D(2), D("0.1")).take_profit == D("103.9")
    short = Levels(entry=D("100"), stop_loss=D("102"), take_profit=D("80"))
    assert near_target(short, D(2), D("0.1")).take_profit == D("96.0")
    close = Levels(entry=D("100"), stop_loss=D("98"), take_profit=D("103"))
    assert near_target(close, D(2), D("0.1")) == close


async def test_exit_lets_trend_setups_run(btc, now):
    bars = bars_from([100 + i * 0.01 for i in range(59)] + [104.0], spread=0.2)
    c = ctx_for(btc, now, bars, managed=managed(now, strategy="trend_pullback", take_profit="110"))
    assert (await ExitAgent().run(c)).data["action"] == "hold"  # tested with stop and 5R target only
    c.managed = managed(now, strategy="trend_pullback", take_profit="104.5", fixed_target=True)
    assert (await ExitAgent().run(c)).data["action"] == "hold"  # 2R for the whole trade is the plan
    c.managed = managed(now, strategy="trend_pullback", take_profit="104.5")  # opened under the old rules
    assert (await ExitAgent().run(c)).data["action"] == "move_stop"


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
    bars.append(Bar(ts=70 * 300, open=93.0, high=93.4, low=low - 1.0, close=92.6, volume=40))  # climax
    c = ctx_for(btc, now, list(bars), liquidations={"sell": D("3000000")})
    c.states["1h"] = state(Regime.TREND_DOWN, [Level(99.0, "resistance", 3)])
    bars[-1] = Bar(ts=70 * 300, open=93.0, high=93.4, low=low - 1.0, close=93.3, volume=40)
    c.bars["5m"] = list(bars)
    assert (await EntryAgent().run(c)).strategy != "liquidation_fade"  # a wick on the climax bar is not enough
    bars.append(Bar(ts=71 * 300, open=93.0, high=93.8, low=92.9, close=93.7, volume=20))  # whole climax bought back
    c.states["5m"] = state(Regime.TREND_DOWN)  # 5m still trends down and the close is under EMA21: wait
    c.bars["5m"] = list(bars)
    assert (await EntryAgent().run(c)).strategy != "liquidation_fade"
    bars[-1] = Bar(ts=71 * 300, open=93.0, high=95.2, low=92.9, close=95.0, volume=20)
    c.bars["5m"] = list(bars)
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
    c = ctx_for(btc, now, bars, htf=HTF_UP)
    c.states["1h"] = state(Regime.RANGE, [Level(110.0, "resistance", 3)], ema_fast=99.0)
    c.states["15m"] = state(Regime.TREND_UP, ema_fast=99.0)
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


async def test_lab_limit_signal_keeps_its_levels_and_quarter_risk(btc, now):
    c = ctx_for(btc, now, bars_from([100.0 + 0.2 * math.sin(i) for i in range(70)], spread=0.2))
    c.states["1h"] = state(Regime.RANGE)
    sig = {"strategy": "sa_msb_ob_cf", "signal": "LONG", "entry": 99.0, "stop_loss": 98.0, "take_profit": 100.0,
           "order_kind": "limit", "valid_until": now.isoformat(), "risk_mult": 0.25}
    c.lab = {"signals": [sig]}
    o = await EntryAgent().run(c)
    assert o.stance is Stance.LONG and o.levels.entry == D("99") and o.levels.take_profit == D("100")
    c.opinions["entry"] = o
    r = await RiskManagerAgent().run(c)  # 1R target: R:R check waived for the tested limit strategy
    assert r.stance is not Stance.BLOCK
    c2 = ctx_for(btc, now, c.bars["5m"])
    c2.states["1h"] = state(Regime.RANGE)
    c2.opinions["entry"] = op("entry", Stance.LONG, levels=o.levels, strategy="lab:sa_msb_ob_cf",
                              data={"lab": sig | {"risk_mult": 1.0}})
    full = await RiskManagerAgent().run(c2)
    assert D(r.data["qty"]) * 4 == pytest.approx(D(full.data["qty"]), rel=D("0.01"))


# ---- decision bookkeeping when an event was missed ------------------------------------------------

def test_pending_ttl_covers_a_long_resting_limit():
    from datetime import UTC, datetime, timedelta

    from services.agents.main import pending_ttl

    now = datetime(2026, 12, 18, 12, tzinfo=UTC)
    assert pending_ttl(None, now) == 3600
    assert pending_ttl((now - timedelta(minutes=5)).isoformat(), now) == 3600  # already over
    assert pending_ttl((now + timedelta(hours=8)).isoformat(), now) == 9 * 3600


class _Sess:
    def __init__(self, decisions, positions, orders):
        self.d, self.p, self.o = decisions, positions, orders
        self.committed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def scalars(self, q):
        rows = self.d

        class R:
            def all(self):
                return rows
        return R()

    async def scalar(self, q):
        ent = q.column_descriptions[0]["entity"].__name__
        crit = str(q.compile(compile_kwargs={"literal_binds": True}))
        if ent == "PositionRow":
            return next((p for p in self.p if str(p.decision_id).replace("-", "") in crit.replace("-", "")), None)
        return next((o for o in self.o if f"'{o.client_order_id}'" in crit), None)

    async def commit(self):
        self.committed = True


async def test_reconcile_books_missed_closes_adopts_fills_and_expires_limits():
    import uuid
    from datetime import UTC, datetime, timedelta
    from decimal import Decimal as D

    from swarm_core.db.models import DecisionRow, OrderRow, PositionRow

    from services.agents.main import AgentsService

    now = datetime(2026, 12, 18, 12, tzinfo=UTC)

    def dec(coid, status, sym):
        return DecisionRow(id=uuid.uuid4(), ts=now - timedelta(hours=3), venue="bybit", symbol=sym, timeframe="5m",
                           trigger_type="candle", status=status, client_order_id=coid, strategy_code="breakout")

    closed, filled, unfilled = dec("c1", "executed", "BTCUSDT"), dec("c2", "submitted", "ETHUSDT"), \
        dec("c3", "submitted", "SOLUSDT")
    pos = [PositionRow(decision_id=closed.id, venue="bybit", symbol="BTCUSDT", side="buy", qty=D("2"),
                       avg_entry=D("100"), stop_loss=D("100"), realized_pnl=D("12"), fees=D("2"),
                       opened_at=now - timedelta(hours=2), closed_at=now - timedelta(hours=1)),
           PositionRow(decision_id=filled.id, venue="bybit", symbol="ETHUSDT", side="sell", qty=D("1"),
                       avg_entry=D("50"), stop_loss=D("52"), take_profit=D("44"), realized_pnl=D("0"), fees=D("0"),
                       opened_at=now - timedelta(hours=2))]
    orders = [OrderRow(client_order_id="c1", stop_loss=D("95"), status="filled", filled_qty=D("4")),
              OrderRow(client_order_id="c2", stop_loss=D("52"), status="filled"),
              OrderRow(client_order_id="c3", stop_loss=D("10"), status="canceled")]
    svc = AgentsService.__new__(AgentsService)
    sess = _Sess([closed, filled, unfilled], pos, orders)
    svc.Session = lambda: sess
    store = {"agents:managed:bybit:BTCUSDT": None}

    class Bus:
        async def get_json(self, k):
            return store.get(k)

        async def set_json(self, k, v, ex=None):
            store[k] = v
    svc.bus = Bus()
    done = await svc.reconcile_decisions(now)
    assert done == {"closed": 1, "adopted": 1, "expired": 1} and sess.committed
    # BTC: closed while the managed key held another decision -> booked from the position; half was closed before,
    # so R counts the 4 it was opened with, on the first stop
    assert closed.status == "closed" and closed.realized_pnl == D("10") and closed.r_multiple == D("0.5")
    m = store["agents:managed:bybit:ETHUSDT"]  # ETH: filled after the pending key expired -> managed now
    assert filled.status == "executed" and m["decision_id"] == str(filled.id) and m["initial_stop"] == "52"
    assert unfilled.status == "expired"  # SOL: the limit ended without a fill


async def test_inflight_orders_count_as_positions_for_the_hedge_agent():
    from services.agents.main import AgentsService

    svc = AgentsService.__new__(AgentsService)
    svc.venue = "bybit"
    store = {"agents:pending:a": {"venue": "bybit", "symbol": "SOLUSDT", "side": "buy"},
             "agents:pending:b": {"venue": "bybit", "symbol": "ETHUSDT", "side": "sell"},
             "agents:pending:c": {"venue": "binance", "symbol": "XRPUSDT", "side": "buy"}}

    class R:
        async def scan_iter(self, match):
            for k in store:
                yield k.encode()

    class Bus:
        r = R()

        async def get_json(self, k):
            return store.get(k)
    svc.bus = Bus()
    held = [{"key": "bybit:ETHUSDT", "qty": "-2"}]  # already filled: not counted twice
    assert await svc.inflight(held) == [{"key": "bybit:SOLUSDT", "qty": "1", "inflight": True}]


def test_fill_gaps_adds_flat_bars_at_previous_close():
    import pandas as pd
    from swarm_core.lab.live import fill_gaps

    idx = pd.to_datetime([0, 300, 900, 1200], unit="s", utc=True)  # the 600 s bar is missing
    df = pd.DataFrame({"open": [1, 2, 4, 5], "high": [1, 2, 4, 5], "low": [1, 2, 4, 5], "close": [1.0, 2.0, 4.0, 5.0],
                       "volume": [1.0] * 4, "buy_volume": [0.5] * 4}, index=idx)
    out, added = fill_gaps(df, pd.Timedelta(minutes=5))
    assert added == 1 and len(out) == 5
    gap = out.loc[pd.Timestamp(600, unit="s", tz="UTC")]
    assert gap["open"] == gap["close"] == 2.0 and gap["volume"] == 0.0
    assert fill_gaps(out, pd.Timedelta(minutes=5))[1] == 0


async def test_lab_5m_history_survives_a_hole_in_the_venue_data():
    import pandas as pd

    from services.agents.main import AgentsService

    now = datetime(2026, 12, 19, 12, 0, 30, tzinfo=UTC)
    end = pd.Timestamp(now).floor("5min") - pd.Timedelta(minutes=5)
    idx = pd.date_range(end - pd.Timedelta(hours=10), end, freq="5min")
    idx = idx.delete(40)  # one bar the venue never printed
    rest = pd.DataFrame({"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 1.0, "buy_volume": 0.0},
                        index=idx)
    svc = AgentsService.__new__(AgentsService)
    svc._lab_5m, svc._lab_failed, svc._lab_beat = {}, {}, {}

    async def fetch(symbol, tf, start):
        return rest
    svc.lab_fetch = fetch
    df = await svc.lab_history_5m("BTCUSDT", now, [])
    assert df is not None and len(df) == len(idx) + 1  # used to be None until the hole aged out (20 days)
    assert svc._lab_5m["BTCUSDT"] is df


async def test_lab_heartbeat_logs_counts_hourly():
    from services.agents.main import AgentsService

    store = {}

    class R:
        async def set(self, k, v, ex=None):
            store[k] = v

    class Bus:
        r = R()
        events = []

        async def publish(self, stream, data, kind=None, **kw):
            self.events.append(kind)
    svc = AgentsService.__new__(AgentsService)
    svc.bus, svc._lab_beat, svc._lab_beat_at, svc._lab_round = Bus(), {}, None, None
    t0 = datetime(2026, 12, 19, 12, tzinfo=UTC)
    await svc.lab_heartbeat(t0)
    svc.lab_note("hold", "js_dual_thrust")
    svc.lab_note("hold", "js_dual_thrust")
    await svc.lab_heartbeat(t0 + timedelta(minutes=30))
    assert "lab:heartbeat" not in store
    await svc.lab_heartbeat(t0 + timedelta(hours=1))
    assert '"js_dual_thrust:hold": 2' in store["lab:heartbeat"] and svc._lab_beat == {}
    assert Bus.events == ["lab_heartbeat"]  # the hourly line of the dashboard journal
