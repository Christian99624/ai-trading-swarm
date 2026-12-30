"""What became of a main-account trade on a copying account (HyroTrader prop, Hyperliquid): copied, or why not."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

WAIT = timedelta(seconds=30)  # both services look at the main account every few seconds
ACTION_WINDOW = timedelta(minutes=5)  # an action this soon after the main entry is about that entry


def _at(v: str) -> datetime:
    return datetime.fromisoformat(v)


def _main_id(t: dict[str, Any]) -> str | None:
    return t.get("main_id") or t.get("position_id")


def copy_of(main_id: str, symbol: str, opened_at: datetime, now: datetime, *, opened: list[dict], closed: list[dict],
            skips: list[dict], actions: list[dict], since: datetime | None) -> dict[str, Any]:
    """``opened`` / ``closed``: the account's own trade journal; ``skips``: reasons its service wrote down.

    state: open | closed | wait (just opened on the main account) | skipped | unknown. Without a written reason (a trade
    from before reasons were kept) it is taken from the account's action log or journal where they leave no doubt."""
    for t in opened:
        if _main_id(t) == main_id:
            return {"state": "open", "qty": t.get("qty"), "opened_at": t["opened_at"], "manual": bool(t.get("manual"))}
    mine = [t for t in closed if _main_id(t) == main_id]
    if mine:
        known = [Decimal(t["pnl"]) for t in mine if t.get("pnl") is not None]
        return {"state": "closed", "pnl": str(sum(known)) if len(known) == len(mine) else None,
                "closed_at": max(t["closed_at"] for t in mine if t.get("closed_at")) if
                any(t.get("closed_at") for t in mine) else None}

    def why(reason: str) -> dict[str, Any]:
        return {"state": "skipped", "reason": reason}

    for s in skips:  # newest first
        if s.get("main_id") == main_id:
            return why(s["reason"])
    if since and opened_at < since:
        return why("открыта до подключения этого счёта")
    if now - opened_at < WAIT:
        return {"state": "wait"}
    for a in actions:  # newest first
        if a.get("symbol") == symbol and opened_at <= _at(a["ts"]) <= opened_at + ACTION_WINDOW:
            if a["kind"] == "skip" and a.get("detail"):
                return why(a["detail"])
            if a["kind"] == "open" and not a["ok"]:
                return why(f"биржа не приняла ордер: {a['detail']}")
            if a["kind"] == "open" and str(a.get("detail", "")).startswith("проверка без ордеров"):
                return why("реальные ордера были выключены")
    for t in opened + closed:
        if t.get("symbol") == symbol and _at(t["opened_at"]) < opened_at \
                and (not t.get("closed_at") or _at(t["closed_at"]) > opened_at):
            return why("на счёте ещё шла прежняя сделка по этой монете")
    return {"state": "unknown", "reason": "причина не записана"}
