import type { LogEntry } from "./store";

export const LOG_FILTERS = [["all", "Все"], ["trades", "Сделки"], ["risk", "Риск"], ["agents", "Агенты"]] as const;
export type LogFilter = (typeof LOG_FILTERS)[number][0];

type Line = Pick<LogEntry, "kind" | "tone" | "trade">;

/** Which journal lines a filter keeps. A refused order is both a trade and a risk event. */
export function inFilter(e: Line, f: LogFilter): boolean {
  if (f === "all") return true;
  if (f === "trades") return e.kind === "order" || !!e.trade;
  if (f === "risk") return e.kind === "risk" || e.kind === "system" || (e.kind === "order" && e.tone === "down");
  return e.kind === "agent" || e.kind === "bot";
}
