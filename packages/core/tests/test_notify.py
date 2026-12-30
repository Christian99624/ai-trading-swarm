import asyncio
import base64
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest
from swarm_core.notify import messages as M
from swarm_core.notify import push
from swarm_core.notify.health import Fault, Health, classify, key_step, key_view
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
    from services.notifier.main import GRACE

    h = Health(GRACE)
    assert h.update("market-data", False, 0) is None  # grace 120 s
    assert h.update("market-data", False, 119) is None
    assert h.update("market-data", False, 121) == "down"
    assert h.update("market-data", False, 500) is None  # once
    assert h.update("market-data", True, 600) is None  # is it really back?
    assert h.update("market-data", False, 630) is None  # no: still the same failure, no second push
    assert h.update("market-data", True, 700) is None
    assert h.update("market-data", True, 760) == "up"
    assert h.clear("market-data") == (0, 700)
    assert h.update("market-data", True, 800) is None
    assert h.update("agents", False, 0) == "down"  # no grace: the idle limit already waited

    h = Health({"x": 90})
    assert not any(h.update("x", ok, t) for ok, t in ((False, 0), (True, 30), (True, 60), (True, 90), (True, 120)))
    assert not h.bad_since and not h.ok_since  # a short blip leaves nothing behind
    h.restore({"x": 1000.0})  # the notifier restarted during a failure: no repeat, but the end is reported
    assert h.update("x", False, 2000) is None and h.update("x", True, 2030) is None
    assert h.update("x", True, 2090) == "up" and h.clear("x") == (1000.0, 2030)


@pytest.mark.parametrize(("error", "kind", "text"), [
    ("/v5/account/wallet-balance: 10016 Internal System Error.", "link", "внутренняя ошибка биржи (код 10016)"),
    ("/v5/position/list: 33004 Your api key has expired.", "key", "срок действия ключа истёк (код 33004)"),
    ("/v5/account/wallet-balance: 10003 API key is invalid.", "key", "Bybit не узнаёт ключ (код 10003)"),
    ("/v5/position/list: 170001 Odd", "link", "ошибка 170001: Odd"),
    ("Server error '502 Bad Gateway' for url 'https://x'", "link", "биржа отвечает ошибкой HTTP 502"),
    ("Client error '401 Unauthorized' for url 'https://x'", "key", "биржа не принимает ключ (HTTP 401)"),
    ("", "link", "биржа не отвечает на запросы"),  # httpx timeouts have no text
    ("API-кошелёк не подтверждён этим счётом", "config", "API-кошелёк не подтверждён этим счётом"),
])
def test_classify(error, kind, text):
    assert classify(error) == Fault(kind, text)


def test_key_reminders():
    until = datetime(2027, 3, 17, 12, tzinfo=UTC)
    steps = {d: key_step(until, until - timedelta(days=d)) for d in (84, 15, 14, 10, 7, 3, 1, 0.5, 0, -2)}
    assert steps == {84: None, 15: None, 14: 14, 10: 14, 7: 7, 3: 3, 1: 1, 0.5: 1, 0: 0, -2: 0}
    v = key_view("demo", "Bybit, демо", until, datetime(2026, 12, 23, 12, tzinfo=UTC))
    assert (v["days"], v["state"]) == (84, "ok")
    assert key_view("hl", "Hyperliquid", None, T0)["state"] == "ok"
    m = M.key_ends("Bybit, демо", "17.03.2027", 13, False, "Создайте новый")
    assert m["title"] == "Ключ скоро истечёт: Bybit, демо, 13 дней"
    assert M.key_ends("Hyperliquid", "22.03.2027", 0, True, "")["title"] == "Ключ истёк: Hyperliquid"


def test_exchange_texts():
    m = M.exchange_down("Bybit", ["demo", "prop"], "внутренняя ошибка биржи (код 10016)", "11:25",
                        {"demo": 7, "prop": 4})
    assert m["title"] == "Bybit не отвечает: демо и проп"
    assert m["body"].startswith("С 11:25 внутренняя ошибка биржи (код 10016). Открыто: демо 7, проп 4, стопы")
    m = M.exchange_down("Hyperliquid", ["hl"], "биржа не отвечает на запросы", "11:25", {"hl": 1})
    assert m["title"] == "Hyperliquid не отвечает" and "Открыто: 1 позиция," in m["body"]
    m = M.exchange_up("Bybit", "11:25", "11:38", 13, {"demo": 7, "prop": 4}, {"demo": 7, "prop": 3})
    assert m["body"] == "Перерыв 13 мин, с 11:25 до 11:38. Открытых позиций стало: проп 4 → 3. Проверьте сделки."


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
