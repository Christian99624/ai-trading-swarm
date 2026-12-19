import { describe, expect, it } from "vitest";
import { activityLines } from "./activity";

describe("activityLines", () => {
  it("summarises a 5m check and lists each setup with its outcome", () => {
    const lines = activityLines({
      kind: "scan", ts: "2026-12-19T12:05:08Z", bar: "1", coins: 26, checked: 25, in_position: 1, no_setup: 23,
      setups: [
        { symbol: "ETHUSDT", setup: "breakout", side: "long", status: "no_trade", why: "вето hedge: уже 2" },
        { symbol: "SOLUSDT", setup: "lab:js_dual_thrust", side: "short", status: "proposed", why: "шорт …" },
      ],
      lab: { asked: 7, hold: 7 }, seconds: 8.2,
    });
    expect(lines[0].text).toBe(
      "БОТЫ · проверено 25 монет из 26 · без сетапа 23 · в позиции 1 · лаборатория: 7 проверок (ждут сетапа 7) · 8 с");
    expect(lines[1]).toMatchObject({ tone: "warn", text: "ETH breakout лонг → пропуск: вето hedge: уже 2" });
    expect(lines[2]).toMatchObject({ tone: "up", text: "SOL js_dual_thrust шорт → ВХОД: шорт …" });
  });

  it("writes the hourly lab report per strategy", () => {
    const [l] = activityLines({ kind: "lab_heartbeat", ts: "2026-12-19T13:00:00Z",
      strategies: { js_dual_thrust: { asked: 96, hold: 96 }, sa_msb_ob_cf: { asked: 84, hold: 80, signal: 1, skip_ml_filter: 3 } } });
    expect(l.text).toBe("ЛАБОРАТОРИЯ ЗА ЧАС · js_dual_thrust: 96 пров., ждёт сетапа · "
      + "sa_msb_ob_cf: 84 пров., сигналов 1, отсечено ML-фильтром 3");
  });
});
