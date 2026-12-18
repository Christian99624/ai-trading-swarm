import math

import numpy as np
import pandas as pd
import pytest
from swarm_core.lab import validation as V


def test_walk_forward_windows_roll_and_stop_at_end():
    s, e = pd.Timestamp("2021-01-01", tz="UTC"), pd.Timestamp("2022-01-01", tz="UTC")
    ws = V.walk_forward_windows(s, e, pd.DateOffset(months=6), pd.DateOffset(months=1))
    assert len(ws) == 6
    assert ws[0].train_start == s and ws[0].test_start == pd.Timestamp("2021-07-01", tz="UTC")
    assert ws[1].train_start == pd.Timestamp("2021-02-01", tz="UTC")
    assert all(w.test_end <= e for w in ws)
    anchored = V.walk_forward_windows(s, e, pd.DateOffset(months=6), pd.DateOffset(months=1), anchored=True)
    assert all(w.train_start == s for w in anchored)


def test_walk_forward_report_counts_positive_windows():
    idx = pd.date_range("2021-01-01", "2021-12-31", freq="D", tz="UTC")
    r = pd.Series(0.0, index=idx)
    r[(idx.month % 2) == 1] = 0.001  # odd months earn, even months lose
    r[(idx.month % 2) == 0] = -0.001
    ws = V.walk_forward_windows(idx[0], idx[-1] + pd.Timedelta(days=1), pd.DateOffset(months=2),
                                pd.DateOffset(months=1))
    rep = V.walk_forward_report(r, ws)
    assert rep["n_windows"] == 10
    assert rep["positive_share"] == pytest.approx(0.5)


def _spans(n=200, hold=5):
    t0 = pd.date_range("2022-01-01", periods=n, freq="h", tz="UTC")
    return pd.Series(t0), pd.Series(t0 + pd.Timedelta(hours=hold))


def test_purged_kfold_never_trains_on_overlapping_labels():
    t0, t1 = _spans()
    for train, test in V.purged_kfold(t0, t1, n_splits=5, embargo=0.02):
        a, b = t0[test].min(), t1[test].max()
        tr0, tr1 = t0.iloc[train], t1.iloc[train]
        assert not ((tr0 <= b) & (tr1 >= a)).any()
        assert len(set(train) & set(test)) == 0
        # embargo: the 4 samples after the test fold are not trained on
        after = set(range(test[-1] + 1, min(len(t0), test[-1] + 5)))
        assert not after & set(train)


def test_cpcv_split_and_path_counts():
    t0, t1 = _spans(120, 2)
    splits = list(V.cpcv_splits(t0, t1, n_groups=6, k_test=2))
    assert len(splits) == math.comb(6, 2)
    assert V.cpcv_n_paths(6, 2) == 5
    for train, test, _ in splits:
        assert len(set(train) & set(test)) == 0


def test_pbo_high_for_noise_low_for_real_edge():
    rng = np.random.default_rng(7)
    noise = rng.normal(0, 0.01, size=(1600, 30))
    assert V.pbo_cscv(noise, n_blocks=10)["pbo"] > 0.3
    edge = noise.copy()
    edge[:, 0] += 0.004  # one column truly better on every block
    res = V.pbo_cscv(edge, n_blocks=10)
    assert res["pbo"] < 0.05
    assert res["oos_loss_share"] == 0.0


def test_deflated_sharpe_penalises_many_trials():
    rng = np.random.default_rng(1)
    r = rng.normal(0.0008, 0.01, 1000)  # ~1.5 annual Sharpe
    one = V.deflated_sharpe(r, n_trials=1)
    many = V.deflated_sharpe(r, n_trials=1000, trial_sharpes=list(rng.normal(0, 0.03, 1000)))
    assert one["dsr"] > many["dsr"]
    assert many["bar_sharpe_annual"] > 0
    assert V.expected_max_sharpe(1, 0.1) == 0.0


def test_probabilistic_sharpe_bounds():
    rng = np.random.default_rng(3)
    good = rng.normal(0.002, 0.01, 2000)
    bad = rng.normal(-0.002, 0.01, 2000)
    assert V.probabilistic_sharpe(good) > 0.99
    assert V.probabilistic_sharpe(bad) < 0.01
    assert V.probabilistic_sharpe([0.0, 0.0, 0.0]) is None


def test_robust_verdict_downgrades_pass():
    ok = {"deflated": {"dsr": 0.99}, "walk_forward": {"positive_share": 0.7}, "pbo": {"pbo": 0.1},
          "cost_stress_net_pnl": 100.0}
    assert V.robust_verdict("PASS", ok)[0] == "PASS"
    bad = {**ok, "pbo": {"pbo": 0.6}}
    v, why = V.robust_verdict("PASS", bad)
    assert v == "WATCH" and any("PBO" in w for w in why)
    assert V.robust_verdict("REJECT", ok)[0] == "REJECT"
    assert V.robust_verdict("WATCH", {**ok, "cost_stress_net_pnl": -5.0})[0] == "WATCH"


def _row(code, daily, verdict="PASS"):
    return {"code": code, "verdict": verdict, "verdict_reasons": ["ok"],
            "validation": {"walk_forward": {"positive_share": 0.8}, "cost_stress_net_pnl": 1.0},
            "_daily": ["2021-01-01", list(daily)]}


def test_family_strips_variant_suffixes():
    from swarm_core.lab.runner import family

    assert family("js_donchian_stop_trend") == "js_donchian"
    assert family("sa_orb_cf") == "sa_orb"
    assert family("ft_binhv45") == "ft_binhv45"


def test_validate_downgrades_lucky_variants_and_keeps_inputs(monkeypatch):
    from swarm_core.lab import runner

    rng = np.random.default_rng(5)
    n = 2000
    rows = [_row(f"x_noise{i}", rng.normal(0, 0.01, n)) for i in range(3)]
    rows += [_row("fam", rng.normal(0, 0.01, n)), _row("fam_stop", rng.normal(0, 0.01, n))]
    doc = runner.document(rows, [], ["BTCUSDT"], None)
    assert "_daily" in rows[0]  # the caller's rows are untouched
    out = {r["code"]: r for r in doc["strategies"]}
    assert all("_daily" not in r for r in out.values())
    assert out["fam"]["validation"]["pbo"]["family"] == ["fam", "fam_stop"]
    assert all(r["verdict"] == "WATCH" and r["verdict_basic"] == "PASS" for r in out.values())  # noise: DSR fails
    assert doc["validation"]["n_trials"] == 5 and doc["validation"]["lab_pbo"]["n_candidates"] == 5
