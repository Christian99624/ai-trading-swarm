"""Portfolio Agent: the whole book against Bitcoin.

Two jobs. (1) Bitcoin leads the market: an alt trade against both BTC's 4h trend (close vs EMA55) and its daily
trend (close vs SMA100) is halved or skipped for strategies where the history check kept that rule; a stricter
rule, `portfolio.btc_day`, asks for the daily trend alone and covers BTC itself. (2) Book
limit, a plain risk rule: no new position when MAX_SAME_SIDE positions (sent orders included) already point the
same way, whatever the coins; altcoins move with BTC, so many longs are one bet. For the same reason entries on one
side are at least SAME_SIDE_GAP_S apart: 22.12.2026 four altcoin shorts opened within ten minutes and all hit their
stops. On the history the pause cut the worst day by about a quarter at the same Sharpe (docs/strategy-lab.md).
"""

from __future__ import annotations

from decimal import Decimal

from swarm_core.agents import filters as F
from swarm_core.agents.base import AgentContext, AgentOpinion, BaseAgent, Stance

BTC = "BTCUSDT"
MAX_SAME_SIDE = 6  # person 22.12: 6 instead of 4
SAME_SIDE_GAP_S = 3600


def _sign(x: float) -> int:
    return 1 if x > 0 else -1 if x < 0 else 0


class PortfolioAgent(BaseAgent):
    code = "portfolio"
    name = "Portfolio Agent"
    role = "Смотрит на портфель целиком: тренд биткоина для альтов и сколько позиций уже смотрят в одну сторону."

    async def evaluate(self, ctx: AgentContext) -> AgentOpinion:
        longs = sum(Decimal(p["qty"]) > 0 for p in ctx.positions)
        shorts = sum(Decimal(p["qty"]) < 0 for p in ctx.positions)
        b = ctx.btc_trend
        h4 = _sign(b["h4_close"] - b["h4_ema55"]) if b else 0
        day = _sign(b["day_close"] - b["day_sma100"]) if b else 0
        word = {1: "вверх", -1: "вниз", 0: "н/д"}
        seen = f"BTC 4h {word[h4]}, день {word[day]}; в портфеле лонгов {longs}, шортов {shorts}"
        data = {"btc_h4": h4, "btc_day": day, "longs": longs, "shorts": shorts, "size_mult": 1.0}
        entry = ctx.opinions.get("entry")
        if not entry or entry.stance not in (Stance.LONG, Stance.SHORT):
            return self.opinion(Stance.INFO, 1, seen, data=data)
        s = 1 if entry.stance is Stance.LONG else -1
        same = longs if s > 0 else shorts
        if same >= MAX_SAME_SIDE:
            return self.opinion(Stance.BLOCK, 1, f"{seen}; уже {same} позиций в эту сторону, новая не нужна",
                                data=data | {"size_mult": 0.0})
        ago = ctx.last_entry_s.get("long" if s > 0 else "short")
        sent = any(p.get("inflight") and (Decimal(p["qty"]) > 0) == (s > 0) for p in ctx.positions)
        if sent or (ago is not None and ago < SAME_SIDE_GAP_S):
            when = "только что" if sent else f"{ago / 60:.0f} мин назад"
            return self.opinion(Stance.BLOCK, 1, f"{seen}; вход в эту сторону был {when}, следующий не раньше чем "
                                f"через {SAME_SIDE_GAP_S // 60} мин", data=data | {"size_mult": 0.0})
        against = ctx.symbol != BTC and s * h4 < 0 and s * day < 0
        acts = {"сделка против дневного тренда биткоина": F.action("portfolio.btc_day", entry.strategy)
                if s * day < 0 else None,
                "сделка против биткоина": F.action("portfolio.btc_against", entry.strategy) if against else None}
        hits = [(F.SIZE[act], why) for why, act in acts.items() if act]
        if hits:
            mult, why = min(hits)  # both rules can apply: the stricter one decides
            text = f"{seen}; {why}: {'пропуск' if mult == 0 else 'размер вдвое меньше'}"
            return self.opinion(Stance.BLOCK if mult == 0 else Stance.INFO, 1, text, data=data | {"size_mult": mult})
        if against:
            return self.opinion(Stance.INFO, 1, f"{seen}; сделка против биткоина (для {entry.strategy} не проверено "
                                "на истории, только отчёт)", data=data)
        return self.opinion(Stance.INFO, 1, seen + "; с биткоином не конфликтует", data=data)
