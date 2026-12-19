import type { DecisionSummary, Position } from "./types";

/** Decision statuses that mean "an order went out and the trade may still be running". */
export const IN_FLIGHT = new Set(["submitted", "executed", "open"]);

const dir = (s: string | null | undefined) => (s === "long" || s === "buy" ? "buy" : s === "short" || s === "sell" ? "sell" : null);
const t = (s: string) => new Date(s).getTime();

/** How long before / after the decision a position may open and still belong to it (limit entries rest a while). */
const BEFORE_MS = 2 * 60_000;
const AFTER_MS = 2 * 3600_000;

/**
 * A decision's status is written by the agents service and can lag behind the account: the exit bookkeeping misses
 * a close when two decisions share a coin or a limit order never fills. The positions table is the truth, so every
 * in-flight decision is matched to the position it opened (same venue, coin and side, opened around the decision)
 * and takes that position's state: still open, or closed with its net PnL. A decision with no position at all after
 * the matching window has passed is shown as expired (the order never filled).
 */
export function reconcile(decisions: DecisionSummary[], open: Position[], closed: Position[], now = Date.now()): DecisionSummary[] {
  const all = [...open, ...closed];
  const claimed = new Set<string>();
  // Decisions already booked as closed own their position.
  for (const d of decisions) {
    if (d.status !== "closed" || !d.closed_at) continue;
    const p = closed.find((p) => p.venue === d.venue && p.symbol === d.symbol && p.closed_at
      && Math.abs(t(p.closed_at) - t(d.closed_at!)) < 5000 && !claimed.has(p.id));
    if (p) claimed.add(p.id);
  }
  const fixed = new Map<string, DecisionSummary>();
  for (const d of [...decisions].sort((a, b) => a.ts.localeCompare(b.ts))) {
    if (!IN_FLIGHT.has(d.status)) continue;
    const ts = t(d.ts);
    const side = dir(d.side);
    const p = all
      .filter((p) => !claimed.has(p.id) && p.venue === d.venue && p.symbol === d.symbol && (!side || p.side === side)
        && t(p.opened_at) >= ts - BEFORE_MS && t(p.opened_at) <= ts + AFTER_MS)
      .sort((a, b) => a.opened_at.localeCompare(b.opened_at))[0];
    if (p) {
      claimed.add(p.id);
      if (p.closed_at) {
        const net = p.net_pnl ?? String(Number(p.realized_pnl) - Number(p.fees));
        fixed.set(d.id, { ...d, status: "closed", closed_at: p.closed_at, realized_pnl: d.realized_pnl ?? net });
      } else if (d.status === "submitted") {
        fixed.set(d.id, { ...d, status: "executed" });
      }
      continue;
    }
    // No position of its own: still open only if the coin has a live position on that side (added to it).
    const live = open.some((p) => p.venue === d.venue && p.symbol === d.symbol && (!side || p.side === side));
    if (!live && now - ts > AFTER_MS) fixed.set(d.id, { ...d, status: d.status === "submitted" ? "expired" : "closed" });
    else if (!live && d.status === "executed" && now - ts > 10 * 60_000) fixed.set(d.id, { ...d, status: "closed" });
  }
  return decisions.map((d) => fixed.get(d.id) ?? d);
}
