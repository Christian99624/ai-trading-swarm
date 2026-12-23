"""Funding and liquidation history of the lab coins, kept next to the candles for strategies to be built on later.

- `funding-<SYMBOL>.pkl`: settled funding rates (Bybit REST, back to the listing), indexed by settlement time.
- `liquidations-<SYMBOL>.pkl`: 5m bars of Bybit liquidations. Bybit has no archive of them, so they come from what
  market-data has stored since the platform started. `covered` says for how many of the bar's 5 minutes the feed was
  up (minutes with trades): a bar without liquidations is a real zero only when it is covered.

Reads the exchange and the database, writes files; nothing here trades.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import text

from swarm_core.lab import data as D

VENUE = "bybit"
FUNDING_PAGE = 200
LIQ_COLUMNS = ["long_usd", "short_usd", "long_n", "short_n", "max_usd", "covered"]
LIQ_GOAL_DAYS = 180  # what a first honest test needs: a part to choose on and a part to check on
COVERED_MIN = 4  # of 5 minutes


def _save(obj: Any, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    obj.to_pickle(tmp)
    tmp.replace(path)


def funding_path(symbol: str, root: Path | None = None) -> Path:
    return (root or D.default_dir()) / f"funding-{symbol}.pkl"


def liquidations_path(symbol: str, root: Path | None = None) -> Path:
    return (root or D.default_dir()) / f"liquidations-{symbol}.pkl"


def load_funding(symbol: str, root: Path | None = None) -> pd.Series | None:
    p = funding_path(symbol, root)
    return pd.read_pickle(p) if p.exists() else None


def load_liquidations(symbol: str, root: Path | None = None) -> pd.DataFrame | None:
    p = liquidations_path(symbol, root)
    return pd.read_pickle(p) if p.exists() else None


async def update_funding(adapter: Any, symbol: str, root: Path | None = None, pause: float = 0.25) -> pd.Series:
    """Add the settlements since the last stored one; the first call goes back to the listing. Pages run from the
    newest to the oldest, so nothing is saved until they meet the stored part: an interrupted call leaves no hole."""
    old = load_funding(symbol, root)
    known = old.index[-1] if old is not None and len(old) else None
    got: dict[datetime, float] = {}
    end: datetime | None = None
    while True:
        rows = await adapter.funding_history(symbol, end, FUNDING_PAGE)
        new = {t: r for t, r in rows if t not in got and (known is None or t > known)}
        got |= new
        oldest = min((t for t, _ in rows), default=None)
        # the listing, the part that is stored already, or an exchange that repeats the same page
        if oldest is None or len(rows) < FUNDING_PAGE or not new or (known is not None and oldest <= known):
            break
        end = oldest - timedelta(milliseconds=1)
        await asyncio.sleep(pause)
    if got:
        fresh = pd.Series(got, dtype=float).sort_index()
        fresh.index = pd.DatetimeIndex(fresh.index)
        old = fresh if old is None else pd.concat([old, fresh])
        _save(old, funding_path(symbol, root))
    return old if old is not None else pd.Series(dtype=float, index=pd.DatetimeIndex([], tz="UTC"))


_LIQ_SQL = text("""
    SELECT to_timestamp(floor(extract(epoch FROM ts) / 300) * 300) AS t,
           sum(CASE WHEN side = 'sell' THEN price * qty ELSE 0 END) AS long_usd,
           sum(CASE WHEN side = 'buy' THEN price * qty ELSE 0 END) AS short_usd,
           count(*) FILTER (WHERE side = 'sell') AS long_n, count(*) FILTER (WHERE side = 'buy') AS short_n,
           max(price * qty) AS max_usd
    FROM liquidations WHERE venue = :venue AND symbol = :symbol AND ts >= :since AND ts < :until GROUP BY 1""")
_FEED_SQL = text("""
    SELECT to_timestamp(floor(extract(epoch FROM ts) / 300) * 300) AS t, count(*) AS covered
    FROM flow_bars WHERE venue = :venue AND symbol = :symbol AND ts >= :since AND ts < :until GROUP BY 1""")


async def update_liquidations(s: Any, symbol: str, now: datetime, root: Path | None = None) -> pd.DataFrame:
    """Add the closed 5m bars since the last stored one. The last day is read again: the database gets its rows
    a little after the events, and a feed that was down leaves uncovered bars, not zeros."""
    old = load_liquidations(symbol, root)
    until = pd.Timestamp(now).floor("5min")
    since = old.index[-1] - pd.Timedelta(days=1) if old is not None and len(old) else pd.Timestamp(0, tz="UTC")
    q = {"venue": VENUE, "symbol": symbol, "since": since.to_pydatetime(), "until": until.to_pydatetime()}
    liq = (await s.execute(_LIQ_SQL, q)).all()
    feed = (await s.execute(_FEED_SQL, q)).all()
    if not feed and not liq:
        return old if old is not None else pd.DataFrame(columns=LIQ_COLUMNS, dtype=float,
                                                        index=pd.DatetimeIndex([], tz="UTC"))
    a = pd.DataFrame([[float(x) for x in r[1:]] for r in liq], columns=LIQ_COLUMNS[:5],
                     index=pd.DatetimeIndex([r[0] for r in liq], tz="UTC"))
    b = pd.Series([float(r[1]) for r in feed], index=pd.DatetimeIndex([r[0] for r in feed], tz="UTC"), name="covered")
    first = min([x.index.min() for x in (a, b) if len(x)])
    first = max(first, since.ceil("5min")) if old is not None and len(old) else first
    grid = pd.date_range(first, until - pd.Timedelta(minutes=5), freq="5min")
    new = a.reindex(grid).join(b.reindex(grid)).fillna(0.0)
    out = new if old is None or not len(old) else pd.concat([old[old.index < grid[0]], new]) if len(grid) else old
    _save(out, liquidations_path(symbol, root))
    return out


def coin_report(symbol: str, funding: pd.Series, liq: pd.DataFrame, now: datetime) -> dict[str, Any]:
    t = pd.Timestamp(now)
    f: dict[str, Any] | None = None
    if len(funding):
        gaps = funding.index[-4:].to_series().diff().dropna()
        hours = float(gaps.median().total_seconds() / 3600) if len(gaps) else 8.0
        month = funding[funding.index >= t - pd.Timedelta(days=30)]
        f = {"from": funding.index[0].isoformat(), "n": len(funding), "last": float(funding.iloc[-1]),
             "last_at": funding.index[-1].isoformat(), "interval_h": hours,
             # what holding a long for a year at the month's average rate would cost
             "year": float(month.sum() / 30 * 365) if len(month) else None}
    q: dict[str, Any] | None = None
    if len(liq):
        ok = liq[liq["covered"] >= COVERED_MIN]
        day, week = (liq[liq.index >= t - pd.Timedelta(days=d)] for d in (1, 7))
        q = {"from": liq.index[0].isoformat(), "days": len(ok) / 288, "missing": 1 - len(ok) / len(liq),
             "long_24h": float(day["long_usd"].sum()), "short_24h": float(day["short_usd"].sum()),
             "long_7d": float(week["long_usd"].sum()), "short_7d": float(week["short_usd"].sum()),
             "events_7d": int(week["long_n"].sum() + week["short_n"].sum()),
             "max_7d": float(week["max_usd"].max()) if len(week) else 0.0}
    return {"symbol": symbol, "funding": f, "liquidations": q}


def report(coins: dict[str, tuple[pd.Series, pd.DataFrame]], now: datetime,
           errors: dict[str, str] | None = None) -> dict[str, Any]:
    """What the dashboard shows: per coin, and the liquidations of all coins hour by hour for the last week."""
    rows = [coin_report(s, f, q, now) for s, (f, q) in coins.items()]
    since = pd.Timestamp(now).floor("1h") - pd.Timedelta(days=7)
    hours = pd.date_range(since, periods=168, freq="1h")
    total = pd.DataFrame(0.0, index=hours, columns=["long_usd", "short_usd", "covered"])
    for _, q in coins.values():
        w = q[(q.index >= since) & (q.index < hours[-1] + pd.Timedelta(hours=1))]
        if len(w):
            total = total.add(w[["long_usd", "short_usd", "covered"]].resample("1h").sum().reindex(hours), fill_value=0)
    days = [r["liquidations"]["days"] for r in rows if r["liquidations"]]
    collected = sorted(days)[len(days) // 2] if days else 0.0
    return {"generated_at": datetime.now(UTC).isoformat(), "coins": rows, "errors": errors or {},
            "liq_days": collected, "liq_goal_days": LIQ_GOAL_DAYS,
            "hours": [[t.isoformat(), round(r.long_usd), round(r.short_usd), bool(r.covered > 0)]
                      for t, r in zip(hours, total.itertuples(), strict=True)]}
