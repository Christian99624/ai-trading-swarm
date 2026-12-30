export type Venue = "binance" | "bybit";
export type Side = "buy" | "sell";

export interface Candle {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  buy_volume?: number | null;
}

export interface Level { price: string; qty: string }
export interface Book { venue: Venue; symbol: string; ts: string; bids: Level[]; asks: Level[] }

/** /market/pulse: futures figures of one coin; liquidations are USDT over the last hour. */
export interface MarketPulse {
  funding_rate: string | null; open_interest: string | null; oi_change_1h: number | null;
  liq_long_1h: number; liq_short_1h: number;
}
/** One trade of the public tape; `side` is the taker's, `big` is set by the gateway. */
export interface TapeTrade {
  venue: Venue; symbol: string; ts: string; price: string; qty: string; side: Side; trade_id: string; big?: boolean;
}

export interface PortfolioPosition {
  qty: string; avg_entry: string; mark: string | null; unrealized_pnl: string; realized_pnl: string;
}

export interface Portfolio {
  account_id: string; mode: string; ts: string; starting_balance: string; balance: string; equity: string;
  unrealized_pnl: string; realized_pnl: string; fees: string; gross_exposure: string; open_positions: number;
  positions: Record<string, PortfolioPosition>; day_start_equity: string; equity_peak: string;
  consecutive_losses: number;
}

export interface Position {
  id: string; venue: Venue; symbol: string; side: Side; qty: string; avg_entry: string;
  stop_loss: string | null; take_profit: string | null; realized_pnl: string; fees: string;
  opened_at: string; closed_at: string | null; exit_price: string | null; close_reason: string | null;
  source: string; mark?: string | null; unrealized_pnl?: string | null; net_pnl?: string;
  /** Set by the person: the stop moves to `stop` (breakeven after fees) once the mark reaches `trigger`. */
  auto_breakeven?: { trigger: string; stop: string } | null;
  decision_id?: string | null;
  /** Closed trades only: strategy and R of the agent decision behind the position. */
  strategy?: string | null; r_multiple?: string | null;
  /** prop position whose stop / take or size was changed by hand */
  manual?: boolean;
}

export interface Order {
  id: string; client_order_id: string; venue: Venue; symbol: string; side: Side; type: string; qty: string;
  requested_qty: string; price: string | null; status: string; filled_qty: string; avg_price: string | null;
  stop_loss: string | null; take_profit: string | null; source: string; reason: string | null; created_at: string;
  /** Strategy of the agent decision behind the order, e.g. "lab:sa_msb_ob_cf". */
  strategy?: string | null;
  /** A lab limit order rests until its strategy bar ends; null for manual orders. */
  valid_until?: string | null;
}

export interface OrderEvent {
  client_order_id: string; status: string; reason?: string | null; symbol?: string; venue?: string;
  side?: string; source?: string; filled_qty?: string; avg_price?: string | null;
  rules?: { rule: string; passed: boolean; detail: string }[];
}

export interface KillSwitch { on: boolean; reason: string; ts: string | null; actor: string | null }
export interface VenueStatus { venue: Venue; connected: boolean; heartbeat_age_s: number | null }
export interface Instrument {
  venue: Venue; symbol: string; tick_size: string; lot_size: string; min_qty: string;
  fee_maker: string; fee_taker: string;
}

export const TIMEFRAMES = ["1m", "5m", "15m", "1h", "4h"] as const;
export type Timeframe = (typeof TIMEFRAMES)[number];

// ---- agents (Stage 3) ----
export type Stance = "long" | "short" | "neutral" | "block" | "info";

export interface AgentInfo {
  code: string; name: string; role: string; enabled: boolean; llm_enabled: boolean; model: string | null;
  llm_spend_today: string;
  last: { ts: string; stance: Stance; confidence: number; rationale: string; latency_ms: number; error: string | null } | null;
}

export interface AgentSettings {
  enabled: boolean; approval: "auto" | "manual"; venue: Venue; timeframe: string; symbols: string[];
  consensus_threshold: number; proposal_ttl_s: number;
  llm: { configured: boolean; model: string; daily_budget_usd: string; spent_today_usd: string };
}

export interface StepChip { agent: string; stance: Stance; confidence: number }

export interface DecisionSummary {
  id: string; ts: string; venue: Venue; symbol: string; timeframe: string; status: string; side: string | null;
  confidence: number | null; summary: string; strategy: string | null; client_order_id: string | null;
  closed_at: string | null; realized_pnl: string | null; r_multiple: string | null; steps: StepChip[];
}

