"""Prop challenge simulation, in its own low-priority process (started by services.lab.main).

Takes what trades now (live lab strategies with their coins and risk, the agents' setups that are switched on), replays
it on the lab's candles and starts a challenge on every day of the check period (swarm_core.prop.simulator).
The agents' setups take hours to scan, so their trades come from the last nightly run (`agent-trades.pkl`).
Writes LAB_RESULTS_DIR/prop-challenge.json, served by the gateway. Places no orders.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import pickle
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import select
from swarm_core.adapters.bybit.client import BybitLinear
from swarm_core.agents import filters as F
from swarm_core.agents.risk_manager import SLIPPAGE
from swarm_core.config.settings import Settings, get_settings
from swarm_core.db.models import RiskLimitsRow, StrategyRow
from swarm_core.db.session import make_engine, make_sessionmaker
from swarm_core.lab import data as D
from swarm_core.lab import live_set
from swarm_core.lab import runner as R
from swarm_core.lab.base import Data
from swarm_core.lab.engine import TradeRec, simulate
from swarm_core.lab.indicators import TF_SECONDS
from swarm_core.lab.strategies import REGISTRY
from swarm_core.ml import agent_filters as AF
from swarm_core.ml import live_filter
from swarm_core.notify.store import get_state
from swarm_core.prop import hyro as H
from swarm_core.prop import simulator as S

REPORT = "prop-challenge.json"
AGENT_TRADES = "agent-trades.pkl"  # {setup code: [TradeRec]}, written by services.lab.job
DEFAULT_SIZE = Decimal(5000)
SETUPS = ("trend_pullback", "session_breakout", "breakout", "range_reversion", "vwap_reversion", "liquidation_fade",
          "funding_reversal")
NO_HISTORY = {
    "liquidation_fade": "нет истории ликвидаций",
    "funding_reversal": "нет истории фандинга",
    "range_reversion": "в торговле почти не проходит порог согласия агентов",
    "vwap_reversion": "в торговле почти не проходит порог согласия агентов",
}


def say(progress: float, step: str) -> None:
    print("@" + json.dumps({"progress": round(progress), "step": step}, ensure_ascii=False), flush=True)


def challenge_of(cfg: Settings, raw: dict[str, Any] | None) -> H.Challenge:
    """The challenge from «Настройки профиля» over the .env defaults, as the live prop service reads it."""
    c = H.parse_challenge(raw or {}, H.Challenge(
        program=cfg.hyro_program, initial=cfg.hyro_initial_balance or DEFAULT_SIZE, daily_pct=cfg.hyro_daily_dd,
        max_pct=cfg.hyro_max_dd, daily_mode=cfg.hyro_daily_mode))
    if c.program != "two_step":
        raise ValueError(f"симулятор знает только Two-Step, а в настройках {c.program}")
    return c


def sim_challenge(c: H.Challenge) -> S.Challenge:
    """Both phases from the start; a target typed in the settings belongs to the phase it was typed for."""
    targets = [float(c.target() if c.phase == p else H.TARGETS["two_step"][p]) for p in ("1", "2")]
    if min(targets) <= 0:
        raise ValueError("в настройках челленджа цель 0%: симулятору нечего проверять")
    return S.Challenge(targets=tuple(targets), min_days=H.MIN_DAYS["two_step"] if c.phase == "funded"
                       else c.days_needed(), target_guard=c.target_guard,
                       own_risk=None if c.risk_pct is None else float(c.risk_pct) / 100)


def challenge_rules(cfg: Settings, c: H.Challenge) -> H.Rules:
    return H.make_rules(c.program, c.initial, c.daily_pct, c.max_pct, daily_mode=c.daily_mode,
                        safety=cfg.hyro_safety, flatten=cfg.hyro_flatten, risk_cap=cfg.hyro_risk_cap,
                        leverage=cfg.hyro_leverage)


async def live_config(cfg: Settings) -> dict[str, Any]:
    """What trades now: lab strategies, agents' setups, risk per trade and the position limit."""
    engine = make_engine(cfg.database_url)
    try:
        async with make_sessionmaker(engine)() as s:
            entries = [e for e in (await live_set.entries(s, cfg)).values() if e["enabled"]]
            on = set((await s.scalars(select(StrategyRow.code).where(
                StrategyRow.code.in_(SETUPS), StrategyRow.is_enabled.is_(True)))).all())
            prop = await get_state(s, H.HYRO_CONFIG)
            # limits are kept per account; the one the user edited last belongs to the account that trades
            row = (await s.scalars(select(RiskLimitsRow).order_by(RiskLimitsRow.updated_at.desc()).limit(1))).first()
    finally:
        await engine.dispose()
    lim = row or cfg
    return {"prop": prop, "entries": entries, "setups": [x for x in SETUPS if x in on],
            "risk": float(lim.risk_per_trade), "max_open": int(lim.max_open_positions),
            "max_leverage": float(min(lim.max_leverage, lim.max_exposure))}


