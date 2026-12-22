import type { DayRow } from "./types";

export interface DayTile { date: string; change: number | null; today: boolean; strength: number }

/** One tile per UTC day, oldest first, ending today. `today` is the live figure, so the last tile always agrees with
 *  the big number. `strength` (12–40) is how much colour a tile gets, by its size against the biggest day shown. */
export function dayTiles(rows: Pick<DayRow, "date" | "change">[], today: number | null, now: Date, days: number): DayTile[] {
  const known = new Map(rows.map((r) => [r.date, r.change]));
  const tiles = Array.from({ length: days }, (_, i) => {
    const date = new Date(now.getTime() - (days - 1 - i) * 86_400_000).toISOString().slice(0, 10);
    const last = i === days - 1;
    return { date, change: last ? today : known.get(date) ?? null, today: last };
  });
  const top = Math.max(...tiles.map((t) => Math.abs(t.change ?? 0))) || 1;
  return tiles.map((t) => ({ ...t, strength: Math.round(12 + 28 * (Math.abs(t.change ?? 0) / top)) }));
}
