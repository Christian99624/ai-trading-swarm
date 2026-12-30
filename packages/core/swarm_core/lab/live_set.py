"""Which lab strategies trade live: the set lives in `strategies.params` of the `lab:<code>` rows.

The dashboard adds and removes strategies, the agents service reads the set before every decision, so no
restart is needed. LAB_STRATEGIES only seeds it on the first start. A removed strategy keeps its row with
`live: false`: its statistics stay, and the automatic step does not bring back what the user took out.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from swarm_core.config.settings import Settings
from swarm_core.db.models import AuditLogRow, StrategyRow, SystemState
from swarm_core.lab.base import LabStrategy
from swarm_core.lab.runner import TEST_TFS, results_path
from swarm_core.lab.strategies import REGISTRY

PREFIX = "lab:"
AUTO_KEY = "lab_auto_add"  # {"enabled": bool}, written by the dashboard
SEEN_KEY = "lab_auto_runs"  # {"native" | tf: generated_at} of the lab runs already looked at
MAX_HISTORY_DAYS = 730


class LiveSetError(ValueError):
    """Why a strategy cannot be added, in words for the dashboard."""


def stop_twin(code: str) -> str:
    """The code that trades for `code`: a strategy without a stop (whole-balance sizing) trades as its `_stop` variant,
    the same entries and exits plus a protective stop at 3 x ATR14, sized at the account's risk per trade."""
    cls = REGISTRY.get(code)
    twin = f"{code}_stop"
    return twin if cls is not None and cls.sizing != "risk" and twin in REGISTRY else code


def add_blocker(cls: type[LabStrategy], timeframe: str | None = None) -> str | None:
    """Why the dashboard's «+ В торговлю» cannot put this strategy into trading: a strategy without a stop goes in as
    its `_stop` variant (stop_twin), so only that variant's own blocker counts. The verdict never blocks."""
    twin = stop_twin(cls.code)
    return blocker(REGISTRY[twin], timeframe) if twin != cls.code else blocker(cls, timeframe)


def blocker(cls: type[LabStrategy], timeframe: str | None = None) -> str | None:
    """Why this strategy cannot trade live the way it was tested, or None."""
    tf = timeframe or cls.timeframe
    if cls.code.startswith("ag_"):
        return "это сетап агентов, он уже есть во вкладке «Стратегии»"
    if tf == "3m":
        return "агенты принимают решения раз в 5 минут, таймфрейм 3m им недоступен"
    if cls.sizing != "risk":
        twin = f"{cls.code}_stop"
        return "у стратегии нет стопа" + (f", добавьте вариант со стопом: {twin}" if twin in REGISTRY else "")
    if cls.exits.trailing:
        return "трейлинг-стоп стратегии в торговле не поддерживается"
    if cls.code.startswith(("sa_", "smc_")) and not cls.live_limits:
        return "стратегия входит отложенными ордерами или двигает цель, в торговле это не поддерживается"
    if history_days(cls, tf, 0) > MAX_HISTORY_DAYS:
        return "стратегии нужно слишком много истории"
    return None


TREND_DAYS = 160  # 1h history the agents turn into daily candles for the SMA100 filter of a _trend strategy


def daily_frames(cls: type[LabStrategy], timeframe: str) -> bool:
    """A _trend strategy below 1h: its daily filter comes from 1h history, the 5m candles are too short."""
    return (cls.code.endswith("_trend") or getattr(cls, "daily_trend", False)) and base_tf(timeframe) == "5m"


def base_tf(timeframe: str) -> str:
    """Candles the live signal is built from: 1h for slow strategies, 5m for the ones below an hour."""
    return "5m" if timeframe in ("5m", "15m", "30m") else "1h"


def history_days(cls: type[LabStrategy], timeframe: str, default: int) -> int:
    """Days of 1h history; more than the default only for strategies with an unusually long warm-up."""
    from swarm_core.lab.indicators import TF_SECONDS
    if cls.warmup <= LabStrategy.warmup:
        return default
    return max(default, int(cls.warmup * TF_SECONDS[timeframe] / 86400 * 1.1) + 1)


def load_results(tf: str | None) -> dict[str, Any] | None:
    p = results_path(tf)
    return json.loads(p.read_text()) if p.exists() else None


