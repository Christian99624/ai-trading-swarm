"use client";

import { create } from "zustand";

/**
 * Terminal window sizes the person sets by dragging the gaps between windows. Kept in this browser.
 *
 * Desktop: the side rail width and the bottom panel height are pixels (null = default); charts are shares of the
 * chart area, per grid size, and every row has its own column shares. Phones stack windows, so there each one has
 * its own height in pixels.
 */
export interface Layout {
  side: number | null;
  bottom: number | null;
  rows: Record<string, number[]>;
  cols: Record<string, number[][]>;
  phoneBottom: number | null;
  phonePanes: Record<string, (number | null)[]>;
  /** The left menu shows icons only. */
  navMini: boolean;
}

/** [rows, columns] of each desktop chart grid. */
export const GRIDS: Record<number, [number, number]> = { 1: [1, 1], 2: [1, 2], 4: [2, 2], 6: [2, 3], 8: [2, 4] };

export const GAP = 12;
export const SIDE = { def: 320, min: 240 };
/** 44px leaves just the tabs of the bottom panel visible. */
export const BOTTOM = { def: 240, min: 44 };
/** The least the chart area is squeezed to by the side rail and the bottom panel. */
export const CHARTS_MIN = { w: 360, h: 180 };
export const PANE_MIN = { w: 150, h: 90 };
export const PHONE_MIN = { pane: 200, bottom: 120 };

const KEY = "swarm.layout.v1";
export const EMPTY: Layout = { side: null, bottom: null, rows: {}, cols: {}, phoneBottom: null, phonePanes: {}, navMini: false };

export const clamp = (v: number, min: number, max: number) => Math.max(min, Math.min(Math.max(min, max), v));
export const even = (n: number): number[] => Array(n).fill(1 / n);

/** Move the border between shares i and i+1 by `delta`; the other windows keep their size. */
export function moveBorder(shares: number[], i: number, delta: number, min: number): number[] {
  const pair = shares[i] + shares[i + 1];
  const least = Math.min(min, pair / 2);
  const a = clamp(shares[i] + delta, least, pair - least);
  return shares.map((s, j) => (j === i ? a : j === i + 1 ? pair - a : s));
}

const px = (v: unknown) => (typeof v === "number" && Number.isFinite(v) && v > 0 ? v : null);
const isShares = (v: unknown, n: number): v is number[] =>
  Array.isArray(v) && v.length === n && v.every((x) => px(x) !== null) && Math.abs(v.reduce((a, b) => a + b, 0) - 1) < 0.01;

/** Saved layout with anything unusable dropped, so a broken entry falls back to the default size. */
export function parseLayout(raw: string | null): Layout {
  let v: Partial<Layout> | null = null;
  try { v = JSON.parse(raw ?? "null"); } catch { /* ignore */ }
  if (!v || typeof v !== "object") return EMPTY;
  const out: Layout = { ...EMPTY, side: px(v.side), bottom: px(v.bottom), phoneBottom: px(v.phoneBottom), navMini: v.navMini === true,
    rows: {}, cols: {}, phonePanes: {} };
  for (const [n, [r, c]] of Object.entries(GRIDS)) {
    const rows = v.rows?.[n], cols = v.cols?.[n], phone = v.phonePanes?.[n];
    if (isShares(rows, r)) out.rows[n] = rows;
    if (Array.isArray(cols) && cols.length === r && cols.every((x) => isShares(x, c))) out.cols[n] = cols;
    if (Array.isArray(phone)) out.phonePanes[n] = phone.slice(0, Number(n)).map(px);
  }
  return out;
}

interface LayoutState extends Layout {
  load: () => void;
  /** Change sizes on screen; `save` stores them (called when a drag ends). */
  set: (p: Partial<Layout>) => void;
  save: () => void;
  reset: (phone: boolean) => void;
}

export const useLayout = create<LayoutState>((set, get) => ({
  ...EMPTY,
  load: () => { try { set(parseLayout(localStorage.getItem(KEY))); } catch { /* private mode */ } },
  set: (p) => set(p),
  save: () => {
    const { side, bottom, rows, cols, phoneBottom, phonePanes, navMini } = get();
    try { localStorage.setItem(KEY, JSON.stringify({ side, bottom, rows, cols, phoneBottom, phonePanes, navMini })); } catch { /* private mode */ }
  },
  reset: (phone) => {
    set(phone ? { phoneBottom: null, phonePanes: {} } : { side: null, bottom: null, rows: {}, cols: {} });
    get().save();
  },
}));

/** Whether any window size differs from the default sizes on this kind of screen. */
export const isCustom = (l: Layout, phone: boolean) => phone
  ? l.phoneBottom !== null || Object.values(l.phonePanes).some((p) => p.some((h) => h !== null))
  : l.side !== null || l.bottom !== null || Object.keys(l.rows).length > 0 || Object.keys(l.cols).length > 0;
