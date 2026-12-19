"use client";
import { create } from "zustand";
import { activityLines } from "./activity";
import { api } from "./api";
import type {
  AgentInfo, AgentSettings, DecisionSummary, Instrument, KillSwitch, Order, OrderEvent, Portfolio, Position,
  Proposal, Side, Venue, VenueStatus,
} from "./types";

export interface LogEntry { id: number; ts: number; kind: "order" | "risk" | "system" | "agent"; text: string; tone: "up" | "down" | "warn" | "dim" }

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
  agents: AgentInfo[];
  agentSettings: AgentSettings | null;
  proposals: Proposal[];
  decisions: DecisionSummary[];
  markersVersion: number;
  openDecision: string | null;
  /** Set (to the click time) each time a coin is clicked anywhere: the terminal opens and the active chart shows that coin. */
  chartFocus: { venue: Venue; symbol: string; n: number } | null;
  openChart: (venue: Venue, symbol: string) => void;
  setOpenDecision: (id: string | null) => void;
  refreshAgents: () => Promise<void>;
  onAgentAction: (kind: string | undefined, data: any) => void;
  setPortfolio: (p: Portfolio) => void;
  select: (s: Selection) => void;
  pushLog: (e: Omit<LogEntry, "id" | "ts">) => void;
  loadActivity: () => Promise<void>;
  onOrderEvent: (e: OrderEvent) => void;
  refresh: () => Promise<void>;
  refreshStatus: () => Promise<void>;
  setWs: (c: boolean) => void;
}

let logId = 0;

export const useStore = create<State>((set, get) => ({
  portfolio: null, positions: [], orders: [], trades: [], instruments: [], venues: [], kill: null, log: [],
  selection: { venue: "bybit", symbol: "BTCUSDT" }, wsConnected: false, error: null,
  agents: [], agentSettings: null, proposals: [], decisions: [], markersVersion: 0, openDecision: null,
  chartFocus: null,
  openChart: (venue, symbol) => set((st) => ({
    chartFocus: { venue, symbol, n: Math.max(Date.now(), (st.chartFocus?.n ?? 0) + 1) }, selection: { venue, symbol } })),
  setOpenDecision: (openDecision) => set({ openDecision }),
  refreshAgents: async () => {
    try {
      const [agents, agentSettings, proposals, decisions] = await Promise.all([
        api.agents(), api.agentSettings(), api.proposals(), api.decisions({ limit: 200 })]);
      set({ agents, agentSettings, proposals, decisions });
    } catch { /* gateway errors are shown by refresh() */ }
  },
  onAgentAction: (kind, d) => {
    const { pushLog } = get();
    if (kind === "decision") {
      const steps = (d.steps ?? []).map((s: any) => ({ agent: s.agent, stance: s.stance, confidence: s.confidence }));
      set((s) => ({ decisions: [{ ...d, steps, client_order_id: d.proposal?.client_order_id ?? null, closed_at: null,
        realized_pnl: null, r_multiple: null }, ...s.decisions].slice(0, 300) }));
      if (d.status !== "no_trade") pushLog({ kind: "agent", tone: "warn", text: `${d.symbol} · ${d.summary}` });
    } else if (kind === "proposal") {
      set((s) => ({ proposals: d.status === "awaiting_user"
        ? [d, ...s.proposals.filter((p) => p.id !== d.id)] : s.proposals.filter((p) => p.id !== d.id) }));
      if (d.status === "awaiting_user") pushLog({ kind: "agent", tone: "warn",
        text: `ПРЕДЛОЖЕНИЕ ${d.side === "buy" ? "LONG" : "SHORT"} ${d.symbol} ${d.qty} · ждёт подтверждения` });
    } else if (kind === "decision_status") {
      set((s) => ({ decisions: s.decisions.map((x) => x.id === d.id ? { ...x, status: d.status,
        summary: d.note ? `${x.summary} | ${d.note}` : x.summary } : x) }));
    } else if (kind === "lab_set") {
      const what = d.action === "added" ? `добавлена в торговлю${d.auto ? " автоматически (PASS)" : ""}`
        : d.action === "removed" ? "убрана из торговли" : "изменены монеты";
      pushLog({ kind: "agent", tone: d.action === "added" ? "up" : "warn", text: `ЛАБОРАТОРИЯ ${d.code}: ${what}` });
    } else if (kind === "scan" || kind === "lab_heartbeat") {
      const lines = activityLines({ kind, ...d });
      set((s) => ({ log: [...lines.reverse().map((l) => ({ ...l, id: ++logId })), ...s.log].slice(0, 300) }));
    } else if (kind === "lab_monitor") {
      if (d.action === "paused") pushLog({ kind: "agent", tone: "warn",
        text: `ЛАБОРАТОРИЯ ${d.code}: ${d.auto ? "автопауза" : "пауза"}${d.reason ? ` — ${d.reason}` : ""}` });
      void get().refreshAgents();
    } else if (kind === "entry" || kind === "exit") {
      set((s) => ({ markersVersion: s.markersVersion + 1 }));
      const text = kind === "entry"
        ? `ВХОД ${d.side === "buy" ? "LONG" : "SHORT"} ${d.symbol} @ ${d.price}`
        : d.action === "closed" ? `ЗАКРЫТА ${d.symbol} · ${d.r_multiple}R · ${d.net_pnl} USDT`
        : `EXIT ${d.symbol} · ${d.rationale}`;
      pushLog({ kind: "agent", tone: kind === "entry" ? "up" : "dim", text });
      if (d.action === "closed") void get().refreshAgents();
    }
  },
  setPortfolio: (portfolio) => set({ portfolio }),
  select: (selection) => set({ selection }),
  setWs: (wsConnected) => set({ wsConnected }),
  pushLog: (e) => set((s) => ({ log: [{ ...e, id: ++logId, ts: Date.now() }, ...s.log].slice(0, 300) })),
  loadActivity: async () => {
    try {
      const rows = await api.activity(120);  // newest first: the journal is not empty after a reload
      const past = rows.flatMap((a) => activityLines(a).reverse()).map((l) => ({ ...l, id: ++logId }));
      set((s) => {
        const newest = past.length ? past[0].ts : 0;
        const live = s.log.filter((e) => e.ts > newest);
        return { log: [...live, ...past].slice(0, 300) };
      });
    } catch { /* older gateway without the journal: live lines only */ }
  },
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
