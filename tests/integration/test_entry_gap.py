"""The pause between entries on one side is counted from the swarm's own positions, closed ones included."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from swarm_core.config.settings import get_settings
from swarm_core.db.models import Account, PositionRow
from swarm_core.db.session import make_engine, make_sessionmaker

from services.agents.main import AgentsService


async def test_last_entries_per_side(stack):
    now = datetime.now(UTC)
    async with make_sessionmaker(make_engine(get_settings().database_url))() as s:
        acc = (await s.scalars(select(Account.id).limit(1))).one()

        def add(side, minutes, source="agent:orchestrator", venue="binance", closed=False):
            at = now - timedelta(minutes=minutes)
            s.add(PositionRow(id=uuid.uuid4(), account_id=acc, venue=venue, symbol="X", side=side, qty=D(1),
                              avg_entry=D(1), opened_at=at, closed_at=now if closed else None, source=source))

        add("sell", 40)
        add("sell", 10, closed=True)
        add("buy", 5, source="manual")
        add("buy", 6, venue="bybit")
        add("buy", 90)
        await s.flush()
        got = await AgentsService.last_entries(SimpleNamespace(venue="binance"), s, now)
        assert got == {"short": pytest.approx(600)}
