import { describe, expect, it } from "vitest";
import { altEnd, howClosed, plot } from "./handsOff";

const T = "2026-12-22T17:17:00Z", at = Date.parse(T) / 1000;
const alt = { status: "done", reason: "stop", text: "", own: false, price: 110, at: null, net: 0, r: 0, stop: 110, target: 10 } as const;

describe("hands-off labels", () => {
  it("names whole, stepwise and partial closes", () => {
    const cut = (...shares: number[]) => ({ closed_at: T, cuts: shares.map((share) => ({ ts: T, price: 1, share })) });
    expect(howClosed(cut(1))).toBe("закрыта целиком");
    expect(howClosed(cut(0.25, 0.375, 0.375))).toBe("закрыта частями");
    expect(howClosed(cut(0.5))).toBe("закрыто 50%");
  });
  it("names the end without the person", () => {
    expect(altEnd({ alt })).toBe("стоп");
    expect(altEnd({ alt: { ...alt, status: "running", reason: null } })).toBe("ещё шла бы");
    expect(altEnd({ alt: { ...alt, status: "no_data", reason: null } })).toBe("нет свечей");
  });
});

describe("hands-off chart", () => {
  const row = { entry: 100, cuts: [{ ts: T, price: 95, share: 1 }], alt,
    path: [[at - 600, 100], [at - 300, 97], [at + 300, 104], [at + 600, 110]] as [number, number][] };
  it("splits the line at the first close and drops a far target", () => {
    const p = plot(row, 400, 200)!;
    expect(p.before.split(" ")).toHaveLength(3);
    expect(p.after.split(" ")).toHaveLength(3);
    expect(p.before.split(" ").at(-1)).toBe(p.after.split(" ")[0]);
    expect([p.stop, p.target]).toEqual([true, false]);
    expect(p.y(110)).toBeLessThan(p.y(95));
  });
  it("needs a path", () => expect(plot({ ...row, path: [] }, 400, 200)).toBeNull());
});