export interface Proposal {
  id: string; decision_id: string; venue: Venue; symbol: string; side: Side; entry: string; stop_loss: string;
  take_profit: string; qty: string; rr: string; strategy: string; status: string; expires_at: string;
  client_order_id: string;
}

export interface DecisionStep {
  agent: string; order: number; stance: Stance; confidence: number; rationale: string;
  output: { data?: Record<string, any>; levels?: { entry: string; stop_loss: string; take_profit: string } | null;
    strategy?: string | null; vote?: number | null };
  latency_ms: number; llm_model: string | null; llm_input_tokens: number; llm_output_tokens: number;
  llm_cost_usd: string | null; error: string | null;
}

export interface DecisionDetail extends Omit<DecisionSummary, "steps"> {
  trigger: Record<string, unknown>;
  steps: DecisionStep[];
  messages: { ts: string; from: string; to: string; kind: string; content: Record<string, unknown> }[];
  proposal: Proposal | null;
  order: { status: string; avg_price: string | null; filled_qty: string | null; reason: string | null } | null;
}

/** Share of the account's risk per trade a strategy may use, and why (lab/quality.py). */
export interface RiskShare {
  share: number; base: number; status: "full" | "trial" | "failed" | "weak" | "owner" | "setup"; reason: string;
  n: number; need: number; avg_r: number | null; pass_r: number; test_r: number | null; account_pct: number;
}
export interface StrategyInfo {
  risk: RiskShare;
  source: "lab" | "agents"; symbols: string[] | null; timeframe: string | null; added_by: string | null;
  verdict: "PASS" | "WATCH" | "REJECT" | null;
  code: string; name: string; enabled: boolean; disabled_reason: string | null; trades: number;
  winrate: number | null; avg_r: number | null; net_pnl: string | null;
}

export interface NewsFeed {
  ts: string | null; failed: string[]; items: { ts: string; source: string; title: string; url: string }[];
}

export interface AgentMarker {
  ts: string; kind: "entry" | "exit"; side: string | null; price: string | null; strategy?: string | null;
  r_multiple?: string | null; reason?: string | null; decision_id: string;
}

export interface RiskOverview {
  kill_switch: KillSwitch;
  gauges: { name: string; value: string; limit: string; utilisation: number; kills: boolean }[];
  feeds: { venue: string; age_s: number | null }[];
  feed_stale_alert_s: number; feed_stale_kill_s: number; cooldown_minutes_left: number | null;
}

// ---- analytics (Stage 5) ------------------------------------------------------------

export interface TradeStats {
  trades: number; wins: number; losses: number; win_rate: number | null; net_pnl: number;
  gross_profit: number; gross_loss: number; fees: number; profit_factor: number | null;
  avg_win: number; avg_loss: number; payoff: number | null; expectancy: number | null;
  avg_r: number | null; total_r: number | null; best: number | null; worst: number | null;
  avg_duration_s: number | null; max_loss_streak: number;
}
export interface EquityStats {
  start: number | null; end: number | null; return_pct: number | null; max_drawdown_pct: number;
  current_drawdown_pct: number; sharpe: number | null; sortino: number | null; days: number;
}
export interface AnalyticsSummary {
  days: number; source: string; summary: TradeStats; equity: EquityStats;
  decisions: Record<string, number>; vetoes: Record<string, number>;
}
export interface EquityPoint { ts: number; equity: number; drawdown_pct: number }
export interface GroupStat extends TradeStats { key: string }
export interface HourStat extends TradeStats { hour: number }
export interface AgentStat {
  agent: string; runs: number; vetoes: number; errors: number; avg_latency_ms: number; llm_cost_usd: number;
  votes_with: number; win_rate_with: number | null; pnl_with: number; avg_r_with: number | null;
  votes_against: number; right_against: number;
}

