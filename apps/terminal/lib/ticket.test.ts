import { describe, expect, it } from "vitest";
import { inFilter } from "./logFilter";
import { offset, plain, plan, type TicketInput } from "./ticket";

const base: TicketInput = { side: "buy", type: "limit", price: "100000", stop: "99000", take: "102000", riskPct: 0.5, mark: 100100,
  equity: 50000, maxLeverage: 5, lot: "0.001", minQty: 0.001, feeTaker: 0.0005, feeMaker: 0.0002 };

describe("order ticket", () => {
  it("sizes from the risk and counts fees", () => {
    const p = plan(base);
    expect(p.error).toBeNull();
    expect(p.qty).toBe("0.250"); // 250 USDT of risk / 1000 per coin
    expect(p.loss).toBeCloseTo(-(250 + 5 + 12.375));
    expect(p.gain).toBeCloseTo(500 - 5 - 12.75);
    expect(p.rr).toBeCloseTo(2);
  });
  it("refuses what the Risk Engine would refuse", () => {
    expect(plan({ ...base, stop: "" }).error).toContain("стоп");
    expect(plan({ ...base, stop: "100500" }).error).toContain("ниже");
    expect(plan({ ...base, side: "sell" }).error).toContain("выше");
    expect(plan({ ...base, take: "99500" }).error).toContain("тейк");
    expect(plan({ ...base, price: "98000", stop: "97000" }).error).toContain("1%");
    expect(plan({ ...base, mark: null }).error).toContain("цены");
    expect(plan({ ...base, equity: 10 }).error).toContain("минимального");
  });
  it("allows no take, caps leverage, reads a comma", () => {
    expect(plan({ ...base, take: "" })).toMatchObject({ gain: null, rr: null, error: null });
    const tight = plan({ ...base, stop: "99990" });
    expect(tight.capped).toBe(true);
    expect(tight.notional).toBeLessThanOrEqual(250000);
    expect(plain("101 330,5")).toBe("101330.5");
    expect(offset(100000.03, -1, "0.10")).toBe("99000");
  });
});

describe("journal filter", () => {
  it("shows entries with orders and a refused order under risk too", () => {
    expect(inFilter({ kind: "agent", tone: "up", trade: true }, "trades")).toBe(true);
    expect(inFilter({ kind: "agent", tone: "up" }, "trades")).toBe(false);
    expect(inFilter({ kind: "order", tone: "down" }, "risk")).toBe(true);
    expect(inFilter({ kind: "order", tone: "up" }, "risk")).toBe(false);
    expect(inFilter({ kind: "bot", tone: "dim" }, "agents")).toBe(true);
  });
});
