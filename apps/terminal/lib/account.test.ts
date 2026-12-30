import { describe, expect, it } from "vitest";
import { followerOrders, followerPosition, hlFigures, hyroFigures, noLink } from "./account";
import { num, signed } from "./format";
import type { HlStatus, HyroStatus } from "./types";

const act = (kind: string, detail: string, ok = true, symbol = "BTCUSDT") =>
  ({ ts: "2026-12-21T20:00:00+00:00", kind, symbol, side: "Buy", qty: "0.01", ok, detail });
const st = {
  enabled: true, ok: true,
  positions: [{ symbol: "BTCUSDT", side: "Sell", size: "0.013", avg_price: "45000", mark: "44900",
    unrealized_pnl: "1.3", stop_loss: "46000", take_profit: "0", managed: true }],
  actions: [act("close", "ордер 2"), act("skip", "нет стопа"), act("open", "ордер 1"), act("open", "проверка без ордеров"),
    act("open", "отказ", false), act("open", "ордер 3", true, "ETHUSDT")],
} as HyroStatus;

describe("prop account on the chart", () => {
  it("turns a prop position into a chart position, a zero level into none", () => {
    expect(followerPosition("hyro", st, "BTCUSDT")).toMatchObject({ side: "sell", qty: "0.013", avg_entry: "45000", stop_loss: "46000", take_profit: null });
  });
  it("shows nothing where the prop account has no position", () => {
    expect(followerPosition("hyro", st, "XLMUSDT")).toBeUndefined();
    expect(followerPosition("hyro", null, "BTCUSDT")).toBeUndefined();
  });
  it("gives a Hyperliquid position its own id, so its buttons never reach another account", () => {
    expect(followerPosition("hl", st, "BTCUSDT")?.id).toBe("hl:BTCUSDT");
  });
  it("counts Hyperliquid's day and total from their own starts", () => {
    const f = hlFigures({ enabled: true, ok: true, equity: "90", base: "100", daily_loss_pct: "25", max_loss_pct: "25",
      day: { start: "120", floor: "90", hit: true } } as HlStatus);
    expect(f).toMatchObject({ dayPnl: -30, dailyUsed: 0.25, dailyLimit: 0.25, ddUsed: 0.1, total: -10 });
  });
  it("does not turn a lost link into an empty account", () => {
    const lost = { enabled: true, ok: false, error: "10016 Internal System Error" } as HyroStatus;
    expect(noLink("hyro", lost)).toBe("нет связи с Bybit");
    expect(noLink("hl", lost)).toBe("нет связи с Hyperliquid");
    expect([noLink("hyro", st), noLink("hyro", null), noLink("hl", { enabled: false, ok: false })]).toEqual([null, null, null]);
    expect(num(hyroFigures(lost).equity)).toBe("—");
    expect(signed(hyroFigures(lost).dayPnl)).toBe("—");
    expect(num(hlFigures(lost as unknown as HlStatus).equity)).toBe("—");
  });
  it("keeps only orders really sent for the coin, oldest first", () => {
    expect(followerOrders(st, "BTCUSDT").map((a) => a.detail)).toEqual(["ордер 1", "ордер 2"]);
  });
});
