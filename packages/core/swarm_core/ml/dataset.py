"""Training datasets: features + triple-barrier labels per symbol, written as parquet.

    uv sync --extra ml
    uv run python -m swarm_core.ml download-funding            # Binance USD-M funding archives (once)
    uv run python -m swarm_core.ml build --tf 1h               # data/ml/1h/<SYMBOL>.parquet

Candles come from the Lab (`swarm_core.lab.data.load`, same LAB_DATA_DIR / LAB_SOURCE), so models train on
exactly the history the Lab backtests.
"""

from __future__ import annotations

import io
import os
import zipfile
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

from swarm_core.lab import data as D
from swarm_core.ml import features as F
from swarm_core.ml import labels as L


def default_dir() -> Path:
    return Path(os.environ.get("ML_DATA_DIR", "data/ml"))


def download_funding(symbols: Iterable[str], start: str, end: str, root: Path | None = None) -> list[Path]:
    """Monthly funding-rate archives from data.binance.vision (or its S3 mirror)."""
    import httpx

    out = (root or D.default_dir()) / "raw-funding"
    out.mkdir(parents=True, exist_ok=True)
    got = []
    with httpx.Client(timeout=60, follow_redirects=True) as http:
        for sym in symbols:
            for m in D.months(start, end):
                name = f"{sym}-fundingRate-{m}.zip"
                path = out / name
                if not path.exists():
                    for base in D.MIRRORS:
                        try:
                            r = http.get(f"{base}/data/futures/um/monthly/fundingRate/{sym}/{name}")
                        except httpx.HTTPError:
                            continue
                        if r.status_code == 200:
                            path.write_bytes(r.content)
                            break
                if path.exists():
                    got.append(path)
    return got


def load_funding(symbol: str, root: Path | None = None) -> pd.Series | None:
    files = sorted(((root or D.default_dir()) / "raw-funding").glob(f"{symbol}-fundingRate-*.zip"))
    if not files:
        return None
    parts = []
    for f in files:
        with zipfile.ZipFile(f) as z:
            parts.append(pd.read_csv(io.StringIO(z.read(z.namelist()[0]).decode())))
    raw = pd.concat(parts, ignore_index=True)
    t = pd.to_datetime(raw["calc_time"].astype("int64"), unit="ms", utc=True)
    s = pd.Series(raw["last_funding_rate"].to_numpy(float), index=t)
    return s[~s.index.duplicated()].sort_index()


def build_symbol(symbol: str, tf: str = "1h", barriers: L.Barriers | None = None,
                 root: Path | None = None) -> pd.DataFrame:
    base = D.load(symbol, "5m", root)
    feats = F.build(base, "5m", tf, load_funding(symbol, root))
    rows = D.resample(base, tf).reindex(feats.index)
    lab = L.atr_labels(rows, tf, barriers)
    df = feats.join(lab)
    df.insert(0, "symbol", symbol)
    df.insert(1, "close", rows["close"])
    return df


def build(symbols: Iterable[str], tf: str = "1h", out: Path | None = None, barriers: L.Barriers | None = None,
          root: Path | None = None) -> list[Path]:
    out = (out or default_dir()) / tf
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for sym in symbols:
        df = build_symbol(sym, tf, barriers, root)
        path = out / f"{sym}.parquet"
        df.to_parquet(path)
        paths.append(path)
        y = df["y_long"].dropna()
        print(f"{sym}: {len(df)} rows, {df.shape[1]} cols, {df.index[0]:%Y-%m-%d}..{df.index[-1]:%Y-%m-%d}, "
              f"long TP/SL/time {(y == 1).mean():.0%}/{(y == -1).mean():.0%}/{(y == 0).mean():.0%}", flush=True)
    return paths
