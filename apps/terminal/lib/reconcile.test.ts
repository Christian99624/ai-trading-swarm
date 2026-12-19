import { describe, expect, it } from "vitest";
import { reconcile } from "./reconcile";
import type { DecisionSummary, Position } from "./types";

const T0 = Date.parse("2026-12-18T12:00:00Z");
const iso = (min: number) => new Date(T0 + min * 60_000).toISOString();
const dec = (id: string, min: number, status: string, extra: Partial<DecisionSummary> = {}): DecisionSummary => ({
  id, ts: iso(min), venue: "bybit", symbol: "BTCUSDT", timeframe: "5m", status, side: "long", confidence: null,
  summary: "", strategy: null, client_order_id: null, closed_at: null, realized_pnl: null, r_multiple: null, steps: [],
  ...extra,
});
const pos = (id: string, open: number, close: number | null, extra: Partial<Position> = {}): Position => ({
  id, venue: "bybit", symbol: "BTCUSDT", side: "buy", qty: "1", avg_entry: "100", stop_loss: null, take_profit: null,
  realized_pnl: "50", fees: "5", opened_at: iso(open), closed_at: close == null ? null : iso(close), exit_price: null,
  close_reason: null, source: "agent", ...extra,
});
const now = T0 + 600 * 60_000;

describe("reconcile", () => {
  it("marks an 'executed' decision closed when its position closed", () => {
    const [d] = reconcile([dec("a", 0, "executed")], [], [pos("p", 1, 30)], now);
    expect(d.status).toBe("closed");
    expect(d.realized_pnl).toBe("45");
  });
  it("keeps a decision open while its position is open", () => {
    const [d] = reconcile([dec("a", 0, "executed")], [pos("p", 1, null)], [], now);
    expect(d.status).toBe("executed");
  });
  it("gives each position to one decision only", () => {
    const out = reconcile([dec("a", 0, "executed"), dec("b", 60, "executed")],
      [pos("p2", 61, null)], [pos("p1", 1, 30)], now);
    expect(out.map((d) => d.status)).toEqual(["closed", "executed"]);
  });
  it("expires a limit order that never filled", () => {
    const [d] = reconcile([dec("a", 0, "submitted")], [], [], now);
    expect(d.status).toBe("expired");
  });
  it("ignores positions on the other side or coin", () => {
    const [d] = reconcile([dec("a", 0, "executed")], [pos("p", 1, null, { side: "sell" }), pos("q", 1, null, { symbol: "ETHUSDT" })], [], now);
    expect(d.status).toBe("closed");
  });
});
