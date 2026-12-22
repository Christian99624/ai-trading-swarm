import type { Candle, Position, ReplayEvent, TradeNote, TradeReplay } from "./types";

const sec = (iso: string) => new Date(iso).getTime() / 1000;

/** Index of the candle an event happened in; events outside the loaded candles go to the nearest end. */
export function barOf(ts: string, candles: Candle[]): number {
  const t = sec(ts);
  let lo = 0, hi = candles.length - 1;
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    if (candles[mid].time <= t) lo = mid; else hi = mid - 1;
  }
  return Math.max(0, lo);
}

export interface ReplayLevels { entry: number | null; stop: number | null; target: number | null }

/** Entry, stop and target as they stood at the end of each candle; null while the trade was not open. */
export function levelsByBar(d: TradeReplay): ReplayLevels[] {
  const from = barOf(d.trade.opened_at, d.candles);
  const to = d.trade.closed_at ? barOf(d.trade.closed_at, d.candles) : d.candles.length - 1;
  const moves = d.events.filter((e) => e.kind === "stop" || e.kind === "target")
    .map((e) => ({ ...e, bar: barOf(e.ts, d.candles) }));
  const num = (v: string | null) => (v === null ? null : Number(v));
  let stop = num(d.trade.first_stop), target = num(d.trade.first_target);
  return d.candles.map((_, i) => {
    if (i < from || i > to) return { entry: null, stop: null, target: null };
    for (const m of moves) if (m.bar === i || (i === from && m.bar < from)) {
      if (m.kind === "stop") stop = num(m.price); else target = num(m.price);
    }
    return { entry: Number(d.trade.avg_entry), stop, target };
  });
}

/** Result of the trade as of the close of candle `i`, before fees: null before the entry, fixed after the exit. */
export function resultAt(d: TradeReplay, i: number): { usdt: number; r: number | null } | null {
  const { trade: t, candles } = d;
  if (!candles.length || i < barOf(t.opened_at, candles)) return null;
  const done = t.closed_at !== null && t.exit_price !== null && i >= barOf(t.closed_at, candles);
  const price = done ? Number(t.exit_price) : candles[i].close;
  const move = (price - Number(t.avg_entry)) * (t.side === "buy" ? 1 : -1);
  const risk = t.first_stop === null ? 0 : Math.abs(Number(t.avg_entry) - Number(t.first_stop));
  return { usdt: move * Number(t.qty), r: risk ? move / risk : null };
}

/** The candle where playback starts: a little before the signal, so the setup is on screen first. */
export function startBar(d: TradeReplay): number {
  const first = d.events[0] as ReplayEvent | undefined;
  return first ? Math.max(0, barOf(first.ts, d.candles) - 5) : 0;
}

export interface TagStat { tag: string; trades: number; wins: number; pnl: number; r: number | null }

const net = (t: Position) => Number(t.net_pnl ?? t.realized_pnl);

/** What trades with each tag brought in, the most expensive tag first. */
export function tagStats(trades: Position[], notes: Record<string, TradeNote>): TagStat[] {
  const by = new Map<string, Position[]>();
  for (const t of trades) for (const tag of notes[t.id]?.tags ?? []) by.set(tag, [...(by.get(tag) ?? []), t]);
  return [...by].map(([tag, ts]) => {
    const rs = ts.filter((t) => t.r_multiple != null).map((t) => Number(t.r_multiple));
    return { tag, trades: ts.length, wins: ts.filter((t) => net(t) > 0).length, pnl: ts.reduce((a, t) => a + net(t), 0),
      r: rs.length ? rs.reduce((a, b) => a + b, 0) / rs.length : null };
  }).sort((a, b) => a.pnl - b.pnl);
}

export interface TradeFilter { query: string; tag: string; show: "all" | "win" | "loss" | "noted" | "bare" }

export function filterTrades(trades: Position[], notes: Record<string, TradeNote>, f: TradeFilter): Position[] {
  const q = f.query.trim().toLowerCase();
  return trades.filter((t) => {
    const n = notes[t.id];
    if (f.tag && !n?.tags.includes(f.tag)) return false;
    if (f.show === "win" && net(t) <= 0) return false;
    if (f.show === "loss" && net(t) > 0) return false;
    if (f.show === "noted" && !n) return false;
    if (f.show === "bare" && n) return false;
    return !q || [t.symbol, t.strategy ?? "", t.source, n?.note ?? "", ...(n?.tags ?? [])].some((x) => x.toLowerCase().includes(q));
  });
}
