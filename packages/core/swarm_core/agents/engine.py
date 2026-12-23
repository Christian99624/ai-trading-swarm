"""Decision Engine: runs the agent pipeline and turns opinions into one decision. Pure logic, no I/O.

Pipeline order matters (later agents read earlier opinions):
market_analyst -> entry -> scalper -> news -> positioning -> session -> portfolio -> hedge -> strategy
-> risk_manager

Consensus:
- any BLOCK -> no trade (Risk Manager, News, Positioning, Session, Portfolio, Hedge and Strategy can block)
- Entry must propose a side with levels
- the Market Analyst must not point the opposite way
- weighted score of directional votes (agreeing +, opposing -, neutral 0) must reach the threshold
- size = Risk Manager qty x min(1, product of the size_mult of the filter agents), floored to the lot size
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Levels, Stance

PIPELINE = ("market_analyst", "entry", "scalper", "news", "positioning", "session", "portfolio", "hedge", "strategy",
            "risk_manager")
SIZERS = ("positioning", "session", "portfolio", "hedge", "strategy")  # agents whose size_mult scales the trade
WEIGHTS: dict[str, float] = {"market_analyst": 0.35, "entry": 0.35, "scalper": 0.2, "news": 0.1}
THRESHOLD = 0.45


@dataclass
class Decision:
    status: str  # no_trade | proposed
    summary: str
    side: Stance | None = None
    confidence: float = 0.0
    levels: Levels | None = None
    qty: Decimal = Decimal(0)
    strategy: str | None = None
    size_mult: Decimal = Decimal(1)  # cut by the filter agents, already in qty
    votes: dict[str, float] = field(default_factory=dict)
    opinions: list[AgentOpinion] = field(default_factory=list)


async def run_pipeline(agents: dict[str, BaseAgent], ctx: AgentContext) -> list[AgentOpinion]:
    out = []
    for code in PIPELINE:
        agent = agents.get(code)
        if agent is None:
            continue
        op = await agent.run(ctx)
        out.append(op)
        # stop early when there is nothing to evaluate or a veto has landed; the trace keeps what ran
        if code == "entry" and op.stance not in (Stance.LONG, Stance.SHORT):
            break
        if op.stance is Stance.BLOCK:
            break
    return out


def consensus(opinions: list[AgentOpinion], lot_size: Decimal, threshold: float = THRESHOLD,
              weights: dict[str, float] | None = None, lab_standalone: bool = True) -> Decision:
    """`lab_standalone`: a Strategy Lab setup keeps its backtested behaviour, so the analyst's direction and
    the vote threshold do not filter it; every veto (Risk Manager, News, Hedge, Strategy) still applies."""
    weights = weights or WEIGHTS
    by = {o.agent: o for o in opinions}
    for o in opinions:
        if o.stance is Stance.BLOCK:
            return Decision("no_trade", f"вето {o.agent}: {o.rationale}", opinions=opinions)
    entry = by.get("entry")
    if entry is None or entry.stance not in (Stance.LONG, Stance.SHORT) or entry.levels is None:
        why = entry.rationale if entry else "Entry Agent не запускался"
        return Decision("no_trade", f"нет сетапа: {why}", opinions=opinions)
    side = entry.stance
    opposite = Stance.SHORT if side is Stance.LONG else Stance.LONG
    lab = lab_standalone and (entry.strategy or "").startswith("lab:")
    analyst = by.get("market_analyst")
    if analyst and analyst.stance is opposite and not lab:
        return Decision("no_trade", f"Market Analyst против: {analyst.rationale}", opinions=opinions)
    votes: dict[str, float] = {}
    for code, w in weights.items():
        o = by.get(code)
        if o is None:
            continue
        sign = 1 if o.stance is side else -1 if o.stance is opposite else 0
        votes[code] = round(w * o.confidence * sign, 4)
    score = sum(votes.values())
    if score < threshold and not lab:
        return Decision("no_trade", f"слабый консенсус {score:.2f} < {threshold}", side=side, confidence=score,
                        votes=votes, opinions=opinions)
    rm = by.get("risk_manager")
    if rm is None or "qty" not in rm.data:
        return Decision("no_trade", "Risk Manager не дал размер", opinions=opinions, votes=votes)
    qty = Decimal(rm.data["qty"])
    mult = Decimal(1)
    for code in SIZERS:
        o = by.get(code)
        if o is not None:
            mult *= Decimal(str(o.data.get("size_mult", 1.0)))
    mult = min(mult, Decimal(1))
    qty *= mult  # Risk Manager qty already uses the full risk budget: a good streak never exceeds it
    qty = (qty / lot_size).to_integral_value(rounding=ROUND_DOWN) * lot_size
    if qty <= 0:
        return Decision("no_trade", "размер после корректировок меньше лота", opinions=opinions, votes=votes)
    side_ru = "лонг" if side is Stance.LONG else "шорт"
    return Decision("proposed", f"{side_ru} {entry.strategy}: консенсус {score:.2f}, {entry.rationale}",
                    side=side, confidence=min(1.0, score), levels=entry.levels, qty=qty, strategy=entry.strategy,
                    size_mult=mult, votes=votes, opinions=opinions)