export interface WeekRow {
  key: string | number; trades: number; wins: number; net: number; avg_r: number | null;
  prev_net?: number | null; red_weeks?: number; // strategies only
}
export interface WeekTrade {
  symbol: string; venue: Venue; side: "long" | "short"; strategy: string; net: number; r: number | null;
  opened_at: string; closed_at: string; reason: string | null;
}
type WeekEnds = { best: WeekRow | null; worst: WeekRow | null };
export interface WeeklyReport {
  tz: string; week: string; last_day: string; label: string; in_progress: boolean; first_week: string | null;
  net: number; trades: number; wins: number; win_rate: number | null; profit_factor: number | null;
  avg_r: number | null; fees: number; prev: { net: number; trades: number } | null;
  equity_start: number | null; equity_end: number | null; equity_change: number | null; equity_change_pct: number | null;
  strategies: WeekRow[]; coins: WeekRow[]; hours: WeekRow[]; days: { date: string; net: number; trades: number }[];
  top: { strategy: WeekEnds; coin: WeekEnds; hour: WeekEnds };
  best_trade: WeekTrade | null; worst_trade: WeekTrade | null; notes: string[];
}

export interface LabStats {
  trades: number; win_rate: number | null; profit_factor: number | null; net_pnl: number; return_pct: number;
  cagr?: number | null; max_drawdown: number; sharpe: number | null; avg_rr: number | null; avg_r?: number | null;
  fees?: number; gross_pnl?: number; cost_share?: number | null; trades_per_month?: number; avg_bars?: number | null;
  long_share?: number | null; exit_reasons?: Record<string, number>;
}
export interface LabTrade {
  symbol: string; side: number; entry_time: string; exit_time: string; entry: number; exit: number;
  stop: number | null; target: number | null; reason: string; bars: number;
}
export interface LabStrategy {
  code: string; name: string; source: string; license: string; timeframe: string; market: string; sides: string;
  sizing: string; summary: string; original: Record<string, string>; deviations: string[];
  variant_of: string | null; improvement: string; verdict: "PASS" | "WATCH" | "REJECT"; verdict_reasons: string[]; native_timeframe?: string;
  in_sample: LabStats; out_of_sample: LabStats; in_sample_before_costs: LabStats; out_of_sample_before_costs: LabStats;
  per_symbol: Record<string, { in_sample: LabStats; out_of_sample: LabStats }>;
  by_year: Record<string, LabStats>; equity: [string, number][]; recent_trades: LabTrade[];
  verdict_basic?: "PASS" | "WATCH" | "REJECT"; verdict_reasons_basic?: string[]; validation?: LabValidation;
}
/** Overfitting checks (stage 1): walk-forward, Deflated Sharpe, PBO within the strategy's family of variants. */
export interface LabValidation {
  walk_forward?: { n_windows: number; n_traded: number; positive_share: number | null; median_return: number | null;
    worst_return: number | null; windows: { test_start: string; test_end: string; return_pct: number }[] };
  deflated?: { dsr: number | null; psr: number | null; sharpe_annual: number | null; bar_sharpe_annual: number;
    n_trials: number };
  pbo?: { pbo: number; family: string[]; n_candidates: number; degradation_slope: number | null };
  cost_stress_net_pnl?: number;
}
export interface LabPortfolio {
  name: string; rule: string; members: string[]; risk_per_trade?: number;
  in_sample: LabStats | null; out_of_sample: LabStats | null; equity: [string, number][];
}
export interface LabResults {
  generated_at: string; symbols: string[]; venue: string; start: string; oos_start: string; end: string;
  equity0: number; risk_per_trade: number; costs: Record<string, number>; acceptance: Record<string, number>;
  strategies: LabStrategy[]; portfolios: LabPortfolio[]; timeframe?: string | null;
  validation?: { n_trials: number; lab_pbo: { pbo: number; n_candidates: number } | null;
    thresholds: { max_pbo: number; min_dsr: number; min_wf_positive: number; cost_stress: number } };
  live: {
    strategies: string[]; symbols: string[]; mode: string; per_strategy?: Record<string, string[]>; auto_add: boolean;
    entries: Record<string, LabLive>; blocked: Record<string, string>; suggested: Record<string, string[]>;
  };
}
/** Status of the lab service: one full run covers the main report and every "Тест <tf>". */
export interface LabRun {
  state: "never" | "running" | "ok" | "error"; available: boolean; requested: boolean; progress?: number;
  step?: string | null; error?: string | null; trigger?: "user" | "schedule"; started_at?: string; finished_at?: string;
  duration_s?: number; last_ok_at?: string; next_run_at?: string; added?: string[];
}
/** A lab strategy that trades: the set the agents read before every decision. */
export interface LabLive {
  code: string; enabled: boolean; symbols: string[]; timeframe: string; added_by: string; added_at: string | null;
}
export interface LabPaperTrade {
  strategy: string; symbol: string; side: string; opened_at: string; closed_at: string | null;
  net_pnl: number; fees: number; close_reason: string | null;
}

