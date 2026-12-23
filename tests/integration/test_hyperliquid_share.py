"""The share of the Hyperliquid risk is read from the strategy behind the copied trade."""

from __future__ import annotations

import uuid
from decimal import Decimal as D
from types import SimpleNamespace

from swarm_core.config.settings import get_settings
from swarm_core.db.models import DecisionRow, StrategyRow
from swarm_core.db.session import make_engine, make_sessionmaker

from services.hyperliquid.main import HyperliquidFollower


async def test_share_of_the_strategy_behind_the_trade(stack):
    f = HyperliquidFollower.__new__(HyperliquidFollower)
    engine = make_engine(get_settings().database_url)
    f.Session = make_sessionmaker(engine)
    trial, plain, unknown = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with f.Session() as s:
        s.add(StrategyRow(code="lab:trial", name="t", params={"hl_risk_mult": 0.25, "risk_mult": 0.25}))
        s.add(StrategyRow(code="lab:plain", name="p", params={"risk_mult": 0.25}))
        for i, code in ((trial, "lab:trial"), (plain, "lab:plain"), (unknown, "gone")):
            s.add(DecisionRow(id=i, venue="binance", symbol="BTCUSDT", timeframe="5m", trigger_type="candle",
                              status="executed", strategy_code=code))
        await s.commit()
    got = [await f.risk_share(SimpleNamespace(decision_id=i)) for i in (trial, plain, unknown, None)]
    assert got == [D("0.25"), D(1), D(1), D(1)]
    await engine.dispose()
