"""Core domain models shared by every service.

All money and price values use ``Decimal`` so that paper fills, fees and PnL are exact.
Timestamps are timezone-aware UTC ``datetime`` objects.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(UTC)


class Venue(StrEnum):
    BINANCE = "binance"
    BYBIT = "bybit"


class AssetClass(StrEnum):
    CRYPTO_PERP = "crypto_perp"
    CRYPTO_SPOT = "crypto_spot"
    FOREX = "forex"
    STOCK = "stock"
    FUTURE = "future"


class Side(StrEnum):
    BUY = "buy"
    SELL = "sell"

    @property
    def sign(self) -> int:
        return 1 if self is Side.BUY else -1

    def opposite(self) -> Side:
        return Side.SELL if self is Side.BUY else Side.BUY


class OrderType(StrEnum):
    MARKET = "market"
    LIMIT = "limit"


class OrderStatus(StrEnum):
    NEW = "new"
    PARTIALLY_FILLED = "partially_filled"
    FILLED = "filled"
    CANCELED = "canceled"
    REJECTED = "rejected"


class TradingMode(StrEnum):
    PAPER = "paper"
    SEMI = "semi"
    AUTO = "auto"


TIMEFRAMES: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True)


class Instrument(_Frozen):
    venue: Venue
    symbol: str  # venue-native symbol, e.g. BTCUSDT
    asset_class: AssetClass = AssetClass.CRYPTO_PERP
    tick_size: Decimal
    lot_size: Decimal
    min_qty: Decimal
    fee_maker: Decimal  # fraction, e.g. 0.0002
    fee_taker: Decimal

    @property
    def key(self) -> str:
        return f"{self.venue.value}:{self.symbol}"


class Candle(_Frozen):
    venue: Venue
    symbol: str
    timeframe: str
    ts: datetime  # candle open time
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    buy_volume: Decimal | None = None  # taker buy base volume when the venue provides it
    trades: int | None = None
    closed: bool = True

    @field_validator("timeframe")
    @classmethod
    def _tf(cls, v: str) -> str:
        if v not in TIMEFRAMES:
            raise ValueError(f"unsupported timeframe {v}")
        return v


class Trade(_Frozen):
    """One public trade from the venue tape. ``side`` is the taker side."""

    venue: Venue
    symbol: str
    ts: datetime
    price: Decimal
    qty: Decimal
    side: Side
    trade_id: str


class BookLevel(_Frozen):
    price: Decimal
    qty: Decimal


class OrderBook(_Frozen):
    venue: Venue
    symbol: str
    ts: datetime
    bids: list[BookLevel]  # best first (highest price)
    asks: list[BookLevel]  # best first (lowest price)

    @property
    def best_bid(self) -> Decimal | None:
        return self.bids[0].price if self.bids else None

    @property
    def best_ask(self) -> Decimal | None:
        return self.asks[0].price if self.asks else None

    @property
    def mid(self) -> Decimal | None:
        if self.best_bid is None or self.best_ask is None:
            return None
        return (self.best_bid + self.best_ask) / 2


class DerivativesSnapshot(_Frozen):
    venue: Venue
    symbol: str
    ts: datetime
    open_interest: Decimal | None = None
    funding_rate: Decimal | None = None
    mark_price: Decimal | None = None
    index_price: Decimal | None = None


class Liquidation(_Frozen):
    venue: Venue
    symbol: str
    ts: datetime
    side: Side  # side of the liquidation order
    price: Decimal
    qty: Decimal


class OrderRequest(BaseModel):
    """An order as submitted by a user or the orchestrator, before risk approval."""

    client_order_id: str = Field(default_factory=lambda: f"ats-{uuid4().hex[:24]}")
    account_id: UUID
    venue: Venue
    symbol: str
    side: Side
    type: OrderType = OrderType.MARKET
    qty: Decimal
    price: Decimal | None = None  # required for LIMIT
    stop_loss: Decimal | None = None
    take_profit: Decimal | None = None
    reduce_only: bool = False
    source: str = "manual"  # manual | agent:<code>
    decision_id: UUID | None = None
    expires_at: datetime | None = None  # LIMIT: cancel what is not filled by then

    @field_validator("qty")
    @classmethod
    def _positive_qty(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("qty must be positive")
        return v


class Fill(_Frozen):
    order_id: UUID
    ts: datetime
    price: Decimal
    qty: Decimal
    fee: Decimal
    fee_currency: str
    liquidity: str  # maker | taker
    slippage_bps: Decimal = Decimal(0)
