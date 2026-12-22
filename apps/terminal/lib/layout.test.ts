import { describe, expect, it } from "vitest";
import { EMPTY, even, isCustom, moveBorder, parseLayout } from "./layout";

describe("moveBorder", () => {
  it("resizes only the two neighbours and keeps the total", () => {
    const s = moveBorder([0.25, 0.25, 0.25, 0.25], 1, 0.1, 0.05);
    expect(s[0]).toBe(0.25);
    expect(s[3]).toBe(0.25);
    expect(s[1]).toBeCloseTo(0.35);
    expect(s[2]).toBeCloseTo(0.15);
  });
  it("stops at the minimum on both sides", () => {
    expect(moveBorder([0.5, 0.5], 0, 9, 0.2)[1]).toBeCloseTo(0.2);
    expect(moveBorder([0.5, 0.5], 0, -9, 0.2)[0]).toBeCloseTo(0.2);
  });
  it("still works when the screen is too small for two minimums", () => {
    expect(moveBorder([0.5, 0.5], 0, 0.3, 0.8)).toEqual([0.5, 0.5]);
  });
});

describe("parseLayout", () => {
  it("restores what was saved", () => {
    const l = { ...EMPTY, side: 400, rows: { 4: [0.7, 0.3] }, cols: { 4: [[0.6, 0.4], even(2)] }, phonePanes: { 2: [null, 300] }, navMini: true };
    expect(parseLayout(JSON.stringify(l))).toEqual(l);
  });
  it("drops broken values", () => {
    expect(parseLayout("{oops")).toEqual(EMPTY);
    expect(parseLayout(JSON.stringify({ side: "x", bottom: -5, rows: { 4: [0.9, 0.9] }, cols: { 4: [[1]] } }))).toEqual(EMPTY);
  });
});

it("isCustom looks at the current kind of screen only", () => {
  expect(isCustom(EMPTY, false)).toBe(false);
  expect(isCustom({ ...EMPTY, side: 400 }, false)).toBe(true);
  expect(isCustom({ ...EMPTY, side: 400 }, true)).toBe(false);
});