export interface LabCell { pf: number | null; sharpe: number | null; trades: number; return_pct: number;
  max_drawdown: number; verdict: "PASS" | "WATCH" | "REJECT" }
export interface LabMatrix { timeframes: string[];
  rows: { code: string; name: string; native: string | null; cells: Record<string, LabCell> }[] }
export interface LabTimeframe { tf: string; ready: boolean; generated_at: string | null }

export interface BybitDemoPosition {
  symbol: string; side: "Buy" | "Sell"; size: string; avg_price?: string; mark?: string;
  unrealized_pnl?: string; stop_loss?: string | null; take_profit?: string | null; managed: boolean;
  /** prop and Hyperliquid: changed by hand (keeps its own stop / take, no longer follows the main account) */
  manual?: boolean; auto_breakeven?: { trigger: string; stop: string } | null;
  /** Hyperliquid: the take is too small for an order on the exchange, the swarm closes the trade there itself */
  take_held?: boolean;
}
export interface BybitDemoAction { ts: string; kind: string; symbol: string; side: string; qty: string; ok: boolean; detail: string }
export interface BybitDemoStatus {
  enabled: boolean; ok: boolean; error?: string | null; updated?: string; equity?: string; available?: string;
  unrealized_pnl?: string; ratio?: string; kill_switch?: boolean; since?: string;
  positions?: BybitDemoPosition[]; actions?: BybitDemoAction[];
}

/** /prop/simulator: would the swarm pass the challenge on history (services/lab/prop_job.py). */
export interface PropVariant {
  size: number; starts: number; horizon: number; passed: number; failed: number; unfinished: number;
  reasons: { daily: number; max: number; stopped: number; inactive: number }; failed_phase1: number;
  days: { p25: number | null; median: number | null; p75: number | null }; phase1_median: number | null;
  by_day: { days: number; passed: number; failed: number }[];
  /** share of starts passed in each order of simultaneous signals, lowest first; absent in reports before 23.12.2026 */
  spread?: number[];
}
export interface PropMonth { month: string; passed: number; failed: number; slow: number; open: number }
export interface PropReport {
  generated_at: string; start: string; end: string; source: string; trades: number; lots: boolean; size_mult: number;
  /** replays the counts below are summed over; absent = 1 */
  orders?: number;
  rules: { initial: number; daily_pct: number; max_pct: number; daily_mode: string; targets: number[]; min_days: number;
    day_cap: number; risk_cap: number; target_guard: boolean; own_risk: number | null };
  variants: PropVariant[]; months: PropMonth[];
  strategies: { code: string; timeframe: string; risk: number; coins: number; trades: number }[];
  excluded: { code: string; reason: string }[];
}
export interface PropSimulator {
  run: { state: "never" | "running" | "ok" | "error"; available: boolean; requested: boolean; progress?: number;
    step?: string; error?: string; finished_at?: string };
  report: PropReport | null;
}

/** /prop/hyro: HyroTrader prop sub-account (services/prop_hyro). */
export interface HyroStatus extends BybitDemoStatus {
  dry_run?: boolean; paused?: boolean; program?: string; guard?: "ok" | "block" | "flatten"; guard_reason?: string;
  halt?: { until: string | null; reason: string; at?: string } | null;
  rules?: { initial: string; daily_pct: string; max_pct: string; daily_mode: string; reset_hour_utc: number;
    safety: string; flatten: string; risk_cap: string; max_notional: string };
  day?: { start: string; peak: string; reset_at: string };
  floors?: { daily: string; max: string; nearest: string };
  open_risk?: string; room?: string; gross_notional?: string;
  challenge?: HyroConfig | null; progress?: HyroProgress | null;
}

/** The real-money Hyperliquid account (/hyperliquid, services/hyperliquid). */
export interface HlStatus {
  enabled: boolean; ok: boolean; error?: string | null; live?: boolean; testnet?: boolean; address?: string | null;
  risk_pct?: string; equity?: string; unrealized_pnl?: string; paused?: boolean; kill_switch?: boolean;
  halt?: { reason: string; at: string } | null; day?: { start: string; floor: string; hit: boolean };
  base?: string; floor?: string; daily_loss_pct?: string; max_loss_pct?: string; agent?: string | null; agent_until?: number | null;
  missing?: string[];
  max_positions?: number; max_notional?: string;
  positions?: (BybitDemoPosition & { value?: string | null })[];
  actions?: BybitDemoAction[];
}

