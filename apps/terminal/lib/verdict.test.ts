import { describe, expect, it } from "vitest";
import type { DecisionSummary, Order, Position } from "./types";
import { coinVerdict, explain } from "./verdict";

const dec = (o: Partial<DecisionSummary>) => ({ id: "d1", ts: "2026-12-22T08:00:00Z", symbol: "BTCUSDT", status: "no_trade",
  summary: "", client_order_id: null, steps: [], ...o }) as DecisionSummary;
const step = (agent: string, stance: "long" | "short" | "neutral" | "block" | "info") => ({ agent, stance, confidence: 1 });

describe("coin verdict", () => {
  it("says who refused and why", () => {
    expect(explain("вето session: часы 04–12 UTC")).toBe("Session Agent запретил вход: часы 04–12 UTC");
    expect(explain("вето risk_manager: вето: R:R 1.1")).toBe("Risk Manager запретил вход: R:R 1.1");
    expect(explain("слабый консенсус 0.19 < 0.45")).toContain("0.19, для входа нужно 0.45");
    expect(explain("нет сетапа: нет сетапа на закрытой свече")).toBe("нет точки входа на последней закрытой свече");
    expect(explain("что-то новое")).toBe("что-то новое");
  });
  it("uses the latest decision of this coin and leaves INFO out of the votes", () => {
    const v = coinVerdict("BTCUSDT", [
      dec({ id: "old", ts: "2026-12-22T07:55:00Z" }),
      dec({ id: "new", summary: "вето session: x", steps: [step("entry", "long"), step("scalper", "short"), step("hedge", "info"), step("session", "block")] }),
      dec({ id: "eth", ts: "2026-12-22T09:00:00Z", symbol: "ETHUSDT" }),
    ], [], []);
    expect([v.decisionId, v.label, v.tone]).toEqual(["new", "нет сделки", "warn"]);
    expect(v.votes).toEqual({ long: 1, short: 1, neutral: 0, veto: 1 });
  });
  it("explains the entry, not the latest round, while a position is open", () => {
    const pos = { symbol: "BTCUSDT", side: "sell", source: "agent:orchestrator" } as Position;
    const v = coinVerdict("BTCUSDT", [dec({ id: "now" }), dec({ id: "in", ts: "2026-12-22T06:00:00Z", status: "executed", summary: "шорт" })], [pos], []);
    expect([v.decisionId, v.label, v.why]).toEqual(["in", "в позиции SHORT", "шорт"]);
    expect(coinVerdict("BTCUSDT", [dec({})], [{ ...pos, source: "manual" }], []).why).toBe("ручной ордер");
  });
  it("shows a resting limit and an unknown coin", () => {
    const o = { symbol: "BTCUSDT", side: "buy", client_order_id: "c", source: "manual" } as Order;
    expect(coinVerdict("BTCUSDT", [dec({})], [], [o]).label).toBe("лимит LONG ждёт");
    expect(coinVerdict("XRPUSDT", [], [], []).label).toBe("нет данных");
  });
});
