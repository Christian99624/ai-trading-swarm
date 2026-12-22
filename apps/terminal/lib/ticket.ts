import { floorToLot, riskSize } from "./format";
import { toTick } from "./levels";
import type { Side } from "./types";

/** Limits the Risk Engine enforces and the form checks first (swarm_core/risk/engine.py). */
export const MAX_LIMIT_DEVIATION = 0.01;

export interface TicketInput {
  side: Side; type: "market" | "limit"; price: string; stop: string; take: string; riskPct: number;
  mark: number | null; equity: number; maxLeverage: number; lot: string; minQty: number; feeTaker: number; feeMaker: number;
}

export interface TicketPlan {
  /** Order price the figures use: the limit price, or the live price for a market order. */
  entry: number; qty: string; notional: number;
  /** USDT result at the stop and at the take, fees included. */
  loss: number | null; gain: number | null; rr: number | null;
  /** The size was cut to the leverage limit, so the stop loses less than the chosen risk. */
  capped: boolean;
  error: string | null;
}

const n = (v: string) => (v.trim() === "" ? NaN : Number(v.replace(",", ".").replace(/\s/g, "")));

/** A typed price as the API wants it («101 330,5» → «101330.5»). */
export const plain = (v: string) => String(n(v));

export function plan(i: TicketInput): TicketPlan {
  const long = i.side === "buy";
  const entry = i.type === "limit" ? n(i.price) : i.mark ?? NaN;
  const out: TicketPlan = { entry, qty: "0", notional: 0, loss: null, gain: null, rr: null, capped: false, error: null };
  const fail = (error: string) => ({ ...out, error });
  if (!i.mark) return fail("нет живой цены по этой монете");
  if (!(entry > 0)) return fail("укажите цену лимита");
  if (i.type === "limit" && Math.abs(entry - i.mark) / i.mark > MAX_LIMIT_DEVIATION) {
    return fail("лимит дальше 1% от текущей цены, проверка риска его не пропустит");
  }
  const stop = n(i.stop), take = n(i.take);
  if (!(stop > 0)) return fail("укажите стоп: без него ордер не уйдёт");
  if (long ? stop >= entry : stop <= entry) return fail(`стоп для ${long ? "LONG" : "SHORT"} должен быть ${long ? "ниже" : "выше"} цены входа`);
  if (i.take.trim() !== "") {
    if (!(take > 0)) return fail("тейк указан неверно");
    if (long ? take <= entry : take >= entry) return fail(`тейк для ${long ? "LONG" : "SHORT"} должен быть ${long ? "выше" : "ниже"} цены входа`);
  }
  let qty = riskSize(i.equity, i.riskPct / 100, entry, stop, i.lot);
  const cap = (i.equity * i.maxLeverage) / entry;
  if (Number(qty) > cap) { qty = floorToLot(cap, i.lot); out.capped = true; }
  const q = Number(qty);
  out.qty = qty;
  out.notional = q * entry;
  const feeIn = out.notional * (i.type === "limit" ? i.feeMaker : i.feeTaker);
  out.loss = -(Math.abs(entry - stop) * q + feeIn + stop * q * i.feeTaker);
  if (take > 0) {
    out.gain = Math.abs(take - entry) * q - feeIn - take * q * i.feeTaker;
    out.rr = Math.abs(take - entry) / Math.abs(entry - stop);
  }
  if (!(q > 0) || q < i.minQty) return fail("объём меньше минимального на Bybit: поднимите риск или поставьте стоп ближе");
  return out;
}

/** A suggested price `pct` percent away from `from`, on the instrument's tick. */
export function offset(from: number, pct: number, tick: string): string {
  return String(toTick(from * (1 + pct / 100), tick));
}
