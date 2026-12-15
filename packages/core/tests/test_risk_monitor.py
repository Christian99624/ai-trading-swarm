from decimal import Decimal as D

from swarm_core.risk.engine import RiskLimits
from swarm_core.risk.monitor import gauges, kill_reason, stale_venues

PF = {"equity": "10000", "day_start_equity": "10000", "week_start_equity": "10000", "equity_peak": "10000",
      "gross_exposure": "15000", "net_exposure": "-5000", "open_positions": 2, "consecutive_losses": 1,
      "positions": {"binance:BTCUSDT": {"qty": "0.1"}, "bybit:SOLUSDT": {"qty": "0"}}}


def test_gauges_utilisation():
    g = {x.name: x for x in gauges(PF, RiskLimits())}
    assert g["gross_exposure"].utilisation == 0.5 and g["net_exposure"].value == D("0.5")
    assert g["daily_loss"].value == 0 and not g["daily_loss"].breached


def test_kill_reason_daily_weekly_drawdown():
    lim = RiskLimits()
    assert kill_reason(PF, lim) is None
    assert "daily loss" in kill_reason(PF | {"equity": "9690"}, lim)
    pf = PF | {"equity": "9390", "day_start_equity": "9400", "equity_peak": "9400"}
    assert "weekly loss" in kill_reason(pf, lim)
    pf = PF | {"equity": "8990", "day_start_equity": "9000", "week_start_equity": "9000", "equity_peak": "10000"}
    assert "drawdown" in kill_reason(pf, lim)


def test_stale_venues_only_with_positions():
    assert stale_venues(PF["positions"], {"binance": 45.0, "bybit": 999.0}, 30) == ["binance"]
    assert stale_venues(PF["positions"], {"binance": 2.0, "bybit": None}, 30) == []
    assert stale_venues(PF["positions"], {"bybit": 1.0}, 30) == ["binance"]
