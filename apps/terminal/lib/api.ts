import type {
  AgentInfo, AgentMarker, AgentSettings, Book, Candle, DecisionDetail, DecisionSummary, Instrument, KillSwitch, LabLive, LabMatrix, LabRun, LabPaperTrade, LabResults, LabTimeframe,
  AgentStat, AnalyticsSummary, TradingCosts, DailyReport, LiveVsLab, BybitDemoStatus, CopiedTrade, HlLimits, HlStatus, HyroConfig, HyroStatus, FollowerTrade, EquityPoint, GroupStat, HourStat, NewsFeed, Order, RiskOverview, OrderEvent, Portfolio, Position, Proposal, Side, StrategyInfo, Venue, VenueStatus, WeeklyReport, HandsOff, TradeNote, TradeReplay, PropSimulator,
} from "./types";
import type { MarketPulse } from "./types";
import type { LabSearch, MarketHistory } from "./types";

const DIRECT_API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** SSH tunnel (localhost:3000) talks to the gateway directly; any other host goes through the same-origin proxy. */
function apiBase(): string {
  if (typeof window === "undefined") return DIRECT_API;
  const { hostname, port, origin } = window.location;
  const tunnel = (hostname === "localhost" || hostname === "127.0.0.1") && port === "3000";
  return tunnel ? DIRECT_API : origin;
}

export const API_URL = apiBase();
export const WS_URL = API_URL.replace(/^http/, "ws") + "/ws";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${API_URL}/api/v1${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  if (!r.ok) {
    let detail = r.statusText;
    try { detail = (await r.json()).detail ?? detail; } catch { /* not json */ }
    throw new Error(`${r.status}: ${typeof detail === "string" ? detail : JSON.stringify(detail)}`);
  }
  return r.json() as Promise<T>;
}

export interface OrderInput {
  venue: Venue; symbol: string; side: Side; type: "market" | "limit"; qty: string;
  price?: string; stop_loss?: string; take_profit?: string; reduce_only?: boolean;
  /** Limit orders: minutes until an unfilled order is cancelled. */
  valid_minutes?: number;
}

/** Position ids `hyro:<symbol>` and `hl:<symbol>` belong to the prop and to Hyperliquid: their own services act on them. */
const followerPath = (id: string) => {
  const [acc, sym] = id.split(":");
  const base = sym && ({ hyro: "/prop/hyro", hl: "/hyperliquid" } as Record<string, string>)[acc];
  return base ? `${base}/positions/${encodeURIComponent(sym)}` : null;
};
const posPath = (id: string) => followerPath(id) ?? `/positions/${id}`;

