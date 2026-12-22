"""LightGBM binary model evaluated without LightGBM.

The trading services do not install the ML extra; the ML filter ships its model as LightGBM's own JSON dump
(`booster.dump_model()`) and scores it here with plain Python. Only numeric splits are supported (our features
are all numeric); `test_ml.py` checks the result against `lightgbm.predict_proba`.
"""

from __future__ import annotations

import math
from typing import Any


def _leaf(node: dict[str, Any], x: list[float]) -> float:
    while "leaf_value" not in node:
        v = x[node["split_feature"]]
        missing = node.get("missing_type", "None")
        if v != v:  # NaN
            if missing == "NaN":
                go_left = node["default_left"]
            else:  # LightGBM treats NaN as 0 unless missing values were seen as NaN in training
                v = 0.0
                go_left = (missing == "Zero" and node["default_left"]) or (missing != "Zero" and v <= node["threshold"])
        elif missing == "Zero" and abs(v) <= 1e-35:
            go_left = node["default_left"]
        else:
            if node.get("decision_type", "<=") != "<=":
                raise ValueError(f"unsupported split {node.get('decision_type')}")
            go_left = v <= node["threshold"]
        node = node["left_child"] if go_left else node["right_child"]
    return float(node["leaf_value"])


class TreeModel:
    def __init__(self, dump: dict[str, Any]) -> None:
        if dump.get("objective", "binary").split()[0] != "binary":
            raise ValueError("only binary models are supported")
        self.features: list[str] = list(dump["feature_names"])
        self.trees = [t["tree_structure"] for t in dump["tree_info"]]

    def proba(self, row: dict[str, float]) -> float:
        x = [float(row.get(f, float("nan"))) if row.get(f) is not None else float("nan") for f in self.features]
        raw = sum(_leaf(t, x) for t in self.trees)
        return 1.0 / (1.0 + math.exp(-raw))
