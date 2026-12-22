import type { HlLimits, HlStatus } from "./types";

const n = (v: string | number | undefined) => Number(String(v ?? "").trim().replace(",", ".") || NaN);

/** What the limits in the form mean in money on this account. */
export function hlLimitFigures(f: HlLimits, st: HlStatus) {
  const eq = Number(st.equity ?? 0), start = Number(st.day?.start ?? eq), base = Number(st.base ?? eq);
  const risk = n(f.risk_pct), pos = n(f.max_positions), size = n(f.max_notional);
  const all = risk * pos; // every stop hit at once, % of the account
  return {
    risk: (eq * risk) / 100, dayFloor: start * (1 - n(f.daily_loss_pct) / 100), floor: base * (1 - n(f.max_loss_pct) / 100),
    size: eq * size, all, allUsd: (eq * all) / 100,
    /** a closer stop makes a bigger trade; from this distance on (% of the price) all of them fit into the total size */
    fitStop: all / size,
    overDaily: all >= n(f.daily_loss_pct), overTotal: all >= n(f.max_loss_pct),
  };
}
