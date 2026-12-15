"""SQLAlchemy models. Stage 2 tables; agent/decision tables arrive with Stage 3."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

PRICE = Numeric(38, 12)
JSONT = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    pass


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _created() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


# --- reference ---------------------------------------------------------------------


class InstrumentRow(Base):
    __tablename__ = "instruments"
    id: Mapped[uuid.UUID] = _id()
    venue: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(64))
    asset_class: Mapped[str] = mapped_column(String(32))
    tick_size: Mapped[Decimal] = mapped_column(PRICE)
    lot_size: Mapped[Decimal] = mapped_column(PRICE)
    min_qty: Mapped[Decimal] = mapped_column(PRICE)
    fee_maker: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    fee_taker: Mapped[Decimal] = mapped_column(Numeric(12, 8))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (UniqueConstraint("venue", "symbol"),)


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(String(64), unique=True)
    venue: Mapped[str] = mapped_column(String(32))  # "paper" for the simulator
    mode: Mapped[str] = mapped_column(String(16))  # paper | live
    base_currency: Mapped[str] = mapped_column(String(16), default="USDT")
    starting_balance: Mapped[Decimal] = mapped_column(PRICE)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _created()


class RiskLimitsRow(Base):
    __tablename__ = "risk_limits"
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    risk_per_trade: Mapped[Decimal] = mapped_column(Numeric(8, 6))
    daily_loss_limit: Mapped[Decimal] = mapped_column(Numeric(8, 6))
    max_drawdown: Mapped[Decimal] = mapped_column(Numeric(8, 6))
    max_open_positions: Mapped[int] = mapped_column(Integer)
    max_exposure: Mapped[Decimal] = mapped_column(Numeric(8, 4))
    max_leverage: Mapped[Decimal] = mapped_column(Numeric(8, 4))
    max_consecutive_losses: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_by: Mapped[str] = mapped_column(String(64), default="system")


class SystemState(Base):
    __tablename__ = "system_state"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONT)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- market data (TimescaleDB hypertables) ----------------------------------------


class CandleRow(Base):
    __tablename__ = "candles"
    venue: Mapped[str] = mapped_column(String(32), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64), primary_key=True)
    timeframe: Mapped[str] = mapped_column(String(8), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    open: Mapped[Decimal] = mapped_column(PRICE)
    high: Mapped[Decimal] = mapped_column(PRICE)
    low: Mapped[Decimal] = mapped_column(PRICE)
    close: Mapped[Decimal] = mapped_column(PRICE)
    volume: Mapped[Decimal] = mapped_column(PRICE)
    buy_volume: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    trades: Mapped[int | None] = mapped_column(Integer, nullable=True)


class FlowBarRow(Base):
    """Per-bar taker delta and running CVD, computed from the live trade tape."""

    __tablename__ = "flow_bars"
    venue: Mapped[str] = mapped_column(String(32), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)  # 1m bars
    buy_volume: Mapped[Decimal] = mapped_column(PRICE)
    sell_volume: Mapped[Decimal] = mapped_column(PRICE)
    delta: Mapped[Decimal] = mapped_column(PRICE)
    cvd: Mapped[Decimal] = mapped_column(PRICE)


class DerivativesMetricRow(Base):
    __tablename__ = "derivatives_metrics"
    venue: Mapped[str] = mapped_column(String(32), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    open_interest: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    funding_rate: Mapped[Decimal | None] = mapped_column(Numeric(18, 10), nullable=True)
    mark_price: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    index_price: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)


class LiquidationRow(Base):
    __tablename__ = "liquidations"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    venue: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(8))
    price: Mapped[Decimal] = mapped_column(PRICE)
    qty: Mapped[Decimal] = mapped_column(PRICE)


# --- trading -------------------------------------------------------------------------


class OrderRow(Base):
    __tablename__ = "orders"
    id: Mapped[uuid.UUID] = _id()
    client_order_id: Mapped[str] = mapped_column(String(64), unique=True)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"))
    venue: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(8))
    type: Mapped[str] = mapped_column(String(16))
    qty: Mapped[Decimal] = mapped_column(PRICE)
    requested_qty: Mapped[Decimal] = mapped_column(PRICE)
    price: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    stop_loss: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    take_profit: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    reduce_only: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24))
    filled_qty: Mapped[Decimal] = mapped_column(PRICE, default=Decimal(0))
    avg_price: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    source: Mapped[str] = mapped_column(String(64))
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    __table_args__ = (Index("ix_orders_account_status", "account_id", "status"),)


class RiskCheckRow(Base):
    __tablename__ = "risk_checks"
    id: Mapped[uuid.UUID] = _id()
    client_order_id: Mapped[str] = mapped_column(String(64), index=True)
    verdict: Mapped[str] = mapped_column(String(16))
    approved_qty: Mapped[Decimal] = mapped_column(PRICE)
    reason: Mapped[str] = mapped_column(Text)
    rules: Mapped[list] = mapped_column(JSONT)
    created_at: Mapped[datetime] = _created()


class FillRow(Base):
    __tablename__ = "fills"
    id: Mapped[uuid.UUID] = _id()
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    price: Mapped[Decimal] = mapped_column(PRICE)
    qty: Mapped[Decimal] = mapped_column(PRICE)
    fee: Mapped[Decimal] = mapped_column(PRICE)
    fee_currency: Mapped[str] = mapped_column(String(16))
    liquidity: Mapped[str] = mapped_column(String(8))
    slippage_bps: Mapped[Decimal] = mapped_column(Numeric(12, 4))
    realized_pnl: Mapped[Decimal] = mapped_column(PRICE, default=Decimal(0))


class PositionRow(Base):
    """One row per position lifecycle (open -> flat)."""

    __tablename__ = "positions"
    id: Mapped[uuid.UUID] = _id()
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"))
    venue: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(8))
    qty: Mapped[Decimal] = mapped_column(PRICE)
    avg_entry: Mapped[Decimal] = mapped_column(PRICE)
    stop_loss: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    take_profit: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    realized_pnl: Mapped[Decimal] = mapped_column(PRICE, default=Decimal(0))
    fees: Mapped[Decimal] = mapped_column(PRICE, default=Decimal(0))
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_price: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    close_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source: Mapped[str] = mapped_column(String(64), default="manual")
    decision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    __table_args__ = (Index("ix_positions_open", "account_id", "closed_at"),)


class BalanceSnapshotRow(Base):
    __tablename__ = "balance_snapshots"
    account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    balance: Mapped[Decimal] = mapped_column(PRICE)
    equity: Mapped[Decimal] = mapped_column(PRICE)
    unrealized_pnl: Mapped[Decimal] = mapped_column(PRICE)
    realized_pnl_total: Mapped[Decimal] = mapped_column(PRICE)
    fees_total: Mapped[Decimal] = mapped_column(PRICE)
    gross_exposure: Mapped[Decimal] = mapped_column(PRICE)


# --- audit ---------------------------------------------------------------------------


class RiskEventRow(Base):
    __tablename__ = "risk_events"
    id: Mapped[uuid.UUID] = _id()
    ts: Mapped[datetime] = _created()
    kind: Mapped[str] = mapped_column(String(32))
    details: Mapped[dict] = mapped_column(JSONT)


class AuditLogRow(Base):
    __tablename__ = "audit_log"
    id: Mapped[uuid.UUID] = _id()
    ts: Mapped[datetime] = _created()
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(128))
    before: Mapped[dict | None] = mapped_column(JSONT, nullable=True)
    after: Mapped[dict | None] = mapped_column(JSONT, nullable=True)


HYPERTABLES = {
    "candles": "ts",
    "flow_bars": "ts",
    "derivatives_metrics": "ts",
    "liquidations": "ts",
    "balance_snapshots": "ts",
}
