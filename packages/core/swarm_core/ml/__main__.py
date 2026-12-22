from __future__ import annotations

import argparse
from pathlib import Path

from swarm_core.lab.runner import SYMBOLS
from swarm_core.ml import dataset
from swarm_core.ml.labels import Barriers

p = argparse.ArgumentParser(prog="python -m swarm_core.ml")
sub = p.add_subparsers(dest="cmd", required=True)
f = sub.add_parser("download-funding")
f.add_argument("--symbols", nargs="*", default=SYMBOLS)
f.add_argument("--start", default="2021-01")
f.add_argument("--end", default="2026-11")
mt = sub.add_parser("download-metrics", help="daily Binance metrics archives (5m open interest, L/S ratios)")
mt.add_argument("--symbols", nargs="*", default=SYMBOLS)
mt.add_argument("--start", default="2021-12-01")
mt.add_argument("--end", default="2026-11-30")
b = sub.add_parser("build")
b.add_argument("--symbols", nargs="*", default=SYMBOLS)
b.add_argument("--tf", default="1h")
b.add_argument("--out")
b.add_argument("--tp-atr", type=float, default=Barriers.tp_atr)
b.add_argument("--sl-atr", type=float, default=Barriers.sl_atr)
b.add_argument("--horizon", type=int, default=Barriers.horizon)
m = sub.add_parser("meta", help="ML filter over strategy signals: walk-forward report")
m.add_argument("--symbols", nargs="*", default=SYMBOLS)
m.add_argument("--out", default=None)
m.add_argument("--export-live", action="store_true", help="also train the live filter model on all trades")
st = sub.add_parser("strategies", help="stage 4: backtest the ml_* strategies with the Lab checks")
st.add_argument("--symbols", nargs="*", default=SYMBOLS)
st.add_argument("--out", default=None)
bp = sub.add_parser("download-bybit-positioning", help="Bybit 15m long/short ratio + open interest history")
bp.add_argument("--symbols", nargs="*", default=SYMBOLS)
bp.add_argument("--start", default="2022-01-01")
af = sub.add_parser("agent-filters", help="history check of the Positioning/Session/Portfolio agents")
af.add_argument("--symbols", nargs="*", default=SYMBOLS)
af.add_argument("--live-out", default=None, help="where to write filters.json (default: next to the agents code)")
a = p.parse_args()
if a.cmd == "download-funding":
    files = dataset.download_funding(a.symbols, a.start, a.end)
    print(f"{len(files)} monthly funding archives")
elif a.cmd == "download-metrics":
    print(f"{dataset.download_metrics(a.symbols, a.start, a.end)} daily metrics archives")
elif a.cmd == "meta":
    from swarm_core.ml import meta

    meta.run(symbols=a.symbols, out=Path(a.out) if a.out else dataset.default_dir() / "meta" / "report.json",
             export=a.export_live)
elif a.cmd == "download-bybit-positioning":
    print(dataset.download_bybit_positioning(a.symbols, a.start))
elif a.cmd == "agent-filters":
    from swarm_core.ml import agent_filters

    agent_filters.run(a.symbols, **({"live": Path(a.live_out)} if a.live_out else {}))
elif a.cmd == "strategies":
    from swarm_core.ml import strategies

    strategies.run(a.symbols, out=Path(a.out) if a.out else dataset.default_dir() / "strategies" / "results.json")
else:
    dataset.build(a.symbols, a.tf, Path(a.out) if a.out else None, Barriers(a.tp_atr, a.sl_atr, a.horizon))
