"""Which history-checked filter rules apply to which strategy (`filters.json`, written by
`python -m swarm_core.ml agent-filters`). A rule acts on a strategy only where the check kept it; everywhere
else the filter agents only report what they see."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

FILE = Path(__file__).with_name("filters.json")
SIZE = {"block": 0.0, "half": 0.5}


@lru_cache(maxsize=1)
def load(path: Path = FILE) -> dict[str, Any]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {"rules": {}, "session_blocks": {}, "params": {}}


def strategy_key(strategy: str | None) -> str:
    """Decision strategy code -> code used in the check: lab strategies by their lab code, setups as ag_<setup>."""
    s = strategy or ""
    return s[4:] if s.startswith("lab:") else f"ag_{s}"


def action(rule: str, strategy: str | None) -> str | None:
    return (load().get("rules", {}).get(rule) or {}).get(strategy_key(strategy))


def param(name: str, default: float) -> float:
    return float(load().get("params", {}).get(name, default))
