import { API_URL } from "./api";

/** Strategy builder: the user's own strategies from rule blocks (gateway /api/v1/builder). */

export type Kind = string;
export interface Operand { kind: Kind; period: number | null; mult: number | null; value: number | null }
export interface Cond { left: Operand; op: string; right: Operand; bars: number | null }
export interface Exit {
  stop_kind: "atr" | "swing" | "pct"; stop_value: number; target_r: number | null;
  exit_long: Cond[][]; time_stop_bars: number | null;
}
export interface Spec {
  name: string; timeframe: string; sides: "long" | "short" | "both"; symbols: string[];
  long: Cond[][]; short: Cond[][] | null; trend_filter: boolean; exit: Exit; risk_pct: number;
}
export interface Indicator { kind: string; label: string; period: number | null; mult: number | null }
export interface BuilderMeta {
  indicators: Indicator[]; ops: { op: string; label: string }[]; timeframes: string[]; risks: number[];
  symbols: string[]; templates: Partial<Spec>[]; llm: boolean;
}
export interface BuilderResult {
  verdict: string; verdict_basic: string | null; reasons: string[]; trades: number | null; win_rate: number | null;
  profit_factor: number | null; avg_r: number | null; return_pct: number | null; max_drawdown: number | null;
  sharpe: number | null; in_sample_return_pct: number | null; dsr: number | null; wf_positive: number | null;
  n_trials: number | null; version: string | null; equity?: [string, number][];
  per_symbol?: Record<string, { trades: number; net_pnl: number; profit_factor: number | null }>;
}
export interface BuilderTest { state: "queued" | "running" | "ok" | "error"; progress?: number; step?: string; error?: string; verdict?: string }
export interface BuilderItem {
  id: string; code: string; name: string; spec: Spec; summary: string; created_at: string; updated_at: string;
  tests: number; result: BuilderResult | null; result_fresh: boolean; test: BuilderTest | null;
  live: { symbols: string[]; enabled: boolean; risk_mult: number | null } | null;
}
export interface DraftOut { spec: Spec; summary: string; notes: string[]; problem: string | null; cost_usd: number }

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${API_URL}/api/v1/builder${path}`, {
    ...init, headers: { "content-type": "application/json", ...(init?.headers ?? {}) }, cache: "no-store",
  });
  if (!r.ok) {
    let detail: unknown = r.statusText;
    try { detail = (await r.json()).detail ?? detail; } catch { /* not json */ }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return r.json() as Promise<T>;
}

export const builderApi = {
  meta: () => req<BuilderMeta>("/meta"),
  list: () => req<BuilderItem[]>(""),
  get: (id: string) => req<BuilderItem>(`/${id}`),
  create: (spec: Spec) => req<BuilderItem>("", { method: "POST", body: JSON.stringify({ spec }) }),
  update: (id: string, spec: Spec) => req<BuilderItem>(`/${id}`, { method: "PUT", body: JSON.stringify({ spec }) }),
  remove: (id: string) => req<unknown>(`/${id}`, { method: "DELETE" }),
  test: (id: string) => req<BuilderTest>(`/${id}/test`, { method: "POST" }),
  live: (id: string, symbols?: string[]) => req<unknown>(`/${id}/live`, { method: "POST", body: JSON.stringify({ symbols }) }),
  unlive: (id: string) => req<unknown>(`/${id}/live`, { method: "DELETE" }),
  draft: (text: string, current: Spec | null) =>
    req<DraftOut>("/draft", { method: "POST", body: JSON.stringify({ text, current }) }),
};

export const op = (kind: string, period: number | null = null, mult: number | null = null, value: number | null = null): Operand =>
  ({ kind, period, mult, value });

export function blankSpec(symbols: string[]): Spec {
  return {
    name: "Новая стратегия", timeframe: "15m", sides: "both", symbols, trend_filter: false, short: null, risk_pct: 0.25,
    long: [[{ left: op("ema", 50), op: "gt", right: op("ema", 200), bars: null }]],
    exit: { stop_kind: "atr", stop_value: 2, target_r: 2, exit_long: [], time_stop_bars: null },
  };
}
