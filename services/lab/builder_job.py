"""Lab test of one builder strategy, in its own low-priority process (started by services.lab.main).

Reads {"id", "record", "n_trials"} as JSON on stdin, backtests the strategy on its coins over the lab period with
costs, checks it the way the nightly run checks everything (walk-forward, Deflated Sharpe against the number of
builder tests so far, costs x1.5) and puts its row into the main lab report, which live trading, the auto-pause and
«+ В торговлю» read. The report keeps its `generated_at`, so the automatic PASS step does not treat it as a new run.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd
from swarm_core.lab import builder as B
from swarm_core.lab import data as D
from swarm_core.lab import runner as R
from swarm_core.lab import validation as V


def say(progress: float, step: str) -> None:
    print("@" + json.dumps({"progress": round(progress), "step": step}, ensure_ascii=False), flush=True)


def evaluate(sid: str, spec: B.Spec, n_trials: int, frames: dict[str, pd.DataFrame],
             version: str | None = None) -> dict[str, Any]:
    cls = B.compile_spec(sid, spec)
    t0 = time.perf_counter()
    run = R.run_strategy(cls(), frames)
    r = R.summarize(run, list(frames))
    r["runtime_s"] = round(time.perf_counter() - t0, 1)
    r["native_timeframe"] = cls.timeframe
    r["builder"] = {"id": sid, "n_trials": n_trials, "version": version}
    d = r.pop("_daily", None)
    val = r.setdefault("validation", {})
    if d:
        t = pd.Timestamp(d[0])
        t = t.tz_localize("UTC") if t.tz is None else t
        daily = pd.Series(d[1], index=pd.date_range(t, periods=len(d[1]), freq="D"))
        val["deflated"] = V.deflated_sharpe(daily[daily.index >= R.OOS_START].to_numpy(), n_trials=max(1, n_trials))
    r["verdict_basic"], r["verdict_reasons_basic"] = r["verdict"], r["verdict_reasons"]
    v, why = V.robust_verdict(r["verdict"], val)
    r["verdict"] = v
    if r["verdict_basic"] == "REJECT":
        r["verdict_reasons"] = r["verdict_reasons_basic"] + why
    elif v != r["verdict_basic"]:
        r["verdict_reasons"] = why
    return R._clean(r)


def merge(row: dict[str, Any], out_dir: Path) -> None:
    """Replace the strategy's row in the main report; the report itself (and its date) stays."""
    src = R.results_path(None)
    doc = json.loads(src.read_text()) if src.exists() else {"strategies": [], "portfolios": [],
                                                             "generated_at": pd.Timestamp.now(tz="UTC").isoformat()}
    doc["strategies"] = [s for s in doc.get("strategies", []) if s["code"] != row["code"]] + [row]
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "results.json"
    tmp = path.with_suffix(".builder.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1))
    tmp.replace(path)


def main() -> None:
    req = json.loads(sys.stdin.read())
    sid, spec = req["id"], B.Spec.model_validate(req["record"]["spec"])
    out = Path(os.environ.get("LAB_RESULTS_DIR") or R.RESULTS_PATH.parent)
    R.END = pd.Timestamp.now(tz="UTC").floor("D")
    frames = {}
    for k, s in enumerate(spec.symbols):
        say(5 + 45 * k / len(spec.symbols), f"свечи {s}")
        f = D.load(s, "5m")
        frames[s] = f[(f.index >= R.START - pd.Timedelta(days=400)) & (f.index < R.END)]
    say(55, "бэктест 2021–" + str(R.END.year))
    row = evaluate(sid, spec, int(req.get("n_trials") or 1), frames, req["record"].get("updated_at"))
    merge(row, out)
    o = row["out_of_sample"]
    print("@" + json.dumps({"progress": 100, "step": "готово", "verdict": row["verdict"],
                            "trades": o["trades"]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    sys.exit(main())
