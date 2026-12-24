"""Registry of lab strategies by code."""

from __future__ import annotations

from swarm_core.lab.base import LabStrategy
from swarm_core.lab.strategies import freqtrade, jesse

ALL: list[type[LabStrategy]] = [*freqtrade.STRATEGIES, *jesse.STRATEGIES]
from swarm_core.lab.strategies import agents, intraday, smc, variants, web  # noqa: E402

ALL += [*intraday.STRATEGIES, *smc.STRATEGIES, *agents.AGENT_SETUPS]
VARIANTS: list[type[LabStrategy]] = list(variants.STRATEGIES)
ALL += VARIANTS
ALL += web.STRATEGIES

REGISTRY: dict[str, type[LabStrategy]] = {s.code: s for s in ALL}


def get(code: str) -> LabStrategy:
    return REGISTRY[code]()
