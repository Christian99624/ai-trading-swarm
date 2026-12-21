/**
 * Stop-loss / take-profit maths for the draggable lines on the chart.
 *
 * Money is shown as on Bybit: price move × quantity (gross). `net` also takes off the fees already paid on entry
 * and the taker fee of the exit (both SL and TP on Bybit close with a market order).
 */
import type { Position } from "./types";

export type LevelKind = "sl" | "tp";

/** Gross PnL in USDT if the position closes at `price`. */
export function pnlAt(p: Pick<Position, "side" | "qty" | "avg_entry">, price: number): number {
  const qty = Math.abs(Number(p.qty));
  const dir = p.side === "buy" ? 1 : -1;
  return (price - Number(p.avg_entry)) * qty * dir;
}

/** PnL after fees: entry fees already paid + taker fee on the exit notional. */
export function netPnlAt(p: Pick<Position, "side" | "qty" | "avg_entry" | "fees">, price: number,
  feeTaker: number): number {
  return pnlAt(p, price) - Number(p.fees || 0) - Math.abs(Number(p.qty)) * price * feeTaker;
}

/** Price move from entry in %, signed so that a profit is positive. */
export function movePct(p: Pick<Position, "side" | "avg_entry">, price: number): number {
  const e = Number(p.avg_entry);
  return ((price - e) / e) * 100 * (p.side === "buy" ? 1 : -1);
}

/** Round to the instrument tick (string tick like "0.10"). */
export function toTick(price: number, tick: string | number | undefined): number {
  const t = Number(tick);
  if (!(t > 0)) return price;
  const decimals = (String(tick).split(".")[1] ?? "").replace(/0+$/, "").length;
  return Number((Math.round(price / t) * t).toFixed(decimals));
}

/**
 * Keep a dragged level on its valid side of the current price: a stop must stay on the losing side
 * (the gateway rejects anything else), a take-profit on the winning side (else Bybit rejects it).
 * `gap` is the minimal distance from the mark as a fraction (0.05% by default).
 */
export function clampLevel(kind: LevelKind, side: Position["side"], price: number, mark: number,
  gap = 0.0005): number {
  if (!(mark > 0)) return price;
  const below = (kind === "sl") === (side === "buy"); // long SL and short TP live below the price
  const lo = mark * (1 + gap), hi = mark * (1 - gap);
  return below ? Math.min(price, hi) : Math.max(price, lo);
}

/** Default new take-profit when a position has none: 2R from entry if there is a stop, else 2%. */
export function defaultTp(p: Pick<Position, "side" | "avg_entry" | "stop_loss">): number {
  const e = Number(p.avg_entry);
  const risk = p.stop_loss ? Math.abs(e - Number(p.stop_loss)) : e * 0.01;
  return p.side === "buy" ? e + 2 * risk : e - 2 * risk;
}

/** Default new stop when a position has none: 1% from entry. */
export function defaultSl(p: Pick<Position, "side" | "avg_entry">): number {
  const e = Number(p.avg_entry);
  return p.side === "buy" ? e * 0.99 : e * 1.01;
}

/** Whole USDT with a sign and thin thousands separators: "−250", "+1 000". */
export function money(v: number): string {
  const r = Math.round(v);
  const s = Math.abs(r).toLocaleString("ru-RU").replace(/\s/g, " ");
  return (r > 0 ? "+" : r < 0 ? "−" : "") + s;
}

/** Text on the line itself, e.g. "SL −250 USDT" / "TP +1 000 USDT". */
export function levelTitle(kind: LevelKind, p: Pick<Position, "side" | "qty" | "avg_entry">, price: number): string {
  return `${kind === "sl" ? "SL" : "TP"} ${money(pnlAt(p, price))} USDT`;
}
