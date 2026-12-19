"""Historical candles for the lab.

Source: Binance USD-M futures monthly kline archives (https://data.binance.vision). The same files are
served from the public S3 bucket behind that site, which is used as a fallback when data.binance.vision
itself is unreachable. Archives are cached on disk and turned into one pickle per symbol and timeframe.
"""

from __future__ import annotations

import asyncio
import io
import os
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pandas as pd

MIRRORS = (
    "https://data.binance.vision",
    "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision",
)
COLUMNS = ["open_time", "open", "high", "low", "close", "volume", "close_time", "quote_volume", "count",
           "taker_buy_volume", "taker_buy_quote_volume", "ignore"]
RULES = {"3m": "3min", "5m": "5min", "15m": "15min", "30m": "30min", "1h": "1h", "3h": "3h", "4h": "4h", "6h": "6h",
         "1d": "1D"}


def default_dir() -> Path:
    return Path(os.environ.get("LAB_DATA_DIR", "data/lab"))


def source() -> str:
    """History the lab runs on: `binance` (data.binance.vision monthly archives) or `bybit` (V5 kline dumps
    `bybit-<SYMBOL>-5m.csv.gz` in the data dir, see docs/strategy-lab.md)."""
    return os.environ.get("LAB_SOURCE", "binance")


def _load_bybit(symbol: str, root: Path) -> pd.DataFrame:
    path = root / f"bybit-{symbol}-5m.csv.gz"
    if not path.exists():
        raise FileNotFoundError(f"no Bybit history for {symbol}: {path}")
    raw = pd.read_csv(path)
    df = pd.DataFrame({
        "open": raw["open"].to_numpy(float), "high": raw["high"].to_numpy(float),
        "low": raw["low"].to_numpy(float), "close": raw["close"].to_numpy(float),
        "volume": raw["volume"].to_numpy(float),
        "buy_volume": raw["volume"].to_numpy(float) / 2,  # Bybit klines have no taker-buy split; no strategy uses it
    }, index=pd.to_datetime(raw["open_time"].astype("int64"), unit="ms", utc=True))
    return df[~df.index.duplicated()].sort_index()


async def update_bybit(adapter: Any, symbol: str, tf: str, end: pd.Timestamp, root: Path | None = None,
                       pause: float = 0.25, default_start: pd.Timestamp | None = None) -> pd.DataFrame:
    """Append the missing closed bars up to `end` to the cached Bybit history, one request of 1000 bars at a time
    with a pause: the trading services share the same IP and its request limit. Saves as it goes, so an interrupted
    first download continues where it stopped."""
    root = root or default_dir()
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"bybit-{symbol}-{tf}.pkl"
    step = pd.Timedelta(RULES[tf])
    if path.exists():
        df = pd.read_pickle(path)
    elif tf == "5m" and (root / f"bybit-{symbol}-5m.csv.gz").exists():
        df = _load_bybit(symbol, root)
    else:  # a new coin: everything from default_start
        df = pd.DataFrame(columns=["open", "high", "low", "close", "volume", "buy_volume"], dtype=float,
                          index=pd.DatetimeIndex([], tz="UTC"))
    cursor = df.index[-1] if len(df) else default_start
    if cursor is None:
        raise ValueError(f"no start for {symbol} {tf}")
    parts: list[pd.DataFrame] = []

    def save() -> None:
        nonlocal df, parts
        if parts:
            df = pd.concat([df, *parts]) if len(df) else pd.concat(parts)
            df = df[~df.index.duplicated(keep="last")].sort_index()
            parts = []
            tmp = path.with_suffix(".tmp")
            df.to_pickle(tmp)
            tmp.replace(path)

    n = 0
    while cursor < end:
        stop = min(end, cursor + step * 999)
        rows = await adapter.candles(symbol, tf, cursor.to_pydatetime(), stop.to_pydatetime())
        if rows:
            vol = [float(c.volume) for c in rows]
            parts.append(pd.DataFrame({
                "open": [float(c.open) for c in rows], "high": [float(c.high) for c in rows],
                "low": [float(c.low) for c in rows], "close": [float(c.close) for c in rows],
                "volume": vol, "buy_volume": [v / 2 for v in vol],
            }, index=pd.to_datetime([c.ts for c in rows], utc=True).as_unit(df.index.unit if len(df) else "ms")))
        cursor = stop + step
        n += 1
        if n % 200 == 0:
            save()
        await asyncio.sleep(pause)
    save()
    if not len(df) or df.index[-1] < end - 2 * step:
        raise RuntimeError(f"{symbol} {tf}: history ends at {df.index[-1] if len(df) else None}, expected {end}")
    return df


