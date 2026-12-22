import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D
from zoneinfo import ZoneInfo

from swarm_core.analytics import weekly as W
from swarm_core.analytics.metrics import Trade
from swarm_core.notify import messages as M

AMS = ZoneInfo("Europe/Amsterdam")
MON = date(2026, 12, 14)


def tr(symbol, strategy, pnl, closed, opened=None, r=None, fees="0"):
    return Trade("bybit", symbol, "buy", opened or closed - timedelta(hours=1), closed, D(pnl), D(fees), r, strategy)


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC)


def test_week_is_local_monday_to_monday():
    # Sunday 23:30 UTC is already Monday in Amsterdam
    assert W.last_finished(datetime(2026, 12, 20, 22, 30, tzinfo=UTC), AMS) == date(2026, 12, 7)
    assert W.last_finished(datetime(2026, 12, 20, 23, 30, tzinfo=UTC), AMS) == MON
    start, end = W.bounds(date(2026, 12, 17), AMS)
    assert start.astimezone(UTC) == at(13, 23) and end.astimezone(UTC) == at(20, 23)
    # the week the clocks go back has 169 hours
    a, b = W.bounds(date(2026, 10, 25), AMS)
    assert b.astimezone(UTC) - a.astimezone(UTC) == timedelta(hours=169)


def test_report_ranks_strategies_coins_and_hours():
    out = W.build([
        tr("BTCUSDT", "breakout", "200", at(15, 12), opened=at(15, 8), r=2.0),
        tr("BTCUSDT", "breakout", "-50", at(16, 12), opened=at(16, 8), r=-1.0),
        tr("ETHUSDT", "lab:msb", "-120", at(17, 3), opened=at(17, 1), r=-1.0),
        tr("SOLUSDT", None, "10", at(20, 22, 59)),  # last minute of the week
        tr("SOLUSDT", "lab:msb", "-999", at(20, 23)),  # already next week
        tr("ETHUSDT", "lab:msb", "-30", at(10, 12)),  # the week before
    ], MON, AMS, (D("50000"), D("50500")), now=at(22, 6))
    assert (out["net"], out["trades"], out["wins"]) == (40.0, 4, 2)
    assert out["label"] == "14.12–20.12" and out["in_progress"] is False
    assert [r["key"] for r in out["strategies"]] == ["breakout", "manual", "msb"]
    assert out["strategies"][0]["avg_r"] == 0.5
    assert out["strategies"][-1]["prev_net"] == -30.0 and out["strategies"][-1]["red_weeks"] == 2
    assert out["top"]["coin"]["best"]["key"] == "BTC" and out["top"]["coin"]["worst"]["key"] == "ETH"
    assert out["top"]["hour"]["best"]["key"] == 9 and out["top"]["hour"]["worst"]["key"] == 2  # Amsterdam, by entry
    assert [d["net"] for d in out["days"]] == [0, 200, -50, -120, 0, 0, 10]
    assert out["best_trade"]["symbol"] == "BTCUSDT" and out["worst_trade"]["strategy"] == "msb"
    assert out["prev"] == {"net": -30.0, "trades": 1} and out["equity_change"] == 500.0
    assert out["notes"] == ["msb в минусе 2 недели подряд, за эту −120.00 USDT"]
    json.dumps(out, allow_nan=False)


def test_only_wins_has_no_worst_and_stays_valid_json():
    out = W.build([tr("BTCUSDT", "breakout", "60", at(15, 12), fees="40")], MON, AMS, now=at(16, 0))
    assert out["in_progress"] is True and out["profit_factor"] is None
    assert all(out["top"][k]["worst"] is None for k in ("strategy", "coin", "hour")) and out["worst_trade"] is None
    assert out["notes"] == ["Комиссии забрали 40% результата: 40.00 USDT"]
    json.dumps(out, allow_nan=False)


def test_fees_that_turn_a_profit_into_a_loss():
    out = W.build([tr("BTCUSDT", "breakout", "-20", at(15, 12), fees="50")], MON, AMS)
    assert out["notes"] == ["Комиссии съели всю прибыль: до них было +30.00, с ними −20.00 USDT"]


def test_red_weeks_stop_at_a_week_without_a_loss():
    h = [tr("BTCUSDT", "a", "-5", at(15, 12) - timedelta(days=7 * k)) for k in (0, 1, 3)]
    h += [tr("BTCUSDT", "b", "-5", at(15, 12) - timedelta(days=7 * k)) for k in range(4)]
    out = {r["key"]: r["red_weeks"] for r in W.build(h, MON, AMS)["strategies"]}
    assert out == {"a": 2, "b": 4}


def test_all_lost_note_and_push():
    out = W.build([tr("XRPUSDT", "x", "-10", at(15, h)) for h in (9, 10, 11)], MON, AMS)
    assert out["notes"] == ["x: ни одной прибыльной сделки из 3, −30.00 USDT",
                            "XRP: ни одной прибыльной сделки из 3, −30.00 USDT"]
    p = M.weekly(out)
    assert p["title"] == "Неделя 14.12–20.12: −30.00 USDT"
    assert p["body"].startswith("Сделок 3, в плюс 0. Стратегии: x −30.00. Монеты: XRP −30.00. Часы: 09:00 −10.00")
    empty = M.weekly(W.build([], MON, AMS))
    assert empty["title"] == "Неделя 14.12–20.12: сделок не было"
