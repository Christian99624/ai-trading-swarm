import { describe, expect, it } from "vitest";
import { hlStops, hyroStops, mainStops, stopsRisk, stopsTone, stopsWarning } from "./stops";
import type { HlStatus, HyroStatus, Portfolio, Position, RiskOverview } from "./types";

const acc = { equity: 1000, base: 1000, used: 0, limit: 0.05, floor: 800 };
const leg = (o = {}) => ({ long: true, qty: 1, mark: 100, stop: 90, ...o });

describe("stopsRisk", () => {
  it("adds up mark-to-stop losses of longs and shorts", () => {
    const r = stopsRisk([leg(), leg({ long: false, stop: 120 })], acc);
    expect([r.loss, r.after, r.pct, r.over]).toEqual([30, 970, 0.03, null]);
  });
  it("counts what is already lost today against the daily limit", () => {
    expect(stopsRisk([leg({ qty: 3 })], { ...acc, used: 0.02 }).over).toBe("day");
    expect(stopsRisk([leg({ qty: 3 })], { ...acc, used: 0.01 }).over).toBe(null);
  });
  it("names the total limit when that one is reached", () => {
    expect(stopsRisk([leg()], { ...acc, floor: 995 }).over).toBe("total");
  });
  it("does not hide a position without a stop", () => {
    const r = stopsRisk([leg({ stop: null })], acc);
    expect([r.loss, r.noStop, stopsTone(r)]).toEqual([0, 1, "bad"]);
    expect(stopsWarning("main", r, "0")).toContain("без стопа 1");
  });
  it("a flat account over its limit today is not a stops warning", () => {
    expect(stopsRisk([], { ...acc, used: 0.06 }).over).toBe(null);
  });
});

const risk = { gauges: [{ name: "daily_loss", limit: "0.05" }, { name: "drawdown", limit: "0.3" }] } as RiskOverview;

it("main account: live size and mark, stop from the positions list", () => {
  const pf = { equity: "50000", day_start_equity: "50000", equity_peak: "52000",
    positions: { "bybit:SOLUSDT": { qty: "-100", mark: "100", avg_entry: "110" }, "bybit:ARBUSDT": { qty: "0", mark: "1", avg_entry: "1" } } } as unknown as Portfolio;
  const pos = [{ venue: "bybit", symbol: "SOLUSDT", stop_loss: "177.5" }] as Position[];
  const r = mainStops(pf, pos, risk)!;
  expect([r.positions, r.loss, r.pct, r.over]).toEqual([1, 7750, 0.155, "day"]);
  expect(mainStops(pf, [], risk)).toMatchObject({ positions: 0, noStop: 0 }); // not in the list yet: unknown, no alarm
  expect(stopsWarning("main", r, "−7 750 USDT")).toBe("Демо: если сработают все стопы, потеря 15.5% (−7 750 USDT) при дневном лимите 5.0%");
});

it("prop: shares of the challenge balance, trailing from the day's peak", () => {
  const h = { enabled: true, ok: true, equity: "5000", rules: { initial: "5000", daily_pct: "0.05", max_pct: "0.1", daily_mode: "trailing" },
    day: { start: "4950", peak: "5100" }, floors: { max: "4500" },
    positions: [{ symbol: "SOLUSDT", side: "Buy", size: "10", mark: "100", stop_loss: "84", managed: true }] } as unknown as HyroStatus;
  expect(hyroStops(h)).toMatchObject({ loss: 160, used: 0.02, over: "day" });
  expect(hyroStops({ ...h, ok: false })).toBe(null); // unknown, not zero
});

it("hyperliquid: shares of the balance at the day's start", () => {
  const h = { enabled: true, ok: true, equity: "100", base: "100", floor: "75", daily_loss_pct: "25", max_loss_pct: "25", day: { start: "100", floor: "75", hit: false },
    positions: [{ symbol: "AVAXUSDT", side: "Sell", size: "2", mark: "10", stop_loss: "12", managed: true }] } as unknown as HlStatus;
  expect(hlStops(h)).toMatchObject({ loss: 4, pct: 0.04, limit: 0.25, over: null });
});
