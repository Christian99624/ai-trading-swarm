import type { AccountView } from "./account";
import { hlFigures, hyroFigures, noLink } from "./account";
import type { HlStatus, HyroStatus, Portfolio, Position, RiskOverview } from "./types";

/** «Если сработают все стопы»: what an account loses from now if every open position goes to its stop, and whether
 *  its loss limits survive that. Fees and slippage are not included. */
export interface StopsRisk {
  positions: number;
  /** open positions with no stop on them: their loss has no bound and is not in `loss` */
  noStop: number;
  loss: number;
  /** equity left after that */
  after: number;
  /** shares of the balance the account's limits count from */
  pct: number; used: number; limit: number;
  /** which loss limit it would reach */
  over: "day" | "total" | null;
  /** how much of the daily limit would be spent, 1 = all of it */
  share: number;
}

export interface Leg { long: boolean; qty: number; mark: number; stop: number | null }

/** Loss of one position from now to its stop; a mark already past the stop is about to close and counts as 0. */
export const legLoss = (l: Leg) => (l.stop ? Math.max(0, l.qty * (l.long ? l.mark - l.stop : l.stop - l.mark)) : 0);

/** `base`: the balance limits are counted from; `used`: share of it already lost today; `floor`: equity at which the
 *  total loss limit is reached. */
export function stopsRisk(legs: Leg[], acc: { equity: number; base: number; used: number; limit: number; floor: number | null }): StopsRisk {
  let loss = 0, noStop = 0;
  for (const l of legs) {
    if (!l.stop) noStop += 1;
    else loss += legLoss(l);
  }
  const pct = acc.base > 0 ? loss / acc.base : 0, after = acc.equity - loss;
  const share = acc.limit > 0 ? (acc.used + pct) / acc.limit : 0;
  const over = !loss ? null : acc.floor !== null && after <= acc.floor ? "total" : share >= 1 ? "day" : null;
  return { positions: legs.length, noStop, loss, after, pct, used: acc.used, limit: acc.limit, over, share };
}

const n = (v: string | null | undefined) => (v && Number(v) > 0 ? Number(v) : null);
type FollowerRows = NonNullable<HyroStatus["positions"]>;
export const followerLeg = (p: FollowerRows[number]): Leg => ({ long: p.side === "Buy", qty: Math.abs(Number(p.size)),
  mark: n(p.mark) ?? Number(p.avg_price ?? 0), stop: n(p.stop_loss) });
const legsOf = (rows: FollowerRows) => rows.map(followerLeg);

/** The main account. Sizes and marks come from the live portfolio, stops from the positions list. */
export function mainStops(pf: Portfolio | null, positions: Position[], risk: RiskOverview | null): StopsRisk | null {
  if (!pf || !risk) return null;
  const g = (name: string) => risk.gauges.find((x) => x.name === name);
  const rows = new Map(positions.map((p) => [`${p.venue}:${p.symbol}`, p]));
  // a position of the last seconds may not be in the list yet: its stop is unknown then, not missing
  const legs = Object.entries(pf.positions).filter(([key, p]) => Number(p.qty) !== 0 && rows.has(key)).map(([key, p]): Leg => (
    { long: Number(p.qty) > 0, qty: Math.abs(Number(p.qty)), mark: n(p.mark) ?? Number(p.avg_entry), stop: n(rows.get(key)!.stop_loss) }));
  const equity = Number(pf.equity), start = Number(pf.day_start_equity), dd = Number(g("drawdown")?.limit ?? 0);
  return stopsRisk(legs, { equity, base: start, used: start > 0 ? Math.max(0, (start - equity) / start) : 0,
    limit: Number(g("daily_loss")?.limit ?? 0), floor: dd > 0 ? Number(pf.equity_peak) * (1 - dd) : null });
}

/** The prop and Hyperliquid. null: not connected or the exchange does not answer, so the risk is unknown, not zero. */
export function hyroStops(h: HyroStatus | null): StopsRisk | null {
  if (!h?.enabled || noLink("hyro", h) || !h.rules) return null;
  const f = hyroFigures(h);
  return stopsRisk(legsOf(h.positions ?? []), { equity: f.equity, base: f.initial, used: f.dailyUsed, limit: f.dailyLimit, floor: n(h.floors?.max) });
}

export function hlStops(h: HlStatus | null): StopsRisk | null {
  if (!h?.enabled || noLink("hl", h) || !h.day) return null;
  const f = hlFigures(h);
  return stopsRisk(legsOf(h.positions ?? []), { equity: f.equity, base: Number(h.day.start), used: f.dailyUsed, limit: f.dailyLimit, floor: n(h.floor) });
}

export type Tone = "ok" | "warn" | "bad";
export const stopsTone = (r: StopsRisk): Tone => (r.over || r.noStop ? "bad" : r.share >= 0.7 ? "warn" : "ok");

export const ACCOUNT_NAME: Record<AccountView, string> = { main: "Демо", hyro: "Проп", hl: "Hyperliquid" };

export const pc = (v: number) => `${(v * 100).toFixed(1)}%`;

/** The warning under the header for one account, or null when its limits survive all stops. */
export function stopsWarning(account: AccountView, r: StopsRisk | null, money: string): string | null {
  if (!r) return null;
  const name = ACCOUNT_NAME[account];
  const bare = r.noStop ? `${name}: позиций без стопа ${r.noStop}, потеря по ним не ограничена` : null;
  if (!r.over) return bare;
  const limit = r.over === "total" ? "и счёт дойдёт до общего лимита убытка"
    : `при дневном лимите ${pc(r.limit)}${r.used >= 0.0005 ? `, из которого ${pc(r.used)} уже потеряно` : ""}`;
  return `${name}: если сработают все стопы, потеря ${pc(r.pct)} (${money}) ${limit}${r.noStop ? `. Без стопа ещё ${r.noStop}` : ""}`;
}
