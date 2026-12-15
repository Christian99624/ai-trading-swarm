"use client";
import { create } from "zustand";
import { api } from "./api";
import type {
  Instrument, KillSwitch, Order, OrderEvent, Portfolio, Position, Side, Venue, VenueStatus,
} from "./types";

export interface LogEntry { id: number; ts: number; kind: "order" | "risk" | "system"; text: string; tone: "up" | "down" | "warn" | "dim" }

export interface Selection { venue: Venue; symbol: string; side?: Side; price?: number }

interface State {
  portfolio: Portfolio | null;
  positions: Position[];
  orders: Order[];
  trades: Position[];
  instruments: Instrument[];
  venues: VenueStatus[];
  kill: KillSwitch | null;
  log: LogEntry[];
  selection: Selection;
  wsConnected: boolean;
  error: string | null;
  setPortfolio: (p: Portfolio) => void;
  select: (s: Selection) => void;
  pushLog: (e: Omit<LogEntry, "id" | "ts">) => void;
  onOrderEvent: (e: OrderEvent) => void;
  refresh: () => Promise<void>;
  refreshStatus: () => Promise<void>;
  setWs: (c: boolean) => void;
}

let logId = 0;

export const useStore = create<State>((set, get) => ({
  portfolio: null, positions: [], orders: [], trades: [], instruments: [], venues: [], kill: null, log: [],
  selection: { venue: "binance", symbol: "BTCUSDT" }, wsConnected: false, error: null,
  setPortfolio: (portfolio) => set({ portfolio }),
  select: (selection) => set({ selection }),
  setWs: (wsConnected) => set({ wsConnected }),
  pushLog: (e) => set((s) => ({ log: [{ ...e, id: ++logId, ts: Date.now() }, ...s.log].slice(0, 300) })),
  onOrderEvent: (e) => {
    const tone = e.status === "filled" ? "up" : e.status === "rejected" ? "down" : e.status === "canceled" ? "warn" : "dim";
    const who = e.source?.startsWith("system:") ? e.source.slice(7).toUpperCase() : (e.source ?? "");
    get().pushLog({
      kind: "order", tone,
      text: `${e.status.toUpperCase()} ${e.side?.toUpperCase() ?? ""} ${e.symbol ?? ""}`
        + `${e.filled_qty && Number(e.filled_qty) > 0 ? ` ${e.filled_qty} @ ${e.avg_price}` : ""}`
        + `${who ? ` · ${who}` : ""}${e.reason ? ` · ${e.reason}` : ""}`,
    });
    void get().refresh();
  },
  refresh: async () => {
    try {
      const [positions, orders, trades] = await Promise.all([api.positions(), api.orders(), api.trades()]);
      set({ positions, orders, trades, error: null });
    } catch (e) {
      set({ error: (e as Error).message });
    }
  },
  refreshStatus: async () => {
    try {
      const [venues, risk] = await Promise.all([api.venues(), api.riskStatus()]);
      set({ venues, kill: risk.kill_switch });
      if (get().instruments.length === 0) set({ instruments: await api.instruments() });
    } catch (e) {
      set({ error: (e as Error).message });
    }
  },
}));
