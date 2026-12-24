import { describe, expect, it } from "vitest";
import { daysWord, healthState, lostExchanges, type HealthInfo, type HealthState } from "./notify";

const info = (exchange: HealthState, key: HealthState, stale = false): HealthInfo => ({
  ts: "2026-12-23T10:27:00Z", stale, services: [],
  exchanges: [{ id: "demo", name: "Bybit, демо", state: exchange, detail: "", since: null }],
  keys: [{ id: "demo", name: "Bybit, демо", state: key, until: null, days: null }],
});

describe("health", () => {
  it("shows the worst state", () => {
    expect(healthState(null)).toBe("ok");
    expect(healthState(info("ok", "ok"))).toBe("ok");
    expect(healthState(info("ok", "warn"))).toBe("warn");
    expect(healthState(info("down", "warn"))).toBe("down");
    expect(healthState(info("ok", "ok", true))).toBe("down");
  });
  it("names an exchange once and only for a fresh, reported failure", () => {
    const h = info("down", "ok");
    h.exchanges.push({ ...h.exchanges[0], id: "prop", name: "Bybit, проп" });
    expect(lostExchanges(h)).toEqual(["BYBIT"]);
    expect(lostExchanges(info("warn", "ok"))).toEqual([]);
    expect(lostExchanges(info("down", "ok", true))).toEqual([]);
  });
  it("declines days", () => {
    expect([1, 3, 11, 14, 21, 84].map(daysWord)).toEqual(["1 день", "3 дня", "11 дней", "14 дней", "21 день", "84 дня"]);
  });
});
