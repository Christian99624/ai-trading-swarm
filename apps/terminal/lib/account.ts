"use client";
import { useEffect } from "react";
import { create } from "zustand";
import { api } from "./api";
import type { HyroStatus } from "./types";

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
