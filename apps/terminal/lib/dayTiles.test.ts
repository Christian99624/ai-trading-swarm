import { expect, it } from "vitest";
import { dayTiles } from "./dayTiles";

const now = new Date("2026-12-22T00:30:00Z");

it("ends today with the live figure and leaves gaps empty", () => {
  const t = dayTiles([{ date: "2026-12-20", change: -50 }, { date: "2026-12-22", change: 1 }], 100, now, 4);
  expect(t.map((x) => [x.date, x.change])).toEqual([["2026-12-19", null], ["2026-12-20", -50], ["2026-12-21", null], ["2026-12-22", 100]]);
  expect(t.map((x) => x.strength)).toEqual([12, 26, 12, 40]);
  expect(t.at(-1)!.today).toBe(true);
});

it("has a tile for every day before anything loads", () => {
  expect(dayTiles([], null, now, 28)).toHaveLength(28);
});
