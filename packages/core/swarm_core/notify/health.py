"""What the notifier knows about exchanges, services and API keys. Pure functions and the debounce: no network here."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

SNAPSHOT = "notify:health"  # Redis: last check, shown in the bell («Связь»)
ALERTS = "notify:health:alerts"  # Redis: problems already reported, so a restart neither repeats nor forgets them

KEY_DAYS = (14, 7, 3, 1, 0)  # a push this many days before a key ends; 0 = it has ended
RECOVERY_S = 60  # a problem is over only after this long without it: a flapping exchange gives one push, not ten

# Bybit codes that mean "this key is not accepted", not "Bybit is down"
KEY_CODES = {
    10003: "Bybit не узнаёт ключ",
    10004: "секрет не подходит к ключу",
    10005: "у ключа нет нужных прав",
    10010: "ключ привязан к другому IP",
    33004: "срок действия ключа истёк",
}
_BYBIT = re.compile(r"^/v5/\S+: (-?\d+) ?(.*)", re.S)
_HTTP = re.compile(r"'(\d{3}) [^']*' for url")


@dataclass(frozen=True)
class Fault:
    kind: str  # "link": the exchange does not answer; "key": it refuses the key; "config": our own settings
    text: str


def classify(error: str | None) -> Fault:
    """An error text from a follower's status (or str() of an exception) -> whose fault it is, in plain words."""
    e = (error or "").strip()
    if m := _BYBIT.match(e):
        code = int(m[1])
        if code in KEY_CODES:
            return Fault("key", f"{KEY_CODES[code]} (код {code})")
        if code in (10000, 10016):
            return Fault("link", f"внутренняя ошибка биржи (код {code})")
        if code in (10006, 10018):
            return Fault("link", f"биржа ограничила частоту запросов (код {code})")
        return Fault("link", f"ошибка {code}: {m[2][:80]}".rstrip(": "))
    if m := _HTTP.search(e):
        if m[1] == "401":
            return Fault("key", "биржа не принимает ключ (HTTP 401)")
        return Fault("link", f"биржа отвечает ошибкой HTTP {m[1]}")
    if re.search("[а-яё]", e, re.I):  # our services write their own reasons in Russian
        return Fault("config", e[:160])
    return Fault("link", "биржа не отвечает на запросы")  # timeouts and broken connections, often with an empty text


class Health:
    """Debounce: a problem is reported once it has lasted its grace period, and once more when it is over."""

    def __init__(self, grace: dict[str, float] | None = None, default: float = 0,
                 recovery: float = RECOVERY_S) -> None:
        self.grace, self.default, self.recovery = grace or {}, default, recovery
        self.bad_since: dict[str, float] = {}
        self.ok_since: dict[str, float] = {}
        self.alerted: dict[str, float] = {}  # id -> when the problem began

    def update(self, key: str, ok: bool, now: float) -> str | None:
        """Returns "down", "up" or None."""
        if ok:
            if key not in self.bad_since:
                return None
            if now - self.ok_since.setdefault(key, now) < self.recovery:
                return None
            self.bad_since.pop(key)
            if key in self.alerted:
                return "up"  # the caller reads the times with clear()
            self.ok_since.pop(key)
            return None
        self.ok_since.pop(key, None)
        first = self.bad_since.setdefault(key, now)
        if key not in self.alerted and now - first >= self.grace.get(key, self.default):
            self.alerted[key] = first
            return "down"
        return None

    def clear(self, key: str) -> tuple[float, float]:
        """Forget a reported problem that is over: when it began and when it ended."""
        began = self.alerted.pop(key)
        return began, self.ok_since.pop(key, began)

    def restore(self, alerted: dict[str, float]) -> None:
        self.alerted = dict(alerted)
        self.bad_since = dict(alerted)


def key_step(until: datetime, now: datetime) -> int | None:
    """The tightest reminder that is due for a key that ends at ``until``, or None while there is time."""
    left = (until - now).total_seconds() / 86400
    due = [d for d in KEY_DAYS if left <= d]
    return min(due) if due else None


def key_view(kid: str, name: str, until: datetime | None, now: datetime, **kw: Any) -> dict[str, Any]:
    days = None if until is None else max(0, int((until - now).total_seconds() // 86400))
    state = "ok" if until is None or key_step(until, now) is None else "down" if until <= now else "warn"
    return {"id": kid, "name": name, "until": until.astimezone(UTC).isoformat() if until else None, "days": days,
            "state": state} | kw