export const api = {
  candles: (venue: Venue, symbol: string, tf: string, limit = 500) =>
    req<Candle[]>(`/market/candles?venue=${venue}&symbol=${symbol}&tf=${tf}&limit=${limit}`),
  book: (venue: Venue, symbol: string) => req<Book>(`/market/orderbook/${venue}/${symbol}`),
  pulse: (venue: Venue, symbol: string) => req<MarketPulse>(`/market/pulse?venue=${venue}&symbol=${symbol}`),
  instruments: () => req<Instrument[]>("/market/instruments"),
  venues: () => req<VenueStatus[]>("/venues"),
  bybitDemo: () => req<BybitDemoStatus>("/bybit-demo"),
  hyro: () => req<HyroStatus>("/prop/hyro"),
  hyroConfig: () => req<HyroConfig>("/prop/hyro/config"),
  hyroConfigSave: (c: Partial<HyroConfig>) => req<HyroConfig>("/prop/hyro/config", { method: "POST", body: JSON.stringify(c) }),
  hyroTrades: (limit = 200) => req<{ open: FollowerTrade[]; closed: FollowerTrade[] }>(`/prop/hyro/trades?limit=${limit}`),
  /** Market order on the prop account only; the prop service sizes it down to its drawdown limits if needed. */
  hyroOrder: (o: { symbol: string; side: string; qty: string; stop_loss: string; take_profit?: string }) =>
    req<{ ok: boolean; status: string; filled_qty: string; avg_price: string; reduced: string | null }>(
      "/prop/hyro/orders", { method: "POST", body: JSON.stringify(o) }),
  copies: (hours = 24) => req<{ trades: CopiedTrade[] }>(`/accounts/copies?hours=${hours}`),
  hyperliquid: () => req<HlStatus>("/hyperliquid"),
  hyperliquidTrades: (limit = 200) => req<{ open: FollowerTrade[]; closed: FollowerTrade[] }>(`/hyperliquid/trades?limit=${limit}`),
  hyperliquidConnect: (address: string, key: string) =>
    req<{ address: string; agent: string }>("/hyperliquid/account", { method: "PUT", body: JSON.stringify({ address, key }) }),
  hyperliquidDisconnect: () => req<{ ok: boolean }>("/hyperliquid/account", { method: "DELETE" }),
  hyperliquidLive: (live: boolean) => req<{ live: boolean }>("/hyperliquid/live", { method: "POST", body: JSON.stringify({ live }) }),
  hyperliquidLimits: (l: HlLimits) => req<HlLimits>("/hyperliquid/limits", { method: "PUT", body: JSON.stringify(l) }),
  hyperliquidPause: (paused: boolean) => req<HlStatus>("/hyperliquid/pause", { method: "POST", body: JSON.stringify({ paused }) }),
  hyroPause: (paused: boolean) => req<HyroStatus>("/prop/hyro/pause", { method: "POST", body: JSON.stringify({ paused }) }),
  propSimulator: () => req<PropSimulator>("/prop/simulator"),
  propSimulatorRun: () => req<unknown>("/prop/simulator/run", { method: "POST" }),
  portfolio: () => req<Portfolio>("/portfolio/summary"),
  equity: (hours = 168) => req<{ time: number; equity: number; balance: number }[]>(`/portfolio/equity?hours=${hours}`),
  positions: () => req<Position[]>("/positions"),
  trades: (limit?: number) => req<Position[]>(`/trades${limit ? `?limit=${limit}` : ""}`),
  tradeReplay: (id: string, tf?: string) => req<TradeReplay>(`/trades/${id}/replay${tf ? `?tf=${tf}` : ""}`),
  tradeNotes: () => req<{ notes: Record<string, TradeNote>; presets: string[] }>("/trades/notes"),
  saveTradeNote: (id: string, body: { note: string; tags: string[] }) =>
    req<TradeNote>(`/trades/${id}/note`, { method: "PUT", body: JSON.stringify(body) }),
  orders: (status?: string) => req<Order[]>(`/orders${status ? `?status=${status}` : ""}`),
  placeOrder: (o: OrderInput) => req<OrderEvent>("/orders", { method: "POST", body: JSON.stringify(o) }),
  cancelOrder: (coid: string) => req<unknown>(`/orders/${coid}`, { method: "DELETE" }),
  /** fraction < 1 closes that share of the position by market (lot-rounded on the server). */
  closePosition: (venue: Venue, symbol: string, fraction = 1) =>
    req<OrderEvent>(`/positions/${venue}/${symbol}/close${fraction < 1 ? `?fraction=${fraction}` : ""}`, { method: "POST" }),
  closeAny: (p: { id: string; venue: Venue; symbol: string }, fraction = 1): Promise<{ status: string; reason?: string | null }> =>
    followerPath(p.id)
      ? req<{ status: string }>(`${followerPath(p.id)}/close${fraction < 1 ? `?fraction=${fraction}` : ""}`, { method: "POST" })
      : req<OrderEvent>(`/positions/${p.venue}/${p.symbol}/close${fraction < 1 ? `?fraction=${fraction}` : ""}`, { method: "POST" }),
  setAutoBreakeven: (id: string, trigger: string) =>
    req<{ trigger: string; stop: string }>(`${posPath(id)}/auto-breakeven`, { method: "PUT", body: JSON.stringify({ trigger }) }),
  clearAutoBreakeven: (id: string) => req<{ ok: boolean }>(`${posPath(id)}/auto-breakeven`, { method: "DELETE" }),
  protect: (id: string, body: { stop_loss?: string; take_profit?: string }) =>
    followerPath(id)
      ? req<unknown>(`${followerPath(id)}/protect`, { method: "POST", body: JSON.stringify(body) })
      : req<Position>(`/positions/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  riskStatus: () => req<{ kill_switch: KillSwitch; events: { ts: string; kind: string; details: unknown }[] }>(
    "/risk/status"),
  riskOverview: () => req<RiskOverview>("/risk/overview"),

  analyticsSummary: (days: number, source: string) =>
    req<AnalyticsSummary>(`/analytics/summary?days=${days}&source=${source}`),
  analyticsEquity: (days: number) =>
    req<{ bucket_minutes: number; points: EquityPoint[] }>(`/analytics/equity?days=${days}`),
  analyticsGroup: (kind: "by-strategy" | "by-instrument" | "by-exit" | "by-side", days: number, source: string) =>
    req<GroupStat[]>(`/analytics/${kind}?days=${days}&source=${source}`),
  analyticsHours: (days: number, source: string) => req<HourStat[]>(`/analytics/by-hour?days=${days}&source=${source}`),
  labResults: (tf?: string) => req<LabResults>(`/lab/results${tf ? `?tf=${tf}` : ""}`),
  labMatrix: () => req<LabMatrix>("/lab/matrix"),
  labTimeframes: () => req<LabTimeframe[]>("/lab/timeframes"),
  labLive: () => req<{ auto_add: boolean; strategies: LabLive[] }>("/lab/live"),
  labAdd: (code: string, timeframe: string | undefined, symbols: string[]) =>
    req<LabLive>("/lab/live", { method: "POST", body: JSON.stringify({ code, timeframe: timeframe ?? null, symbols }) }),
  labSymbols: (code: string, symbols: string[]) =>
    req<unknown>(`/lab/live/${code}`, { method: "PATCH", body: JSON.stringify({ symbols }) }),
  labRisk: (code: string, full: boolean) =>
    req<unknown>(`/lab/live/${code}/risk`, { method: "PUT", body: JSON.stringify({ full }) }),
  labRemove: (code: string) => req<unknown>(`/lab/live/${code}`, { method: "DELETE" }),
  labAutoAdd: (auto_add: boolean) =>
    req<{ auto_add: boolean }>("/lab/settings", { method: "PUT", body: JSON.stringify({ auto_add }) }),
  labRun: () => req<LabRun>("/lab/run"),
  labStart: () => req<unknown>("/lab/run", { method: "POST" }),
  labSearch: () => req<LabSearch>("/lab/search"),
  labSearchRun: () => req<unknown>("/lab/search/run", { method: "POST" }),
  marketHistory: () => req<MarketHistory>("/lab/market-history"),
  labPaper: () => req<LabPaperTrade[]>("/lab/paper"),
  analyticsAgents: (days: number) => req<AgentStat[]>(`/analytics/by-agent?days=${days}`),
  liveVsLab: (days: number) => req<LiveVsLab>(`/analytics/live-vs-lab?days=${days}`),
  analyticsDaily: (days: number, tz: string) =>
    req<DailyReport>(`/analytics/daily?days=${days}&tz=${encodeURIComponent(tz)}`),
  analyticsCosts: (days: number) => req<TradingCosts>(`/analytics/costs?days=${days}`),
  analyticsWeekly: (week: string | null) => req<WeeklyReport>(`/analytics/weekly${week ? `?week=${week}` : ""}`),
  handsOff: (days: number) => req<HandsOff>(`/analytics/hands-off?days=${days}`),
  limits: () => req<Record<string, string>>("/risk/limits"),
  putLimits: (l: Record<string, string>) => req<Record<string, string>>("/risk/limits", {
    method: "PUT", body: JSON.stringify(l) }),
  kill: (flatten: boolean) => req<KillSwitch>("/risk/kill-switch", {
    method: "POST", body: JSON.stringify({ reason: "manual from terminal", flatten }) }),
  resume: () => req<KillSwitch>("/risk/resume", { method: "POST" }),

  agents: () => req<AgentInfo[]>("/agents"),
  patchAgent: (code: string, body: { enabled?: boolean; llm_enabled?: boolean }) =>
    req<unknown>(`/agents/${code}`, { method: "PATCH", body: JSON.stringify(body) }),
  agentSettings: () => req<AgentSettings>("/agents/settings"),
  putAgentSettings: (body: { enabled?: boolean; approval?: "auto" | "manual" }) =>
    req<AgentSettings>("/agents/settings", { method: "PUT", body: JSON.stringify(body) }),
  decisions: (q: { symbol?: string; status?: string; trades_only?: boolean; limit?: number } = {}) => {
    const p = new URLSearchParams();
    if (q.symbol) p.set("symbol", q.symbol);
    if (q.status) p.set("status", q.status);
    if (q.trades_only) p.set("trades_only", "true");
    p.set("limit", String(q.limit ?? 200));
    return req<DecisionSummary[]>(`/decisions?${p}`);
  },
  decision: (id: string) => req<DecisionDetail>(`/decisions/${id}`),
  proposals: () => req<Proposal[]>("/proposals"),
  confirmProposal: (id: string) => req<unknown>(`/proposals/${id}/confirm`, { method: "POST" }),
  rejectProposal: (id: string) => req<unknown>(`/proposals/${id}/reject`, {
    method: "POST", body: JSON.stringify({ reason: "rejected in terminal" }) }),
  strategies: () => req<StrategyInfo[]>("/strategies"),
  patchStrategy: (code: string, enabled: boolean) =>
    req<unknown>(`/strategies/${code}`, { method: "PATCH", body: JSON.stringify({ enabled }) }),
  news: () => req<NewsFeed>("/news"),
  markers: (venue: Venue, symbol: string) => req<AgentMarker[]>(`/agents/markers?venue=${venue}&symbol=${symbol}`),
};
