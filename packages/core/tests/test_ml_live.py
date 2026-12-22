"""Live part of the ML filter and the limit-order path of sa_msb_ob_cf."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import numpy as np
import pandas as pd
import pytest
from swarm_core.lab import live as lab_live
from swarm_core.lab.base import Data
from swarm_core.lab.strategies import REGISTRY
from swarm_core.ml import features as F
from swarm_core.ml import live_filter as LF
from swarm_core.ml.tree_model import TreeModel


def walk_5m(days=40, seed=3, start="2026-10-01"):
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=days * 288, freq="5min", tz="UTC")
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.003, len(idx))))
    o = np.r_[c[0], c[:-1]]
    h = np.maximum(o, c) * (1 + rng.uniform(0, 0.002, len(idx)))
    lo = np.minimum(o, c) * (1 - rng.uniform(0, 0.002, len(idx)))
    return pd.DataFrame({"open": o, "high": h, "low": lo, "close": c, "volume": rng.uniform(5, 15, len(idx))},
                        index=idx)


def test_tree_model_matches_lightgbm():
    lgb = pytest.importorskip("lightgbm")
    rng = np.random.default_rng(1)
    X = pd.DataFrame(rng.normal(size=(1500, 4)), columns=list("abcd"))
    X[X > 2] = np.nan
    y = (X["a"].fillna(0) + rng.normal(size=1500) > 0).astype(int)
    m = lgb.LGBMClassifier(n_estimators=40, num_leaves=7, verbose=-1).fit(X, y)
    tm = TreeModel(json.loads(json.dumps(m.booster_.dump_model())))
    got = np.array([tm.proba(r) for r in X.to_dict("records")])
    assert np.abs(got - m.predict_proba(X)[:, 1]).max() < 1e-9


def test_msb_pending_is_what_the_backtest_fills_next_bar():
    """Every limit the backtest fills on bar b was offered by `pending` on the bars up to b-1."""
    cls = REGISTRY["sa_msb_ob"]
    df = walk_5m()
    full = cls().plan(Data(df, "5m"))
    assert full.orders, "the random walk should produce some order blocks"
    checked = 0
    for od in full.orders[-25:]:
        b = od.i + 1
        offered = cls().pending(Data(df.iloc[:b], "5m"))
        assert any(o.side == od.side and o.price == pytest.approx(od.price) and o.sl == pytest.approx(od.sl)
                   for o in offered)
        checked += 1
    assert checked


def test_msb_cf_trades_live_with_limits():
    from swarm_core.lab import live_set

    assert live_set.blocker(REGISTRY["sa_msb_ob_cf"]) is None
    assert live_set.blocker(REGISTRY["sa_orb"]) is not None  # stop orders still not supported
    df = walk_5m()
    od = REGISTRY["sa_msb_ob"]().plan(Data(df, "5m")).orders[-1]
    now = df.index[od.i] + pd.Timedelta(minutes=5)
    sig = lab_live.evaluate(REGISTRY["sa_msb_ob"](), df[df.index < now], "5m", now, 10_000, 0.01)
    assert sig.order_kind == "limit" and sig.signal.value in ("LONG", "SHORT")
    assert pd.Timestamp(sig.valid_until) == now + pd.Timedelta(minutes=5)


def tiny_model(cols):
    """Stump on stop_atr: chance 0.73 when the stop is below 1 ATR, 0.27 otherwise."""
    leaf = {"split_feature": cols.index("stop_atr"), "threshold": 1.0, "decision_type": "<=", "default_left": True,
            "missing_type": "None", "left_child": {"leaf_value": 1.0}, "right_child": {"leaf_value": -1.0}}
    return {"objective": "binary sigmoid:1", "feature_names": cols, "tree_info": [{"tree_structure": leaf}]}


def test_live_filter_row_matches_training_design_and_gates():
    from swarm_core.lab.engine import TradeRec
    from swarm_core.ml import meta as M

    base = walk_5m(days=320, start="2025-11-01")
    h1 = base.resample("1h").agg({"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"})
    now = h1.index[-30] + pd.Timedelta(hours=1)
    sig_t = now - pd.Timedelta(minutes=5)  # a 5m bar that closed at `now`
    entry, stop = float(h1["close"].iloc[-31]), float(h1["close"].iloc[-31]) * 0.99
    tr = TradeRec("BTCUSDT", 1, sig_t, now, now + pd.Timedelta(hours=2), entry, entry, stop, None, "tp",
                  0.0005, 0.0005, 3)
    X = M.design([M.Sample("sa_msb_ob_cf", tr, now, 1)], {"BTCUSDT": F.build(base, "5m", "1h")}, M.CANDIDATES)
    cols = M.live_columns(X)
    live = LF.row(h1, now, "sa_msb_ob_cf", 1, entry, stop, list(M.CANDIDATES))
    for c in cols:
        a, b = X[c].iloc[0], live[c]
        assert (a != a and b != b) or a == pytest.approx(b, rel=1e-6, abs=1e-9), c
    doc = {"filtered": ["sa_msb_ob_cf"], "candidates": list(M.CANDIDATES), "thresholds": {"sa_msb_ob_cf": 0.5},
           "_tree": TreeModel(tiny_model(cols))}
    near = LF.score(h1, now, "sa_msb_ob_cf", 1, entry, entry - 0.5 * live["1h_atr_pct"] * entry, doc)
    far = LF.score(h1, now, "sa_msb_ob_cf", 1, entry, entry - 3 * live["1h_atr_pct"] * entry, doc)
    assert near.take and not far.take and near.proba == pytest.approx(0.7311, abs=1e-3)
    stale = LF.score(h1.iloc[:-200], now, "sa_msb_ob_cf", 1, entry, stop, doc)
    assert not stale.take  # fail-closed


def test_shipped_live_model_loads():
    doc = LF.load()
    assert doc is not None and LF.applies("sa_msb_ob_cf", doc) and not LF.applies("js_donchian_stop", doc)
    assert 0.3 < doc["thresholds"]["sa_msb_ob_cf"] < 0.8


class FakeEx:
    def __init__(self):
        self.status = {}
        self.calls = []

    async def limit(self, sym, side, qty, price, link, sl, tp):
        self.calls.append(("limit", sym, link, price))
        self.status[link] = {"orderStatus": "New", "cumExecQty": "0"}

    async def cancel(self, sym, link):
        self.calls.append(("cancel", sym, link))
        if self.status.get(link, {}).get("orderStatus") == "New":
            self.status[link] = {"orderStatus": "Cancelled", "cumExecQty": "0"}

    async def order(self, sym, link):
        return self.status.get(link)


async def test_exchange_limit_rests_replaces_and_expires(monkeypatch):
    from swarm_core.domain.models import OrderRequest, OrderType, Side

    from services.execution.exchange import ExchangeExecutionService

    svc = ExchangeExecutionService.__new__(ExchangeExecutionService)
    svc.ex, svc.resting, svc.busy, svc.ex_pos = FakeEx(), {}, set(), {}
    booked, events = [], []

    async def book(coid, info):
        svc.resting.pop(coid, None)
        booked.append((coid, info["orderStatus"]))

    async def event(coid, status, reason, order=None, row=None):
        events.append((coid, status))

    monkeypatch.setattr(svc, "_book_limit", book)
    monkeypatch.setattr(svc, "_event", event)

    class Inst:
        tick_size = D("0.1")

    class Row:
        qty = D("0.01")
        id = None

    def order(coid, until):
        return OrderRequest(client_order_id=coid, account_id="00000000-0000-0000-0000-000000000001",
                            venue="bybit", symbol="BTCUSDT", side=Side.BUY, type=OrderType.LIMIT,
                            price=D("100.04"), qty=D("0.01"), stop_loss=D("99"), take_profit=D("101"),
                            expires_at=until)

    now = datetime.now(UTC)
    await svc._place_limit(Row(), order("a", now + timedelta(minutes=5)), Inst(), "Buy")
    assert svc.ex.calls[-1] == ("limit", "BTCUSDT", "a", D("100.0")) and "a" in svc.resting
    await svc._place_limit(Row(), order("b", now - timedelta(seconds=1)), Inst(), "Buy")
    assert ("cancel", "BTCUSDT", "a") in svc.ex.calls  # one resting limit per symbol
    await svc.check_limits()  # "a" now reported Cancelled -> booked; "b" past its time -> cancel requested
    assert ("a", "Cancelled") in booked and ("cancel", "BTCUSDT", "b") in svc.ex.calls
    await svc.check_limits()
    assert ("b", "Cancelled") in booked and not svc.resting


def test_ml_strategy_scores_do_not_see_the_future(monkeypatch):
    pytest.importorskip("lightgbm")
    from swarm_core.ml import strategies as MS

    monkeypatch.setattr(MS, "MIN_TRAIN_ROWS", 24 * 15)
    monkeypatch.setattr(MS, "TRAIN_DAYS", 40)
    monkeypatch.setattr(MS, "RETRAIN_DAYS", 20)
    monkeypatch.setattr(MS, "DI_SAMPLE", 300)
    monkeypatch.setattr(MS, "PARAMS", {**MS.PARAMS, "n_estimators": 10, "min_child_samples": 20})
    base = walk_5m(days=240, start="2025-01-01")
    s = MS.MLStrategyDI()
    full = s.scores(Data(base, "5m"))
    assert full["p_long"].notna().sum() > 24 * 30 and full["di"].notna().any()
    cut = full.index[-24 * 25]  # inside a retrain period, its model was fit before `cut`
    part = s.scores(Data(base[base.index < cut + pd.Timedelta(hours=1)], "5m"))
    a, b = full.loc[:cut], part.loc[:cut]
    assert np.allclose(a[["p_long", "p_short"]].to_numpy(), b[["p_long", "p_short"]].to_numpy(), equal_nan=True)
    plan = s.plan(Data(base, "5m"))
    assert all(o.sl is not None and o.tp is not None for o in plan.orders)


def test_market_entry_goes_live_as_limit_at_signal_close():
    s = REGISTRY["js_dual_thrust"]()
    assert s.limit_entry and REGISTRY["ft_binhv45_trend"].limit_entry and not REGISTRY["sa_orb"].limit_entry
    base = walk_5m(days=60)
    h4 = s.frame(Data(base, "5m"))
    od = s.plan(Data(base, "5m")).orders[-1]
    assert od.kind == "market"
    now = h4.index[od.i] + pd.Timedelta(hours=4)
    sig = lab_live.evaluate(s, base[base.index < now], "5m", now, 10_000, 0.01)
    assert sig.order_kind == "limit" and sig.entry == pytest.approx(float(h4["close"].iat[od.i]))
    assert pd.Timestamp(sig.valid_until) == now + pd.Timedelta(hours=4)  # rests for the next bar only


async def test_exchange_cancels_resting_limit_once_a_position_is_open(monkeypatch):
    from services.execution.exchange import ExchangeExecutionService

    svc = ExchangeExecutionService.__new__(ExchangeExecutionService)
    svc.ex, svc.busy = FakeEx(), set()
    svc.ex.status["a"] = {"orderStatus": "New", "cumExecQty": "0"}
    svc.resting = {"a": ("BTCUSDT", datetime.now(UTC) + timedelta(minutes=5))}
    svc.ex_pos = {"BTCUSDT": {"qty": D("0.5")}}
    await svc.check_limits()
    assert ("cancel", "BTCUSDT", "a") in svc.ex.calls


def test_trend_strategy_on_15m_gets_its_daily_filter_from_1h_history():
    """ft_binhv45_trend on 15m: live sees only 20 days of 5m candles, the SMA100 filter comes from 1h history
    turned into daily candles. The signals must be the backtest's."""
    from swarm_core.lab import live_set
    from swarm_core.lab.data import resample

    cls = REGISTRY["ft_binhv45_trend"]
    assert live_set.blocker(cls, "15m") is None and live_set.daily_frames(cls, "15m")
    assert not live_set.daily_frames(cls, "1h") and not live_set.daily_frames(REGISTRY["ft_binhv45"], "15m")
    s = REGISTRY["js_donchian_stop_trend"]()  # same filter, more signals on a random walk than binhv45
    s.timeframe = "15m"
    base = walk_5m(days=200)
    df = s.frame(Data(base, "5m"))
    orders = [o for o in s.plan(Data(base, "5m")).orders if df.index[o.i] > base.index[0] + pd.Timedelta(days=150)]
    assert orders, "the walk must have signals after the filter's warm-up"
    h1 = resample(base, "1h")
    checked = 0
    for od in orders[-5:]:
        now = df.index[od.i] + pd.Timedelta(minutes=15)
        recent = base[(base.index < now) & (base.index >= now - pd.Timedelta(days=20))]
        sig = lab_live.evaluate(s, recent, "5m", now, 10_000, 0.01, frames={"1d": resample(h1[h1.index < now], "1d")})
        assert sig.signal.value == ("LONG" if od.side > 0 else "SHORT"), now
        no_filter = lab_live.evaluate(s, recent, "5m", now, 10_000, 0.01)  # 20 days: SMA100 is NaN, nothing passes
        assert no_filter.signal.value == "HOLD"
        checked += 1
    assert checked
