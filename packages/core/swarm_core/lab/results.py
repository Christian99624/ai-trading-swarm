"""Where the lab's result files are. Apart from runner.py, so that reading a result doesn't load pandas."""

from __future__ import annotations

import os
from pathlib import Path

RESULTS_PATH = Path(__file__).with_name("results.json")  # shipped with the package, served by the gateway


def results_path(tf: str | None = None) -> Path:
    """Native timeframes -> results.json; a timeframe test -> results-<tf>.json. The nightly runner writes to
    LAB_RESULTS_DIR; until it has a file there, the one shipped with the package is served."""
    name = "results.json" if not tf else f"results-{tf}.json"
    fresh = os.environ.get("LAB_RESULTS_DIR")
    if fresh and (Path(fresh) / name).exists():
        return Path(fresh) / name
    return RESULTS_PATH.with_name(name)
