import type { SearchCell, SearchReport, SearchRow } from "./types";

export const TF_ORDER = ["30m", "1h", "3h", "4h", "6h", "1d"];

/** Families as rows, timeframes as columns; families with more finds and qualified variants first. */
export function searchMap(cells: SearchCell[]): { tfs: string[]; rows: { title: string; cells: (SearchCell | null)[] }[] } {
  const tfs = TF_ORDER.filter((tf) => cells.some((c) => c.timeframe === tf));
  const fams = [...new Set(cells.map((c) => c.family))];
  const weight = (f: string) => cells.filter((c) => c.family === f)
    .reduce((s, c) => s + c.found * 1000 + (c.qualified ?? 0), 0);
  return {
    tfs,
    rows: fams.sort((a, b) => weight(b) - weight(a) || a.localeCompare(b)).map((f) => ({
      title: cells.find((c) => c.family === f)!.title,
      cells: tfs.map((tf) => cells.find((c) => c.family === f && c.timeframe === tf) ?? null),
    })),
  };
}

export const found = (r: SearchReport): SearchRow[] => r.rows.filter((x) => x.ever_found);
export const count = (r: SearchReport, level: SearchRow["level"]) => r.rows.filter((x) => x.level === level).length;

/** 1234567 -> "1,2 млн": dollar sizes of liquidations. */
export function usd(v: number): string {
  const f = (x: number, unit: string) => `${x.toLocaleString("ru-RU", { maximumFractionDigits: x < 10 ? 1 : 0 })} ${unit}`;
  return v >= 1e9 ? f(v / 1e9, "млрд") : v >= 1e6 ? f(v / 1e6, "млн") : v >= 1e3 ? f(v / 1e3, "тыс") : v.toFixed(0);
}
