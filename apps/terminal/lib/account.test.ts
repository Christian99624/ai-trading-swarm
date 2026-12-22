import { describe, expect, it } from "vitest";
import { hyroOrders, hyroPosition } from "./account";
import type { HyroStatus } from "./types";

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
    expect(hyroPosition(st, "BTCUSDT")).toMatchObject({ side: "sell", qty: "0.013", avg_entry: "45000", stop_loss: "46000", take_profit: null });
  });
  it("shows nothing where the prop account has no position", () => {
    expect(hyroPosition(st, "XLMUSDT")).toBeUndefined();
    expect(hyroPosition(null, "BTCUSDT")).toBeUndefined();
  });
  it("keeps only orders really sent for the coin, oldest first", () => {
    expect(hyroOrders(st, "BTCUSDT").map((a) => a.detail)).toEqual(["ордер 1", "ордер 2"]);
  });
});
