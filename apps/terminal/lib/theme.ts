/** Mono Scan palette: one place for colours that canvas charts and SVGs need as literals (CSS uses the same values). */
export const C = {
  bg: "#0b0b0b",
  panel: "#101010",
  chart: "#0e0e0e",
  grid: "#171717",
  line: "#1f1f1f",
  dim: "#6e6e6e",
  muted: "#9a9a9a",
  text: "#ededed",
  accent: "#8b6cff",
  up: "#7ee35a",
  down: "#ff6b6b",
  warn: "#f5c542",
  upVol: "#7ee35a33",
  downVol: "#ff6b6b33",
} as const;

/** "rgba(r,g,b,a)" for a "#rrggbb" colour. */
export function alpha(hex: string, a: number): string {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}
