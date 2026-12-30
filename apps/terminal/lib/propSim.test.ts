import { describe, expect, it } from "vitest";
import { currentVariant, daysText, share, spreadText } from "./propSim";
import type { PropReport } from "./types";

describe("propSim", () => {
  it("rounds shares without hiding rare outcomes", () => {
    expect(share(1, 700)).toBe("<1%");
    expect(share(699, 700)).toBe(">99%");
    expect(share(0, 700)).toBe("0%");
    expect(share(700, 700)).toBe("100%");
    expect(share(0, 0)).toBe("—");
  });
  it("gives the lowest and highest replay", () => {
    expect(spreadText([0.0664, 0.156, 0.416])).toBe("7% до 42%");
    expect(spreadText([0, 0.004], "–")).toBe("0%–<1%");
  });
  it("declines days", () => {
    expect([1, 3, 11, 21, 45].map(daysText)).toEqual(["1 день", "3 дня", "11 дней", "21 день", "45 дней"]);
    expect(daysText(null)).toBe("—");
  });
  it("picks the size the prop account runs with", () => {
    const r = (size_mult: number) => ({ size_mult, variants: [{ size: 0.5 }, { size: 1 }] }) as unknown as PropReport;
    expect(currentVariant(r(0.5))?.size).toBe(0.5);
    expect(currentVariant(r(3))?.size).toBe(1);
  });
});
