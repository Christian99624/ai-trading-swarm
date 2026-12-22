import { describe, expect, it } from "vitest";
import { hourLabel, plural, shiftWeek, weekTitle } from "./weekly";

describe("weekly report labels", () => {
  it("moves by whole weeks across a year and a clock change", () => {
    expect(shiftWeek("2026-12-28", 1)).toBe("2027-01-04");
    expect(shiftWeek("2026-10-26", -1)).toBe("2026-10-19");
  });
  it("names the week", () => {
    expect(weekTitle("2026-12-14", "2026-12-20")).toBe("14–20 декабря 2026");
    expect(weekTitle("2026-12-28", "2027-01-03")).toBe("28 декабря – 3 января 2027");
  });
  it("labels hours and counts", () => {
    expect(hourLabel(23)).toBe("23:00–00:00");
    expect([1, 3, 5, 11, 12, 21, 22].map((n) => plural(n, "сделка", "сделки", "сделок")))
      .toEqual(["сделка", "сделки", "сделок", "сделок", "сделок", "сделка", "сделки"]);
  });
});