/** Limits of the Hyperliquid account set by the owner (/hyperliquid/limits); % of the account, size in balances. */
export type HlLimits = Record<"risk_pct" | "daily_loss_pct" | "max_loss_pct" | "max_positions" | "max_notional", string>;

/** A trade on the prop or on Hyperliquid and the main decision it follows. */
export interface FollowerTrade {
  symbol: string; side: "buy" | "sell"; qty: string; entry: string | null; opened_at: string;
  decision_id: string | null; strategy: string | null;
  closed_at?: string; pnl?: string | null; exit_price?: string | null;
}

/** /accounts/copies: a main trade and what became of it on the prop and Hyperliquid (null: account not connected). */
export interface TradeCopy {
  state: "open" | "closed" | "wait" | "skipped" | "unknown"; reason?: string; qty?: string; manual?: boolean;
  pnl?: string | null; closed_at?: string | null;
}
export interface CopiedTrade {
  id: string; symbol: string; venue: Venue; side: Side; strategy: string; opened_at: string; closed_at: string | null;
  net_pnl: string | null; hyro: TradeCopy | null; hl: TradeCopy | null;
}

/** Challenge settings from «Настройки профиля» (/prop/hyro/config); shares of the initial balance. */
export interface HyroConfig {
  program: string; phase: "1" | "2" | "funded"; initial: string; target_pct: string; daily_pct: string; max_pct: string;
  daily_mode: "trailing" | "swing"; min_days: number; target_guard: boolean;
  risk_pct: string | null; saved?: boolean; // % of prop equity lost at the stop; null: the main account's share
}
export interface HyroProgress {
  phase: string; target_pct: string; target_amount: string; profit: string; profit_pct: string; counted_profit: string;
  done: string | null; days_traded: number; min_days: number; best_day: string; consistency_cap: string | null;
  consistency_hit: boolean; passed: boolean; risk_mult: string; risk_reason: string;
}

/** /analytics/live-vs-lab: a live strategy next to the out-of-sample lab run it trades from. */
export interface LabSide {
  code: string; timeframe: string | null; verdict: string | null; trades: number | null; win_rate: number | null;
  profit_factor: number | null; avg_r: number | null; net_pnl: number | null; max_drawdown: number | null;
  trades_per_month: number | null; cost_share: number | null; sharpe: number | null;
}
export interface LiveVsLabRow {
  strategy: string; name: string; kind: "lab" | "agents"; live: TradeStats; lab: LabSide | null;
  gap: { profit_factor: number | null; win_rate: number | null; avg_r: number | null };
  check: { n: number; t: number | null; reason: string; below_test: boolean };
  enabled: boolean | null; note: string | null;
}
export interface LiveVsLab { days: number; min_trades: number; t_limit: number; strategies: LiveVsLabRow[] }

/** /analytics/daily: the account per calendar day. */
export interface DayStrategy { pnl: number; trades: number; wins: number; r: number | null }
export interface DayRow {
  date: string; equity: number | null; change: number | null; change_pct: number | null;
  drawdown_pct: number | null; max_drawdown_pct: number | null; realized: number; trades: number;
  by_strategy: Record<string, DayStrategy>; cumulative: Record<string, number>;
}
export interface DailyReport {
  tz: string; days: DayRow[]; strategies: { strategy: string; net_pnl: number; trades: number }[];
  max_drawdown_pct: number; worst_day: DayRow | null; best_day: DayRow | null;
}

/** /trades/{id}/replay: one trade on its candles, with what happened and why. */
export interface ReplayEvent {
  ts: string; kind: "signal" | "entry" | "add" | "reduce" | "stop" | "target" | "exit"; title: string; text: string;
  price: string | null;
}
export interface ReplayReason { agent: string; confidence: number; rationale: string }
export interface Excursion { price: number; usdt: number; r: number | null }
export interface TradeReplay {
  trade: {
    id: string; venue: Venue; symbol: string; side: Side; qty: string; avg_entry: string; exit_price: string | null;
    opened_at: string; closed_at: string | null; strategy: string | null; decision_id: string | null;
    net_pnl: string | null; fees: string; r: string | null; first_stop: string | null; first_target: string | null;
    stop_loss: string | null; take_profit: string | null;
  };
  tf: string; tfs: string[]; bar_s: number;
  /** false: the database lacks some candles of the trade itself. */
  covered: boolean;
  candles: Candle[]; events: ReplayEvent[];
  entry: { summary: string | null; for: ReplayReason[]; against: ReplayReason[] };
  exit: { name: string; text: string } | null;
  excursion: { best: Excursion; worst: Excursion } | null;
}
export interface TradeNote { note: string; tags: string[]; updated_at: string | null }

