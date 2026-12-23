"""Risk share of a live lab strategy: trial, weak test, the owner's choice."""

from decimal import Decimal as D

import pytest
from swarm_core.lab import quality as Q
from swarm_core.risk.share import open_risk, similarity_mult

GOOD = {"n": 700, "avg_r": 0.4, "r_sd": 3.0}  # 3.5 standard errors above zero


def test_trial_then_full_then_back():
    s = Q.share([1.0] * (Q.TRIAL_TRADES - 1), GOOD, trial=True)
    assert (s["status"], s["share"], s["n"]) == ("trial", 0.25, 29)
    s = Q.share([0.21] * Q.TRIAL_TRADES, GOOD, trial=True)  # half of the test is enough
    assert (s["status"], s["share"]) == ("full", 1.0)
    s = Q.share([0.19] * Q.TRIAL_TRADES, GOOD, trial=True)
    assert (s["status"], s["share"]) == ("failed", 0.25)


def test_without_a_test_the_trial_needs_a_profit():
    assert Q.share([0.01] * 30, None, trial=True)["status"] == "full"
    assert Q.share([-0.01] * 30, None, trial=True)["status"] == "failed"
    assert Q.share([], None)["share"] == 1.0  # traded before trials existed


@pytest.mark.parametrize(("test", "status"), [
    ({"n": 1310, "avg_r": 0.008, "r_sd": 0.5}, "weak"), ({"n": 400, "avg_r": -0.1, "r_sd": 2.0}, "weak"),
    ({"n": 1310, "avg_r": 0.008, "r_sd": None}, "full"), (GOOD, "full")])
def test_weak_test(test, status):
    assert Q.share([], test)["status"] == status


def test_share_only_lowers_the_strategys_own():
    assert Q.share([], GOOD, base=0.1, trial=True)["share"] == 0.1
    assert Q.share([], GOOD, base=0.5, trial=True)["share"] == 0.25
    s = Q.share([], {"n": 400, "avg_r": -0.1, "r_sd": 2.0}, base=0.5, trial=True, full=True)
    assert (s["status"], s["share"]) == ("owner", 0.5)


def test_test_stats_pool_both_periods():
    r = {"in_sample": {"trades": 2, "avg_r": 0.0, "r_sd": 1.0},
         "out_of_sample": {"trades": 2, "avg_r": 2.0, "r_sd": 1.0}}
    t = Q.test_stats(r)
    assert t["n"] == 4 and t["avg_r"] == 1.0 and t["r_sd"] == pytest.approx(2 ** 0.5)
    r["in_sample"].pop("r_sd")
    assert Q.test_stats(r)["r_sd"] is None
    assert Q.test_stats({"out_of_sample": {"trades": 0, "avg_r": None}}) is None


def test_result_counts_the_whole_entry():
    # half closed at a profit, the row was booked against what was left
    assert Q.result_r(D("2.68"), D("10"), D("100"), D("98"), D("5")) == 1.0
    assert Q.result_r(D("0.5"), D("10"), None, None, None) == 0.5
    assert Q.result_r(None, None, None, None, None) is None


def test_similarity():
    assert similarity_mult([]) == 1
    assert similarity_mult([(1.0, 1.0)]) == pytest.approx(0.7071, abs=1e-4)
    assert similarity_mult([(-0.5, 1.0), (None, 1.0), (0.9, 0.0)]) == 1
    assert open_risk("100", "98", "-5", D(10)) == 1.0
    assert open_risk("100", None, "5", D(10)) == 1.0
