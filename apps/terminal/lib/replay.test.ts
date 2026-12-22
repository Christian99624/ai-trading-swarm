import { describe, expect, it } from "vitest";
import { barOf, filterTrades, levelsByBar, resultAt, startBar, tagStats } from "./replay";
import type { Candle, Position, TradeNote, TradeReplay } from "./types";

const T0 = Date.UTC(2026, 11, 20, 10) / 1000;
const iso = (min: number) => new Date((T0 + min * 60) * 1000).toISOString();
const candles: Candle[] = Array.from({ length: 20 }, (_, i) => (
  { time: T0 + i * 60, open: 100, high: 101, low: 99, close: 100 + i, volume: 1 }));

const d = {
  trade: { side: "buy", qty: "2", avg_entry: "106", exit_price: "112", opened_at: iso(6.5), closed_at: iso(12.2),
    first_stop: "103", first_target: "120" },
  candles, bar_s: 60,
  events: [{ ts: iso(6.4), kind: "signal" }, { ts: iso(6.5), kind: "entry" }, { ts: iso(9.1), kind: "stop", price: "107" },
    { ts: iso(12.2), kind: "exit" }],
} as unknown as TradeReplay;

describe("trade replay", () => {
  it("puts an event on the candle it happened in", () => {
    expect(barOf(iso(6.5), candles)).toBe(6);
    expect(barOf(iso(-100), candles)).toBe(0);
    expect(barOf(iso(500), candles)).toBe(19);
  });
  it("shows levels only while the trade is open and moves the stop when it was moved", () => {
    const l = levelsByBar(d);
    expect(l[5].entry).toBeNull();
    expect(l[6]).toEqual({ entry: 106, stop: 103, target: 120 });
    expect(l[8].stop).toBe(103);
    expect(l[9].stop).toBe(107);
    expect(l[12].stop).toBe(107);
    expect(l[13].stop).toBeNull();
  });
  it("counts the running result and freezes it at the exit", () => {
    expect(resultAt(d, 5)).toBeNull();
    expect(resultAt(d, 9)).toEqual({ usdt: 6, r: 1 });
    expect(resultAt(d, 12)).toEqual({ usdt: 12, r: 2 });
    expect(resultAt(d, 19)).toEqual({ usdt: 12, r: 2 });
  });
  it("starts a little before the signal", () => expect(startBar(d)).toBe(1));
});

describe("tags", () => {
  const p = (id: string, net_pnl: string, r_multiple: string | null, symbol = "BTCUSDT") =>
    ({ id, net_pnl, r_multiple, symbol, source: "x" }) as Position;
  const n = (note: string, ...tags: string[]): TradeNote => ({ note, tags, updated_at: null });
  const trades = [p("1", "10", "1"), p("2", "-30", "-1"), p("3", "-5", null, "ETHUSDT"), p("4", "7", "0.5")];
  const notes = { 1: n("", "A"), 2: n("поспешил", "A", "B"), 3: n("", "B") };
  it("sums trades per tag, the most expensive first", () => {
    expect(tagStats(trades, notes)).toEqual([
      { tag: "B", trades: 2, wins: 0, pnl: -35, r: -1 }, { tag: "A", trades: 2, wins: 1, pnl: -20, r: 0 }]);
  });
  it("filters by tag, text and result", () => {
    const ids = (f: Partial<Parameters<typeof filterTrades>[2]>) =>
      filterTrades(trades, notes, { query: "", tag: "", show: "all", ...f }).map((t) => t.id);
    expect(ids({ tag: "B" })).toEqual(["2", "3"]);
    expect(ids({ query: "ПОСПЕШ" })).toEqual(["2"]);
    expect(ids({ query: "eth", show: "loss" })).toEqual(["3"]);
    expect(ids({ show: "bare" })).toEqual(["4"]);
  });
});
