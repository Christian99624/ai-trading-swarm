import { describe, expect, it } from "vitest";
import { hlLimitFigures } from "./hlLimits";
import type { HlStatus } from "./types";

const st = { enabled: true, ok: true, equity: "100", base: "120", day: { start: "110", floor: "0", hit: false } } as HlStatus;
const f = { risk_pct: "4", daily_loss_pct: "25", max_loss_pct: "25", max_positions: "4", max_notional: "4" };

describe("hlLimitFigures", () => {
  it("turns percents into USDC", () => {
    expect(hlLimitFigures(f, st)).toEqual({ risk: 4, dayFloor: 82.5, floor: 90, size: 400, all: 16, allUsd: 16, fitStop: 4,
      overDaily: false, overTotal: false });
  });
  it("warns when all stops together reach a limit, and reads a comma", () => {
    const x = hlLimitFigures({ ...f, risk_pct: "6,5", daily_loss_pct: "20" }, st);
    expect([x.all, x.overDaily, x.overTotal]).toEqual([26, true, true]);
  });
});
