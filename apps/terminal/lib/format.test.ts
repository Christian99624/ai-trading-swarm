import { describe, expect, it } from "vitest";
import { floorToLot, riskSize, signed } from "./format";

describe("format", () => {
  it("floors to lot size", () => {
    expect(floorToLot(0.0567, "0.001")).toBe("0.056");
    expect(floorToLot(12.9, "1")).toBe("12");
    expect(floorToLot(0.3, "0.1")).toBe("0.3");
  });
  it("matches risk engine sizing", () => {
    // 1% of 10k = 100 USDT, stop 2000 away -> 0.05
    expect(riskSize(10000, 0.01, 100000, 98000, "0.001")).toBe("0.050");
    expect(riskSize(10000, 0.01, 100, 100, "0.001")).toBe("0");
  });
  it("signs numbers", () => {
    expect(signed(1.5)).toBe("+1.50");
    expect(signed(-2)).toBe("-2.00");
  });
});