def lab_symbols(result: dict[str, Any], allowed: list[str]) -> list[str]:
    """Coins where the strategy made money out of sample; every tested coin when there is none."""
    per = {s: v["out_of_sample"] for s, v in result["per_symbol"].items() if s in allowed}
    return [s for s, o in per.items() if o["trades"] and o["net_pnl"] > 0] or list(per)


def _entry(row: StrategyRow, cfg: Settings) -> dict[str, Any] | None:
    code = row.code.removeprefix(PREFIX)
    p = row.params or {}
    if code not in REGISTRY or not p.get("live", code in cfg.lab_strategies):
        return None
    return {"code": code, "enabled": row.is_enabled, "symbols": p.get("symbols") or cfg.lab_symbols_for(code),
            "timeframe": p.get("timeframe") or REGISTRY[code].timeframe, "added_by": p.get("added_by", "seed"),
            "added_at": p.get("added_at"), "risk_mult": p.get("risk_mult")}


async def entries(s: Any, cfg: Settings) -> dict[str, dict[str, Any]]:
    from swarm_core.lab import builder, search

    await builder.sync(s)  # strategies from the dashboard's builder join the registry of this process
    await search.sync(s)  # and so do the finds of the night search
    rows = (await s.scalars(select(StrategyRow).where(StrategyRow.code.like(f"{PREFIX}%"))
                            .order_by(StrategyRow.code))).all()
    return {e["code"]: e for r in rows if (e := _entry(r, cfg))}


async def seed(s: Any, cfg: Settings) -> None:
    """First start: LAB_STRATEGIES become the stored set. Rows that already carry a choice are left alone."""
    for code in cfg.lab_strategies:
        if code in REGISTRY:
            await s.execute(insert(StrategyRow).values(code=PREFIX + code, name=REGISTRY[code].name[:128], params={})
                            .on_conflict_do_nothing())
    for row in (await s.scalars(select(StrategyRow).where(StrategyRow.code.like(f"{PREFIX}%")))).all():
        code = row.code.removeprefix(PREFIX)
        if code in REGISTRY and "live" not in (row.params or {}):
            row.params = {**(row.params or {}), "live": code in cfg.lab_strategies, "added_by": "seed",
                          "symbols": cfg.lab_symbols_for(code), "timeframe": REGISTRY[code].timeframe}


def check_symbols(symbols: list[str], result: dict[str, Any], cfg: Settings) -> list[str]:
    ok = [x for x in cfg.lab_symbols if x in result["per_symbol"]]
    bad = [x for x in symbols if x not in ok]
    if bad or not symbols:
        raise LiveSetError(f"монеты не из теста лаборатории: {', '.join(bad)}" if bad else "выберите хотя бы одну монету")
    return [x for x in ok if x in symbols]


async def add(s: Any, cfg: Settings, code: str, result: dict[str, Any], *, timeframe: str | None, actor: str,
              symbols: list[str] | None = None, risk_mult: float | None = None,
              hl_risk_mult: float | None = None) -> dict[str, Any]:
    cls = REGISTRY.get(code)
    if cls is None:
        raise LiveSetError("неизвестная стратегия")
    tf = timeframe or cls.timeframe
    why = blocker(cls, tf)
    if why:
        raise LiveSetError(why)
    syms = check_symbols(symbols if symbols is not None else lab_symbols(result, cfg.lab_symbols), result, cfg)
    await s.execute(insert(StrategyRow).values(code=PREFIX + code, name=cls.name[:128], params={"live": False})
                    .on_conflict_do_nothing())
    row = await s.get(StrategyRow, PREFIX + code, with_for_update=True, populate_existing=True)
    if _entry(row, cfg):
        raise LiveSetError("стратегия уже в торговле")
    before = {"params": row.params, "enabled": row.is_enabled}
    row.params = {"live": True, "symbols": syms, "timeframe": tf, "added_by": actor,
                  "added_at": datetime.now(UTC).isoformat(),
                  "trial": True}  # lab/quality.py: a quarter of the risk first
    if risk_mult is not None:
        row.params["risk_mult"] = risk_mult  # share of the account's risk per trade, e.g. 0.25 for a trial run
    if hl_risk_mult is not None:
        row.params["hl_risk_mult"] = hl_risk_mult  # the same share on Hyperliquid, which has its own risk per trade
    row.is_enabled, row.disabled_reason = True, None
    s.add(AuditLogRow(actor=actor, action="lab_strategy_add", target=row.code, before=before,
                      after={"params": row.params, "verdict": result["verdict"]}))
    return _entry(row, cfg)  # type: ignore[return-value]


