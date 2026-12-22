"use client";

import { ColorType } from "lightweight-charts";
import { flushSync } from "react-dom";
import { create } from "zustand";
import { crossfade } from "./motion";

/**
 * Colours that canvas charts and SVGs need as literals. CSS uses the same values through variables
 * (app/globals.css: :root for light, html[data-theme="dark"] for dark).
 */
const LIGHT = {
  bg: "#f4f6fa",
  panel: "#ffffff",
  chart: "#ffffff",
  grid: "#eef1f6",
  line: "#e9ecf2",
  dim: "#8a93a6",
  muted: "#6b7488",
  text: "#0f1729",
  accent: "#1f5cff",
  up: "#0f9d58",
  down: "#e5383b",
  warn: "#c77700",
  upVol: "#0f9d5833",
  downVol: "#e5383b33",
};

const DARK: typeof LIGHT = {
  bg: "#0b0f17",
  panel: "#121826",
  chart: "#121826",
  grid: "#1b2232",
  line: "#232c3d",
  dim: "#7d879b",
  muted: "#94a0b6",
  text: "#e6eaf2",
  accent: "#5b85ff",
  up: "#22c07a",
  down: "#f0505a",
  warn: "#e8a33a",
  upVol: "#22c07a38",
  downVol: "#f0505a38",
};

export type Theme = "light" | "dark";
export type Palette = typeof LIGHT;

/** The palette of the current theme. A live binding: importers always read the current one. */
export let C: Palette = LIGHT;

export { THEME_KEY } from "./themeBoot";
import { THEME_KEY } from "./themeBoot";

interface ThemeState { theme: Theme; setTheme: (t: Theme) => void; toggle: () => void }

export const useTheme = create<ThemeState>((set, get) => ({
  theme: "light",
  setTheme: (theme) => crossfade(() => {
    C = theme === "dark" ? DARK : LIGHT;
    document.documentElement.dataset.theme = theme;
    document.documentElement.style.colorScheme = theme;
    try { localStorage.setItem(THEME_KEY, theme); } catch { /* private mode */ }
    flushSync(() => set({ theme }));
  }),
  toggle: () => get().setTheme(get().theme === "dark" ? "light" : "dark"),
}));

/** Pick up the theme the inline script in layout.tsx already put on <html> (no flash on load). */
export function initTheme(): void {
  const t = document.documentElement.dataset.theme === "dark" ? "dark" : "light";
  C = t === "dark" ? DARK : LIGHT;
  useTheme.setState({ theme: t });
}

/** Background, text, grid and borders for a lightweight-charts chart in the current theme. */
export function chartColors() {
  return {
    layout: { background: { type: ColorType.Solid, color: C.chart }, textColor: C.dim },
    grid: { vertLines: { color: C.grid }, horzLines: { color: C.grid } },
    rightPriceScale: { borderColor: C.line },
    timeScale: { borderColor: C.line },
  };
}

/** "rgba(r,g,b,a)" for a "#rrggbb" colour. */
export function alpha(hex: string, a: number): string {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}
