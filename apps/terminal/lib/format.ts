export function num(v: string | number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = typeof v === "number" ? v : Number(v);
  if (!Number.isFinite(n)) return "—";
  return n.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function price(v: string | number | null | undefined): string {
  if (v === null || v === undefined || v === "") return "—";
  const n = Number(v);
  const d = n >= 1000 ? 1 : n >= 10 ? 2 : n >= 1 ? 4 : 6;
  return num(n, d);
}

export function signed(v: string | number | null | undefined, digits = 2): string {
  if (v === null || v === undefined) return "—";
  const n = Number(v);
  return (n > 0 ? "+" : "") + num(n, digits);
}

export function pnlClass(v: string | number | null | undefined): string {
  const n = Number(v ?? 0);
  return n > 0 ? "text-up" : n < 0 ? "text-down" : "text-dim";
}

export function time(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour12: false });
}

/** Floor qty to the instrument lot size, returned as a plain decimal string. */
export function floorToLot(qty: number, lot: string): string {
  const step = Number(lot);
  if (!(step > 0)) return String(qty);
  const decimals = (lot.split(".")[1] ?? "").replace(/0+$/, "").length;
  const v = Math.floor(qty / step + 1e-9) * step;
  return v.toFixed(decimals);
}

/** Size so that hitting the stop loses riskFraction of equity (fees excluded). Mirrors the Risk Engine. */
export function riskSize(equity: number, riskFraction: number, entry: number, stop: number, lot: string): string {
  const perUnit = Math.abs(entry - stop);
  if (!(perUnit > 0) || !(equity > 0)) return "0";
  return floorToLot((equity * riskFraction) / perUnit, lot);
}

/** Age of a moment in one short unit: «40с», «5м», «3ч». */
export function ago(ts: string): string {
  const s = Math.max(0, (Date.now() - new Date(ts).getTime()) / 1000);
  if (s < 60) return `${Math.floor(s)}с`;
  if (s < 3600) return `${Math.floor(s / 60)}м`;
  return `${Math.floor(s / 3600)}ч`;
}
