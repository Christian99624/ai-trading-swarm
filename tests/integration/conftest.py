"""Shared integration fixtures: real Postgres + Redis, risk and execution services in-process."""

from __future__ import annotations

import asyncio
import os
import time
from datetime import UTC, datetime
from decimal import Decimal as D

import httpx
import pytest

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql+asyncpg://swarm:swarm@localhost:5432/swarm_test")
TEST_REDIS = os.environ.get("TEST_REDIS_URL", "redis://localhost:6379/15")
os.environ.update(DATABASE_URL=TEST_DB, REDIS_URL=TEST_REDIS, RISK_TOKEN_SECRET="test-secret",
                  PAPER_LATENCY_MS="0", VENUES='["binance"]', AGENT_VENUE="binance")

from swarm_core.bus import streams as S  # noqa: E402
from swarm_core.bus.streams import Bus  # noqa: E402
from swarm_core.config.settings import get_settings  # noqa: E402

get_settings.cache_clear()

ASK, BID = D("100010"), D("99990")
RUNNING: dict = {}  # services started by the stack fixture, for tests that poke at them


async def _reachable() -> bool:
    try:
        b = Bus(TEST_REDIS)
        await b.r.ping()
        await b.close()
        return True
    except Exception:
        return False


@pytest.fixture
async def stack():
    if not await _reachable():
        pytest.skip("redis/postgres not running")
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    eng = create_async_engine(TEST_DB)
    async with eng.begin() as c:
        await c.execute(text("TRUNCATE agent_messages, trade_proposals, decision_steps, decisions, "
                             "agents, strategies, liquidations, fills, orders, positions, risk_checks, risk_events, audit_log, "
                             "balance_snapshots, system_state, risk_limits, accounts CASCADE"))
    await eng.dispose()
    bus = Bus(TEST_REDIS)
    await bus.r.flushdb()
    await bus.set_json("md:instrument:binance:BTCUSDT", {
        "venue": "binance", "symbol": "BTCUSDT", "asset_class": "crypto_perp", "tick_size": "0.1",
        "lot_size": "0.001", "min_qty": "0.001", "fee_maker": "0.0002", "fee_taker": "0.0005"})
    await set_market(bus)

    from services.execution.main import ExecutionService
    from services.risk.main import RiskService

    exe, risk = ExecutionService(), RiskService()
    RUNNING.update(exe=exe, risk=risk)
    tasks = [asyncio.create_task(exe.run()), asyncio.create_task(risk.run())]
    for _ in range(50):
        if await bus.r.get(S.DEFAULT_ACCOUNT):
            break
        await asyncio.sleep(0.1)

    from services.gateway.main import app
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
    yield bus, client, exe
    for t in tasks:
        t.cancel()
    await client.aclose()
    await bus.close()


async def set_market(bus: Bus, bid: D = BID, ask: D = ASK) -> None:
    now = datetime.now(UTC).isoformat()
    await bus.set_json(S.book_key("binance", "BTCUSDT"), {
        "venue": "binance", "symbol": "BTCUSDT", "ts": now,
        "bids": [{"price": str(bid), "qty": "2"}], "asks": [{"price": str(ask), "qty": "2"}]})
    await bus.set_json(S.mark_key("binance", "BTCUSDT"), {
        "venue": "binance", "symbol": "BTCUSDT", "ts": now, "mark_price": str((bid + ask) / 2)})
    await bus.r.set(S.heartbeat_key("binance"), str(time.time()))


