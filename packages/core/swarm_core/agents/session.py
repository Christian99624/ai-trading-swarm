"""Session Agent: time of day and weekday.

The history check (`filters.json`) found, per strategy, the 4-hour blocks of the day (UTC) whose trades were
clearly worse in 2021-2023 and stayed worse in 2024-2026, and whether weekends hurt. In those windows the agent
halves or skips the trade; otherwise it only reports the session.
"""

from __future__ import annotations

from swarm_core.agents import filters as F
from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Stance

SESSIONS = ((0, "Азия"), (7, "Лондон"), (13, "Нью-Йорк"), (21, "тихие часы"))


def session_name(hour: int) -> str:
    name = SESSIONS[-1][1]
    for start, n in SESSIONS:
        if hour >= start:
            name = n
    return name


class SessionAgent(BaseAgent):
    code = "session"
    name = "Session Agent"
    role = "Учитывает время суток и выходные: в часы, где стратегия на истории теряет, режет размер или пропускает."

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        hour, weekend = ctx.now.hour, ctx.now.weekday() >= 5
        seen = f"{ctx.now:%H:%M} UTC, {session_name(hour)}" + (", выходной" if weekend else "")
        data = {"hour_utc": hour, "weekend": weekend, "size_mult": 1.0}
        entry = ctx.opinions.get("entry")
        if not entry or entry.stance not in (Stance.LONG, Stance.SHORT):
            return self.opinion(Stance.INFO, 1, seen, data=data)
        doc = F.load()
        width = int(doc.get("block_hours", 4))
        mult, why = 1.0, []
        bad = (doc.get("session_blocks") or {}).get(F.strategy_key(entry.strategy))
        if bad and hour // width in bad["blocks"]:
            mult = min(mult, F.SIZE[bad["action"]])
            lo = hour // width * width
            why.append(f"{lo:02d}–{lo + width:02d} UTC: на истории у {entry.strategy} это худшие часы")
        act = F.action("session.weekend", entry.strategy) if weekend else None
        if act:
            mult = min(mult, F.SIZE[act])
            why.append(f"выходные: на истории у {entry.strategy} хуже")
        data["size_mult"] = mult
        if not why:
            return self.opinion(Stance.INFO, 1, seen + "; время подходит", data=data)
        text = f"{seen}; {'; '.join(why)}: {'пропуск' if mult == 0 else 'размер вдвое меньше'}"
        return self.opinion(Stance.BLOCK if mult == 0 else Stance.INFO, 1, text, data=data)