async def update_live(s: Any, cfg: Settings, code: str, *, actor: str, symbols: list[str] | None = None,
                      remove: bool = False, result: dict[str, Any] | None = None) -> None:
    """Change the coins of a live strategy, or take it out of trading (open positions keep their exit rules)."""
    row = await s.get(StrategyRow, PREFIX + code, with_for_update=True, populate_existing=True)
    entry = _entry(row, cfg) if row is not None else None
    if row is None or entry is None:
        raise LiveSetError("стратегии нет в торговле")
    before = {"params": row.params}
    p = {**(row.params or {}), "symbols": entry["symbols"], "timeframe": entry["timeframe"], "live": not remove}
    if symbols is not None:
        ok = result or {"per_symbol": dict.fromkeys(cfg.lab_symbols)}
        p["symbols"] = check_symbols(symbols, ok, cfg)
    row.params = p
    s.add(AuditLogRow(actor=actor, action="lab_strategy_remove" if remove else "lab_strategy_symbols",
                      target=row.code, before=before, after={"params": p}))


async def set_full_risk(s: Any, cfg: Settings, code: str, full: bool, *, actor: str) -> None:
    """The owner's choice: the strategy's full risk now, or the automatic share (lab/quality.py)."""
    row = await s.get(StrategyRow, PREFIX + code, with_for_update=True, populate_existing=True)
    if row is None or _entry(row, cfg) is None:
        raise LiveSetError("стратегии нет в торговле")
    before = {"params": row.params}
    row.params = {**(row.params or {}), "risk_full": full}
    s.add(AuditLogRow(actor=actor, action="lab_strategy_risk", target=row.code, before=before,
                      after={"params": row.params}))


async def get_state(s: Any, key: str) -> dict[str, Any] | None:
    row = await s.get(SystemState, key)
    return row.value if row else None


async def set_state(s: Any, key: str, value: dict[str, Any]) -> None:
    await s.execute(insert(SystemState).values(key=key, value=value)
                    .on_conflict_do_update(index_elements=["key"], set_={"value": value, "updated_at": func.now()}))


async def auto_enabled(s: Any) -> bool:
    return bool((await get_state(s, AUTO_KEY) or {"enabled": True})["enabled"])


async def auto_add(s: Any, cfg: Settings, load: Any = load_results) -> list[dict[str, Any]]:
    """Add the PASS strategies of lab runs that appeared since the last look. The first look only remembers
    the runs that exist, so switching this on does not change what trades. Never removes anything, and skips
    strategies that were in the set before: taking one out is the user's decision."""
    docs = {tf or "native": load(tf) for tf in (None, *TEST_TFS)}
    now = {k: d["generated_at"] for k, d in docs.items() if d}
    seen = await get_state(s, SEEN_KEY)
    if seen == now:
        return []
    await set_state(s, SEEN_KEY, now)
    if seen is None or not await auto_enabled(s):
        return []
    out = []
    passed = [(r, None if k == "native" else k) for k, gen in now.items() if seen.get(k) != gen
              for r in docs[k]["strategies"] if r["verdict"] == "PASS"]
    # a strategy that passed on several timeframes trades the one with the best out-of-sample Sharpe
    for r, tf in sorted(passed, key=lambda x: -(x[0].get("out_of_sample", {}).get("sharpe") or 0)):
        if r["code"].startswith(("cb_", "as_")) or await s.get(StrategyRow, PREFIX + r["code"]) is not None:
            # builder strategies and finds of the night search go to trading only by the user's own «+»
            continue
        try:
            out.append(await add(s, cfg, r["code"], r, timeframe=tf, actor="agent:lab"))
        except LiveSetError as e:
            s.add(AuditLogRow(actor="agent:lab", action="lab_strategy_skip", target=PREFIX + r["code"], before={},
                              after={"reason": str(e), "timeframe": tf}))
    return out
