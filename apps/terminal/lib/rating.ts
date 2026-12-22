import type { RatedStrategy, Trading } from "./siteApi";

export type SortBy = "demo" | "drawdown" | "history";

/** Strategies in rating order. A place needs enough trades; the rest follow without one, most trades first. */
export function rank(items: RatedStrategy[], by: SortBy, minTrades: number): { s: RatedStrategy; place: number | null }[] {
  const has = (s: RatedStrategy) => (by === "history" ? s.history !== null : s.demo.trades >= minTrades);
  // equal on the chosen number: the calmer or the more profitable one goes first
  const key = (s: RatedStrategy): [number, number] =>
    by === "history" ? [-s.history!.year_pct, s.history!.drawdown_pct]
      : by === "drawdown" ? [s.demo.drawdown_pct, -s.demo.return_pct] : [-s.demo.return_pct, s.demo.drawdown_pct];
  const placed = items.filter(has).sort((a, b) => key(a)[0] - key(b)[0] || key(a)[1] - key(b)[1]);
  const rest = items.filter((s) => !has(s)).sort((a, b) => b.demo.trades - a.demo.trades);
  return [...placed.map((s, i) => ({ s, place: i + 1 })), ...rest.map((s) => ({ s, place: null }))];
}

/** Whether the strategy opens trades on the user's account now. Its tick doesn't count while trading is off. */
export const connected = (t: Trading, code: string) => t.on && (t.chosen === null || t.chosen.includes(code));
