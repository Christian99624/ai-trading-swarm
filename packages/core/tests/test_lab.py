"""Strategy Lab: fill model, metrics, verdicts, no-lookahead for every strategy, live adapter and agents."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest
from swarm_core.agents.base import AgentContext, Stance
from swarm_core.agents.engine import consensus
from swarm_core.agents.entry import EntryAgent
from swarm_core.agents.exit import ExitAgent
from swarm_core.domain.models import Instrument
from swarm_core.indicators.ta import Bar
from swarm_core.lab import live
from swarm_core.lab.base import Data, ExitRules, Order, Plan, Trailing, no_bars
from swarm_core.lab.engine import Costs, TradeRec, roi_threshold, simulate
from swarm_core.lab.indicators import TF_SECONDS, align_htf, crossed_above, supertrend_dir
from swarm_core.lab.metrics import size_trades, stats, verdict
from swarm_core.lab.strategies import ALL, REGISTRY

T0 = pd.Timestamp("2024-01-01", tz="UTC")


def frame(rows: list[tuple[float, float, float, float]], tf: str = "1h") -> pd.DataFrame:
    idx = pd.date_range(T0, periods=len(rows), freq=pd.Timedelta(seconds=TF_SECONDS[tf]))
    o, h, low, c = zip(*rows, strict=True)
    return pd.DataFrame({"open": o, "high": h, "low": low, "close": c, "volume": 1.0, "buy_volume": 0.5}, index=idx)


def plan(n: int, orders: list[Order], **kw) -> Plan:
    return Plan(orders=orders, exit_long=kw.get("exl", no_bars(n)), exit_short=kw.get("exs", no_bars(n)),
                flat=kw.get("flat", no_bars(n)), tp_line=kw.get("tp_line"), max_per_group=kw.get("mpg"))


# ---------------------------------------------------------------- fill model

def test_market_fill_next_open_with_slippage_and_stop_gap():
    df = frame([(100, 101, 99, 100), (100, 102, 99, 101), (101, 101, 90, 92), (92, 93, 91, 92)])
    tr = simulate(df, plan(4, [Order(i=0, side=1, sl=95.0)]), ExitRules(), "1h", costs=Costs(0.001, 0.0, 0.001))
    t = tr[0]
    assert t.entry_time == df.index[1] and t.entry == pytest.approx(100 * 1.001)
    # stop shifted by the fill slippage (relative), hit on bar 2 at the stop (open 101 is above it)
    assert t.reason == "stop_loss" and t.exit == pytest.approx((95 + 0.1) * 0.999)
    assert t.net_per_unit == pytest.approx(t.exit - t.entry - 0.001 * t.entry - 0.001 * t.exit)


def test_stop_checked_before_target_in_the_same_bar():
    df = frame([(100, 100, 100, 100), (100, 100, 100, 100), (100, 110, 90, 100)])
    tr = simulate(df, plan(3, [Order(i=0, side=1, sl=95.0, tp=105.0)]), ExitRules(), "1h", costs=Costs.zero())
    assert tr[0].reason == "stop_loss" and tr[0].exit == 95.0


def test_limit_order_target_not_on_fill_bar_and_maker_fee():
    df = frame([(100, 100, 100, 100), (100, 100, 95, 99), (99, 104, 98, 103)])
    od = Order(i=0, side=1, kind="limit", price=96.0, sl=90.0, tp=101.0, ttl=2)
    t = simulate(df, plan(3, [od]), ExitRules(), "1h", costs=Costs(0.0005, 0.0002, 0.0002))[0]
    assert t.entry == 96.0 and t.fee_rate_in == 0.0002
    assert t.exit_time == df.index[2] and t.reason == "take_profit" and t.exit == 101.0


def test_stop_entry_gap_fills_at_open():
    df = frame([(100, 100, 100, 100), (103, 104, 102, 103), (103, 103, 103, 103)])
    t = simulate(df, plan(3, [Order(i=0, side=1, kind="stop", price=101.0, sl=95.0)]), ExitRules(), "1h",
                 costs=Costs.zero())[0]
    assert t.entry == 103.0


def test_exit_signal_next_open_and_exit_profit_only():
    n = 5
    df = frame([(100, 100, 100, 100), (100, 100, 100, 100), (100, 100, 98, 98), (98, 103, 98, 102),
                (102, 103, 101, 102)])
    exl = np.array([False, False, True, True, False])
    tr = simulate(df, plan(n, [Order(i=0, side=1)], exl=exl), ExitRules(exit_profit_only=True), "1h",
                  costs=Costs.zero())
    assert tr[0].reason == "exit_signal" and tr[0].exit_time == df.index[4] and tr[0].exit == 102


def test_roi_table_and_trailing():
    assert roi_threshold({0: 0.05, 30: 0.03, 60: 0.01}, 45) == 0.03
    df = frame([(100, 100, 100, 100)] * 2 + [(100, 104, 100, 104), (104, 104, 102.9, 103)], "15m")
    tr = simulate(df, plan(4, [Order(i=0, side=1)]), ExitRules(stoploss=0.1, roi={0: 0.05, 30: 0.03}), "15m",
                  costs=Costs.zero())
    # 15 min: needs 5% (high 104 misses); 30 min: 3% = 103, the bar opens above it -> filled at the open
    assert tr[0].reason == "roi" and tr[0].exit_time == df.index[3] and tr[0].exit == pytest.approx(104.0)
    df = frame([(100, 100, 100, 100)] * 2 + [(100, 120, 100, 119), (119, 119, 105, 106)])
    ex = ExitRules(stoploss=0.2, trailing=Trailing(positive=0.05, offset=0.1, only_offset_is_reached=True))
    t = simulate(df, plan(4, [Order(i=0, side=1)]), ex, "1h", costs=Costs.zero())[0]
    assert t.reason == "trailing_stop" and t.exit == pytest.approx(120 * 0.95)


def test_one_position_at_a_time_and_max_per_group():
    df = frame([(100, 100, 100, 100)] * 6)
    ods = [Order(i=0, side=1, group="d"), Order(i=1, side=1, group="d"), Order(i=3, side=1, group="d")]
    flat = np.array([False, False, True, False, False, True])
    tr = simulate(df, plan(6, ods, flat=flat, mpg=1), ExitRules(), "1h", costs=Costs.zero())
    assert len(tr) == 1 and tr[0].reason == "session_close"


def test_dynamic_target_follows_line():
    df = frame([(100, 100, 100, 100), (100, 100, 100, 100), (100, 101, 99, 100), (100, 103, 100, 102)])
    line = np.array([np.nan, 105.0, 102.5, 102.5])
    tr = simulate(df, plan(4, [Order(i=0, side=1, sl=90.0, dyn_tp=True)], tp_line=line), ExitRules(), "1h",
                  costs=Costs.zero())
    assert tr[0].reason == "take_profit" and tr[0].exit == 102.5


# ---------------------------------------------------------------- indicators

def test_crossed_and_htf_alignment_has_no_lookahead():
    assert crossed_above(np.array([1, 2, 3.0]), 1.5).tolist() == [False, True, False]
    ltf = frame([(i, i, i, i) for i in range(8)], "1h")
    htf = ltf.resample("4h").agg({"close": "last"})
    out = align_htf(ltf, "1h", htf, "4h", ["close"])["close"].tolist()
    assert np.isnan(out[2]) and out[3] == 3 and out[6] == 3 and out[7] == 7


def test_supertrend_direction_flips():
    up = [(100 + i, 101 + i, 99 + i, 100.5 + i) for i in range(40)]
    down = [(140 - i, 141 - i, 139 - i, 139.5 - i) for i in range(40)]
    d = supertrend_dir(frame(up + down), 10, 3)
    assert d[30] == "up" and d[-1] == "down"


# ---------------------------------------------------------------- metrics and verdicts

def _trade(day: int, pnl_r: float) -> TradeRec:
    t = T0 + pd.Timedelta(days=day)
    return TradeRec("BTCUSDT", 1, t, t, t + pd.Timedelta(hours=1), 100.0, 100.0 + pnl_r, 99.0, None, "x", 0.0, 0.0, 1)


def test_sizing_risks_one_percent_and_stats():
    trades = [_trade(i, 2.0 if i % 2 else -1.0) for i in range(40)]
    sz = size_trades(trades, "risk", 10_000)
    assert sz[0].qty == pytest.approx(100.0) and sz[0].pnl == pytest.approx(-100.0)
    st = stats(sz, 10_000, T0, T0 + pd.Timedelta(days=41))
    assert st["trades"] == 40 and st["win_rate"] == 0.5 and st["avg_rr"] == pytest.approx(2.0, rel=0.05)
    assert st["profit_factor"] > 1.9 and st["max_drawdown"] > 0


def test_verdict_rejects_and_passes():
    good = {"trades": 50, "net_pnl": 1000, "profit_factor": 1.5, "sharpe": 1.0, "max_drawdown": 0.08}
    assert verdict(good, good)[0] == "PASS"
    assert verdict(good, good | {"profit_factor": 1.05})[0] == "REJECT"
    assert verdict(good, good | {"trades": 10})[0] == "REJECT"
    assert verdict(good | {"net_pnl": -5, "profit_factor": 0.9}, good)[0] == "WATCH"
    assert verdict(good, good | {"max_drawdown": 0.15})[0] == "WATCH"


# ---------------------------------------------------------------- every strategy: no lookahead

def synthetic(days: int = 260, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    n = days * 288
    ret = rng.standard_t(4, n) * 0.0018 + 0.00002 * np.sin(np.arange(n) / 4000)
    c = 30_000 * np.exp(np.cumsum(ret))
    o = np.r_[c[0], c[:-1]]
    span = np.abs(rng.normal(0, 0.0012, n)) * c
    h, low = np.maximum(o, c) + span, np.minimum(o, c) - span
    v = rng.lognormal(3, 0.6, n)
    return pd.DataFrame({"open": o, "high": h, "low": low, "close": c, "volume": v, "buy_volume": v / 2},
                        index=pd.date_range(T0, periods=n, freq="5min"))


@pytest.fixture(scope="module")
def base() -> pd.DataFrame:
    return synthetic()


@pytest.mark.parametrize("cls", ALL, ids=lambda c: c.code)
def test_orders_do_not_depend_on_future_bars(cls, base):
    if getattr(cls, "fixed_timeframe", False):  # agent setups: slow pure-python scan, a shorter window is enough
        base = base.iloc[-20 * 288:]
    s = cls()
    full_data = Data(base)
    full = s.plan(full_data)
    df = s.frame(full_data)
    step = pd.Timedelta(seconds=TF_SECONDS[s.timeframe])
    rng = np.random.default_rng(1)
    picks = [o for o in full.orders if o.i > 50]
    for od in (rng.choice(picks, size=min(4, len(picks)), replace=False) if picks else []):
        # everything up to the close of the bar after the signal (resting stop/limit orders may use it)
        cut = df.index[min(od.i + 1, len(df) - 1)] + step
        part = s.plan(Data(base[base.index < cut]))
        same = [o for o in part.orders if o.i == od.i]
        assert same, f"{s.code}: order at {df.index[od.i]} disappears with less data"
        assert same[0].side == od.side
        if od.price is not None:
            assert same[0].price == pytest.approx(od.price, rel=1e-9)
        if od.sl is not None:
            assert same[0].sl == pytest.approx(od.sl, rel=1e-6)


def test_registry_meta_is_complete():
    assert len(REGISTRY) == len(ALL)
    for cls in ALL:
        m = cls().meta()
        assert m["summary"] and m["source"] and m["license"] and m["timeframe"] in TF_SECONDS
        assert set(m["original"]) >= {"entry", "exit", "sl_tp", "sizing", "data"}


# ---------------------------------------------------------------- live adapter and agents

def test_live_evaluate_matches_backtest_signal(base):
    s = REGISTRY["js_turtle"]()
    h1 = base.resample("1h").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum",
                                   "buy_volume": "sum"})
    full = s.plan(Data(h1, "1h"))
    df = s.frame(Data(h1, "1h"))
    od = [o for o in full.orders if o.i > 60][0]
    now = df.index[od.i] + pd.Timedelta(days=1)
    sig = live.evaluate(s, h1, "1h", now, equity=10_000)
    assert sig.signal.value == ("LONG" if od.side > 0 else "SHORT")
    assert sig.stop_loss == pytest.approx(od.sl) and sig.target_is_runner
    assert sig.qty == pytest.approx(100 / abs(sig.entry - sig.stop_loss))
    # one hour later the 1d bar has not closed again: no new signal
    later = live.evaluate(s, h1, "1h", now + pd.Timedelta(hours=1))
    assert later.bar_time == sig.bar_time


def test_live_trend_variant_matches_backtest_with_default_history(base):
    """js_turtle_trend live on LAB_HISTORY_DAYS of 1h bars gives the same signals as the full backtest."""
    from swarm_core.config.settings import Settings
    days = Settings().lab_history_days
    s = REGISTRY["js_turtle_trend"]()
    h1 = base.resample("1h").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum",
                                   "buy_volume": "sum"})
    full = s.plan(Data(h1, "1h"))
    df = s.frame(Data(h1, "1h"))
    start = df.index[0] + pd.Timedelta(days=days)
    orders = [o for o in full.orders if df.index[o.i] > start][:5]
    assert orders, "synthetic data should produce trend signals"
    for od in orders:
        now = df.index[od.i] + pd.Timedelta(days=1)
        window = h1[h1.index >= now - pd.Timedelta(days=days)]
        sig = live.evaluate(s, window, "1h", now, equity=10_000)
        assert sig.signal.value == ("LONG" if od.side > 0 else "SHORT")
        assert sig.stop_loss == pytest.approx(od.sl, rel=1e-3)  # ATR warm-up differs slightly


def _ctx(lab: dict, bars: list[Bar]) -> AgentContext:
    inst = Instrument(venue="binance", symbol="BTCUSDT", base="BTC", quote="USDT", tick_size=Decimal("0.1"),
                      lot_size=Decimal("0.001"), min_qty=Decimal("0.001"), min_notional=Decimal("5"),
                      fee_maker=Decimal("0.0002"), fee_taker=Decimal("0.0005"))
    return AgentContext(venue="binance", symbol="BTCUSDT", timeframe="5m", now=datetime.now(UTC), instrument=inst,
                        bars={"5m": bars, "1h": bars}, lab=lab)


async def test_entry_agent_takes_lab_signal_and_consensus_keeps_it():
    bars = [Bar(ts=i * 300, open=100, high=101, low=99, close=100, volume=1) for i in range(80)]
    sig = {"strategy": "js_turtle", "signal": "LONG", "entry": 200.0, "stop_loss": 190.0, "take_profit": 300.0,
           "target_is_runner": True, "reason": "test"}
    ctx = _ctx({"signals": [sig]}, bars)
    from swarm_core.agents.market_analyst import MarketAnalyst

    await MarketAnalyst().run(ctx)
    op = await EntryAgent().run(ctx)
    assert op.stance is Stance.LONG and op.strategy == "lab:js_turtle"
    assert op.levels.stop_loss == Decimal("90.0") and op.levels.take_profit == Decimal("200.0")
    from swarm_core.agents.base import AgentOpinion

    rm = AgentOpinion(agent="risk_manager", stance=Stance.INFO, confidence=1, rationale="ok", data={"qty": "1"})
    against = AgentOpinion(agent="market_analyst", stance=Stance.SHORT, confidence=1, rationale="down")
    d = consensus([against, op, rm], Decimal("0.001"))
    assert d.status == "proposed"
    assert consensus([against, op, rm], Decimal("0.001"), lab_standalone=False).status == "no_trade"


async def test_exit_agent_follows_lab_rule():
    bars = [Bar(ts=i * 300, open=100, high=101, low=99, close=100, volume=1) for i in range(80)]
    ctx = _ctx({"exit": {"action": "close", "reason": "сигнал выхода стратегии"}}, bars)
    ctx.managed = {"side": "buy", "entry": "100", "initial_stop": "95", "stop_loss": "95",
                   "opened_at": datetime.now(UTC).isoformat(), "strategy": "lab:js_turtle"}
    op = await ExitAgent().run(ctx)
    assert op.data["action"] == "close"


def test_max_open_skips_signals_over_the_position_limit():
    import pandas as pd
    from swarm_core.lab.engine import TradeRec
    from swarm_core.lab.metrics import size_trades

    t0 = pd.Timestamp("2024-01-01", tz="UTC")
    trades = [TradeRec(symbol=f"S{i}", side=1, signal_time=t0, entry_time=t0 + pd.Timedelta(minutes=i),
                       exit_time=t0 + pd.Timedelta(days=1), entry=100.0, exit=101.0, stop=99.0, target=None,
                       reason="exit_signal", fee_rate_in=0.0, fee_rate_out=0.0, bars=10) for i in range(7)]
    assert len(size_trades(trades, "risk", max_open=5)) == 5
    assert len(size_trades(trades, "risk", max_open=None)) == 7


def test_lab_symbols_per_strategy():
    from swarm_core.config.settings import Settings

    s = Settings(lab_symbols=["BTCUSDT", "ETHUSDT"], lab_strategy_symbols={"js_turtle": ["BTCUSDT", "XRPUSDT"]})
    assert s.lab_symbols_for("js_turtle") == ["BTCUSDT"]
    assert s.lab_symbols_for("js_dual_thrust") == ["BTCUSDT", "ETHUSDT"]


def test_timeframe_test_reruns_a_strategy_on_another_timeframe(base, tmp_path, monkeypatch):
    from swarm_core.lab import runner

    monkeypatch.setattr(runner.D, "load", lambda sym, tf, root=None: base)
    monkeypatch.setattr(runner, "START", base.index[0] + pd.Timedelta(days=60))
    monkeypatch.setattr(runner, "OOS_START", base.index[0] + pd.Timedelta(days=160))
    monkeypatch.setattr(runner, "END", base.index[-1])
    out = tmp_path / "r.json"
    doc = runner.backtest(["js_sma_cross"], ["BTCUSDT"], out, tf="1h")
    s = doc["strategies"][0]
    assert doc["timeframe"] == "1h" and s["timeframe"] == "1h" and s["native_timeframe"] == "3h"
    assert runner.results_path("15m").name == "results-15m.json" and runner.results_path().name == "results.json"


def test_bybit_history_loader(tmp_path, monkeypatch):
    import gzip

    from swarm_core.lab import data as D

    with gzip.open(tmp_path / "bybit-BTCUSDT-5m.csv.gz", "wt") as f:
        f.write("open_time,open,high,low,close,volume,turnover\n")
        for i in (1, 0, 1):  # unsorted, one duplicate
            f.write(f"{1704067200000 + i * 300000},100,101,99,100.5,4,400\n")
    monkeypatch.setenv("LAB_SOURCE", "bybit")
    df = D.load("BTCUSDT", "5m", tmp_path)
    assert len(df) == 2 and df.index.is_monotonic_increasing and df["buy_volume"].iloc[0] == 2
    assert (tmp_path / "bybit-BTCUSDT-5m.pkl").exists()


def test_htf_trend_uses_closed_bars_only():
    n = 24 * 130 + 10  # ends 10 hours into a day
    close = np.linspace(100, 200, n)
    df = frame([(c, c, c, c) for c in close])
    now = df.index[-1] + pd.Timedelta(hours=1)
    t = live.htf_trend(df, now)
    assert t["day_close"] == pytest.approx(close[24 * 130 - 1])  # yesterday, not the running day
    assert t["h4_close"] == pytest.approx(close[24 * 130 + 7])  # 04:00-08:00 bar, not the running one
    assert t["day_close"] > t["day_sma100"] and t["h4_close"] > t["h4_ema55"]
    assert live.htf_trend(df.iloc[-24 * 60:], now) is None


def test_stale_signal_is_not_chased():
    sig = live.LiveSignal("js_turtle_trend", live.Signal.SHORT, "t", entry=100.0, stop_loss=110.0)
    assert not live.drifted(sig, 101.0) and not live.drifted(sig, 98.0)
    assert live.drifted(sig, 104.0) and live.drifted(sig, 96.0)


def test_live_blockers_and_symbols():
    from swarm_core.lab import live_set

    ok = {c for c, k in REGISTRY.items() if live_set.blocker(k) is None}
    assert {"ft_binhv45", "js_dual_thrust", "js_donchian_stop", "js_turtle_trend", "ft_adxsma",
            "ft_volatility_stop_trend"} <= ok
    assert "js_donchian_stop" in live_set.blocker(REGISTRY["js_donchian"])
    assert live_set.blocker(REGISTRY["ft_binhv45"], "3m")
    assert live_set.history_days(REGISTRY["js_dual_thrust"], "4h", 150) == 150
    assert live_set.history_days(REGISTRY["ft_multima"], "4h", 150) > 380
    r = {"per_symbol": {s: {"out_of_sample": {"trades": 5, "net_pnl": p}} for s, p in (("A", 1), ("B", -1), ("C", 2))}}
    assert live_set.lab_symbols(r, ["A", "B"]) == ["A"]
    assert live_set.lab_symbols(r, ["B"]) == ["B"]


def test_every_addable_strategy_enters_at_market_with_a_stop(base):
    """Live trading places market orders with a stop: the dashboard offers only strategies that do the same."""
    from swarm_core.lab import live_set

    for code, cls in REGISTRY.items():
        if live_set.blocker(cls):
            continue
        plan = cls().plan(Data(base, "5m"))
        kinds = ("market", "limit") if cls.live_limits else ("market",)  # limits rest via `pending`
        assert all(o.kind in kinds for o in plan.orders) and plan.tp_line is None, code


def test_next_lab_run_is_three_in_the_morning_in_amsterdam():
    from services.lab.main import next_run

    at = lambda *a: datetime(*a, tzinfo=UTC)  # noqa: E731
    assert next_run(at(2026, 12, 17, 12, 40)) == at(2026, 12, 18, 2)
    assert next_run(at(2026, 12, 18, 1, 59)) == at(2026, 12, 18, 2)
    assert next_run(at(2026, 12, 18, 2)) == at(2026, 12, 19, 2)
    assert next_run(at(2026, 7, 1, 12)) == at(2026, 7, 2, 1)  # summer time


async def test_bybit_history_is_appended_and_checked(tmp_path):
    from types import SimpleNamespace

    from swarm_core.lab.data import load, update_bybit

    asked = []

    class Adapter:
        last = None

        async def candles(self, symbol, tf, start, end):
            asked.append(pd.Timestamp(start))
            idx = pd.date_range(start, min(pd.Timestamp(end), self.last or pd.Timestamp(end)), freq="3min")
            return [SimpleNamespace(ts=t.to_pydatetime(), open=1, high=2, low=0.5, close=1.5, volume=4) for t in idx]

    t0 = pd.Timestamp("2026-12-01", tz="UTC")
    ad = Adapter()
    df = await update_bybit(ad, "BTCUSDT", "3m", t0 + pd.Timedelta(days=5), tmp_path, 0, t0)
    assert len(asked) == 3 and (df.index[1:] - df.index[:-1] == pd.Timedelta("3min")).all()
    asked.clear()
    df = await update_bybit(ad, "BTCUSDT", "3m", t0 + pd.Timedelta(days=6), tmp_path, 0)
    assert asked == [t0 + pd.Timedelta(days=5)]  # only the new day, starting with the last stored bar
    assert len(df) == 6 * 480 + 1 and not df.index.duplicated().any() and df["buy_volume"].iloc[0] == 2
    assert len(pd.read_pickle(tmp_path / "bybit-BTCUSDT-3m.pkl")) == len(df)
    ad.last = t0 + pd.Timedelta(days=6)
    with pytest.raises(RuntimeError, match="history ends"):  # the venue did not return the new bars
        await update_bybit(ad, "BTCUSDT", "3m", t0 + pd.Timedelta(days=8), tmp_path, 0)
    assert load is not None


def test_lab_job_writes_the_same_numbers_as_the_backtest(base, tmp_path, monkeypatch):
    from swarm_core.lab import runner

    from services.lab import job

    monkeypatch.setattr(runner.D, "load", lambda sym, tf, root=None: base)
    monkeypatch.setattr(runner, "START", base.index[0] + pd.Timedelta(days=60))
    monkeypatch.setattr(runner, "OOS_START", base.index[0] + pd.Timedelta(days=160))
    monkeypatch.setattr(runner, "END", base.index[-1])
    codes = ("js_sma_cross", "js_sma_cross_stop", "ft_cluc")
    few = [REGISTRY[c] for c in codes]
    monkeypatch.setattr(job, "ALL", few)
    monkeypatch.setattr(runner, "ALL", few)
    job.stage([None, "5m", "1h"], "5m", base.index[-1], 10, 70, tmp_path, ["BTCUSDT"])
    drop = ("runtime_s",)
    for tf, name in ((None, "results.json"), ("5m", "results-5m.json"), ("1h", "results-1h.json")):
        got = json.loads((tmp_path / name).read_text())
        want = json.loads(json.dumps(runner.backtest(list(codes), ["BTCUSDT"], tf=tf)))
        strip = lambda d: {s["code"]: {k: v for k, v in s.items() if k not in drop} for s in d["strategies"]}  # noqa: E731
        assert strip(got) == strip(want), name
    monkeypatch.setenv("LAB_RESULTS_DIR", str(tmp_path))
    assert runner.results_path("1h").parent == tmp_path and runner.results_path("4h") == runner.RESULTS_PATH.with_name(
        "results-4h.json")


def test_lab_run_in_two_stages_gives_the_same_reports(base, tmp_path, monkeypatch):
    """Stage 1: lab strategies' main report; stage 2: agents' setups on coin chunks joined into it + the tests."""
    from swarm_core.lab import runner

    from services.lab import job

    monkeypatch.setattr(runner.D, "load", lambda sym, tf, root=None: base)
    monkeypatch.setattr(runner, "START", base.index[0] + pd.Timedelta(days=60))
    monkeypatch.setattr(runner, "OOS_START", base.index[0] + pd.Timedelta(days=160))
    monkeypatch.setattr(runner, "END", base.index[-1])
    codes = ("js_sma_cross", "ft_cluc", "ag_breakout")
    few = [REGISTRY[c] for c in codes]
    monkeypatch.setattr(job, "ALL", few)
    monkeypatch.setattr(runner, "ALL", few)
    syms = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]
    job.stage([None], "5m", base.index[-1], 10, 99, tmp_path, syms, agents=False)
    first = json.loads((tmp_path / "results.json").read_text())
    assert [s["code"] for s in first["strategies"]] == ["js_sma_cross", "ft_cluc"]
    job.stage([None, "1h"], "5m", base.index[-1], 5, 80, tmp_path, syms, lab=False)
    got = {s["code"]: s for s in json.loads((tmp_path / "results.json").read_text())["strategies"]}
    assert list(got) == list(codes) and "_daily" not in got["ag_breakout"]
    want = {s["code"]: s for s in json.loads(json.dumps(runner.backtest(list(codes), syms)))["strategies"]}
    for k in ("trades", "profit_factor", "net_pnl"):
        assert got["ag_breakout"]["out_of_sample"].get(k) == want["ag_breakout"]["out_of_sample"].get(k), k
    assert got["js_sma_cross"] == first["strategies"][0]  # the first stage's rows stay as they were
    tests = {s["code"]: s for s in json.loads((tmp_path / "results-1h.json").read_text())["strategies"]}
    assert set(tests) == {"js_sma_cross", "ft_cluc"}


async def test_lab_service_runs_two_stages_each_with_its_own_limit():
    import sys as _sys

    from services.lab import main as lab_main

    puts = []

    class Bus:
        async def set_json(self, key, value):
            puts.append(dict(value))

        class r:
            @staticmethod
            async def delete(key):
                return 1

    svc = lab_main.LabService.__new__(lab_main.LabService)
    svc.bus, svc.status, svc.timeout = Bus(), {}, 5
    # the fake job prints its progress; stage 2 fails, stage 1's result still counts
    svc.job = ["-c", "import sys, json; print('@' + json.dumps({'progress': 50, 'step': 'x'})); "
               "sys.exit(0 if sys.argv[1] == '1' else 3)"]
    added = []

    async def add_passed():
        added.append(1)
        return []
    svc.add_passed = add_passed
    assert _sys.executable
    await svc.run_once("user")
    steps = [p.get("step") for p in puts]
    assert "этап 1 из 2: x" in steps and "этап 2 из 2: x" in steps
    assert any(p.get("progress") == 25 for p in puts) and any(p.get("progress") == 75 for p in puts)
    assert len(added) == 2 and puts[-1]["state"] == "error" and puts[-1]["error"].startswith("этап 2:")
