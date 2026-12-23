"use client";
import { useEffect } from "react";
import { create } from "zustand";
import { api } from "./api";
import type { BybitDemoAction, BybitDemoPosition, HlStatus, HyroStatus, Position } from "./types";

/** Which account the pages show: the swarm's main Bybit demo, the HyroTrader prop or Hyperliquid (real money). */
export type AccountView = "main" | "hyro" | "hl";

interface AccountState {
  view: AccountView;
  hyro: HyroStatus | null;
  hl: HlStatus | null;
  setView: (v: AccountView) => void;
  setHyro: (h: HyroStatus | null) => void;
  setHl: (h: HlStatus | null) => void;
}

const KEY = "swarm.account";

function savedView(): AccountView {
  const v = typeof window !== "undefined" ? localStorage.getItem(KEY) : null;
  return v === "hyro" || v === "hl" ? v : "main";
}

export const useAccount = create<AccountState>((set) => ({
  view: savedView(),
  hyro: null,
  hl: null,
  setView: (view) => { localStorage.setItem(KEY, view); set({ view }); },
  setHyro: (hyro) => set({ hyro }),
  setHl: (hl) => set({ hl }),
}));

let polling = 0;

/** The account shown now; the main one until the chosen one has answered. */
export function useShown(): AccountView {
  return useAccount((s) => (s.view === "hyro" && s.hyro?.enabled ? "hyro" : s.view === "hl" && s.hl?.enabled ? "hl" : "main"));
}

/** Poll the prop and Hyperliquid every 5 s while any component that needs them is mounted. Falls back to the main
 *  view when the chosen account is not connected. */
export function useAccountPoll() {
  const setHyro = useAccount((s) => s.setHyro), setHl = useAccount((s) => s.setHl);
  useEffect(() => {
    polling += 1;
    if (polling > 1) return () => { polling -= 1; };
    let alive = true;
    const leave = (v: AccountView) => { if (useAccount.getState().view === v) useAccount.getState().setView("main"); };
    const load = () => {
      api.hyro().then((s) => { if (alive) { setHyro(s); if (!s.enabled) leave("hyro"); } }, () => alive && setHyro(null));
      api.hyperliquid().then((s) => { if (alive) { setHl(s); if (!s.enabled) leave("hl"); } }, () => alive && setHl(null));
    };
    load();
    const t = setInterval(load, 5000);
    return () => { alive = false; polling -= 1; clearInterval(t); };
  }, [setHyro, setHl]);
}

/** After a change on a position: show its own account's fresh state right away. */
export async function refreshFor(p: { id: string }, main: () => unknown) {
  try {
    if (p.id.startsWith("hyro:")) useAccount.getState().setHyro(await api.hyro());
    else if (p.id.startsWith("hl:")) useAccount.getState().setHl(await api.hyperliquid());
    else await main();
  } catch { /* the 5 s poll will catch up */ }
}

/** Which of the copying accounts a position belongs to, as shown next to it. */
export const followerName = (p: { id: string }) =>
  (p.id.startsWith("hyro:") ? "Проп HyroTrader" : p.id.startsWith("hl:") ? "Hyperliquid" : null);

const level = (v?: string | null) => (v && Number(v) > 0 ? v : null);

type Follower = { positions?: BybitDemoPosition[]; actions?: BybitDemoAction[] } | null;

/** An open position of the prop (`hyro`) or Hyperliquid (`hl`) on a coin, in the shape the chart and the position
 *  buttons use. From its id `<account>:<symbol>` lib/api knows which service gets stop / take and close. */
export function followerPosition(account: "hyro" | "hl", h: Follower, symbol: string): Position | undefined {
  const p = h?.positions?.find((x) => x.symbol === symbol);
  if (!p) return undefined;
  return { id: `${account}:${symbol}`, venue: "bybit", symbol, side: p.side === "Buy" ? "buy" : "sell", qty: p.size,
    avg_entry: p.avg_price ?? "0", stop_loss: level(p.stop_loss), take_profit: level(p.take_profit),
    realized_pnl: "0", fees: "0", opened_at: "", closed_at: null, exit_price: null, close_reason: null,
    source: account, mark: level(p.mark), unrealized_pnl: p.unrealized_pnl ?? null,
    auto_breakeven: p.auto_breakeven ?? null, manual: !!p.manual };
}

const ORDER_KINDS = new Set(["open", "add", "reduce", "close"]); // not "skip", "manual" (stop/take), "auto_be"
const DRY = "проверка без ордеров"; // detail prefix both services give to orders it did not send

/** Orders really sent to a copying account for a coin, oldest first (the service keeps the last 20). */
export function followerOrders(h: Follower, symbol: string) {
  return (h?.actions ?? []).filter((a) => a.symbol === symbol && a.ok && ORDER_KINDS.has(a.kind)
    && !a.detail.startsWith(DRY)).reverse();
}

/** «нет связи с …» while the exchange does not answer: what is open there is unknown, not zero. */
export const noLink = (account: AccountView, h: { enabled: boolean; ok: boolean } | null) =>
  (h?.enabled && !h.ok ? `нет связи с ${account === "hl" ? "Hyperliquid" : "Bybit"}` : null);

/** Header figures of Hyperliquid, in the shape of ``hyroFigures``. Both limits count from the start: day and total. */
export function hlFigures(h: HlStatus): ReturnType<typeof hyroFigures> {
  const eq = Number(h.equity ?? (h.ok ? 0 : NaN)), init = Number(h.base ?? 0), start = Number(h.day?.start ?? eq);
  return {
    equity: eq, initial: init, dayPnl: eq - start, dayPct: start ? ((eq - start) / start) * 100 : null,
    dailyUsed: start ? Math.max(0, (start - eq) / start) : 0, dailyLimit: Number(h.daily_loss_pct ?? 0) / 100,
    ddUsed: init ? Math.max(0, (init - eq) / init) : 0, ddLimit: Number(h.max_loss_pct ?? 0) / 100,
    total: eq - init, totalPct: init ? ((eq - init) / init) * 100 : null,
  };
}

/** Header figures of the prop account in the same shape the main header uses. */
export function hyroFigures(h: HyroStatus) {
  const eq = Number(h.equity ?? (h.ok ? 0 : NaN)), init = Number(h.rules?.initial ?? 0); // NaN is shown as «—»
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
