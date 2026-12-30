"""Pauses a live lab strategy whose demo trades fall clearly short of its backtest.

Rule, fixed before looking at any live result: at least MIN_TRADES closed trades since the strategy went live
(or since the user turned it back on after a pause), the live average R below zero, and that average more than
T_LIMIT standard errors below the average R of the lab test. A run of bad luck that the backtest itself would produce
does not trip it; a strategy that does not trade the way it was tested does.

The standard error uses the spread of the test's trades. A dozen live trades of a strategy with a 25% win rate are often
nothing but stops, their own spread is close to zero, and any shortfall then looks certain: on Bybit 2021-2026 the first
version (12 trades, live spread) paused 57% of the good strategies within 200 trades, this one 35%.

A pause sets `is_enabled = False` with the reason: the strategy keeps its row, its coins and its statistics, open
positions keep their exits, and the user turns it back on in the «Стратегии» tab. Counting then restarts.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any

from swarm_core.config.settings import Settings
from swarm_core.db.models import AuditLogRow, StrategyRow
from swarm_core.lab import live_set, quality

MIN_TRADES = 30
T_LIMIT = 2.0
ACTOR = "agent:monitor"


def verdict(live_r: list[float], lab_r: float | None, lab_sd: float | None = None) -> dict[str, Any]:
    """{'pause': bool, 'n', 'mean', 't', 'reason'} for the live R multiples against the lab's average R and spread."""
    n = len(live_r)
    out: dict[str, Any] = {"pause": False, "n": n, "lab_avg_r": lab_r, "mean": None, "t": None}
    if n == 0:
        return out | {"reason": "нет закрытых сделок"}
    mean = sum(live_r) / n
    out["mean"] = mean
    if n < MIN_TRADES:
        return out | {"reason": f"мало сделок ({n} из {MIN_TRADES})"}
    if lab_r is None:
        return out | {"reason": "нет результата лаборатории для сравнения"}
    sd = lab_sd if lab_sd is not None else math.sqrt(sum((x - mean) ** 2 for x in live_r) / (n - 1))
    t = (mean - lab_r) / (sd / math.sqrt(n)) if sd > 0 else (-99.0 if mean < lab_r else 99.0)
    out["t"] = t
    if mean < 0 and t < -T_LIMIT:
        return out | {"pause": True, "reason": f"на демо {mean:+.2f}R за сделку на {n} сделках против "
                                                f"{lab_r:+.2f}R в тесте (t = {t:.1f})"}
    return out | {"reason": f"в пределах теста: {mean:+.2f}R против {lab_r:+.2f}R"}


async def check(s: Any, cfg: Settings, load: Any = live_set.load_results,
                now: datetime | None = None) -> list[dict[str, Any]]:
    """Look at every enabled live lab strategy; pause the ones that fail. Returns what was paused."""
    now = now or datetime.now(UTC)
    paused = []
    for code, e in (await live_set.entries(s, cfg)).items():
        if not e["enabled"]:
            continue
        row = await s.get(StrategyRow, live_set.PREFIX + code, with_for_update=True, populate_existing=True)
        p = row.params or {}
        live_r = await quality.live_results(s, code, p)
        test = quality.test_stats(quality.report_of(code, e["timeframe"], load)) or {}
        v = verdict(live_r, test.get("avg_r"), test.get("r_sd"))
        if not v["pause"]:
            continue
        row.is_enabled = False
        row.disabled_reason = f"автопауза: {v['reason']}"[:256]
        row.params = {**p, "paused_at": now.isoformat()}
        s.add(AuditLogRow(actor=ACTOR, action="lab_strategy_pause", target=row.code, before={"enabled": True},
                          after={"enabled": False, **{k: v[k] for k in ("n", "mean", "t", "lab_avg_r", "reason")}}))
        paused.append({"code": code, "timeframe": e["timeframe"], **v})
    return paused