RAW_TFS = ("3m", "5m")  # timeframes loaded from their own archives; the rest is resampled from 5m


def months(start: str, end: str) -> list[str]:
    """'2021-01', '2021-03' -> ['2021-01', '2021-02', '2021-03']"""
    return [p.strftime("%Y-%m") for p in pd.period_range(start, end, freq="M")]


def download(symbols: Iterable[str], start: str, end: str, tf: str = "5m", out: Path | None = None) -> list[Path]:
    """Fetch missing monthly archives. Returns the paths that exist afterwards."""
    import httpx

    out = (out or default_dir()) / "raw"
    out.mkdir(parents=True, exist_ok=True)
    got: list[Path] = []
    with httpx.Client(timeout=60, follow_redirects=True) as http:
        for sym in symbols:
            for m in months(start, end):
                name = f"{sym}-{tf}-{m}.zip"
                path = out / name
                if not path.exists():
                    for base in MIRRORS:
                        url = f"{base}/data/futures/um/monthly/klines/{sym}/{tf}/{name}"
                        try:
                            r = http.get(url)
                        except httpx.HTTPError:
                            continue
                        if r.status_code == 200:
                            path.write_bytes(r.content)
                            break
                if path.exists():
                    got.append(path)
    return got


def _read_zip(path: Path) -> pd.DataFrame:
    with zipfile.ZipFile(path) as z:
        raw = z.read(z.namelist()[0]).decode()
    first = raw.split("\n", 1)[0]
    header = 0 if first.startswith("open_time") else None
    df = pd.read_csv(io.StringIO(raw), header=header, names=None if header == 0 else COLUMNS)
    return df


def load(symbol: str, tf: str = "5m", root: Path | None = None) -> pd.DataFrame:
    """OHLCV indexed by bar open time (UTC). Columns: open high low close volume buy_volume.

    Built from 5m archives; other timeframes are resampled from 5m so every timeframe agrees.
    """
    root = root or default_dir()
    src = source()
    cache = root / (f"{symbol}-{tf}.pkl" if src == "binance" else f"{src}-{symbol}-{tf}.pkl")
    if cache.exists():
        return pd.read_pickle(cache)
    if src == "bybit" and tf == "5m":
        df = _load_bybit(symbol, root)
    elif src == "bybit" and tf == "3m":
        raise FileNotFoundError(f"no Bybit 3m history for {symbol}: run the lab service once")
    elif tf not in RAW_TFS:
        df = resample(load(symbol, "5m", root), tf)
    else:
        files = sorted((root / "raw").glob(f"{symbol}-{tf}-*.zip"))
        if not files:
            raise FileNotFoundError(f"no archives for {symbol} in {root / 'raw'}; run `python -m swarm_core.lab "
                                    "download` first")
        raw = pd.concat([_read_zip(f) for f in files], ignore_index=True)
        ts = raw["open_time"].astype("int64")
        ts = ts.where(ts < 10**14, ts // 1000)  # some archives use microseconds
        df = pd.DataFrame({
            "open": raw["open"].to_numpy(float), "high": raw["high"].to_numpy(float),
            "low": raw["low"].to_numpy(float), "close": raw["close"].to_numpy(float),
            "volume": raw["volume"].to_numpy(float), "buy_volume": raw["taker_buy_volume"].to_numpy(float),
        }, index=pd.to_datetime(ts, unit="ms", utc=True))
        df = df[~df.index.duplicated()].sort_index()
    root.mkdir(parents=True, exist_ok=True)
    df.to_pickle(cache)
    return df


def resample(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    rule = RULES[tf]
    if "buy_volume" not in df:
        df = df.assign(buy_volume=0.0)
    out = df.resample(rule, label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum", "buy_volume": "sum"})
    return out.dropna(subset=["open"])
