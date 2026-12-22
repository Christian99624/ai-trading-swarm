"""Trade replay: timeframe choice, reasons in words, stop moves, best/worst point; notes: tag clean-up."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from swarm_core.analytics import notes
from swarm_core.analytics import replay as R

T0 = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)
TFS = ["1h", "1m", "5m", "15m", "4h"]


def test_timeframes_fit_the_trade():
    hour = T0 + timedelta(hours=1)
    assert R.timeframes_for(T0, hour, TFS) == ["1m", "5m", "15m", "1h", "4h"]
    assert R.auto_order(T0, hour, R.timeframes_for(T0, hour, TFS))[0] == "1m"
    week = T0 + timedelta(days=7)
    tfs = R.timeframes_for(T0, week, TFS)
    assert "1m" not in tfs and "5m" not in tfs
    assert R.auto_order(T0, week, tfs) == ["4h", "1h", "15m"]
    assert R.timeframes_for(T0, T0 + timedelta(days=900), TFS) == ["4h"]


def test_context_keeps_a_waiting_limit_signal_in_view():
    end = T0 + timedelta(minutes=30)
    assert R.context_bars("1m", T0, end, T0) == 40
    assert R.context_bars("1m", T0, end, T0 - timedelta(hours=2)) == 126
    assert R.context_bars("1m", T0, end, T0 - timedelta(days=1)) == 40


def test_level_events_attach_the_agents_reason_and_skip_unchanged():
    ev = R.level_events(
        [(T0, "agent:exit", {"stop_loss": "95"}, {"stop_loss": "100.2"}),
         (T0 + timedelta(minutes=5), "user", {"stop_loss": "100.2", "take_profit": "None"},
          {"stop_loss": "100.2", "take_profit": "120"})],
        [(T0, "100.2", "+1.05R: стоп в безубыток с учётом комиссий")])
    assert [(e.kind, e.title) for e in ev] == [("stop", "Exit Agent: стоп 95 → 100.2"), ("target", "Вы: тейк 120")]
    assert "безубыток" in ev[0].text and ev[1].text == ""


def test_first_level_is_what_the_first_move_replaced():
    assert R.first_level(D("101"), "stop_loss", [{"take_profit": "5"}, {"stop_loss": "95"}, {"stop_loss": "99"}]) == 95
    assert R.first_level(D("101"), "stop_loss", []) == 101
    assert R.first_level(D("101"), "stop_loss", [{"stop_loss": "None"}]) is None


def test_fill_events_for_a_short():
    ev = R.fill_events([(T0, "sell", D("10"), D("1.50")), (T0, "buy", D("9"), D("1"))], "sell")
    assert [e.kind for e in ev] == ["add", "reduce"] and ev[0].text == "объём 1.5"


def test_entry_reasons_put_the_level_setter_first_and_list_opponents():
    def step(agent, stance, conf, levels=False):
        return {"agent": agent, "stance": stance, "confidence": conf, "rationale": "x", "levels": levels}
    r = R.entry_reasons([step("market_analyst", "long", 0.9), step("entry", "long", 0.5, True),
                         step("scalper", "short", 0.4), step("risk_manager", "long", 1),
                         step("news", "neutral", 1)], "buy")
    assert [s["agent"] for s in r["for"]] == ["entry", "market_analyst"]
    assert [s["agent"] for s in r["against"]] == ["scalper"]


@pytest.mark.parametrize(("reason", "stop", "name", "part"), [
    ("stop_loss", "95", "Стоп", "не сработала"),
    ("stop_loss", "97", "Стоп", "подтянули с 95"),
    ("stop_loss", "100.2", "Стоп", "безубыток"),
    ("stop_loss?", "95", "Стоп", "примерная"),
    ("take_profit", "95", "Тейк", "110"),
    ("agent_exit", "95", "Exit Agent", "режим сменился"),
    ("exchange", "95", "На бирже", "Bybit"),
    ("kill switch flatten", "95", "Закрытие всех", "Kill Switch"),
    (None, "95", "Система", "не записана"),
])
def test_exit_reason(reason, stop, name, part):
    got = R.exit_reason("buy", reason, D(100), D(99), D(stop), D(95), D(110), "режим сменился")
    assert got[0] == name and part in got[1]


def test_excursion_long_and_short():
    x = R.excursion("buy", D(100), D(101), D(2), D(95), D(110), D(98))
    assert x["best"] == {"price": 110, "usdt": 20, "r": 2} and x["worst"]["usdt"] == -4
    x = R.excursion("sell", D(100), D(103), D(1), None, D(101), D(90))
    assert x["best"] == {"price": 90, "usdt": 10, "r": None} and x["worst"]["price"] == 103


def test_clean_tags():
    assert notes.clean_tags([" #Поздний  вход", "поздний вход", "", "FOMO"]) == ["Поздний вход", "FOMO"]
    with pytest.raises(ValueError):
        notes.clean_tags(["x" * 33])
    with pytest.raises(ValueError):
        notes.clean_tags([str(i) for i in range(11)])
