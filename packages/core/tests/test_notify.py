import asyncio
import base64
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from swarm_core.notify import messages as M
from swarm_core.notify import push
from swarm_core.notify.store import new_vapid
from swarm_core.notify.summary import normalize_reason, trade_r

T0 = datetime(2026, 12, 19, 8, tzinfo=UTC)


def test_entry_and_exit_text():
    m = M.entry("BTCUSDT", "long", D("97500.5"), D("96900"), D("100500"), D("0.2"), "breakout")
    assert m["title"] == "Вход LONG BTC · breakout"
    assert "по 97 500.5" in m["body"] and "стоп 96 900" in m["body"] and "риск 120.10 USDT" in m["body"]
    x = M.exit_("ETHUSDT", "short", D("-123.456"), "stop_loss", D("3400.1"), D("-1.02"), "lab:js_turtle_trend")
    assert x["title"] == "Стоп: ETH SHORT −123.46 USDT (-1.02R)"
    assert M.close_word("system:stop_all") == "Закрыта по «Стоп всё»"
    assert M.close_word("take_profit") == "Тейк" and M.close_word(None) == "Закрыта"
    assert M.strategy_name("lab:js_dual_thrust") == "js_dual_thrust"


def test_price_format():
    assert M.price(D("0.000123456")) == "0.000123"
    assert M.price(D("2.5")) == "2.5"
    assert M.money(D("1234.5")) == "+1 234.50" and M.money(D("0")) == "0.00"


def test_trade_r():
    assert trade_r(D("-100"), D("100"), D("10"), D("90"), None) == D("-1.00")
    assert trade_r(D("50"), D("100"), D("10"), None, None) is None
    assert trade_r(D("50"), D("100"), D("10"), D("90"), D("0.7")) == D("0.7")
    assert normalize_reason("spread 31.5 bps > 25") == "spread N bps > N"


def test_health_debounce():
    from services.notifier.main import Health

    h = Health()
    assert h.update("market-data", False, 0) is None  # grace 120 s
    assert h.update("market-data", False, 119) is None
    assert h.update("market-data", False, 121) == "down"
    assert h.update("market-data", False, 500) is None  # once
    assert h.update("market-data", True, 600) == "up"
    assert h.update("market-data", True, 700) is None
    assert h.update("agents", False, 0) == "down"  # no grace: the idle limit already waited


def _summary_input(**kw):
    trades = [
        M.Trade("BTCUSDT", "long", "breakout", D("200"), D("1.5"), "take_profit", T0 + timedelta(hours=1)),
        M.Trade("ETHUSDT", "short", "breakout", D("-80"), D("-1"), "stop_loss", T0 + timedelta(hours=2)),
        M.Trade("SOLUSDT", "long", "js_turtle_trend", D("-50"), D("-1"), "stop_loss", T0 + timedelta(hours=3)),
        M.Trade("LTCUSDT", "long", "js_turtle_trend", D("-40"), None, "stop_loss", T0 + timedelta(hours=4)),
    ]
    base = dict(since=T0, until=T0 + timedelta(hours=24), trades=trades, equity_start=D("50000"),
                equity_end=D("50030"), open_positions=[{"symbol": "LINKUSDT", "side": "long", "strategy": "x"}])
    return M.SummaryInput(**(base | kw))


def test_summary_compose():
    out = M.compose_summary(_summary_input(rejects=Counter({"market data stale": 3}),
                                           pauses=["js_donchian — на демо −0.8R"]), "20.12")
    assert out["trades"] == 4 and out["wins"] == 1 and out["net"] == 30.0
    assert out["equity_change"] == 30.0
    assert out["strategies"][0]["strategy"] == "js_turtle_trend"  # worst first
    assert out["strategies"][1]["avg_r"] == 0.25
    probs = out["problems"]
    assert any(p.startswith("Автопауза: js_donchian") for p in probs)
    assert any("Риск отклонил 3 заявок" in p for p in probs)
    assert any(p.startswith("js_turtle_trend: 2 убыточных") for p in probs)
    assert out["push"]["title"] == "Сводка 20.12: +30.00 USDT"
    assert "Открыто 1" in out["push"]["body"] and len(out["push"]["body"]) <= 240
    json.dumps(out)  # stored as JSON


def test_summary_quiet_day():
    out = M.compose_summary(_summary_input(trades=[], equity_start=None, equity_end=None, open_positions=[]), "21.12")
    assert out["problems"] == [] and out["text"].startswith("Закрытых сделок не было")
    assert out["push"]["body"].endswith("Проблем нет")
    out = M.compose_summary(_summary_input(trades=[], kill_on=True, kill_reason="daily loss limit"), "21.12")
    assert out["problems"][0].startswith("Торговля сейчас остановлена: daily loss limit")


def test_vapid_keys_and_claims():
    k = new_vapid()
    raw = base64.urlsafe_b64decode(k["public_key"] + "==")
    assert len(raw) == 65 and raw[0] == 4  # uncompressed P-256 point, what browsers want
    from py_vapid import Vapid

    v = Vapid.from_pem(k["private_pem"].encode())
    hdr = v.sign({"aud": "https://web.push.apple.com", "sub": push.claims_sub("https://x.sslip.io")})
    assert hdr["Authorization"].startswith("vapid t=")
    assert push.claims_sub("http://localhost:3000") == push.FALLBACK_SUB


def test_push_send_drops_gone_endpoints(monkeypatch):
    codes = {"https://a/1": 201, "https://a/2": 410, "https://a/3": 500}
    monkeypatch.setattr(push, "_send_one", lambda sub, body, pem, ttl: codes[sub["endpoint"]])
    subs = [{"endpoint": e, "keys": {}} for e in codes]
    ok, gone = asyncio.run(push.send(subs, {"title": "t"}, "pem"))
    assert ok == 1 and gone == ["https://a/2"]


@pytest.mark.parametrize("n", [0, 2])
def test_exchange_cancel_all_cancels_on_bybit(n):
    from services.execution.exchange import ExchangeExecutionService

    svc = ExchangeExecutionService.__new__(ExchangeExecutionService)
    later = datetime.now(UTC) + timedelta(hours=1)
    svc.resting = {f"c{i}": (f"S{i}USDT", later) for i in range(n)}
    called = []

    async def cancel(coid, sym, why):
        called.append((coid, sym, why))

    svc._cancel_limit = cancel
    asyncio.run(svc.cancel_all("stop_all"))
    assert called == [(f"c{i}", f"S{i}USDT", "stop_all") for i in range(n)]
    assert all(until <= datetime.now(UTC) for _, until in svc.resting.values())  # loop re-cancels if needed
    asyncio.run(svc.handle_cancel({"client_order_id": "missing"}))
