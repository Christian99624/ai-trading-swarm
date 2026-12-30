"""Text of every notification and of the morning summary. Pure functions: easy to test, easy to reword."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

CLOSE_WORD = {"stop_loss": "Стоп", "take_profit": "Тейк", "breakeven": "Безубыток", "manual": "Закрыта вручную",
              "stop_all": "Закрыта по «Стоп всё»"}


def strategy_name(code: str | None, source: str | None = None) -> str:
    code = code or source or ""
    for p in ("lab:", "agent:", "agents:"):
        code = code.removeprefix(p)
    return code or "—"


def price(v: Decimal | float | str | None) -> str:
    if v is None:
        return "—"
    d = Decimal(str(v))
    digits = 2 if abs(d) >= 100 else 4 if abs(d) >= 1 else 6
    s = f"{d:,.{digits}f}".replace(",", " ")
    return s.rstrip("0").rstrip(".") if "." in s else s


def money(v: Decimal | float, sign: bool = True) -> str:
    d = Decimal(str(v)).quantize(Decimal("0.01"))
    s = f"{abs(d):,.2f}".replace(",", " ")
    if not sign:
        return s
    return ("+" if d > 0 else "−" if d < 0 else "") + s


def coin(symbol: str) -> str:
    return symbol.removesuffix("USDT")


def close_word(reason: str | None) -> str:
    r = (reason or "").lower()
    if r.startswith("system:"):
        r = r.removeprefix("system:")
    if "flatten" in r or "stop_all" in r:
        return "Закрыта по «Стоп всё»"
    return CLOSE_WORD.get(r, "Закрыта" if not r else f"Закрыта ({r})")


def entry(symbol: str, side: str, avg: Decimal, stop: Decimal | None, take: Decimal | None, qty: Decimal,
          strategy: str) -> dict[str, str]:
    long = side.lower() in ("long", "buy")
    risk = abs(avg - stop) * qty if stop is not None else None
    parts = [f"по {price(avg)}"]
    if stop is not None:
        parts.append(f"стоп {price(stop)}")
    if take is not None:
        parts.append(f"тейк {price(take)}")
    if risk is not None:
        parts.append(f"риск {money(risk, sign=False)} USDT")
    return {"title": f"Вход {'LONG' if long else 'SHORT'} {coin(symbol)} · {strategy}",
            "body": ", ".join(parts)}


def exit_(symbol: str, side: str, net: Decimal, reason: str | None, exit_price: Decimal | None,
          r: Decimal | None, strategy: str) -> dict[str, str]:
    long = side.lower() in ("long", "buy")
    word = close_word(reason)
    r_txt = f" ({float(r):+.2f}R)" if r is not None else ""
    return {"title": f"{word}: {coin(symbol)} {'LONG' if long else 'SHORT'} {money(net)} USDT{r_txt}",
            "body": f"{strategy}, выход по {price(exit_price)}"}


def pause(p: dict[str, Any]) -> dict[str, str]:
    return {"title": f"Автопауза: {strategy_name(p.get('code'))} {p.get('timeframe', '')}".rstrip(),
            "body": str(p.get("reason") or "стратегия торгует хуже теста")}


def halted(state: dict[str, Any]) -> dict[str, str]:
    return {"title": "Торговля остановлена", "body": str(state.get("reason") or "сработал лимит риска")}


# ---- health ------------------------------------------------------------------------

SERVICE_NAME = {"agents": "Агенты", "execution": "Исполнение ордеров", "risk": "Риск-движок",
                "market-data": "Рыночные данные", "prop-hyro": "Сервис пропа", "hyperliquid-svc": "Сервис Hyperliquid",
                "gateway": "Сервер сайта", "terminal": "Сайт", "accounts": "Вход на сайт", "lab": "Лаборатория",
                "postgres": "База данных", "redis": "Redis"}
SERVICE_EFFECT = {
    "agents": "Новых решений роя нет. Стопы и тейки открытых сделок стоят на бирже.",
    "execution": "Ордера не отправляются. Стопы и тейки открытых сделок стоят на бирже.",
    "risk": "Новые сделки не проходят проверку и не откроются.",
    "market-data": "Агенты не видят свежих цен.",
    "prop-hyro": "Сделки на проп не копируются, защита просадки не следит. Стопы стоят на бирже.",
    "hyperliquid-svc": "Сделки на Hyperliquid не копируются. Стопы стоят на бирже.",
    "gateway": "Сайт не показывает данные, «Стоп всё» недоступна. Торговля идёт отдельно.",
    "terminal": "Сайт не открывается. Торговля идёт отдельно.",
    "accounts": "Войти на сайт нельзя. Торговля идёт отдельно.",
    "lab": "Тесты стратегий и автопауза стоят.",
    "postgres": "Рой не может вести сделки. Стопы и тейки открытых сделок стоят на бирже.",
    "redis": "Сервисы роя не слышат друг друга. Стопы и тейки открытых сделок стоят на бирже.",
}
ACCOUNT_NAME = {"demo": "демо", "prop": "проп", "hl": "Hyperliquid"}


def _sentence(*parts: str) -> str:
    done = [p.strip().rstrip(".") for p in parts if p and p.strip()]
    return " ".join(p[0].upper() + p[1:] + "." for p in done)


def down(service: str, detail: str) -> dict[str, str]:
    verb = "не отвечают" if service in ("agents", "market-data") else "не отвечает"
    title = "Сбой: нет котировок с биржи" if service == "market-data" else \
        f"Сбой: {SERVICE_NAME.get(service, service)} {verb}"
    return {"title": title,
            "body": _sentence(detail, SERVICE_EFFECT.get(service, ""))}


def up(service: str, minutes: float) -> dict[str, str]:
    return {"title": f"Восстановлено: {SERVICE_NAME.get(service, service)}",
            "body": f"снова работает, перерыв ~{max(1, round(minutes))} мин"}


def positions_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} позиция"
    return f"{n} позиции" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else f"{n} позиций"


def _open_list(counts: dict[str, int]) -> str:
    """{"demo": 7, "prop": 4} -> "демо 7, проп 4"; one account: just the number."""
    if len(counts) == 1:
        return positions_word(next(iter(counts.values())))
    return ", ".join(f"{ACCOUNT_NAME[a]} {n}" for a, n in counts.items())


def exchange_down(exchange: str, accounts: list[str], reason: str, since: str,
                  counts: dict[str, int]) -> dict[str, str]:
    """``counts``: open positions per account as last seen before the failure."""
    who = "" if exchange == "Hyperliquid" else ": " + " и ".join(ACCOUNT_NAME[a] for a in accounts)
    held = ("Стопы и тейки стоят на самой бирже" if not counts or not any(counts.values())
            else f"Открыто: {_open_list(counts)}, стопы и тейки стоят на самой бирже")
    return {"title": f"{exchange} не отвечает{who}",
            "body": _sentence(f"с {since} {reason}", held,
                              "Пока связи нет, новые сделки и «Стоп всё» там не сработают")}


def exchange_up(exchange: str, start: str, end: str, minutes: float, before: dict[str, int],
                after: dict[str, int]) -> dict[str, str]:
    body = [f"Перерыв {max(1, round(minutes))} мин, с {start} до {end}"]
    if after:
        moved = [f"{ACCOUNT_NAME[a]} {before[a]} → {after[a]}" for a in after if a in before and before[a] != after[a]]
        body.append(f"Открытых позиций стало: {', '.join(moved)}. Проверьте сделки" if moved
                    else f"Открыто: {_open_list(after)}")
    return {"title": f"Восстановлено: {exchange} отвечает", "body": _sentence(*body)}


def account_problem(account: str, kind: str, reason: str) -> dict[str, str]:
    """One account does not trade although its exchange works: a refused key, or a setting."""
    name = "Hyperliquid" if account == "hl" else f"Bybit, {ACCOUNT_NAME[account]}"
    if kind == "key":
        return {"title": f"{name}: ключ не работает",
                "body": _sentence(reason, "Сделок на этом счёте не будет, пока ключ не заменён")}
    return {"title": f"{name}: счёт не торгует", "body": _sentence(reason)}


def account_ok(account: str) -> dict[str, str]:
    name = "Hyperliquid" if account == "hl" else f"Bybit, {ACCOUNT_NAME[account]}"
    return {"title": f"Восстановлено: {name}", "body": "Счёт снова работает."}


def days_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} день"
    return f"{n} дня" if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14) else f"{n} дней"


def key_ends(name: str, until: str, days: int, over: bool, how: str) -> dict[str, str]:
    if over:
        return {"title": f"Ключ истёк: {name}", "body": _sentence(f"Срок вышел {until}, сделок на этом счёте нет", how)}
    left = "меньше суток" if days < 1 else days_word(days)
    return {"title": f"Ключ скоро истечёт: {name}, {left}",
            "body": _sentence(f"Действует до {until}, потом сделки на этом счёте остановятся", how)}


def agent_errors(counts: dict[str, int], sample: str) -> dict[str, str]:
    total = sum(counts.values())
    who = ", ".join(f"{k} ×{v}" for k, v in sorted(counts.items(), key=lambda x: -x[1]))
    return {"title": f"Ошибки агентов: {total} за 15 мин", "body": f"{who}. {sample}"[:240]}


# ---- weekly report -----------------------------------------------------------------


def weekly(r: dict[str, Any]) -> dict[str, str]:
    """Push for swarm_core.analytics.weekly.build()."""
    if not r["trades"]:
        return {"title": f"Неделя {r['label']}: сделок не было", "body": "Закрытых сделок за неделю нет."}

    def ends(name: str, key: str, show: Any = str) -> str:
        best, worst = r["top"][key]["best"], r["top"][key]["worst"]
        got = [f"{show(x['key'])} {money(x['net'])}" for x in (best, worst) if x]
        return f"{name}: {' / '.join(got)}" if got else ""

    parts = [f"Сделок {r['trades']}, в плюс {r['wins']}", ends("Стратегии", "strategy"), ends("Монеты", "coin"),
             ends("Часы", "hour", lambda h: f"{h:02d}:00")]
    return {"title": f"Неделя {r['label']}: {money(r['net'])} USDT", "body": ". ".join(p for p in parts if p)[:240]}


# ---- morning summary ---------------------------------------------------------------


@dataclass
class Trade:
    symbol: str
    side: str
    strategy: str
    net: Decimal
    r: Decimal | None
    reason: str | None
    closed_at: datetime


@dataclass
class SummaryInput:
    since: datetime
    until: datetime
    trades: list[Trade]
    equity_start: Decimal | None
    equity_end: Decimal | None
    open_positions: list[dict[str, Any]]
    entries: int = 0
    rejects: Counter = field(default_factory=Counter)  # risk reject reason -> count
    agent_errors: Counter = field(default_factory=Counter)  # agent -> count
    pauses: list[str] = field(default_factory=list)
    halts: list[str] = field(default_factory=list)
    alerts: list[str] = field(default_factory=list)  # failure notifications sent in the window
    protection_failed: int = 0
    kill_on: bool = False
    kill_reason: str = ""


def _short_reason(r: str) -> str:
    r = r.strip()
    return r if len(r) <= 60 else r[:57] + "…"


def compose_summary(x: SummaryInput, label: str) -> dict[str, Any]:
    trades = sorted(x.trades, key=lambda t: t.closed_at)
    net = sum((t.net for t in trades), Decimal(0))
    wins = sum(1 for t in trades if t.net > 0)
    by: dict[str, list[Trade]] = defaultdict(list)
    for t in trades:
        by[t.strategy].append(t)
    strategies = []
    for name, ts in sorted(by.items(), key=lambda kv: sum(t.net for t in kv[1])):
        rs = [t.r for t in ts if t.r is not None]
        strategies.append({"strategy": name, "trades": len(ts), "wins": sum(1 for t in ts if t.net > 0),
                           "net": float(sum((t.net for t in ts), Decimal(0))),
                           "avg_r": round(float(sum(rs) / len(rs)), 2) if rs else None})
    eq_change = (x.equity_end - x.equity_start) if x.equity_start is not None and x.equity_end is not None else None
    eq_pct = (eq_change / x.equity_start * 100) if eq_change is not None and x.equity_start else None

    problems: list[str] = []
    if x.kill_on:
        problems.append(f"Торговля сейчас остановлена: {_short_reason(x.kill_reason) or 'kill switch'}")
    problems += [f"Остановка торговли: {_short_reason(h)}" for h in x.halts]
    problems += [f"Автопауза: {p}" for p in x.pauses]
    if x.protection_failed:
        problems.append(f"Не удалось поставить SL/TP на бирже: {x.protection_failed} раз")
    if x.agent_errors:
        problems.append("Ошибки агентов: " + ", ".join(f"{k} ×{v}" for k, v in x.agent_errors.most_common(4)))
    problems += x.alerts
    if x.rejects:
        top = ", ".join(f"«{_short_reason(k)}» ×{v}" for k, v in x.rejects.most_common(3))
        problems.append(f"Риск отклонил {sum(x.rejects.values())} заявок: {top}")
    losers = [s for s in strategies if s["trades"] >= 2 and s["net"] < 0 and s["wins"] == 0]
    problems += [f"{s['strategy']}: {s['trades']} убыточных подряд ({money(s['net'])} USDT)" for s in losers]

    head = (f"{money(net)} USDT за {len(trades)} сделок, {wins} в плюс" if trades
            else "Закрытых сделок не было")
    if eq_change is not None:
        head += f" · капитал {money(eq_change)} ({float(eq_pct or 0):+.2f}%)"
    lines = [head]
    for s in reversed(strategies):
        lines.append(f"• {s['strategy']}: {s['trades']} сд., {money(Decimal(str(s['net'])))} USDT"
                     + (f", {s['avg_r']:+.2f}R" if s["avg_r"] is not None else ""))
    if x.open_positions:
        lines.append("Открыто: " + ", ".join(f"{coin(p['symbol'])} {p['side'].upper()}" for p in x.open_positions))
    lines.append("Проблем нет" if not problems else f"Проблемы ({len(problems)}):")
    lines += [f"• {p}" for p in problems]

    push_body = head
    if x.open_positions:
        push_body += f". Открыто {len(x.open_positions)}"
    push_body += ". " + ("Проблем нет" if not problems else f"Проблем: {len(problems)} — {problems[0]}")
    return {
        "label": label, "since": x.since.isoformat(), "until": x.until.isoformat(),
        "net": float(net), "trades": len(trades), "wins": wins, "entries": x.entries,
        "equity_start": float(x.equity_start) if x.equity_start is not None else None,
        "equity_end": float(x.equity_end) if x.equity_end is not None else None,
        "equity_change": float(eq_change) if eq_change is not None else None,
        "strategies": strategies, "open_positions": x.open_positions, "problems": problems,
        "trade_list": [{"symbol": t.symbol, "side": t.side, "strategy": t.strategy, "net": float(t.net),
                        "r": float(t.r) if t.r is not None else None, "reason": close_word(t.reason),
                        "closed_at": t.closed_at.isoformat()} for t in trades],
        "text": "\n".join(lines),
        "push": {"title": f"Сводка {label}: {money(net)} USDT", "body": push_body[:240]},
    }
