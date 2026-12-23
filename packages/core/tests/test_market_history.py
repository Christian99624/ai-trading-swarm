"""Funding paging and the liquidation report."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
from swarm_core.lab import market_history as H

T0 = datetime(2025, 1, 1, tzinfo=UTC)


class Bybit:
    def __init__(self, n):
        self.rates = [(T0 + timedelta(hours=8 * i), i / 1e6) for i in range(n)]
        self.calls = 0
        self.fail_at = None

    async def funding_history(self, symbol, end=None, limit=200):
        self.calls += 1
        if self.calls == self.fail_at:
            raise RuntimeError("HTTP 500")
        return [x for x in reversed(self.rates) if end is None or x[0] <= end][:limit]


async def test_funding_goes_back_to_the_listing_then_only_adds(tmp_path):
    ad = Bybit(450)
    s = await H.update_funding(ad, "X", tmp_path, pause=0)
    assert len(s) == 450 and s.index.is_monotonic_increasing and s.index.is_unique and ad.calls == 3
    ad.rates.append((T0 + timedelta(hours=8 * 450), 0.5))
    s = await H.update_funding(ad, "X", tmp_path, pause=0)
    assert len(s) == 451 and s.iloc[-1] == 0.5 and ad.calls == 4
    assert H.load_funding("X", tmp_path).equals(s)


async def test_interrupted_funding_leaves_no_hole(tmp_path):
    ad = Bybit(450)
    ad.fail_at = 2
    with pytest.raises(RuntimeError):
        await H.update_funding(ad, "X", tmp_path, pause=0)
    assert H.load_funding("X", tmp_path) is None
    assert len(await H.update_funding(ad, "X", tmp_path, pause=0)) == 450


async def test_a_full_history_that_ends_on_a_page_edge(tmp_path):
    assert len(await H.update_funding(Bybit(400), "X", tmp_path, pause=0)) == 400


def test_report_tells_a_quiet_hour_from_a_dead_feed():
    now = datetime(2025, 3, 10, 12, 0, tzinfo=UTC)
    idx = pd.date_range(now - timedelta(days=2), now - timedelta(minutes=5), freq="5min")
    q = pd.DataFrame(0.0, index=idx, columns=H.LIQ_COLUMNS)
    q["covered"] = 5.0
    dead = (idx >= now - timedelta(hours=10)) & (idx < now - timedelta(hours=8))
    q.loc[dead, "covered"] = 0.0
    q.loc[idx[-1], ["long_usd", "long_n", "max_usd"]] = [1000.0, 2, 700.0]
    f = pd.Series([0.0001] * 90, index=pd.date_range(now - timedelta(days=30), periods=90, freq="8h"))
    r = H.report({"X": (f, q)}, now, {})
    c = r["coins"][0]
    assert c["liquidations"]["days"] == pytest.approx(2 - 2 / 24)
    assert c["liquidations"]["long_24h"] == 1000 and c["liquidations"]["max_7d"] == 700
    assert c["funding"]["interval_h"] == 8 and c["funding"]["year"] == pytest.approx(0.0001 * 3 * 365, rel=0.02)
    hours = {h[0]: h for h in r["hours"]}
    assert len(hours) == 168
    assert hours[(now - timedelta(hours=9)).isoformat()][3] is False  # the feed was down
    assert hours[(now - timedelta(hours=5)).isoformat()][3] is True  # nothing was liquidated
