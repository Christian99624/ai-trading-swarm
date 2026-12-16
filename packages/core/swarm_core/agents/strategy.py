"""Strategy Agent: tracks live paper results per strategy and adapts.

Blocks a disabled strategy, flags one with negative expectancy after enough trades so the
service can disable it, and scales size by recent performance.
"""

from __future__ import annotations

from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Stance
from swarm_core.agents.memory import recall, size_effect, snapshot

MIN_TRADES_TO_JUDGE = 20
MIN_TRADES_TO_WEIGHT = 10
DISABLE_BELOW_R = -0.1


class StrategyAgent(BaseAgent):
    code = "strategy"
    name = "Strategy Agent"
    role = "Ведёт статистику стратегий, меняет их вес и отключает убыточные."

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        entry = ctx.opinions.get("entry")
        if not entry or not entry.strategy:
            return self.opinion(Stance.INFO, 1, "нет активного сетапа")
        st = ctx.strategy_stats.get(entry.strategy, {})
        features = snapshot(ctx, entry)
        rc = recall(features, ctx.memory)
        mem_mult, mem_block = size_effect(rc)
        data = {"strategy": entry.strategy, **st, "features": features,
                "memory": {"cases": rc.cases, "avg_r": rc.avg_r, "win_rate": rc.win_rate,
                           "examples": rc.examples, "size_mult": mem_mult}}
        mem_why = (f"; похожих прошлых сделок {rc.cases}, в среднем {rc.avg_r:+.2f}R"
                   if rc.cases else "; похожих прошлых сделок нет")
        if st.get("enabled") is False:
            return self.opinion(Stance.BLOCK, 1, f"стратегия {entry.strategy} отключена: "
                                f"{st.get('disabled_reason') or 'вручную'}", data=data | {"size_mult": 0.0})
        n = int(st.get("trades", 0))
        avg_r = float(st.get("avg_r", 0.0))
        if n >= MIN_TRADES_TO_JUDGE and avg_r < DISABLE_BELOW_R:
            return self.opinion(Stance.BLOCK, 1, f"{entry.strategy}: ожидание {avg_r:+.2f}R за {n} сделок, "
                                "стратегия отключается", data=data | {"size_mult": 0.0, "disable": True})
        if mem_block:
            return self.opinion(Stance.BLOCK, 1, f"память: {rc.cases} похожих сделок {entry.strategy} закончились "
                                f"в среднем {rc.avg_r:+.2f}R", data=data | {"size_mult": 0.0})
        mult = max(0.5, min(1.5, 1 + avg_r)) if n >= MIN_TRADES_TO_WEIGHT else 1.0
        mult = max(0.5, min(1.5, mult * mem_mult))
        why = (f"{entry.strategy}: {n} сделок, винрейт {st.get('winrate', 0):.0%}, ожидание {avg_r:+.2f}R"
               if n else f"{entry.strategy}: статистики пока нет, базовый вес") + mem_why
        return self.opinion(Stance.INFO, 1, why, data=data | {"size_mult": mult})
