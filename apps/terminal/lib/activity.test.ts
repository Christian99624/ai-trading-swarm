import { describe, expect, it } from "vitest";
import { addToRound, barOf, heartbeatText, newRound, reasonOf, roundText } from "./activity";

describe("activity journal", () => {
  it("groups decisions of one 5m close", () => {
    expect(barOf("2026-12-19T11:20:04Z")).toBe(barOf("2026-12-19T11:24:59Z"));
    expect(barOf("2026-12-19T11:20:04Z")).not.toBe(barOf("2026-12-19T11:25:01Z"));
  });

  it("names the reason", () => {
    expect(reasonOf("no_trade", "нет сетапа: нет сетапа на закрытой свече")).toBe("нет сетапа");
    expect(reasonOf("no_trade", "слабый консенсус 0.19 < 0.45")).toBe("слабый консенсус");
    expect(reasonOf("no_trade", "вето hedge: уже 2 позиции")).toBe("вето hedge");
    expect(reasonOf("submitted", "лонг breakout")).toBe("сделка");
  });

  it("counts each decision once and summarises the lab", () => {
    const r = newRound(barOf("2026-12-19T11:20:04Z"));
    const base = { ts: "2026-12-19T11:20:04Z", status: "no_trade", summary: "нет сетапа: x", strategy: null };
    expect(addToRound(r, { ...base, id: "1", symbol: "BTCUSDT", lab: { "sa_msb_ob_cf:asked": 1, "sa_msb_ob_cf:hold": 1 } })).toBe(true);
    expect(addToRound(r, { ...base, id: "1", symbol: "BTCUSDT" })).toBe(false);
    addToRound(r, { ...base, id: "2", symbol: "ZECUSDT", summary: "слабый консенсус 0.2 < 0.45", strategy: "breakout",
      lab: { "js_dual_thrust:asked": 1, "js_dual_thrust:hold": 1 } });
    const { text, tone } = roundText(r, 1);
    expect(text).toContain("проверено 2 монет");
    expect(text).toContain("breakout ZEC → слабый консенсус");
    expect(text).toContain("Lab: 2 стратегий, 2 проверок → ждут сетап 2");
    expect(text).toContain("Exit Agent: 1");
    expect(tone).toBe("warn");
  });

  it("writes the hourly lab report", () => {
    const t = heartbeatText({ "sa_msb_ob_cf:asked": 96, "sa_msb_ob_cf:hold": 95, "sa_msb_ob_cf:skip_ml_filter": 1 });
    expect(t).toBe("LAB ЗА ЧАС · sa_msb_ob_cf: проверок 96, ждут сетап 95, отсеял ML 1");
  });
});
