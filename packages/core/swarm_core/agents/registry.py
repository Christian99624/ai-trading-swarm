"""All agents in one place, for the service and the API."""

from __future__ import annotations

from swarm_core.agents.base import BaseAgent
from swarm_core.agents.entry import EntryAgent
from swarm_core.agents.exit import ExitAgent
from swarm_core.agents.hedge import HedgeAgent
from swarm_core.agents.llm import LLMClient
from swarm_core.agents.market_analyst import MarketAnalyst
from swarm_core.agents.news import NewsAgent
from swarm_core.agents.portfolio import PortfolioAgent
from swarm_core.agents.positioning import PositioningAgent
from swarm_core.agents.risk_manager import RiskManagerAgent
from swarm_core.agents.scalper import ScalperAgent
from swarm_core.agents.session import SessionAgent
from swarm_core.agents.strategy import StrategyAgent


def build_agents(llm: LLMClient | None = None) -> dict[str, BaseAgent]:
    agents: list[BaseAgent] = [MarketAnalyst(), EntryAgent(), ScalperAgent(), NewsAgent(llm), PositioningAgent(),
                               SessionAgent(), PortfolioAgent(), HedgeAgent(),
                               StrategyAgent(), RiskManagerAgent(), ExitAgent()]
    return {a.code: a for a in agents}


ORCHESTRATOR = {"code": "orchestrator", "name": "AI Orchestrator",
                "role": "Собирает мнения агентов, считает консенсус и принимает решение; ведёт полный трейс."}
