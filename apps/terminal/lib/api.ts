import type {
  Book, Candle, Instrument, KillSwitch, Order, OrderEvent, Portfolio, Position, Side, Venue, VenueStatus,
} from "./types";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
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
}

export const api = {
  candles: (venue: Venue, symbol: string, tf: string, limit = 500) =>
    req<Candle[]>(`/market/candles?venue=${venue}&symbol=${symbol}&tf=${tf}&limit=${limit}`),
  book: (venue: Venue, symbol: string) => req<Book>(`/market/orderbook/${venue}/${symbol}`),
  instruments: () => req<Instrument[]>("/market/instruments"),
  venues: () => req<VenueStatus[]>("/venues"),
  portfolio: () => req<Portfolio>("/portfolio/summary"),
  equity: (hours = 168) => req<{ time: number; equity: number; balance: number }[]>(`/portfolio/equity?hours=${hours}`),
  positions: () => req<Position[]>("/positions"),
  trades: () => req<Position[]>("/trades"),
  orders: (status?: string) => req<Order[]>(`/orders${status ? `?status=${status}` : ""}`),
  placeOrder: (o: OrderInput) => req<OrderEvent>("/orders", { method: "POST", body: JSON.stringify(o) }),
  cancelOrder: (coid: string) => req<unknown>(`/orders/${coid}`, { method: "DELETE" }),
  closePosition: (venue: Venue, symbol: string) =>
    req<OrderEvent>(`/positions/${venue}/${symbol}/close`, { method: "POST" }),
  protect: (id: string, body: { stop_loss?: string; take_profit?: string }) =>
    req<Position>(`/positions/${id}`, { method: "PATCH", body: JSON.stringify(body) }),
  riskStatus: () => req<{ kill_switch: KillSwitch; events: { ts: string; kind: string; details: unknown }[] }>(
    "/risk/status"),
  limits: () => req<Record<string, string>>("/risk/limits"),
  putLimits: (l: Record<string, string>) => req<Record<string, string>>("/risk/limits", {
    method: "PUT", body: JSON.stringify(l) }),
  kill: (flatten: boolean) => req<KillSwitch>("/risk/kill-switch", {
    method: "POST", body: JSON.stringify({ reason: "manual from terminal", flatten }) }),
  resume: () => req<KillSwitch>("/risk/resume", { method: "POST" }),
};
