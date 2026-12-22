"""Trade replay: what the swarm saw and did in one trade, as events on the time axis plus plain-language reasons.

Pure functions; services/gateway/trades_api.py reads the rows and candles and calls them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from swarm_core.domain.models import TIMEFRAMES
from swarm_core.notify.messages import price as fmt

AUTO_BARS = 150  # the default timeframe keeps the trade itself within this many bars
MAX_BARS = 1500  # finer timeframes than this are not offered
AFTER_BARS = 40
NOT_VOTERS = ("orchestrator", "risk_manager")


@dataclass(frozen=True)
class Event:
    ts: datetime
    kind: str  # signal | entry | add | reduce | stop | target | exit
    title: str
    text: str = ""
    price: Decimal | None = None


def is_long(side: str) -> bool:
    return side in ("buy", "long")


def bars_in(tf: str, start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds() // TIMEFRAMES[tf]) + 1


def timeframes_for(start: datetime, end: datetime, available: Iterable[str]) -> list[str]:
    """Timeframes a trade can be replayed on, finest first. The coarsest one always stays."""
    tfs = sorted((t for t in available if t in TIMEFRAMES), key=lambda t: TIMEFRAMES[t])
    return [t for t in tfs if bars_in(t, start, end) <= MAX_BARS] or tfs[-1:]


def auto_order(start: datetime, end: datetime, tfs: list[str]) -> list[str]:
    """Timeframes to try by default: the finest that shows the trade in AUTO_BARS, then coarser, then finer ones."""
    fit = [t for t in tfs if bars_in(t, start, end) <= AUTO_BARS]
    return fit + [t for t in reversed(tfs) if t not in fit]


def context_bars(tf: str, start: datetime, end: datetime, signal: datetime | None) -> int:
    """Bars shown before the entry: enough to see the setup, not so many that the trade gets lost. A limit order can
    wait for hours, so the signal is kept in view when it is not too far back."""
    n = min(120, max(40, bars_in(tf, start, end)))
    wait = bars_in(tf, signal, start) + 5 if signal is not None and signal <= start else 0
    return max(n, wait) if wait <= 300 else n


def _dec(v: Any) -> Decimal | None:
    return None if v in (None, "", "None") else Decimal(str(v))


def first_level(now: Decimal | None, field: str, befores: Iterable[dict | None]) -> Decimal | None:
    """A stop or target as it was at the entry: what the first recorded move replaced, else the current one."""
    return next((_dec(b[field]) for b in befores if b and field in b), now)


def level_events(changes: Iterable[tuple[datetime, str, dict | None, dict | None]],
                 rationales: Iterable[tuple[datetime, Any, str]]) -> list[Event]:
    """Stop and target moves from the audit log; an Exit Agent move carries its rationale."""
    said = list(rationales)
    out = []
    for ts, actor, before, after in changes:
        who = "Exit Agent" if actor == "agent:exit" else "Вы"
        for field, kind, word in (("stop_loss", "stop", "стоп"), ("take_profit", "target", "тейк")):
            old, new = _dec((before or {}).get(field)), _dec((after or {}).get(field))
            if new is None or new == old:
                continue
            why = next((text for t, level, text in said if kind == "stop" and actor == "agent:exit"
                        and _dec(level) == new and abs((t - ts).total_seconds()) < 10), "")
            move = f"{fmt(old)} → {fmt(new)}" if old is not None else fmt(new)
            out.append(Event(ts, kind, f"{who}: {word} {move}", why, new))
    return out


def fill_events(fills: Iterable[tuple[datetime, str, Decimal, Decimal]], side: str) -> list[Event]:
    """Fills between the first one (the entry) and the last one (the exit): added to or reduced the position."""
    long = is_long(side)
    return [Event(ts, "add", "Добор позиции", f"объём {qty.normalize():f}", px) if is_long(s) == long
            else Event(ts, "reduce", "Закрыта часть", f"объём {qty.normalize():f}", px) for ts, s, px, qty in fills]


def entry_reasons(steps: Iterable[dict[str, Any]], side: str) -> dict[str, list[dict[str, Any]]]:
    """Agents that argued for the trade (the one that set the levels first) and those that voted against it."""
    want = "long" if is_long(side) else "short"
    other = "short" if want == "long" else "long"
    voters = [s for s in steps if s["rationale"] and s["agent"] not in NOT_VOTERS]
    pro = [s for s in voters if s["levels"] or s["stance"] == want]
    pro.sort(key=lambda s: (not s["levels"], -s["confidence"]))
    con = sorted((s for s in voters if s["stance"] == other and not s["levels"]), key=lambda s: -s["confidence"])

    def pick(rows: list[dict[str, Any]], n: int) -> list[dict[str, Any]]:
        return [{k: s[k] for k in ("agent", "confidence", "rationale")} for s in rows[:n]]
    return {"for": pick(pro, 4), "against": pick(con, 3)}


def exit_reason(side: str, reason: str | None, entry: Decimal, exit_price: Decimal | None, stop: Decimal | None,
                first_stop: Decimal | None, target: Decimal | None, rationale: str | None = None) -> tuple[str, str]:
    """(short name, why it closed) in the words the terminal shows."""
    raw = reason or ""
    approx = " Биржа не прислала точную цену закрытия, она примерная." if raw.endswith("?") else ""
    code = raw.rstrip("?")
    sign = 1 if is_long(side) else -1
    if code == "stop_loss":
        if stop is None:
            return "Стоп", f"Цена дошла до стопа.{approx}"
        if (stop - entry) * sign >= 0:
            text = f"Цена вернулась к стопу {fmt(stop)}. Его уже передвинули в безубыток или дальше в прибыль."
        elif first_stop is not None and (stop - first_stop) * sign > 0:
            text = f"Цена дошла до стопа {fmt(stop)}, который раньше подтянули с {fmt(first_stop)}."
        else:
            text = f"Цена дошла до стопа {fmt(stop)}: идея сделки не сработала."
        return "Стоп", text + approx
    if code == "take_profit":
        return "Тейк", f"Цена дошла до цели{f' {fmt(target)}' if target is not None else ''}.{approx}"
    if code == "agent_exit":
        return "Exit Agent", rationale or "Exit Agent закрыл позицию по своим правилам, пояснение не сохранилось."
    if code == "manual":
        return "Вручную", "Позицию закрыли кнопкой в терминале."
    if code == "liquidation":
        return "Ликвидация", "Биржа принудительно закрыла позицию."
    if code == "exchange":
        return "На бирже", ("Позицию закрыли на Bybit, не рой: например, в приложении биржи. "
                            f"Цена закрытия далеко от стопа и тейка.{approx}")
    if "flatten" in code:
        return "Закрытие всех", "Все позиции закрыты разом: «Стоп всё» или Kill Switch."
    return "Система", f"Причина в журнале: {raw or 'не записана'}."


def excursion(side: str, entry: Decimal, exit_price: Decimal | None, qty: Decimal, first_stop: Decimal | None,
              high: Decimal | None, low: Decimal | None) -> dict[str, dict[str, float | None]]:
    """Best and worst point of the trade, before fees. The entry and exit prices count too."""
    seen = [p for p in (entry, exit_price, high, low) if p is not None]
    hi, lo = max(seen), min(seen)
    risk = abs(entry - first_stop) if first_stop is not None else None

    def at(px: Decimal) -> dict[str, float | None]:
        move = px - entry if is_long(side) else entry - px
        return {"price": float(px), "usdt": float(move * qty), "r": float(move / risk) if risk else None}
    return {"best": at(hi if is_long(side) else lo), "worst": at(lo if is_long(side) else hi)}
