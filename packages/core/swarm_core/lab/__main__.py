from __future__ import annotations

import argparse
from pathlib import Path

from swarm_core.lab import data as D
from swarm_core.lab.runner import SYMBOLS, TEST_TFS, backtest, results_path

p = argparse.ArgumentParser(prog="python -m swarm_core.lab")
sub = p.add_subparsers(dest="cmd", required=True)
d = sub.add_parser("download")
d.add_argument("--symbols", nargs="*", default=SYMBOLS)
d.add_argument("--start", default="2021-01")
d.add_argument("--end", default="2026-11")
d.add_argument("--tf", default="5m", choices=["3m", "5m"])
b = sub.add_parser("backtest")
b.add_argument("--only", nargs="*")
b.add_argument("--symbols", nargs="*", default=SYMBOLS)
b.add_argument("--out")
b.add_argument("--tf", choices=list(TEST_TFS), help="re-run every strategy on this timeframe")
a = p.parse_args()
if a.cmd == "download":
    files = D.download(a.symbols, a.start, a.end, a.tf)
    print(f"{len(files)} monthly archives in {D.default_dir() / 'raw'}")
else:
    backtest(a.only, a.symbols, Path(a.out) if a.out else results_path(a.tf), tf=a.tf)
