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


def download_metrics(symbols: Iterable[str], start: str, end: str, root: Path | None = None,
                     workers: int = 16) -> int:
    """Daily Binance USD-M `metrics` archives (5m open interest, long/short ratios, taker buy/sell ratio).
    Published from December 2021. Returns the number of files present."""
    from concurrent.futures import ThreadPoolExecutor

    import httpx

    out = (root or D.default_dir()) / "raw-metrics"
    out.mkdir(parents=True, exist_ok=True)
    days = pd.date_range(start, end, freq="D")
    jobs = [(sym, d.strftime("%Y-%m-%d")) for sym in symbols for d in days]

    def get(job: tuple[str, str]) -> bool:
        sym, day = job
        path = out / f"{sym}-metrics-{day}.zip"
        if path.exists():
            return True
        with httpx.Client(timeout=60, follow_redirects=True) as http:
            for base in D.MIRRORS:
                try:
                    r = http.get(f"{base}/data/futures/um/daily/metrics/{sym}/{path.name}")
                except httpx.HTTPError:
                    continue
                if r.status_code == 200:
                    path.write_bytes(r.content)
                    return True
        return False

    with ThreadPoolExecutor(workers) as ex:
        return sum(ex.map(get, jobs))


def load_metrics(symbol: str, root: Path | None = None) -> pd.DataFrame | None:
    """5m metrics indexed by their timestamp (UTC): oi, oi_value, ls_top (top-trader position ratio), ls_all
    (account ratio), taker_ratio (taker buy/sell volume)."""
    import zipfile

    files = sorted(((root or D.default_dir()) / "raw-metrics").glob(f"{symbol}-metrics-*.zip"))
    if not files:
        return None
    parts = []
    for f in files:
        with zipfile.ZipFile(f) as z:
            with z.open(z.namelist()[0]) as fh:
                parts.append(pd.read_csv(fh))
    df = pd.concat(parts, ignore_index=True)
    df.index = pd.to_datetime(df["create_time"], utc=True)
    out = pd.DataFrame({
        "oi": pd.to_numeric(df["sum_open_interest"], errors="coerce"),
        "oi_value": pd.to_numeric(df["sum_open_interest_value"], errors="coerce"),
        "ls_top": pd.to_numeric(df["sum_toptrader_long_short_ratio"], errors="coerce"),
        "ls_all": pd.to_numeric(df["count_long_short_ratio"], errors="coerce"),
        "taker_ratio": pd.to_numeric(df["sum_taker_long_short_vol_ratio"], errors="coerce"),
    }, index=df.index)
    return out[~out.index.duplicated()].sort_index()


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


BYBIT_REST = "https://api.bybit.com"


def bybit_positioning_path(symbol: str, root: Path | None = None) -> Path:
    return (root or D.default_dir()) / f"bybit-positioning-{symbol}.pkl"


def download_bybit_positioning(symbols: Iterable[str], start: str, root: Path | None = None,
                               pause: float = 0.3) -> dict[str, int]:
    """Bybit 15m history of the account long/short ratio (/v5/market/account-ratio) and open interest
    (/v5/market/open-interest), newest first page by page back to `start` or as far as Bybit keeps it.
    Slow on purpose (one request per `pause` seconds): the trading services share the IP and its limit.
    Saved per symbol as columns ls_all, oi on the 15m period start; a rerun only fetches the newer part."""
    import time

    import httpx

    t0 = int(pd.Timestamp(start, tz="UTC").timestamp() * 1000)
    got: dict[str, int] = {}

    def fetch(http: httpx.Client, path: str, params: dict) -> list[dict]:
        delay = 1.0
        for _ in range(6):
            time.sleep(pause)
            try:
                r = http.get(path, params=params)
                body = r.json() if r.status_code == 200 else {}
            except (httpx.HTTPError, ValueError):
                body = {}
            if body.get("retCode") == 0:
                return (body.get("result") or {}).get("list") or []
            time.sleep(delay)
            delay *= 2
        raise RuntimeError(f"Bybit {path} {params.get('symbol')}: no answer")

    def series(http: httpx.Client, path: str, sym: str, since: int, extra: dict, limit: int, key: str,
               value) -> pd.Series:
        out: dict[int, float] = {}
        end = int(pd.Timestamp.now(tz="UTC").timestamp() * 1000)
        while end > since:
            rows = fetch(http, path, {"category": "linear", "symbol": sym, "limit": limit, "startTime": since,
                                      "endTime": end, **extra})
            if not rows:
                break
            for x in rows:
                out[int(x["timestamp"])] = value(x)
            oldest = min(int(x["timestamp"]) for x in rows)
            if oldest >= end:
                break
            end = oldest - 1
        s = pd.Series(out, dtype=float)
        s.index = pd.to_datetime(s.index, unit="ms", utc=True)
        return s.sort_index().rename(key)

    def ratio(x: dict) -> float:
        b, sl = float(x["buyRatio"]), float(x["sellRatio"])
        return b / sl if sl > 0 else float("nan")

    with httpx.Client(base_url=BYBIT_REST, timeout=15) as http:
        for sym in symbols:
            path = bybit_positioning_path(sym, root)
            old = pd.read_pickle(path) if path.exists() else None
            since = int(old.index[-1].timestamp() * 1000) if old is not None and len(old) else t0
            ls = series(http, "/v5/market/account-ratio", sym, since, {"period": "15min"}, 500, "ls_all", ratio)
            oi = series(http, "/v5/market/open-interest", sym, since, {"intervalTime": "15min"}, 200, "oi",
                        lambda x: float(x["openInterest"]))
            new = pd.concat([ls, oi], axis=1)
            df = new if old is None else pd.concat([old, new])
            df = df[~df.index.duplicated(keep="last")].sort_index()
            path.parent.mkdir(parents=True, exist_ok=True)
            df.to_pickle(path)
            got[sym] = len(df)
            print(sym, len(df), df.index[0] if len(df) else None, flush=True)
    return got


def load_bybit_positioning(symbol: str, root: Path | None = None) -> pd.DataFrame | None:
    path = bybit_positioning_path(symbol, root)
    return pd.read_pickle(path) if path.exists() else None
