import { describe, expect, it } from "vitest";
import { searchMap, usd } from "./search";
import type { SearchCell } from "./types";

const cell = (family: string, timeframe: string, over: Partial<SearchCell> = {}): SearchCell => ({
  family, title: family, timeframe, variants: 10, tried: true, profitable: 1, qualified: 0, exams: 0, found: 0, ...over });

describe("searchMap", () => {
  it("puts timeframes in order, leaves holes and shows families with finds first", () => {
    const m = searchMap([cell("a", "4h"), cell("a", "30m"), cell("b", "1d", { found: 1 }), cell("c", "4h", { qualified: 5 })]);
    expect(m.tfs).toEqual(["30m", "4h", "1d"]);
    expect(m.rows.map((r) => r.title)).toEqual(["b", "c", "a"]);
    expect(m.rows[0].cells.map((c) => c?.timeframe ?? null)).toEqual([null, null, "1d"]);
  });
});

describe("usd", () => {
  it("shortens", () => expect([usd(950), usd(12_300), usd(1_250_000), usd(3.4e9)]).toEqual(["950", "12 тыс", "1,3 млн", "3,4 млрд"]));
});
