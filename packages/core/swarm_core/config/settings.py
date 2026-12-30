"""Configuration from environment variables (see .env.example)."""

from __future__ import annotations

from decimal import Decimal
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = "postgresql+asyncpg://swarm:swarm@localhost:5432/swarm"
    redis_url: str = "redis://localhost:6379/0"

    # market data
    venues: list[str] = Field(default=["binance", "bybit"])
    symbols: list[str] = Field(
        default=["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "BNBUSDT",
                 "LTCUSDT", "ZECUSDT", "LINKUSDT", "TAOUSDT", "HYPEUSDT",
                 # 18.12.2026: +15 by 24h turnover on Bybit, listed on both venues
                 "ENAUSDT", "NEARUSDT", "WLDUSDT", "1000PEPEUSDT", "ADAUSDT", "SUIUSDT", "AAVEUSDT", "INJUSDT",
                 "UNIUSDT", "AVAXUSDT", "ONDOUSDT", "XLMUSDT", "FILUSDT", "HBARUSDT", "ARBUSDT"]
    )
    timeframes: list[str] = Field(default=["1m", "5m", "15m", "1h", "4h"])
    backfill_days: int = 7
    market_data_processes: int = 2  # per venue: the coins are dealt out over them
    book_snapshot_interval_s: float = 1.0

    # paper account
    paper_starting_balance: Decimal = Decimal("10000")
    paper_latency_ms: int = 150

    # risk (defaults agreed for Stage 2)
    risk_per_trade: Decimal = Decimal("0.01")
    daily_loss_limit: Decimal = Decimal("0.03")
    max_drawdown: Decimal = Decimal("0.10")
    max_open_positions: int = 8
    max_exposure: Decimal = Decimal("3")
    max_leverage: Decimal = Decimal("5")
    max_consecutive_losses: int = 4
    loss_cooldown_minutes: int = 120
    weekly_loss_limit: Decimal = Decimal("0.06")
    max_net_exposure: Decimal = Decimal("2")
    max_orders_per_minute: int = 10
    max_spread_bps: Decimal = Decimal("25")
    feed_stale_alert_s: int = 30  # risk event when a venue with open positions goes quiet
    feed_stale_kill_s: int = 300  # kill switch when it stays quiet this long (0 = never)

    # safety: real-money execution is impossible unless this is explicitly true
    live_trading_enabled: bool = False
    risk_token_secret: str = "change-me-in-.env"

    # paper: simulated fills on the paper ledger | bybit_demo: orders go to the Bybit demo account (virtual money)
    execution_mode: str = "paper"

    # Bybit DEMO trading account (virtual money, api-demo.bybit.com only): follows the paper account.
    bybit_demo_enabled: bool = False
    bybit_demo_api_key: str | None = None
    bybit_demo_api_secret: str | None = None
    bybit_demo_size_mult: Decimal = Decimal("1")  # demo size = paper size * demo_equity/paper_equity * this
    bybit_demo_leverage: int = 5
    bybit_demo_copy_existing: bool = False  # also copy paper positions opened before the follower was enabled
    bybit_demo_poll_s: float = 3.0

    # HyroTrader prop challenge (docs/prop-hyrotrader.md): a separate Bybit DEMO sub-account that repeats the
    # main account's trades under HyroTrader's drawdown limits. Off by default; with dry-run on it only shows
    # what it would do and sends no orders.
    hyro_enabled: bool = False
    hyro_dry_run: bool = True
    hyro_api_key: str | None = None
    hyro_api_secret: str | None = None
    hyro_program: str = "two_step"  # two_step | one_step | core | instant
    hyro_initial_balance: Decimal = Decimal("0")  # challenge size, USDT (e.g. 10000)
    hyro_daily_dd: Decimal | None = None  # override the program's daily drawdown (share, e.g. 0.05)
    hyro_max_dd: Decimal | None = None  # override the program's max drawdown
    hyro_daily_mode: str = "trailing"  # trailing (default HyroTrader) | swing (paid add-on)
    hyro_reset_hour_utc: int = 0
    hyro_safety: Decimal = Decimal("0.01")  # worst case (all stops hit) stays this far above the floor
    hyro_flatten: Decimal = Decimal("0.005")  # close everything this close to the floor
    hyro_risk_cap: Decimal = Decimal("0.01")  # max loss to stop of one trade, share of initial balance
    hyro_size_mult: Decimal = Decimal("1")  # prop qty = main qty × initial / main equity × this
    hyro_leverage: int = 5
    hyro_entry_window_s: int = 120  # copy only trades the main account opened less than this ago
    hyro_poll_s: float = 3.0

    # Hyperliquid (docs/hyperliquid.md): REAL money on a small deposit. Off by default; orders are sent only with
    # hl_live_orders. The key belongs to an API wallet, which can trade but is refused if it is the main wallet's.
    hl_enabled: bool = False
    hl_live_orders: bool = False
    hl_testnet: bool = False
    hl_address: str | None = None  # the main wallet's public address
    hl_agent_key: str | None = None
    hl_seal_file: str = "/hl/seal.key"  # opens the key saved in the profile; a volume only this service mounts
    hl_test_deposit: Decimal = Decimal("100")  # USDC assumed while no address is set
    hl_risk_pct: Decimal = Decimal("1")  # % of this account lost at the stop, fees included
    hl_max_positions: int = 3
    hl_max_notional: Decimal = Decimal("2")  # all positions together, x equity
    hl_leverage: int = 3  # isolated margin, at most this; lower when the stop is far (see safe_leverage)
    hl_daily_loss_pct: Decimal = Decimal("5")
    hl_max_loss_pct: Decimal = Decimal("20")
    hl_entry_window_s: int = 120
    hl_poll_s: float = 5.0

    # agents (Stage 3)
    agents_enabled: bool = True
    agent_venue: str = "bybit"  # venue the agents trade on (paper)
    agent_timeframe: str = "5m"  # decisions run on each closed candle of this timeframe
    agents_approval: str = "auto"  # auto: paper orders go straight to Risk | manual: Semi-Auto, user confirms
    # Entry Agent setups risk this share of risk_per_trade: at 1% their 2021-2026 backtest draws down ~30%,
    # above the 10% platform limit. Strategy Lab trades keep the full risk_per_trade.
    setup_risk_mult: Decimal = Decimal("0.25")
    # setups that lose in the 2021-2026 test even with the ML filter (PF 0.5-0.7): minimum risk, 0.1% at 1%
    setup_risk: dict[str, Decimal] = Field(default={"breakout": Decimal("0.1"), "range_reversion": Decimal("0.1"),
                                                    "vwap_reversion": Decimal("0.1")})
    # breakout on a stop so tight that fees and slippage eat over a quarter of the risk loses -0.62R a trade in
    # the 2024-26 test; with the cap it loses -0.18R (16% of the trades are left). Checked before entry.
    setup_max_cost_r: dict[str, Decimal] = Field(default={"breakout": Decimal("0.25")})
    # early take of new trades: this share of a new position is closed at early_take_r times its risk, the rest
    # runs to the strategy's own target or exit. 0 = off, 1 = the whole position (the target itself moves there)
    early_take_part: Decimal = Decimal(0)
    early_take_r: Decimal = Decimal(2)
    early_take_scope: str = "all"  # all | setups (only trend_pullback, breakout and session_breakout)
    consensus_threshold: float = 0.45
    proposal_ttl_s: int = 120
    news_poll_s: int = 120

    # Strategy Lab (backtested open-source strategies, see docs/strategy-lab.md). Paper only.
    lab_strategies: list[str] = Field(default=["js_donchian_stop", "js_turtle_trend", "js_dual_thrust"])
    lab_symbols: list[str] = Field(default=["BTCUSDT", "ETHUSDT", "SOLUSDT", "LTCUSDT", "ZECUSDT", "LINKUSDT",
                                            "TAOUSDT", "HYPEUSDT"])  # what the lab tested
    # Per-strategy override of lab_symbols: coins where the strategy was profitable out-of-sample in the lab.
    lab_strategy_symbols: dict[str, list[str]] = Field(default={
        "js_donchian_stop": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "ZECUSDT", "LINKUSDT", "TAOUSDT", "HYPEUSDT"],
        "js_dual_thrust": ["BTCUSDT", "ETHUSDT", "SOLUSDT", "LTCUSDT", "ZECUSDT", "LINKUSDT", "TAOUSDT", "HYPEUSDT"],
    })
    lab_mode: str = "standalone"  # standalone: vetoes apply, no vote threshold | consensus: normal swarm vote
    lab_history_days: int = 150  # 1h history for lab strategies; *_trend variants need >= 100 daily bars

    def lab_symbols_for(self, code: str) -> list[str]:
        return [s for s in self.lab_strategy_symbols.get(code, self.lab_symbols) if s in self.lab_symbols]

    # LLM (Claude). Without a key or with budget 0 the agents run on their deterministic cores.
    anthropic_api_key: str | None = None
    llm_model: str = "claude-opus-5-5"
    llm_effort: str = "low"
    llm_daily_budget_usd: Decimal = Decimal("2")

    # public site accounts (docs/accounts.md). Sign-up stays closed until it is opened AND e-mail can be sent.
    signup_open: bool = False
    login_config: str | None = None  # JSON file with the dashboard owner's login (infra/login)
    smtp_host: str | None = None
    smtp_port: int = 587  # 587 = STARTTLS, 465 = TLS from the start
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None  # defaults to smtp_user

    # users' own Bybit demo keys: sealed with this public key (accounts/keybox.py). Empty = connecting is off.
    site_keys_public: str | None = None
    site_trading: bool = False  # services/site_trader repeats the main account's trades on users' demo accounts
    site_keys_private_file: str | None = None  # site_trader only; never give it to `accounts`
    site_server_ip: str | None = None  # shown to users so they can bind their key to this server

    # gateway
    gateway_host: str = "0.0.0.0"
    gateway_port: int = 8000
    cors_origins: list[str] = Field(default=["http://localhost:3000"])


@lru_cache
def get_settings() -> Settings:
    return Settings()