export type HandsVerdict = "helped" | "hurt" | "same";
export interface HandsOffRow {
  id: string; venue: Venue; symbol: string; side: "buy" | "sell"; strategy: string; entry: number;
  opened_at: string; closed_at: string | null; touched_at: string; moved_levels: boolean; risk: number;
  cuts: { ts: string; price: number; share: number }[];
  actual: { net: number; r: number };
  alt: {
    status: "done" | "running" | "no_data"; reason: "stop" | "target" | "rule" | null; text: string; own: boolean;
    price: number | null; at: string | null; net: number | null; r: number | null; stop: number; target: number | null;
  };
  diff: number | null; diff_r: number | null; verdict: HandsVerdict | null;
  reopened: { opened_at: string; net: number } | null;
  path: [number, number][];
}
export interface HandsOffSide {
  trades: number; helped: number; hurt: number; same: number;
  actual: number; alt: number; diff: number; actual_r: number; alt_r: number; diff_r: number;
}
export interface HandsOff {
  days: number; rows: HandsOffRow[]; done: HandsOffSide; running: HandsOffSide; few: boolean; enough: number;
  together: { trades: number; side: "buy" | "sell"; from: string; to: string } | null; reopened_net: number;
}

/** /lab/search: the night search (swarm_core.lab.search). */
export interface SearchRow {
  id: string; code: string; name: string; family: string; timeframe: string; level: "passed" | "candidate" | "failed";
  reasons: string[]; found_at: string; summary: string;
  train: { trades: number; profit_factor: number | null; net_pnl: number; sharpe: number | null; max_drawdown: number };
  exam: { trades: number; win_rate: number | null; profit_factor: number | null; avg_r: number | null; return_pct: number;
    max_drawdown: number; sharpe: number | null };
  neighbours: number; breadth: { coins_positive: number; top_coin: number }; dsr: number | null; bar_sharpe: number;
  wf_positive: number | null; fresh: { since: string; trades: number; net_r: number; wins: number } | null;
  twin: { code: string; name: string; corr: number } | null; ever_found: boolean; equity: [string, number][];
  per_symbol: Record<string, number>;
}
export interface SearchCell {
  family: string; title: string; timeframe: string; variants: number; tried: boolean; profitable: number | null;
  qualified: number | null; exams: number; found: number;
}
export interface SearchReport {
  generated_at: string; symbols: string[]; train_from: string; exam_from: string; end: string; total: number; tried: number;
  qualified: number; exams: number; lab_trials: number; min_dsr: number; finished: boolean;
  nights: { day: string; tried: number; exams: number; found: number }[]; cells: SearchCell[]; rows: SearchRow[];
}
export interface LabSearch {
  run: { state: "never" | "running" | "ok" | "error"; available: boolean; requested: boolean; progress?: number | null;
    step?: string | null; error?: string | null; finished_at?: string | null };
  report: SearchReport | null; live: string[];
}

/** /lab/market-history: funding and liquidations collected for future strategies. */
export interface MarketHistoryCoin {
  symbol: string;
  funding: { from: string; n: number; last: number; last_at: string; interval_h: number; year: number | null } | null;
  liquidations: { from: string; days: number; missing: number; long_24h: number; short_24h: number; long_7d: number;
    short_7d: number; events_7d: number; max_7d: number } | null;
}
export interface MarketHistory {
  run: { state: "never" | "running" | "ok" | "error"; error?: string | null; finished_at?: string | null };
  report: { generated_at: string; coins: MarketHistoryCoin[]; errors: Record<string, string>; liq_days: number;
    liq_goal_days: number; hours: [string, number, number, boolean][] } | null;
}

/** «Издержки» (GET /analytics/costs). */
export interface CostTotals {
  trades: number; gross: number; fees: number; net: number; turnover: number; slippage_est: number;
  fee_pct: number | null; fee_r: number | null;
}
export interface CostAccount extends CostTotals { strategies: (CostTotals & { strategy: string; heavy: boolean })[]; no_result?: number }
export interface TradingCosts { days: number; slippage_pct: number; accounts: Record<"demo" | "prop" | "hyperliquid", CostAccount> }
