"""Adapter interfaces. A new venue plugs in by implementing ``MarketDataAdapter``
(and, in Stage 6, ``ExecutionAdapter``) in its own sub-package."""

from __future__ import annotations

import abc
from collections.abc import AsyncIterator
from datetime import datetime

from swarm_core.domain.models import (
    Candle,
    DerivativesSnapshot,
    Instrument,
    Liquidation,
    OrderBook,
    Trade,
    Venue,
)

MarketEvent = Candle | Trade | OrderBook | DerivativesSnapshot | Liquidation


class MarketDataAdapter(abc.ABC):
    venue: Venue

    @abc.abstractmethod
    async def instruments(self, symbols: list[str]) -> list[Instrument]:
        """Contract specs (tick size, lot size) from the venue's public REST API."""

    @abc.abstractmethod
    async def candles(
        self, symbol: str, timeframe: str, start: datetime, end: datetime | None = None
    ) -> list[Candle]:
        """Historical closed candles in ascending time order."""

    @abc.abstractmethod
    def stream(self, symbols: list[str], timeframes: list[str]) -> AsyncIterator[MarketEvent]:
        """Live, normalized events. Reconnects internally; yields forever."""

    async def positioning(self, symbol: str, limit: int = 3) -> list[dict]:
        """Long/short ratios and taker buy/sell ratio per 5m period: dicts with ts (datetime, period start),
        ls_account, ls_top_position, taker_buy_sell (Decimal or None). Default: not offered."""
        return []

    async def aclose(self) -> None:  # pragma: no cover - default no-op
        return None
