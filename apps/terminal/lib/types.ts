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
}

export interface Order {
  id: string; client_order_id: string; venue: Venue; symbol: string; side: Side; type: string; qty: string;
  requested_qty: string; price: string | null; status: string; filled_qty: string; avg_price: string | null;
  stop_loss: string | null; take_profit: string | null; source: string; reason: string | null; created_at: string;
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
