"""ML filter for live strategy signals (stage 3 of docs/ml-rl-plan.md, live part).

The model file is written by `python -m swarm_core.ml meta --export-live` and scored with plain Python
(`tree_model.py`), so the trading services need neither LightGBM nor the ML extra. The row is built exactly
as in training (`meta.design`): 1h features as of the last closed hour, side, stop distance in 1h ATR and the
strategy dummies. A signal passes when the predicted chance of a profitable trade is at least the strategy's
win rate over the training trades.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import pandas as pd

from swarm_core.ml.tree_model import TreeModel

MODEL = Path(__file__).parent / "models" / "meta_filter.json"
HISTORY_DAYS = 300  # 1d SMA200 and the 48-bar daily volume z-score need this much 1h history


@dataclass
class FilterResult:
    take: bool
    proba: float | None
    threshold: float | None
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {"take": self.take, "proba": self.proba, "threshold": self.threshold, "reason": self.reason}


@lru_cache(maxsize=2)
def load(path: str = str(MODEL)) -> dict[str, Any] | None:
    p = Path(path)
    if not p.exists():
        return None
    doc = json.loads(p.read_text())
    doc["_tree"] = TreeModel(doc["model"])
    return doc


def applies(code: str, doc: dict[str, Any] | None = None) -> bool:
    doc = doc if doc is not None else load()
    return bool(doc) and code in doc["filtered"]


def row(h1: pd.DataFrame, now: pd.Timestamp, code: str, side: int, entry: float, stop: float,
        candidates: list[str]) -> dict[str, float]:
    from swarm_core.ml import features as F

    closed = h1[h1.index + pd.Timedelta(hours=1) <= now]
    if len(closed) < 50:
        raise ValueError("мало истории 1h")
    f = F.build(closed, "1h", "1h", None)
    x = {k: float(v) for k, v in f.iloc[-1].items()}
    atr = x.get("1h_atr_pct", math.nan) * entry
    x["side"] = float(side)
    x["stop_atr"] = abs(entry - stop) / atr if atr and atr == atr else math.nan
    for c in candidates:
        x[f"is_{c}"] = float(c == code)
    return x


def score(h1: pd.DataFrame | None, now: pd.Timestamp, code: str, side: int, entry: float, stop: float,
          doc: dict[str, Any] | None = None) -> FilterResult:
    """Fail-closed: no model or no history -> the signal is skipped (the strategy was only tested filtered)."""
    doc = doc if doc is not None else load()
    if not doc:
        return FilterResult(False, None, None, "нет файла модели ML-фильтра")
    thr = doc["thresholds"].get(code)
    if thr is None:
        return FilterResult(False, None, None, "стратегии нет в модели ML-фильтра")
    if h1 is None or h1.empty or now - (h1.index[-1] + pd.Timedelta(hours=1)) > pd.Timedelta(hours=2):
        return FilterResult(False, None, thr, "нет свежей истории 1h для ML-фильтра")
    try:
        x = row(h1, now, code, side, entry, stop, doc["candidates"])
    except ValueError as e:
        return FilterResult(False, None, thr, str(e))
    p = doc["_tree"].proba(x)
    take = p >= thr
    why = f"ML-фильтр: шанс {p:.0%} {'≥' if take else '<'} порога {thr:.0%}"
    return FilterResult(take, round(p, 4), round(thr, 4), why)
