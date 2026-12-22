import { describe, expect, it } from "vitest";
import { connected, rank } from "./rating";
import type { RatedStrategy, Trading } from "./siteApi";

const s = (code: string, trades: number, ret: number, dd: number, year: number | null = null): RatedStrategy => ({
  code, name: code, timeframe: null, sides: null, demo: { trades, wins: 0, return_pct: ret, drawdown_pct: dd },
  history: year === null ? null : { trades: 100, since: null, year_pct: year, drawdown_pct: 10 },
});
const items = [s("lucky", 2, 9, 0, -5), s("a", 20, 3, 4), s("b", 12, 5, 6, 12), s("c", 15, -1, 2, 30), s("new", 0, 0, 0)];
const order = (by: Parameters<typeof rank>[1]) => rank(items, by, 10).map((r) => `${r.place ?? "-"}${r.s.code}`);

describe("rank", () => {
  it("gives no place to a strategy with few trades, however good", () => expect(order("demo")).toEqual(["1b", "2a", "3c", "-lucky", "-new"]));
  it("by drawdown, smallest first", () => expect(order("drawdown")).toEqual(["1c", "2a", "3b", "-lucky", "-new"]));
  it("by history", () => expect(order("history")).toEqual(["1c", "2b", "3lucky", "-a", "-new"]));
});

it("nothing is connected while trading is off", () => {
  const t = (on: boolean, chosen: string[] | null) => ({ on, chosen }) as Trading;
  expect([connected(t(false, null), "a"), connected(t(true, null), "a"), connected(t(true, ["b"]), "a"), connected(t(true, ["a"]), "a")])
    .toEqual([false, true, false, true]);
});
