"use client";
import { useEffect } from "react";
import { create } from "zustand";
import { api } from "./api";
import type { HyroStatus, Position } from "./types";

/** Which account the header and «Позиции» show: the swarm's main Bybit demo or the HyroTrader prop. */
export type AccountView = "main" | "hyro";

interface AccountState {
  view: AccountView;
  hyro: HyroStatus | null;
  setView: (v: AccountView) => void;
  setHyro: (h: HyroStatus | null) => void;
}

const KEY = "swarm.account";

export const useAccount = create<AccountState>((set) => ({
  view: typeof window !== "undefined" && localStorage.getItem(KEY) === "hyro" ? "hyro" : "main",
  hyro: null,
  setView: (view) => { localStorage.setItem(KEY, view); set({ view }); },
  setHyro: (hyro) => set({ hyro }),
}));

let polling = 0;

/** Poll /prop/hyro every 5 s while any component that needs it is mounted. Falls back to the main view
 *  when the prop account is not connected. */
export function useHyroPoll() {
  const setHyro = useAccount((s) => s.setHyro);
  useEffect(() => {
    polling += 1;
    if (polling > 1) return () => { polling -= 1; };
    let alive = true;
    const load = () => api.hyro().then((s) => {
      if (!alive) return;
      setHyro(s);
      if (!s.enabled && useAccount.getState().view === "hyro") useAccount.getState().setView("main");
    }).catch(() => alive && setHyro(null));
    load();
    const t = setInterval(load, 5000);
    return () => { alive = false; polling -= 1; clearInterval(t); };
  }, [setHyro]);
}

/** After a change on the prop account: show the service's fresh status right away. */
export async function refreshHyro() {
  try { useAccount.getState().setHyro(await api.hyro()); } catch { /* the 5 s poll will catch up */ }
}

export const isHyro = (p: { id: string }) => p.id.startsWith("hyro:");

const level = (v?: string | null) => (v && Number(v) > 0 ? v : null);

/** The prop account's open position on a coin, in the shape the chart and the position buttons use. Its id is
 *  `hyro:<symbol>`: lib/api sends stop / take, close and auto-breakeven for it to the prop service. */
export function hyroPosition(h: HyroStatus | null, symbol: string): Position | undefined {
  const p = h?.positions?.find((x) => x.symbol === symbol);
  if (!p) return undefined;
  return { id: `hyro:${symbol}`, venue: "bybit", symbol, side: p.side === "Buy" ? "buy" : "sell", qty: p.size,
    avg_entry: p.avg_price ?? "0", stop_loss: level(p.stop_loss), take_profit: level(p.take_profit),
    realized_pnl: "0", fees: "0", opened_at: "", closed_at: null, exit_price: null, close_reason: null,
    source: "hyro", mark: level(p.mark), unrealized_pnl: p.unrealized_pnl ?? null,
    auto_breakeven: p.auto_breakeven ?? null, manual: !!p.manual };
}

const ORDER_KINDS = new Set(["open", "add", "reduce", "close"]); // not "skip", "manual" (stop/take), "auto_be"
const DRY = "проверка без ордеров"; // detail prefix services/prop_hyro gives to orders it did not send

/** Orders really sent to the prop account for a coin, oldest first (the service keeps the last 20). */
export function hyroOrders(h: HyroStatus | null, symbol: string) {
  return (h?.actions ?? []).filter((a) => a.symbol === symbol && a.ok && ORDER_KINDS.has(a.kind)
    && !a.detail.startsWith(DRY)).reverse();
}

/** Header figures of the prop account in the same shape the main header uses. */
export function hyroFigures(h: HyroStatus) {
  const eq = Number(h.equity ?? 0), init = Number(h.rules?.initial ?? 0);
  const start = Number(h.day?.start ?? eq), peak = Number(h.day?.peak ?? eq);
  const base = h.rules?.daily_mode === "swing" ? start : peak;
  const dayPnl = eq - start;
  return {
    equity: eq, initial: init, dayPnl, dayPct: start ? (dayPnl / start) * 100 : null,
    dailyUsed: init ? Math.max(0, (base - eq) / init) : 0, dailyLimit: Number(h.rules?.daily_pct ?? 0),
    ddUsed: init ? Math.max(0, (init - eq) / init) : 0, ddLimit: Number(h.rules?.max_pct ?? 0),
    total: eq - init, totalPct: init ? ((eq - init) / init) * 100 : null,
  };
}
