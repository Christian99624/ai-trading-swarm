"use client";
import { create } from "zustand";
import { addToRound, barOf, heartbeatText, newRound, type Round, type RoundDecision, roundText } from "./activity";
import { api } from "./api";
import type {
  AgentInfo, AgentSettings, DecisionSummary, Instrument, KillSwitch, Order, OrderEvent, Portfolio, Position,
  Proposal, RiskOverview, Side, Venue, VenueStatus,
} from "./types";

export interface LogEntry {
  id: number; ts: number; kind: "order" | "risk" | "system" | "agent" | "bot"; text: string; tone: "up" | "down" | "warn" | "dim";
  /** Entries with a key are updated in place (one journal line per decision round). */
  key?: string;
  /** An agent line about a real entry or exit: the journal's «Сделки» filter shows it with the orders. */
  trade?: boolean;
}

export interface Selection { venue: Venue; symbol: string; side?: Side; price?: number }

interface State {
  portfolio: Portfolio | null;
  positions: Position[];
  orders: Order[];
  /** Resting limit orders, fetched on their own: an old one can fall out of the latest-orders list. */
  limits: Order[];
  trades: Position[];
  instruments: Instrument[];
  venues: VenueStatus[];
  kill: KillSwitch | null;
  /** Limits of the main account and how much of them is used. */
  risk: RiskOverview | null;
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
  /** Ask for the weekly report: a date in the week, or "last" for the last finished one. The report clears it. */
  weekFocus: string | null;
  setWeekFocus: (week: string | null) => void;
  /** Exchanges whose accounts do not answer now, as the notifier sees them ("BYBIT"): the header chip names them. */
  lostExchanges: string[];
  setLostExchanges: (names: string[]) => void;
  refreshAgents: () => Promise<void>;
  onAgentAction: (kind: string | undefined, data: any) => void;
  setPortfolio: (p: Portfolio) => void;
  select: (s: Selection) => void;
  pushLog: (e: Omit<LogEntry, "id" | "ts">) => void;
  upsertLog: (key: string, ts: number, e: Omit<LogEntry, "id" | "ts" | "key">) => void;
  trackRound: (d: RoundDecision) => void;
  onOrderEvent: (e: OrderEvent) => void;
  refresh: () => Promise<void>;
  refreshStatus: () => Promise<void>;
  /** Limits and open positions with their stops, which the server can move without an order event. */
  refreshRisk: () => Promise<void>;
  setWs: (c: boolean) => void;
}

let logId = 0;
const rounds = new Map<number, Round>();
let backfilled = false;

export const useStore = create<State>((set, get) => ({
  portfolio: null, positions: [], orders: [], limits: [], trades: [], instruments: [], venues: [], kill: null, risk: null, log: [],
  selection: { venue: "bybit", symbol: "BTCUSDT" }, wsConnected: false, error: null,
  agents: [], agentSettings: null, proposals: [], decisions: [], markersVersion: 0, openDecision: null,
  chartFocus: null,
  openChart: (venue, symbol) => set((st) => ({
    chartFocus: { venue, symbol, n: Math.max(Date.now(), (st.chartFocus?.n ?? 0) + 1) }, selection: { venue, symbol } })),
  setOpenDecision: (openDecision) => set({ openDecision }),
  weekFocus: null,
  setWeekFocus: (weekFocus) => set({ weekFocus }),
  lostExchanges: [],
  setLostExchanges: (lostExchanges) => set({ lostExchanges }),
  refreshAgents: async () => {
    try {
      const [agents, agentSettings, proposals, decisions] = await Promise.all([
        api.agents(), api.agentSettings(), api.proposals(), api.decisions({ limit: 200 })]);
      set({ agents, agentSettings, proposals, decisions });
      if (!backfilled) {  // the journal starts with the last rounds instead of empty
        backfilled = true;
        for (const d of [...decisions].reverse()) get().trackRound(d);
      }
    } catch { /* gateway errors are shown by refresh() */ }
  },
  onAgentAction: (kind, d) => {
    const { pushLog } = get();
    if (kind === "decision") {
      get().trackRound(d);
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
    } else if (kind === "lab_heartbeat") {
      pushLog({ kind: "bot", tone: "dim", text: heartbeatText(d.counts ?? {}) });
    } else if (kind === "lab_set") {
      const what = d.action === "added" ? `добавлена в торговлю${d.auto ? " автоматически (PASS)" : ""}`
        : d.action === "removed" ? "убрана из торговли"
        : d.action === "risk" ? (d.full ? "включён полный риск" : "риск снова автоматический") : "изменены монеты";
      pushLog({ kind: "agent", tone: d.action === "added" ? "up" : "warn", text: `ЛАБОРАТОРИЯ ${d.code}: ${what}` });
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
      pushLog({ kind: "agent", tone: kind === "entry" ? "up" : "dim", text, trade: true });
      if (d.action === "closed") void get().refreshAgents();
    }
  },
  setPortfolio: (portfolio) => set({ portfolio }),
  select: (selection) => set({ selection }),
  setWs: (wsConnected) => set({ wsConnected }),
  pushLog: (e) => set((s) => ({ log: [{ ...e, id: ++logId, ts: Date.now() }, ...s.log].slice(0, 300) })),
  upsertLog: (key, ts, e) => set((s) => {
    const old = s.log.find((x) => x.key === key);
    if (old) return { log: s.log.map((x) => x.key === key ? { ...x, ...e } : x) };
    const log = [...s.log, { ...e, key, id: ++logId, ts }].sort((a, b) => b.ts - a.ts);
    return { log: log.slice(0, 300) };
  }),
  trackRound: (d) => {
    const bar = barOf(d.ts);
    let r = rounds.get(bar);
    if (!r) {
      r = newRound(bar);
      rounds.set(bar, r);
      for (const k of [...rounds.keys()].sort((a, b) => a - b).slice(0, -50)) rounds.delete(k);
    }
    if (!addToRound(r, d)) return;
    const { text, tone } = roundText(r, get().positions.length);
    get().upsertLog(`round:${bar}`, bar, { kind: "bot", tone, text });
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
      const [positions, orders, limits, trades] = await Promise.all([api.positions(), api.orders(), api.orders("open"), api.trades()]);
      set({ positions, orders, limits, trades, error: null });
    } catch (e) {
      set({ error: (e as Error).message });
    }
  },
  refreshRisk: async () => {
    await Promise.all([api.riskOverview().then((risk) => set({ risk }), () => undefined),
      api.positions().then((positions) => set({ positions }), () => undefined)]);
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