async def lot_sizes(symbols: list[str]) -> dict[str, float]:
    """Bybit's quantity steps: on a small account the rounding matters. Without them quantities are not rounded."""
    ad = BybitLinear()
    try:
        return {i.symbol: float(i.lot_size) for i in await ad.instruments(symbols)}
    finally:
        await ad.http.aclose()


def lab_trades(e: dict[str, Any], frames: dict[str, pd.DataFrame], risk: float) -> list[S.SimTrade]:
    strat = REGISTRY[e["code"]]()
    strat.timeframe = e["timeframe"]
    out = []
    for sym in e["symbols"]:
        if sym not in frames:
            continue
        data = Data(frames[sym], "5m")
        recs = simulate(strat.frame(data), strat.plan(data), strat.exits, strat.timeframe, sym, S.COSTS,
                        start=R.OOS_START)
        mult = filter_mult(e["code"], recs, strat.timeframe, frames)
        out += [t for r, m in zip(recs, mult, strict=True) if m > 0
                and (t := S.to_sim(r, e["code"], strat.timeframe, frames[sym], risk * m))]
    return out


def filter_mult(code: str, recs: list[TradeRec], tf: str, frames: dict[str, pd.DataFrame]) -> list[float]:
    """Size of each trade after the live Session and Portfolio filters (1 = full, 0 = skipped)."""
    if not recs:
        return []
    dt = pd.Timedelta(seconds=TF_SECONDS[tf])
    btc = AF.btc_trend_frame(D.resample(frames[AF.BTC], "1h")) if AF.BTC in frames else None
    df = AF.annotate([AF.Trade(code, t.symbol, t.side, t.signal_time + dt, t.entry_time, 0.0) for t in recs], {},
                     btc if btc is not None else pd.DataFrame(index=pd.DatetimeIndex([], tz="UTC")))
    doc = F.load()
    mult = pd.Series(1.0, index=df.index)

    def apply(flag: pd.Series, act: str | None) -> None:
        if act:
            mult[flag.fillna(False).astype(bool)] = mult.clip(upper=F.SIZE[act])

    def act(rule: str) -> str | None:
        return (doc.get("rules", {}).get(rule) or {}).get(code)

    apply(AF.weekend_rule(df), act("session.weekend"))
    if "btc_h4" in df:
        apply(AF.btc_rule(df), act("portfolio.btc_against"))
        apply(AF.btc_day_rule(df), act("portfolio.btc_day"))
    bad = (doc.get("session_blocks") or {}).get(code)
    if bad:
        apply((df["hour"] // int(doc.get("block_hours", 4))).isin(bad["blocks"]), bad["action"])
    return mult.tolist()


def setup_trades(code: str, recs: list[TradeRec], frames: dict[str, pd.DataFrame], risk: float,
                 max_cost: float | None) -> list[S.SimTrade]:
    """Trades of an agents' setup that the live filters (Session, Portfolio, cost cap) would have let through."""
    recs = [t for t in recs if t.stop is not None and t.entry_time >= R.OOS_START and t.symbol in frames]
    if max_cost is not None:
        fee = 2 * (S.COSTS.taker + float(SLIPPAGE))
        recs = [t for t in recs if t.risk_per_unit and fee * t.entry / t.risk_per_unit <= max_cost]
    return [t for r, m in zip(recs, filter_mult(code, recs, "5m", frames), strict=True) if m > 0
            and (t := S.to_sim(r, code, "5m", frames[r.symbol], risk * m))]


def collect(live: dict[str, Any], cfg: Settings, frames: dict[str, pd.DataFrame],
            agent_trades: dict[str, list[TradeRec]]) -> tuple[list[S.SimTrade], list[dict], list[dict]]:
    """(trades, strategies in the simulation, strategies left out and why)"""
    trades: list[S.SimTrade] = []
    used: list[dict[str, Any]] = []
    left: list[dict[str, Any]] = []
    for k, e in enumerate(live["entries"]):
        code = e["code"]
        say(20 + 40 * k / max(1, len(live["entries"])), f"сделки {code}")
        if live_filter.applies(code):
            # the filter's model was trained on these very years: its past choices would be hindsight
            left.append({"code": code, "reason": "ML-фильтр обучен на этой же истории, проверка была бы нечестной"})
            continue
        risk = live["risk"] * float(e.get("risk_mult") or 1.0)
        trades += lab_trades(e, frames, risk)
        used.append({"code": code, "timeframe": e["timeframe"], "risk": risk, "coins": len(e["symbols"])})
    for setup in live["setups"]:
        code = f"ag_{setup}"
        if setup in NO_HISTORY:
            left.append({"code": code, "reason": NO_HISTORY[setup]})
        elif code not in agent_trades:
            left.append({"code": code, "reason": "сделки появятся после ночного прогона лаборатории"})
        else:
            risk = live["risk"] * float(cfg.setup_risk.get(setup, cfg.setup_risk_mult))
            cap = cfg.setup_max_cost_r.get(setup)
            trades += setup_trades(code, agent_trades[code], frames, risk, float(cap) if cap is not None else None)
            used.append({"code": code, "timeframe": "5m", "risk": risk, "coins": len(frames)})
    return trades, used, left


def main() -> None:
    cfg = get_settings()
    out = Path(os.environ["LAB_RESULTS_DIR"])
    live = asyncio.run(live_config(cfg))
    challenge = challenge_of(cfg, live["prop"])
    rules, ch = challenge_rules(cfg, challenge), sim_challenge(challenge)
    symbols = sorted({s for e in live["entries"] for s in e["symbols"]} | set(cfg.lab_symbols))
    frames: dict[str, pd.DataFrame] = {}
    for k, s in enumerate(symbols):
        say(20 * k / len(symbols), f"свечи {s}")
        with contextlib.suppress(FileNotFoundError):
            f = D.load(s, "5m")
            frames[s] = f[f.index >= R.OOS_START - pd.Timedelta(days=400)]
    if not frames:
        raise SystemExit("нет истории свечей: сначала нужен прогон лаборатории")
    end = max(f.index[-1] for f in frames.values()).floor("D")
    path = out / AGENT_TRADES
    trades, used, left = collect(live, cfg, frames, pickle.loads(path.read_bytes()) if path.exists() else {})
    lots: dict[str, float] = {}
    with contextlib.suppress(Exception):
        lots = asyncio.run(lot_sizes(list(frames)))
    say(65, "старты челленджа")
    book = S.BookLimits(max_open=live["max_open"], max_leverage=live["max_leverage"])
    doc = S.report(trades, frames, rules, R.OOS_START, end, book=book, current=float(cfg.hyro_size_mult), ch=ch,
                   lots=lots,
                   say=lambda k, n: say(65 + 34 * k / n, f"старты челленджа: вариант {k} из {n}"))
    for u in used:
        u["trades"] = doc["trades_by_strategy"].get(u["code"], 0)
    doc |= {
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(), "source": D.source(), "lots": bool(lots),
        "program": "two_step", "size_mult": float(cfg.hyro_size_mult),
        "rules": {"initial": float(rules.initial), "daily_pct": float(rules.daily_pct),
                  "max_pct": float(rules.max_pct), "daily_mode": rules.daily_mode,
                  "targets": list(ch.targets), "min_days": ch.min_days, "day_cap": ch.day_cap,
                  "target_guard": ch.target_guard, "own_risk": ch.own_risk,
                  "risk_cap": float(rules.risk_cap)},
        "strategies": sorted(used, key=lambda u: -u["trades"]), "excluded": left,
    }
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / (REPORT + ".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False))
    tmp.replace(out / REPORT)
    say(100, "готово")


if __name__ == "__main__":
    sys.exit(main())
