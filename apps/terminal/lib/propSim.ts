import type { PropReport, PropVariant } from "./types";

/** The variant the prop account trades with now. */
export const currentVariant = (r: PropReport): PropVariant | undefined =>
  r.variants.find((v) => v.size === r.size_mult) ?? r.variants.find((v) => v.size === 1);

/** Share as a whole percent; a small but real share never reads as 0, an incomplete one never as 100. */
export function share(n: number, of: number): string {
  if (!of) return "—";
  const p = (n / of) * 100;
  if (n > 0 && p < 1) return "<1%";
  if (n < of && p > 99) return ">99%";
  return `${Math.round(p)}%`;
}

export function plural(n: number, one: string, few: string, many: string): string {
  const a = Math.abs(n) % 100, b = a % 10;
  return a > 10 && a < 20 ? many : b === 1 ? one : b > 1 && b < 5 ? few : many;
}

export const daysText = (n: number | null | undefined) => (n == null ? "—" : `${n} ${plural(n, "день", "дня", "дней")}`);

/** Lowest and highest share of a variant's replays, as «7% до 42%». */
export const spreadText = (each: number[], sep = " до ") =>
  `${share(Math.min(...each) * 1e4, 1e4)}${sep}${share(Math.max(...each) * 1e4, 1e4)}`;
