import { describe, expect, it } from "vitest";
import { clampLevel, defaultTp, levelTitle, money, movePct, netPnlAt, pnlAt, toTick } from "./levels";

const long = { side: "buy" as const, qty: "0.5", avg_entry: "100000", fees: "27.5", stop_loss: "99500" };
const short = { side: "sell" as const, qty: "0.5", avg_entry: "100000", fees: "0", stop_loss: "100500" };

describe("levels", () => {
  it("pnl in USDT like Bybit: move × qty", () => {
    expect(pnlAt(long, 99500)).toBe(-250);
    expect(pnlAt(long, 102000)).toBe(1000);
    expect(pnlAt(short, 100500)).toBe(-250);
    expect(pnlAt(short, 98000)).toBe(1000);
  });
  it("net takes entry fees and exit taker fee", () => {
    expect(netPnlAt(long, 102000, 0.00055)).toBeCloseTo(1000 - 27.5 - 0.5 * 102000 * 0.00055, 6);
  });
  it("move % positive for profit", () => {
    expect(movePct(short, 98000)).toBeCloseTo(2);
    expect(movePct(long, 99000)).toBeCloseTo(-1);
  });
  it("clamps SL/TP to their side of the price", () => {
    expect(clampLevel("sl", "buy", 101000, 100000)).toBeLessThan(100000);
    expect(clampLevel("tp", "buy", 99000, 100000)).toBeGreaterThan(100000);
    expect(clampLevel("sl", "sell", 99000, 100000)).toBeGreaterThan(100000);
    expect(clampLevel("tp", "sell", 101000, 100000)).toBeLessThan(100000);
    expect(clampLevel("sl", "buy", 98000, 100000)).toBe(98000);
  });
  it("rounds to tick", () => {
    expect(toTick(99512.37, "0.10")).toBe(99512.4);
    expect(toTick(1.234567, "0.0001")).toBe(1.2346);
  });
  it("default TP is 2R", () => {
    expect(defaultTp(long)).toBe(101000);
  });
  it("titles", () => {
    expect(money(1000)).toBe("+1 000");
    expect(money(-250)).toBe("−250");
    expect(levelTitle("sl", long, 99500)).toBe("SL −250 USDT");
  });
});
