"""Where the lab's result files are. Apart from runner.py, so that reading a result doesn't load pandas."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import orjson

RESULTS_PATH = Path(__file__).with_name("results.json")  # shipped with the package, served by the gateway


def results_path(tf: str | None = None) -> Path:
    """Native timeframes -> results.json; a timeframe test -> results-<tf>.json. The nightly runner writes to
    LAB_RESULTS_DIR; until it has a file there, the one shipped with the package is served."""
    name = "results.json" if not tf else f"results-{tf}.json"
    fresh = os.environ.get("LAB_RESULTS_DIR")
    if fresh and (Path(fresh) / name).exists():
        return Path(fresh) / name
    return RESULTS_PATH.with_name(name)


_docs: dict[Path, tuple[float, dict[str, Any]]] = {}  # path -> (mtime, content)


def read_doc(p: Path) -> dict[str, Any]:
    """A result file, parsed again only when the lab wrote a new one: it is megabytes, and parsing holds up every
    other request (18 s in the gateway on 30.12.2026). Everyone gets the same object, so don't change it."""
    mtime = p.stat().st_mtime
    if p not in _docs or _docs[p][0] != mtime:
        raw = p.read_bytes()
        try:
            doc = orjson.loads(raw)
        except orjson.JSONDecodeError:  # json.dumps writes NaN and Infinity, which orjson refuses
            doc = json.loads(raw)
        _docs[p] = (mtime, doc)
    return _docs[p][1]
