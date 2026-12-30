// Words and chart maths of «Ручные закрытия»: what was closed by hand and how it would have ended.
import type { HandsOffRow } from "./types";

/** «закрыта целиком», «закрыто 50%», «закрыта частями». */
export function howClosed(r: Pick<HandsOffRow, "cuts" | "closed_at">): string {
  const total = r.cuts.reduce((a, c) => a + c.share, 0);
  if (total < 0.995) return `закрыто ${Math.round(total * 100)}%`;
  return r.cuts.length > 1 ? "закрыта частями" : "закрыта целиком";
}

const REASON = { stop: "стоп", target: "тейк", rule: "выход стратегии" } as const;

export function altEnd(r: Pick<HandsOffRow, "alt">): string {
  if (r.alt.status === "no_data") return "нет свечей";
  if (r.alt.status === "running") return "ещё шла бы";
  return r.alt.reason ? REASON[r.alt.reason] : "—";
}

export interface Plot {
  before: string; after: string; // SVG polylines: until the first close by hand and from there on
  x: (unix: number) => number; y: (price: number) => number;
  stop: boolean; target: boolean; // whether the level is near enough to be drawn
}

/** Fits the price path into w x h. A stop or target far outside the path is left out: it would flatten the line. */
export function plot(r: Pick<HandsOffRow, "path" | "entry" | "cuts" | "alt">, w: number, h: number, pad = 8): Plot | null {
  if (r.path.length < 2) return null;
  const prices = [...r.path.map((p) => p[1]), r.entry, ...r.cuts.map((c) => c.price), ...(r.alt.price != null ? [r.alt.price] : [])];
  let lo = Math.min(...prices), hi = Math.max(...prices);
  const span = hi - lo || hi * 0.001;
  const near = (v: number | null) => v != null && v >= lo - span * 0.6 && v <= hi + span * 0.6;
  const stop = near(r.alt.stop), target = near(r.alt.target);
  if (stop) { lo = Math.min(lo, r.alt.stop); hi = Math.max(hi, r.alt.stop); }
  if (target) { lo = Math.min(lo, r.alt.target!); hi = Math.max(hi, r.alt.target!); }
  const t0 = r.path[0][0], t1 = r.path[r.path.length - 1][0];
  const x = (t: number) => pad + ((Math.min(Math.max(t, t0), t1) - t0) / (t1 - t0 || 1)) * (w - 2 * pad);
  const y = (p: number) => pad + ((hi - p) / (hi - lo || 1)) * (h - 2 * pad);
  const cut = Date.parse(r.cuts[0].ts) / 1000;
  const line = (ps: [number, number][]) => ps.map(([t, p]) => `${x(t).toFixed(1)},${y(p).toFixed(1)}`).join(" ");
  const join: [number, number] = [cut, r.cuts[0].price];
  return {
    before: line([...r.path.filter((p) => p[0] <= cut), join]), after: line([join, ...r.path.filter((p) => p[0] > cut)]),
    x, y, stop, target,
  };
}
