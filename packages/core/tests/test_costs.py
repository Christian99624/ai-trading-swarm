from swarm_core.analytics import costs


def test_copy_fee_is_the_taker_rate_and_gross_adds_it_back():
    # HL AVAX short of 22.12.2026: 200.61 in, 204.57 out, fee 0.18233 in the exchange's fills
    t = {"qty": "1", "entry": "200.61", "exit_price": "204.57", "pnl": "-4.1429"}
    c = costs.from_copy("hyperliquid", t, "trend_pullback", 204.36)
    assert round(c.fees, 4) == 0.1823 and round(c.gross, 2) == -3.96 and round(c.risk, 2) == 3.75
    assert costs.from_copy("prop", t | {"pnl": None}, "x", None) is None


def test_report_groups_and_marks_heavy_only_with_enough_trades():
    def t(name, gross, fees, risk=100.0):
        return costs.CostTrade(name, gross, fees, turnover=1000.0, taken=500.0, risk=risk)

    r = costs.report([t("a", 10, 6)] * 5 + [t("b", -50, 14)] * 2 + [t("c", 50, 1, None)] * 6)
    a, b, c = (next(x for x in r["strategies"] if x["strategy"] == k) for k in "abc")
    assert a["heavy"] and not b["heavy"] and not c["heavy"]  # b: only two trades
    assert (a["net"], a["fee_r"], c["fee_r"]) == (20, 0.06, None)
    assert r["trades"] == 13 and round(r["slippage_est"], 3) == 1.3  # 0.02% of what went by market
    assert costs.report([])["fee_pct"] is None
