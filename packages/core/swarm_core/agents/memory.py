"""Long-term trade memory: the market picture at each entry, matched against past closed trades.

Every proposal stores a small feature snapshot (in the Strategy Agent's step output). When a trade
closes its R multiple is booked on the decision. On a new setup the Strategy Agent looks up the most
similar past trades of the same strategy and side and adjusts size by how they ended.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from swarm_core.agents.base import AgentContext, AgentOpinion, Stance

K_NEAREST = 10
MIN_SIMILARITY = 0.6
MIN_CASES = 5  # below this the memory only informs, it does not change size
BLOCK_BELOW_R = -0.5  # similar cases this bad, with enough of them, veto the trade
BLOCK_MIN_CASES = 8


def _session(hour: int) -> str:
    return "asia" if hour < 7 else "london" if hour < 13 else "newyork" if hour < 21 else "late"


def snapshot(ctx: AgentContext, entry: AgentOpinion) -> dict[str, Any]:
    """Market features at the moment of the entry signal. Plain JSON types only."""
    h1, m15 = ctx.states.get("1h"), ctx.states.get("15m")
    scalper = ctx.opinions.get("scalper")
    analyst = ctx.opinions.get("market_analyst")
    funding = float((ctx.derivatives or {}).get("funding_avg") or (ctx.derivatives or {}).get("funding_rate") or 0)
    side = entry.stance.value
    liq_with = float(ctx.liquidations.get("sell" if side == "long" else "buy", 0))  # cascade the entry fades
    return {
        "symbol": ctx.symbol,
        "strategy": entry.strategy,
        "side": side,
        "regime_1h": h1.regime.value if h1 else None,
        "regime_15m": m15.regime.value if m15 else None,
        "adx_1h": round(h1.adx, 1) if h1 else None,
        "vol_rank_1h": round(h1.atr_pct_rank, 3) if h1 else None,
        "funding_bp": round(funding * 10_000, 2),  # basis points; sign relative to the side below
        "funding_with_bp": round((funding if side == "short" else -funding) * 10_000, 2),
        "liq_fade_musd": round(liq_with / 1e6, 2),
        "scalper": _agree(scalper, side),
        "analyst": _agree(analyst, side),
        "session": _session(ctx.now.hour),
        "rr": float(entry.levels.rr) if entry.levels else None,
    }


def _agree(op: AgentOpinion | None, side: str) -> int:
    if op is None or op.stance not in (Stance.LONG, Stance.SHORT):
        return 0
    return 1 if op.stance.value == side else -1


def similarity(a: dict[str, Any], b: dict[str, Any]) -> float:
    """0..1. Categorical features match or not; numeric ones decay with distance."""
    score = weight = 0.0

    def cat(key: str, w: float) -> None:
        nonlocal score, weight
        if a.get(key) is None or b.get(key) is None:
            return
        weight += w
        score += w * (a[key] == b[key])

    def num(key: str, w: float, scale: float) -> None:
        nonlocal score, weight
        if a.get(key) is None or b.get(key) is None:
            return
        weight += w
        score += w * max(0.0, 1 - abs(float(a[key]) - float(b[key])) / scale)

    cat("regime_1h", 2.0)
    cat("regime_15m", 1.0)
    cat("scalper", 1.0)
    cat("analyst", 1.0)
    cat("session", 0.5)
    cat("symbol", 0.5)
    num("adx_1h", 1.0, 25)
    num("vol_rank_1h", 1.0, 0.5)
    num("funding_with_bp", 0.5, 5)
    num("liq_fade_musd", 0.5, 3)
    num("rr", 0.5, 2)
    return score / weight if weight else 0.0


@dataclass(frozen=True)
class Recall:
    cases: int
    avg_r: float | None
    win_rate: float | None
    best_match: float | None
    examples: list[dict[str, Any]]


def recall(current: dict[str, Any], past: list[tuple[dict[str, Any], float]], k: int = K_NEAREST) -> Recall:
    """Nearest past trades of the same strategy and side, above the similarity floor."""
    pool = [(similarity(current, f), f, r) for f, r in past
            if f.get("strategy") == current.get("strategy") and f.get("side") == current.get("side")]
    near = sorted((p for p in pool if p[0] >= MIN_SIMILARITY), key=lambda p: p[0], reverse=True)[:k]
    if not near:
        return Recall(0, None, None, None, [])
    rs = [r for _, _, r in near]
    return Recall(
        cases=len(near), avg_r=sum(rs) / len(rs), win_rate=sum(r > 0 for r in rs) / len(rs),
        best_match=near[0][0],
        examples=[{"similarity": round(s, 2), "r": round(r, 2), "symbol": f.get("symbol"),
                   "regime_1h": f.get("regime_1h"), "session": f.get("session")} for s, f, r in near[:3]],
    )


def size_effect(rc: Recall) -> tuple[float, bool]:
    """(size multiplier, veto) from recalled cases."""
    if rc.cases < MIN_CASES or rc.avg_r is None:
        return 1.0, False
    if rc.cases >= BLOCK_MIN_CASES and rc.avg_r <= BLOCK_BELOW_R:
        return 0.0, True
    return max(0.5, min(1.3, 1 + 0.5 * rc.avg_r)), False
