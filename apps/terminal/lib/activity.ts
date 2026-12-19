/** Journal lines that show the bots at work: one line per decision round (every 5m close) and one per lab hour. */

export interface RoundDecision {
  id: string; ts: string; symbol: string; status: string; summary: string; strategy: string | null;
  /** What every lab strategy did on this symbol in this decision, {"sa_msb_ob_cf:hold": 1, ...}. */
  lab?: Record<string, number>;
}

export interface Round {
  bar: number;
  ids: Set<string>;
  symbols: Set<string>;
  reasons: Map<string, number>;
  setups: string[];
  lab: Map<string, number>;
  labSeen: boolean;
}

const BAR_MS = 5 * 60 * 1000;

export function barOf(ts: string): number {
  return Math.floor(new Date(ts).getTime() / BAR_MS) * BAR_MS;
}

export function newRound(bar: number): Round {
  return { bar, ids: new Set(), symbols: new Set(), reasons: new Map(), setups: [], lab: new Map(), labSeen: false };
}

/** Why a decision ended the way it did, in a few words. */
export function reasonOf(status: string, summary: string): string {
  if (status !== "no_trade") {
    if (status === "rejected") return "отказ Risk Engine";
    if (status === "expired") return "истекло";
    return "сделка";
  }
  if (summary.startsWith("нет сетапа")) return "нет сетапа";
  if (summary.startsWith("слабый консенсус")) return "слабый консенсус";
  const veto = /^вето (\S+?):/.exec(summary);
  if (veto) return `вето ${veto[1]}`;
  if (summary.startsWith("Market Analyst против")) return "аналитик против";
  return summary.split(":")[0].slice(0, 30);
}

const coin = (s: string) => s.replace(/USDT$/, "");

/** Adds one decision to its round; a decision seen twice (page load and live stream) counts once. */
export function addToRound(r: Round, d: RoundDecision): boolean {
  if (r.ids.has(d.id)) return false;
  r.ids.add(d.id);
  r.symbols.add(d.symbol);
  const why = reasonOf(d.status, d.summary);
  r.reasons.set(why, (r.reasons.get(why) ?? 0) + 1);
  if (d.strategy) r.setups.push(`${d.strategy} ${coin(d.symbol)} → ${why}`);
  if (d.lab) {
    r.labSeen = true;
    for (const [k, v] of Object.entries(d.lab)) r.lab.set(k, (r.lab.get(k) ?? 0) + v);
  }
  return true;
}

const LAB_WHAT: Record<string, string> = {
  asked: "проверок", hold: "ждут сетап", signal: "сигналов", no_history: "нет истории", failed: "ошибок",
  skip_ml_filter: "отсеял ML", skip_limit_far: "лимит далеко", skip_drifted: "цена ушла",
  already_fired: "уже отправлен", no_history_5m: "нет 5m-истории",
};

function labTotals(counts: Iterable<[string, number]>): { strategies: Set<string>; what: Map<string, number> } {
  const strategies = new Set<string>();
  const what = new Map<string, number>();
  for (const [k, v] of counts) {
    const i = k.lastIndexOf(":");
    const w = i < 0 ? k : k.slice(i + 1);
    if (i >= 0) strategies.add(k.slice(0, i));
    what.set(w, (what.get(w) ?? 0) + v);
  }
  return { strategies, what };
}

function hhmm(ms: number): string {
  return new Date(ms).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false });
}

export function roundText(r: Round, managed = 0): { text: string; tone: "up" | "warn" | "dim" } {
  const reasons = [...r.reasons.entries()].sort((a, b) => b[1] - a[1]).map(([k, v]) => `${k} ${v}`).join(", ");
  const parts = [`РАУНД ${hhmm(r.bar)} · проверено ${r.symbols.size} монет: ${reasons}`];
  if (managed > 0) parts.push(`на сопровождении Exit Agent: ${managed}`);
  if (r.setups.length) {
    const more = r.setups.length > 3 ? ` и ещё ${r.setups.length - 3}` : "";
    parts.push(`сетапы: ${r.setups.slice(0, 3).join("; ")}${more}`);
  }
  if (r.labSeen) {
    const { strategies, what } = labTotals(r.lab.entries());
    const checks = (what.get("asked") ?? 0) + (what.get("no_history") ?? 0);
    const detail = [...what.entries()].filter(([w]) => w !== "asked")
      .map(([w, v]) => `${LAB_WHAT[w] ?? w} ${v}`).join(", ");
    parts.push(checks
      ? `Lab: ${strategies.size} стратегий, ${checks} проверок${detail ? ` → ${detail}` : ""}`
      : "Lab: на этих монетах в этот раунд нет закрытых баров");
  }
  const traded = [...r.reasons.keys()].some((k) => k === "сделка");
  return { text: parts.join(" · "), tone: traded ? "up" : r.setups.length ? "warn" : "dim" };
}

/** The hourly lab report: per strategy, how often it was checked and what came of it. */
export function heartbeatText(counts: Record<string, number>): string {
  const per = new Map<string, Map<string, number>>();
  const global: string[] = [];
  for (const [k, v] of Object.entries(counts)) {
    const i = k.lastIndexOf(":");
    if (i < 0) { global.push(`${LAB_WHAT[k] ?? k} ${v}`); continue; }
    const code = k.slice(0, i);
    if (!per.has(code)) per.set(code, new Map());
    per.get(code)!.set(k.slice(i + 1), v);
  }
  const rows = [...per.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([code, m]) => {
    const order = ["asked", "hold", "signal", ...m.keys()];
    const seen = new Set<string>();
    const bits = order.filter((w) => m.has(w) && !seen.has(w) && seen.add(w)).map((w) => `${LAB_WHAT[w] ?? w} ${m.get(w)}`);
    return `${code}: ${bits.join(", ")}`;
  });
  if (!rows.length && !global.length) return "LAB ЗА ЧАС · стратегии не проверялись";
  return `LAB ЗА ЧАС · ${[...rows, ...global].join(" · ")}`;
}
