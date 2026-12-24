"""Brings the funding and liquidation history up to date (swarm_core.lab.market_history), in its own low-priority
process (started by services.lab.main every few hours). Writes LAB_RESULTS_DIR/market-history.json for the dashboard."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from swarm_core.adapters.bybit.client import BybitLinear
from swarm_core.config.settings import get_settings
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.lab import market_history as H

REPORT = "market-history.json"


def say(progress: float, step: str) -> None:
    print("@" + json.dumps({"progress": round(progress), "step": step}, ensure_ascii=False), flush=True)


def write(out: Path, rep: dict[str, Any]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / "market-history.tmp"
    tmp.write_text(json.dumps(rep, ensure_ascii=False))
    tmp.replace(out / REPORT)


async def run(symbols: list[str], out: Path, adapter: Any = None) -> dict[str, Any]:
    ad = adapter or BybitLinear()
    engine = make_engine(get_settings().database_url)
    Session = make_sessionmaker(engine)
    now = datetime.now(UTC)
    coins: dict[str, tuple[pd.Series, pd.DataFrame]] = {}
    errors: dict[str, str] = {}
    try:
        for i, sym in enumerate(symbols):
            say(100 * i / len(symbols), f"фандинг и ликвидации {sym}")
            try:
                funding = await H.update_funding(ad, sym)
            except Exception as e:  # the exchange did not answer: what is stored stays, the next round catches up
                errors[sym] = f"фандинг: {e}"[:200]
                stored = H.load_funding(sym)
                funding = stored if stored is not None else pd.Series(dtype=float)
            async with Session() as s:
                liq = await H.update_liquidations(s, sym, now)
            coins[sym] = (funding, liq)
    finally:
        await engine.dispose()
        if adapter is None:
            await ad.aclose()
    rep = H.report(coins, now, errors)
    write(out, rep)
    if len(errors) == len(symbols):
        raise RuntimeError(f"Bybit не ответил ни по одной монете: {next(iter(errors.values()))}")
    return rep


if __name__ == "__main__":
    asyncio.run(run(get_settings().lab_symbols, Path(os.environ["LAB_RESULTS_DIR"])))
    say(100, "готово")
    sys.exit()
