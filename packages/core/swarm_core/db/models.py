"""SQLAlchemy models."""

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
    false,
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
    loss_cooldown_minutes: Mapped[int] = mapped_column(Integer, server_default="120")
    weekly_loss_limit: Mapped[Decimal] = mapped_column(Numeric(8, 6), server_default="0.06")
    max_net_exposure: Mapped[Decimal] = mapped_column(Numeric(8, 4), server_default="2")
    max_orders_per_minute: Mapped[int] = mapped_column(Integer, server_default="10")
    max_spread_bps: Mapped[Decimal] = mapped_column(Numeric(8, 2), server_default="25")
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


class PositioningRow(Base):
    """Trader positioning per 5-minute period, polled from the venues' REST data endpoints."""

    __tablename__ = "positioning_metrics"
    venue: Mapped[str] = mapped_column(String(32), primary_key=True)
    symbol: Mapped[str] = mapped_column(String(64), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)  # start of the 5m period
    ls_account: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)  # long/short accounts
    ls_top_position: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)  # top traders, positions
    taker_buy_sell: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)  # taker buy / sell volume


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


# --- agents & decisions (Stage 3) ----------------------------------------------------


class AgentRow(Base):
    __tablename__ = "agents"
    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(Text)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    llm_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    model_provider: Mapped[str] = mapped_column(String(32), default="anthropic")
    model_name: Mapped[str] = mapped_column(String(64), default="")
    prompt_version: Mapped[int] = mapped_column(Integer, default=1)
    settings: Mapped[dict] = mapped_column(JSONT, default=dict)
    llm_budget_usd_day: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("1"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AgentPromptRow(Base):
    __tablename__ = "agent_prompts"
    agent_code: Mapped[str] = mapped_column(ForeignKey("agents.code"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()


class StrategyRow(Base):
    __tablename__ = "strategies"
    code: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    params: Mapped[dict] = mapped_column(JSONT, default=dict)
    weight: Mapped[Decimal] = mapped_column(Numeric(8, 4), default=Decimal(1))
    disabled_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DecisionRow(Base):
    __tablename__ = "decisions"
    id: Mapped[uuid.UUID] = _id()
    ts: Mapped[datetime] = _created()
    venue: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(64))
    timeframe: Mapped[str] = mapped_column(String(8))
    trigger_type: Mapped[str] = mapped_column(String(32))
    trigger_payload: Mapped[dict] = mapped_column(JSONT, default=dict)
    status: Mapped[str] = mapped_column(String(24), index=True)
    # open | no_trade | proposed | awaiting_user | submitted | rejected | expired | executed
    final_side: Mapped[str | None] = mapped_column(String(8), nullable=True)
    final_confidence: Mapped[Decimal | None] = mapped_column(Numeric(6, 4), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    client_order_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    strategy_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # filled when the agent-opened position closes
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    realized_pnl: Mapped[Decimal | None] = mapped_column(PRICE, nullable=True)
    r_multiple: Mapped[Decimal | None] = mapped_column(Numeric(10, 4), nullable=True)
    __table_args__ = (Index("ix_decisions_symbol_ts", "venue", "symbol", "ts"),)


class DecisionStepRow(Base):
    __tablename__ = "decision_steps"
    id: Mapped[uuid.UUID] = _id()
    decision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("decisions.id"), index=True)
    agent_code: Mapped[str] = mapped_column(String(32))
    step_order: Mapped[int] = mapped_column(Integer)
    stance: Mapped[str] = mapped_column(String(16))  # long | short | neutral | block | info
    confidence: Mapped[Decimal] = mapped_column(Numeric(6, 4))
    rationale: Mapped[str] = mapped_column(Text)
    output: Mapped[dict] = mapped_column(JSONT, default=dict)
    latency_ms: Mapped[int] = mapped_column(Integer)
    llm_model: Mapped[str | None] = mapped_column(String(64), nullable=True)
    llm_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    llm_output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    llm_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal(0))
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _created()


class TradeProposalRow(Base):
    __tablename__ = "trade_proposals"
    id: Mapped[uuid.UUID] = _id()
    decision_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("decisions.id"), index=True)
    venue: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(8))
    entry: Mapped[Decimal] = mapped_column(PRICE)
    stop_loss: Mapped[Decimal] = mapped_column(PRICE)
    take_profit: Mapped[Decimal] = mapped_column(PRICE)
    qty: Mapped[Decimal] = mapped_column(PRICE)
    rr: Mapped[Decimal] = mapped_column(Numeric(10, 4))
    strategy_code: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24))  # awaiting_user | submitted | rejected | expired
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    client_order_id: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _created()


