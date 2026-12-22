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
    engine = make_engine(get_settings().database_url)
    async with make_sessionmaker(engine)() as s:
        acc = (await s.scalars(select(Account).limit(1))).one()
        other = Account(name="other", venue=acc.venue, mode=acc.mode, starting_balance=D(1))
        s.add(other)
        await s.flush()

        def add(side, minutes, source="agent:orchestrator", venue="binance", closed=False, account=acc):
            at = now - timedelta(minutes=minutes)
            s.add(PositionRow(id=uuid.uuid4(), account_id=account.id, venue=venue, symbol="X", side=side, qty=D(1),
                              avg_entry=D(1), opened_at=at, closed_at=now if closed else None, source=source))

        add("sell", 40)
        add("sell", 10, closed=True)
        add("sell", 2, account=other)
        add("buy", 5, source="manual")
        add("buy", 6, venue="bybit")
        add("buy", 90)
        await s.flush()
        got = await AgentsService.last_entries(SimpleNamespace(venue="binance"), s, now, str(acc.id))
        assert got == {"short": pytest.approx(600)}
    await engine.dispose()
