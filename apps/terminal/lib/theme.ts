/** Light fintech palette: one place for colours that canvas charts and SVGs need as literals (CSS uses the same values). */
export const C = {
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
} as const;

/** "rgba(r,g,b,a)" for a "#rrggbb" colour. */
export function alpha(hex: string, a: number): string {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}