class AgentMessageRow(Base):
    __tablename__ = "agent_messages"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = _created()
    decision_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    from_agent: Mapped[str] = mapped_column(String(32), index=True)
    to_agent: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(32))
    content: Mapped[dict] = mapped_column(JSONT)


HYPERTABLES = {
    "candles": "ts",
    "flow_bars": "ts",
    "derivatives_metrics": "ts",
    "liquidations": "ts",
    "balance_snapshots": "ts",
}


# --- public site accounts (services/accounts) --------------------------------------


class SiteUser(Base):
    """Someone who registered on the public site. The dashboard owner is not here: they log in with the
    server's own login file, so the owner's access never depends on this table."""

    __tablename__ = "site_users"
    id: Mapped[uuid.UUID] = _id()
    email: Mapped[str] = mapped_column(String(254), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    terms_accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    avatar: Mapped[dict | None] = mapped_column(JSON(none_as_null=True).with_variant(
        JSONB(none_as_null=True), "postgresql"))  # {"color", "icon"}; None = the first letter on blue
    created_at: Mapped[datetime] = _created()


class SiteCode(Base):
    """An e-mailed 6-digit code. A sign-up keeps its password here until the code is confirmed, so a code only
    ever activates the password typed in the same browser."""

    __tablename__ = "site_codes"
    id: Mapped[uuid.UUID] = _id()
    kind: Mapped[str] = mapped_column(String(16))  # signup | reset
    email: Mapped[str] = mapped_column(String(254), index=True)
    password_hash: Mapped[str | None] = mapped_column(String(200))
    code_hash: Mapped[str] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SiteSession(Base):
    __tablename__ = "site_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site_users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SiteDemoAccount(Base):
    """A user's own Bybit demo account. The API key and secret are sealed (accounts/keybox.py): the web service
    that writes this row cannot read them back."""

    __tablename__ = "site_demo_accounts"
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site_users.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    key_hint: Mapped[str] = mapped_column(String(16))
    sealed: Mapped[str] = mapped_column(Text)
    bybit_uid: Mapped[str] = mapped_column(String(32), unique=True)
    ip_bound: Mapped[bool] = mapped_column(Boolean)
    key_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    equity: Mapped[Decimal] = mapped_column(PRICE)  # USDT, when the key was checked
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Written by the site (services/accounts):
    trading: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    trading_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stop_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # «Стоп всё», cleared once all is closed
    risk_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal("0.5"), server_default="0.5")
    daily_loss_pct: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal(3), server_default="3")
    strategies: Mapped[list | None] = mapped_column(JSON(none_as_null=True).with_variant(
        JSONB(none_as_null=True), "postgresql"))  # strategy codes; None = every strategy of the swarm
    # Written by services/site_trader:
    state: Mapped[dict] = mapped_column(JSONT, default=dict, server_default="{}")


class SiteTrade(Base):
    """A main-account position repeated on a user's demo account. The row is saved before the order is sent, and
    the order's link id comes from the row's id, so a restart never opens the same trade twice."""

    __tablename__ = "site_trades"
    id: Mapped[uuid.UUID] = _id()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("site_users.id", ondelete="CASCADE"))
    bybit_uid: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))  # positions.id
    strategy: Mapped[str | None] = mapped_column(String(64))
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(8))  # buy | sell
    status: Mapped[str] = mapped_column(String(16))  # pending | open | closing | closed | skipped | failed
    note: Mapped[str] = mapped_column(Text, default="")
    qty: Mapped[Decimal] = mapped_column(PRICE)
    source_qty: Mapped[Decimal] = mapped_column(PRICE)  # main position's size that `qty` stands for
    entry_price: Mapped[Decimal | None] = mapped_column(PRICE)
    stop_loss: Mapped[Decimal | None] = mapped_column(PRICE)
    take_profit: Mapped[Decimal | None] = mapped_column(PRICE)
    close_try: Mapped[int] = mapped_column(Integer, default=0)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    exit_price: Mapped[Decimal | None] = mapped_column(PRICE)
    realized_pnl: Mapped[Decimal | None] = mapped_column(PRICE)
    __table_args__ = (UniqueConstraint("user_id", "bybit_uid", "source_id", name="uq_site_trades_source"),
                      Index("ix_site_trades_user", "user_id", "opened_at"))
