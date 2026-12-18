import numpy as np
import pandas as pd
import pytest
from swarm_core.lab.engine import Costs
from swarm_core.ml import features as F
from swarm_core.ml import labels as L


def _candles(days=420, seed=11):
    rng = np.random.default_rng(seed)
    n = days * 288
    idx = pd.date_range("2022-01-01", periods=n, freq="5min", tz="UTC")
    c = 100 * np.exp(np.cumsum(rng.normal(0, 0.002, n)))
    o = np.r_[c[0], c[:-1]]
    hi = np.maximum(o, c) * (1 + rng.uniform(0, 0.001, n))
    lo = np.minimum(o, c) * (1 - rng.uniform(0, 0.001, n))
    v = rng.uniform(50, 150, n)
    return pd.DataFrame({"open": o, "high": hi, "low": lo, "close": c, "volume": v,
                         "buy_volume": v * rng.uniform(0.3, 0.7, n)}, index=idx)


def _funding(base):
    t = pd.date_range(base.index[0].normalize(), base.index[-1], freq="8h")
    return pd.Series(np.random.default_rng(2).normal(1e-4, 5e-5, len(t)), index=t)


@pytest.fixture(scope="module")
def base():
    return _candles()


def test_features_never_use_the_future(base):
    """Features at a bar must not change when everything after that bar's close is removed."""
    fund = _funding(base)
    full = F.build(base, "5m", "1h", fund)
    rng = np.random.default_rng(0)
    cuts = rng.choice(np.arange(len(base) // 2, len(base) - 1), size=6, replace=False)
    for cut in cuts:
        part = base.iloc[: cut + 1]
        t_end = part.index[-1] + pd.Timedelta(minutes=5)
        got = F.build(part, "5m", "1h", fund[fund.index <= t_end])
        assert len(got)
        last = got.index[-1]
        assert last + pd.Timedelta(hours=1) <= t_end  # only complete 1h bars
        a, b = got.loc[last], full.loc[last]
        both = a.notna() & b.notna()
        assert (a.isna() == b.isna()).all(), list(a.index[a.isna() != b.isna()])
        np.testing.assert_allclose(a[both].to_numpy(float), b[both].to_numpy(float), rtol=1e-9, atol=1e-12)


def test_feature_columns_and_htf_alignment(base):
    f = F.build(base, "5m", "1h")
    assert {"1h_ret1", "4h_rsi14", "1d_sma200_dist", "hour_sin", "funding"} <= set(f.columns)
    assert f["funding"].isna().all()
    # a 4h value changes only on the 1h row whose close is a 4h close
    ch = f["4h_ret1"].diff().fillna(0) != 0
    closes = (f.index + pd.Timedelta(hours=1))[ch.to_numpy()]
    assert (closes.hour % 4 == 0).all()


def _bars(rows):
    idx = pd.date_range("2024-01-01", periods=len(rows), freq="1h", tz="UTC")
    return pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)


def test_triple_barrier_tp_sl_time_and_stop_first():
    df = _bars([[100, 100, 100, 100], [100, 101, 99.5, 100.5], [100.5, 103, 100, 102.5], [102, 102, 101, 101],
                [101, 101, 101, 101]])
    z = Costs.zero()
    tp = L.triple_barrier(df, np.array([0]), np.array([1]), np.array([98.0]), np.array([102.0]), 5, z)
    assert tp["label"].iloc[0] == 1 and tp["ret"].iloc[0] == pytest.approx(0.02)
    assert tp["t1"].iloc[0] == df.index[2] + pd.Timedelta(hours=1)
    both = _bars([[100, 100, 100, 100], [100, 103, 97, 100], [100, 100, 100, 100]])
    sl = L.triple_barrier(both, np.array([0]), np.array([1]), np.array([98.0]), np.array([102.0]), 2, z)
    assert sl["label"].iloc[0] == -1 and sl["ret"].iloc[0] == pytest.approx(-0.02)
    flat = _bars([[100, 100, 100, 100]] * 6)
    tm = L.triple_barrier(flat, np.array([0]), np.array([-1]), np.array([102.0]), np.array([98.0]), 3, z)
    assert tm["label"].iloc[0] == 0 and tm["bars"].iloc[0] == 3
    # horizon past the end of the data: no label
    assert L.triple_barrier(flat, np.array([4]), np.array([1]), np.array([98.0]), np.array([102.0]), 3, z).empty


def test_triple_barrier_costs_lower_the_return():
    df = _bars([[100, 100, 100, 100], [100, 103, 99.5, 102], [102, 102, 102, 102]])
    gross = L.triple_barrier(df, np.array([0]), np.array([1]), np.array([98.0]), np.array([102.0]), 2, Costs.zero())
    net = L.triple_barrier(df, np.array([0]), np.array([1]), np.array([98.0]), np.array([102.0]), 2, Costs())
    assert net["ret"].iloc[0] < gross["ret"].iloc[0]


def test_atr_labels_cover_both_sides(base):
    rows = F.resample(base, "1h")
    lab = L.atr_labels(rows, "1h", L.Barriers(2.0, 1.0, 12))
    y = lab["y_long"].dropna()
    assert set(y.unique()) <= {-1, 0, 1} and len(y) > 0.9 * len(rows)
    assert (lab["t1_long"].dropna() > lab["t1_long"].dropna().index).all()
    assert lab["y_long"].iloc[-1] != lab["y_long"].iloc[-1]  # last bar: no label (NaN)


def test_meta_walk_forward_scores_only_with_past_outcomes(monkeypatch):
    from swarm_core.lab.engine import TradeRec
    from swarm_core.ml import meta as M

    rng = np.random.default_rng(4)
    t = pd.date_range("2021-06-01", "2024-06-01", freq="12h", tz="UTC")
    samples = []
    for ts in t:
        tr = TradeRec("BTCUSDT", 1, ts, ts, ts + pd.Timedelta(days=20), 100.0, 101.0, 99.0, 102.0, "tp", 0.0, 0.0, 5)
        samples.append(M.Sample("x", tr, ts + pd.Timedelta(days=20), int(rng.random() < 0.5)))
    X = pd.DataFrame({"f": rng.normal(size=len(samples))})
    seen = []
    import lightgbm as lgb

    real_fit = lgb.LGBMClassifier.fit

    def spy(self, Xt, yt, *a, **kw):
        seen.append(Xt.index.max())
        return real_fit(self, Xt, yt, *a, **kw)

    monkeypatch.setattr(lgb.LGBMClassifier, "fit", spy)
    res = M.walk_forward(samples, X, pd.Timestamp("2024-06-01", tz="UTC"))
    assert seen
    first = np.flatnonzero(~np.isnan(res.proba))[0]
    # the newest training row's outcome was known a day before the first scored signal
    assert samples[seen[0]].known_at <= samples[first].trade.signal_time - M.EMBARGO
    assert np.isnan(res.proba[: first]).all()
    assert (res.base[~np.isnan(res.base)] > 0).all()


def test_metric_features_use_only_published_rows():
    rng = np.random.default_rng(5)
    idx = pd.date_range("2025-01-01", periods=288 * 12, freq="5min", tz="UTC")
    m = pd.DataFrame({"oi": 1000 * np.exp(np.cumsum(rng.normal(0, 0.002, len(idx)))), "oi_value": 1.0,
                      "ls_top": rng.uniform(0.8, 1.2, len(idx)), "ls_all": rng.uniform(0.8, 1.2, len(idx)),
                      "taker_ratio": rng.uniform(0.8, 1.2, len(idx))}, index=idx)
    close_t = pd.date_range("2025-01-05", periods=48, freq="1h", tz="UTC")
    full = F.metric_features(m, close_t, close_t)
    for k in (5, 20, 40):
        cut = m[m.index + F.METRIC_LAG <= close_t[k]]
        part = F.metric_features(cut, close_t[: k + 1], close_t[: k + 1])
        assert np.allclose(full.iloc[k].to_numpy(float), part.iloc[k].to_numpy(float), equal_nan=True)
    assert full["oi_chg1h"].notna().all()
