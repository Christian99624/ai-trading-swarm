"""Positioning Agent: where the crowd and the top traders stand, and how fast open interest grows.

Reads the latest z-scores (15m periods, against the last 3 days) of the venue's long/short account ratio, the
top traders' position ratio (Binance only) and the 1h open interest change. Votes on nothing. For strategies
where the history check kept a rule (`filters.json`) it halves or skips a trade that goes with an overcrowded
side, against the top traders, or into an open-interest spike. Elsewhere it only reports.
"""

from __future__ import annotations

from typing import Any

from swarm_core.agents import filters as F
from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Stance

# z-scores on 15m periods against the last 3 days (live history began 18.12.2026, so a longer window would idle).
# 15m because Bybit's history endpoints would need 3x the requests at 5m; live 5m rows are resampled to match.
PERIOD = "15min"
POS_WINDOW = 288
POS_MIN = 96  # one day
OI_CHANGE_ROWS = 4  # 1h


def _z(x: Any) -> Any:
    mu = x.rolling(POS_WINDOW, min_periods=POS_MIN).mean()
    sd = x.rolling(POS_WINDOW, min_periods=POS_MIN).std()
    return (x - mu) / sd.where(sd > 0)


def positioning_z(ls_all: Any, ls_top: Any = None, oi: Any = None, taker: Any = None) -> Any:
    """pandas Series on one 15m index -> DataFrame crowd_z, top_z, oi_z, taker_1h. Shared by the live agent and
    the history check (`ml/agent_filters.py`), so both see the same numbers."""
    import numpy as np
    import pandas as pd

    d = pd.DataFrame(index=ls_all.index)
    d["crowd_z"] = _z(np.log(ls_all.where(ls_all > 0)))
    if ls_top is not None:
        d["top_z"] = _z(np.log(ls_top.where(ls_top > 0)))
    if oi is not None:
        d["oi_z"] = _z(np.log(oi.where(oi > 0)).diff(OI_CHANGE_ROWS))
    if taker is not None:
        d["taker_1h"] = np.log(taker.where(taker > 0)).rolling(OI_CHANGE_ROWS, min_periods=2).mean()
    return d.replace([np.inf, -np.inf], np.nan)


def to_period(df: Any) -> Any:
    """Rows stamped with their period start (5m or 15m) -> 15m periods, last value of each."""
    return df.resample(PERIOD, label="left", closed="left").last()


def latest(frame: Any) -> dict[str, Any]:
    """Last row of positioning_z as plain floats (None where unknown), plus the row count."""
    import math

    out: dict[str, Any] = {"rows": len(frame)}
    if len(frame):
        for k, v in frame.iloc[-1].items():
            out[k] = None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), 3)
    return out


def _fmt(x: float | None) -> str:
    return "н/д" if x is None else f"{x:+.1f}"


class PositioningAgent(BaseAgent):
    code = "positioning"
    name = "Positioning Agent"
    role = "Смотрит перекос толпы (лонги/шорты), позиции топ-трейдеров и всплески открытого интереса."

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        entry = ctx.opinions.get("entry")
        p = ctx.positioning or {}
        crowd, top, oi = p.get("crowd_z"), p.get("top_z"), p.get("oi_z")
        data = {"crowd_z": crowd, "top_z": top, "oi_z": oi, "taker_1h": p.get("taker_1h"), "rows": p.get("rows", 0),
                "size_mult": 1.0}
        if crowd is None and top is None and oi is None:
            return self.opinion(Stance.INFO, 1, "мало истории позиционирования (нужно от 1 дня)", data=data)
        seen = f"толпа {_fmt(crowd)}σ, топ-трейдеры {_fmt(top)}σ, OI за час {_fmt(oi)}σ"
        if not entry or entry.stance not in (Stance.LONG, Stance.SHORT):
            return self.opinion(Stance.INFO, 1, seen, data=data)
        s = 1 if entry.stance is Stance.LONG else -1
        z = F.param("crowd_z", 2.0)
        hits = []
        if crowd is not None and s * crowd >= z:
            hits.append(("positioning.crowd", "толпа уже перегружена в эту сторону"))
        if top is not None and -s * top >= z:
            hits.append(("positioning.top_traders", "топ-трейдеры стоят против"))
        if oi is not None and oi >= F.param("oi_z", 2.5):
            hits.append(("positioning.oi_spike", "всплеск открытого интереса"))
        mult, why = 1.0, []
        for rule, text in hits:
            act = F.action(rule, entry.strategy)
            if act is None:
                why.append(f"{text} (для {entry.strategy} не проверено на истории, только отчёт)")
                continue
            mult = min(mult, F.SIZE[act])
            why.append(f"{text}: {'пропуск' if act == 'block' else 'размер вдвое меньше'}")
        data |= {"size_mult": mult, "flags": [r for r, _ in hits]}
        text = seen + ("; " + "; ".join(why) if why else "; перекоса нет")
        if mult == 0:
            return self.opinion(Stance.BLOCK, 1, text, data=data)
        return self.opinion(Stance.INFO, 1, text, data=data)
