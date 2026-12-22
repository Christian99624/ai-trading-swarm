"use client";

import { useEffect, useMemo, useState } from "react";
import { StatusPill } from "@/components/Agents";
import { CoinLink } from "@/components/CoinLink";
import { PendingLimits } from "@/components/BottomTabs";
import { PageHero } from "@/components/Brand";
import { HlHome, PropHome } from "@/components/HomeProp";
import { api } from "@/lib/api";
import { num, pnlClass, price as fmtPrice, signed } from "@/lib/format";
import { useShown } from "@/lib/account";
import { useNotes } from "@/lib/notes";
import { reconcile } from "@/lib/reconcile";
import { useStore } from "@/lib/store";
import type { AnalyticsSummary, DecisionDetail, DecisionSummary, Position, Stance } from "@/lib/types";

/** Agent codes as people read them on the path map. */
const AGENT_NAME: Record<string, string> = {
  market_analyst: "Market Analyst", market_regime: "Market Regime", entry: "Entry", scalper: "Scalper", news: "News",
  hedge: "Hedge", strategy: "Strategy", risk_manager: "Risk Manager", exit: "Exit", orchestrator: "Orchestrator",
  liquidity: "Liquidity",
};
const agentName = (c: string) => AGENT_NAME[c] ?? c;

/** The home feed lists trades only: positions that are open or already closed. */
const OPEN = new Set(["submitted", "executed", "open"]);
const isTrade = (d: DecisionSummary) => OPEN.has(d.status) || d.status === "closed";
export const STATUS_FILTER: [string, string][] = [["trades", "Все сделки"], ["open", "Открытые"], ["closed", "Закрытые"]];
export const PERIODS: [number, string][] = [[1, "24ч"], [7, "7д"], [30, "30д"]];

export function ago(ts: string): string {
  const s = Math.max(0, (Date.now() - new Date(ts).getTime()) / 1000);
  if (s < 60) return "сейчас";
  if (s < 3600) return `${Math.floor(s / 60)} мин`;
  if (s < 86400) return `${Math.floor(s / 3600)} ч`;
  return `${Math.floor(s / 86400)} д`;
}

/** Agents that voted the same way as the decision, out of those that voted at all. */
function votes(d: DecisionSummary): [number, number] {
  const voting = d.steps.filter((s) => s.stance !== "info" && s.agent !== "orchestrator");
  if (!d.side) return [0, voting.length];
  return [voting.filter((s) => s.stance === d.side).length, voting.length];
}

export const sideCls = (s: string | null) => (s === "long" || s === "buy" ? "text-up" : s === "short" || s === "sell" ? "text-down" : "text-dim");
export const sideLabel = (s: string | null) => (s === "long" || s === "buy" ? "LONG" : s === "short" || s === "sell" ? "SHORT" : "—");

// ---- page ------------------------------------------------------------------------------

/** "Главная" of the account chosen in the header: the swarm's main account, the HyroTrader prop or Hyperliquid. */
export function HomePage() {
  const shown = useShown();
  return shown === "hyro" ? <PropHome /> : shown === "hl" ? <HlHome /> : <MainHome />;
}

/** The main account: the swarm's live decisions as a block-explorer feed, with the path of the selected one. */
function MainHome() {
  const decisions = useStore((s) => s.decisions);
  const [sel, setSel] = useState<string | null>(null);
  const [status, setStatus] = useState("trades");
  const [symbol, setSymbol] = useState("all");
  const [query, setQuery] = useState("");
  const [days, setDays] = useState(1);

  const since = Date.now() - days * 86400_000;
  // The live store keeps only the latest 200 decisions (mostly no_trade), so trades are fetched on their own
  // and merged with the live feed for freshness.
  const [fetched, setFetched] = useState<DecisionSummary[]>([]);
  // Positions are the truth for open / closed: a decision's own status can lag (see lib/reconcile.ts).
  const [book, setBook] = useState<{ open: Position[]; closed: Position[] }>({ open: [], closed: [] });
  const livePositions = useStore((s) => s.positions);
  useEffect(() => {
    const load = () => {
      Promise.all(["submitted", "executed", "closed"].map((st) => api.decisions({ status: st, limit: 300 })))
        .then((ls) => setFetched(ls.flat())).catch(() => {});
      Promise.all([api.positions(), api.trades(1000)]).then(([open, closed]) => setBook({ open, closed })).catch(() => {});
    };
    load();
    const t = setInterval(load, 30_000);
    return () => clearInterval(t);
  }, []);
  const trades = useMemo(() => {
    const by = new Map<string, DecisionSummary>();
    for (const d of fetched) by.set(d.id, d);
    for (const d of decisions) if (isTrade(d)) by.set(d.id, d);
    const open = livePositions.length ? livePositions : book.open;
    return reconcile([...by.values()], open, book.closed).filter(isTrade).sort((a, b) => b.ts.localeCompare(a.ts));
  }, [fetched, decisions, book, livePositions]);
  const symbols = useMemo(() => [...new Set(trades.map((d) => d.symbol))].sort(), [trades]);
  const rows = trades.filter((d) => {
    if (new Date(d.ts).getTime() < since) return false;
    if (status === "open" && !OPEN.has(d.status)) return false;
    if (status === "closed" && d.status !== "closed") return false;
    if (symbol !== "all" && d.symbol !== symbol) return false;
    const q = query.trim().toLowerCase();
    return !q || [d.id, d.symbol, d.strategy ?? "", d.summary].some((x) => x.toLowerCase().includes(q));
  });
  const current = sel ?? rows[0]?.id ?? null;

  return (
    <div className="flex flex-col min-h-full">
      <PageHero index="I.01" crumb="ГЛАВНАЯ / СДЕЛКИ РОЯ / LIVE" title="Главная" tail=" · сделки роя и путь каждого решения" />
      <StatsStrip />
      <div className="flex-1 grid grid-cols-[minmax(0,1fr)_minmax(440px,0.55fr)] gap-5 px-6 pb-5 items-start max-xl:grid-cols-1 max-md:px-2 max-md:gap-3">
        <div className="flex flex-col gap-5 min-w-0 max-md:gap-3">
        <section className="panel overflow-hidden min-w-0">
          <div className="flex items-center gap-x-5 gap-y-2 flex-wrap px-4 py-3 max-md:px-2">
            <span className="flex items-center gap-2 text-[14px] font-bold"><span className="w-1.5 h-1.5 rounded-full bg-up live-dot" />Сделки роя</span>
            <input className="input !w-60 max-md:!w-full" placeholder="Поиск: монета, стратегия, id"
              value={query} onChange={(e) => setQuery(e.target.value)} />
            <div className="ml-auto flex items-center gap-4 text-[11.5px] text-dim font-semibold max-md:ml-0 max-md:flex-wrap max-md:gap-2">
              <Select label="Период" value={String(days)} onChange={(v) => setDays(Number(v))}
                items={PERIODS.map(([v, l]) => [String(v), l])} />
              <Select label="Статус" value={status} onChange={setStatus} items={STATUS_FILTER} />
              <Select label="Монета" value={symbol} onChange={setSymbol}
                items={[["all", "Все"], ...symbols.map((s) => [s, s.replace("USDT", "")] as [string, string])]} />
            </div>
          </div>
          {rows.length === 0 ? (
            <div className="py-10 text-center text-dim">
              {trades.length === 0 ? "сделок пока нет: здесь появятся открытые и закрытые позиции" : "по фильтру ничего не найдено"}
            </div>
          ) : (
            <table className="grid-table text-[12.5px]">
              <thead><tr><th>Статус</th><th>ID</th><th>Инструмент</th><th>Стратегия</th><th>Агенты</th><th>R</th><th>PnL</th><th className="!text-right">Время</th></tr></thead>
              <tbody>
                {rows.slice(0, 120).map((d) => {
                  const [yes, all] = votes(d);
                  return (
                    <tr key={d.id} onClick={() => setSel(d.id)}
                      className={`cursor-pointer ${d.id === current ? "[&>td]:!bg-tint2" : ""}`}>
                      <td><StatusPill status={d.status} /></td>
                      <td className="tabular-nums text-dim" title={d.id}>#{d.id.slice(0, 6)}</td>
                      <td className="!py-2">
                        <span className="inline-flex items-center justify-center w-5 h-5 rounded-full bg-tint text-[10px] font-extrabold text-accent mr-2 align-[-5px]">{d.symbol[0]}</span>
                        <CoinLink symbol={d.symbol} venue={d.venue} />{d.side && <span className={`ml-2 text-[11px] font-bold ${sideCls(d.side)}`}>{sideLabel(d.side)}</span>}
                      </td>
                      <td>{d.strategy ? <span className="chip">{d.strategy}</span> : <span className="text-dim">—</span>}</td>
                      <td className="tabular-nums">{d.side ? `${yes}/${all}` : <span className="text-dim">—</span>}</td>
                      <td className={`tabular-nums ${pnlClass(d.r_multiple)}`}>{d.r_multiple ? `${signed(d.r_multiple, 2)}R` : <span className="text-dim">—</span>}</td>
                      <td className={`tabular-nums ${pnlClass(d.realized_pnl)}`}>{d.realized_pnl ? signed(d.realized_pnl) : <span className="text-dim">—</span>}</td>
                      <td className="text-right text-dim">{ago(d.ts)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          <div className="px-4 py-2.5 text-[11.5px] text-dim">отклонённые и пустые сигналы скрыты: они в «Анализ → Решения»</div>
        </section>
        <SwarmLimits />
        </div>
        <aside className="panel px-4 py-4 min-w-0 max-md:px-2">
          {current ? <DecisionPath id={current} live={trades.find((t) => t.id === current)}
            position={[...livePositions, ...book.closed].find((p) => p.decision_id === current)?.id} /> : <div className="text-dim">Путь решения: выбери сделку</div>}
        </aside>
      </div>
      <StatusBar />
    </div>
  );
}

/** Limit orders the swarm has resting on the exchange: they turn into trades above once the price comes. */
function SwarmLimits() {
  const limits = useStore((s) => s.limits);
  return (
    <section className="panel overflow-hidden min-w-0">
      <div className="flex items-center gap-2 px-4 py-3 max-md:px-2 text-[14px] font-bold">
        <span className={`w-1.5 h-1.5 rounded-full ${limits.length ? "bg-warn" : "bg-dim"}`} />Лимитные ордера роя
        {limits.length > 0 && <span className="text-[11px] rounded-full px-1.5 bg-tint text-accent">{limits.length}</span>}
        <span className="ml-auto text-[11.5px] text-dim font-semibold max-md:hidden">ждут цену, после исполнения станут сделкой</span>
      </div>
      {limits.length
        ? <div className="overflow-x-auto"><PendingLimits rows={limits} title={false} compact /></div>
        : <div className="py-6 text-center text-dim border-t border-line">сейчас лимитных ордеров в ожидании нет</div>}
    </section>
  );
}

export function Select({ label, value, onChange, items }: {
  label: string; value: string; onChange: (v: string) => void; items: [string, string][];
}) {
  return (
    <label className="flex items-center gap-1 whitespace-nowrap">
      {label}:
      <select className="bg-transparent text-text font-sans outline-none cursor-pointer" value={value}
        onChange={(e) => onChange(e.target.value)}>
        {items.map(([v, l]) => <option key={v} value={v} className="bg-panel">{l}</option>)}
      </select>
    </label>
  );
}

// ---- top strip ---------------------------------------------------------------------------

function StatsStrip() {
  const pf = useStore((s) => s.portfolio);
  const [day, setDay] = useState<AnalyticsSummary | null>(null);
  const [month, setMonth] = useState<AnalyticsSummary | null>(null);
  const [eq, setEq] = useState<number[]>([]);
  useEffect(() => {
    const load = () => {
      api.analyticsSummary(1, "all").then(setDay).catch(() => {});
      api.analyticsSummary(30, "all").then(setMonth).catch(() => {});
      api.equity(24).then((p) => setEq(p.map((x) => x.equity))).catch(() => {});
    };
    load();
    const t = setInterval(load, 60_000);
    return () => clearInterval(t);
  }, []);
  const dec = day?.decisions ?? {};
  const total = Object.values(dec).reduce((a, b) => a + b, 0);
  const traded = (dec.executed ?? 0) + (dec.closed ?? 0) + (dec.submitted ?? 0);
  const vetoes = Object.values(day?.vetoes ?? {}).reduce((a, b) => a + b, 0);
  const wr = month?.summary.win_rate;
  const items: [string, string, React.ReactNode][] = [
    ["Equity, USDT", pf ? num(pf.equity) : "—", <Spark key="e" v={eq} />],
    ["Решений за 24ч", day ? String(total) : "—", <Bars key="d" v={Object.values(dec)} />],
    ["Исполнено за 24ч", day ? String(traded) : "—", <Bars key="t" v={[dec.executed ?? 0, dec.closed ?? 0, dec.submitted ?? 0]} />],
    ["Вето агентов за 24ч", day ? String(vetoes) : "—", <Bars key="v" v={Object.values(day?.vetoes ?? {})} />],
    ["Win rate 30д", wr == null ? "—" : `${(wr * 100).toFixed(1)}%`, <span key="w" className="text-dim text-[11.5px]">{month ? `${month.summary.trades} сделок` : ""}</span>],
  ];
  return (
    <div className="grid grid-cols-5 gap-4 mx-6 my-4 max-lg:grid-cols-3 max-md:grid-cols-2 max-md:mx-2 max-md:gap-2">
      {items.map(([label, value, viz]) => (
        <div key={label} className="panel flex items-end justify-between gap-2 px-4 py-3.5 max-md:px-3">
          <div className="min-w-0">
            <div className="text-[12px] text-muted font-semibold whitespace-nowrap">{label}</div>
            <div className="text-[22px] font-extrabold tracking-[-0.02em] mt-1 max-md:text-[18px]">{value}</div>
          </div>
          <div className="max-md:hidden">{viz}</div>
        </div>
      ))}
    </div>
  );
}

function Spark({ v }: { v: number[] }) {
  if (v.length < 2) return null;
  const lo = Math.min(...v), hi = Math.max(...v), r = hi - lo || 1;
  const d = v.map((x, i) => `${i ? "L" : "M"}${((i / (v.length - 1)) * 90).toFixed(1)},${(2 + 24 * (1 - (x - lo) / r)).toFixed(1)}`).join(" ");
  return <svg width={90} height={28}><path d={d} fill="none" stroke="var(--color-accent)" strokeWidth={1.2} /></svg>;
}

function Bars({ v }: { v: number[] }) {
  const vals = v.length ? v : [0];
  const max = Math.max(1, ...vals);
  return (
    <svg width={vals.length * 8} height={28}>
      {vals.map((x, i) => {
        const h = 3 + (x / max) * 24;
        return <rect key={i} x={i * 8} y={28 - h} width={3} height={h} fill="var(--color-dash)" />;
      })}
    </svg>
  );
}

// ---- decision path -----------------------------------------------------------------------

const STANCE_CLS: Record<Stance, string> = { long: "text-up", short: "text-down", neutral: "text-dim", block: "text-warn", info: "text-text" };

function Node({ title, sub, rows, className = "" }: {
  title: string; sub?: string; rows: [string, React.ReactNode, string?][]; className?: string;
}) {
  return (
    <div className={`bg-panel border border-line rounded-xl shadow-[0_1px_3px_#0f172910] w-full ${className}`}>
      <div className="px-3 pt-2.5 pb-1.5 text-[12.5px] font-bold">{title}{sub && <span className="text-dim font-semibold"> / {sub}</span>}</div>
      {rows.length === 0 && <div className="mx-2 mb-2 px-2 py-1.5 rounded-[7px] bg-panel2 text-[11.5px] text-dim">нет</div>}
      {rows.map(([k, v, cls], i) => (
        <div key={i} className="mx-2 mb-1.5 px-2 py-1.5 rounded-[7px] bg-panel2 flex justify-between gap-2 text-[11.5px] text-ink2">
          <span className="truncate">{k}</span><span className={`mono shrink-0 ${cls ?? "text-text"}`}>{v}</span>
        </div>
      ))}
    </div>
  );
}

/** Dotted elbow connectors between the rows of the map. */
function Link({ split }: { split: boolean }) {
  return (
    <div className="relative h-7" aria-hidden>
      <div className="absolute left-1/2 top-0 h-1/2 dotted-v" />
      {split ? (<>
        <div className="absolute left-1/4 right-1/4 top-1/2 border-t-2 border-dashed border-dash" />
        <div className="absolute left-1/4 top-1/2 h-1/2 dotted-v" /><div className="absolute right-1/4 top-1/2 h-1/2 dotted-v" />
        <span className="absolute left-1/4 bottom-0 -translate-x-1/2 w-[5px] h-[5px] rounded-full bg-accent" />
        <span className="absolute right-1/4 bottom-0 translate-x-1/2 w-[5px] h-[5px] rounded-full bg-accent" />
      </>) : (<>
        <div className="absolute left-1/2 top-1/2 h-1/2 dotted-v" />
        <span className="absolute left-1/2 bottom-0 -translate-x-1/2 w-[5px] h-[5px] rounded-full bg-accent" />
      </>)}
    </div>
  );
}

export function DecisionPath({ id, live, position }: { id: string; live?: DecisionSummary; position?: string }) {
  const openReplay = useNotes((s) => s.openReplay);
  const [d, setD] = useState<DecisionDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const open = useStore((s) => s.setOpenDecision);
  useEffect(() => {
    let live = true;
    setErr(null);
    api.decision(id).then((x) => { if (live) setD(x); }).catch((e) => { if (live) setErr((e as Error).message); });
    return () => { live = false; };
  }, [id]);

  if (!d || d.id !== id) return <div className="text-dim">{err ?? "загрузка…"}</div>;

  const steps = d.steps.filter((s) => s.agent !== "orchestrator" && s.agent !== "risk_manager");
  const blockers = steps.filter((s) => s.stance === "block");
  const voters = steps.filter((s) => s.stance !== "block" && s.stance !== "info").sort((a, b) => b.confidence - a.confidence);
  const risk = d.steps.find((s) => s.agent === "risk_manager");
  const orch = d.steps.find((s) => s.agent === "orchestrator");
  const [yes, all] = votes({ ...d, steps: d.steps.map((s) => ({ agent: s.agent, stance: s.stance, confidence: s.confidence })) });
  const lv = d.proposal ?? d.steps.find((s) => s.output.levels)?.output.levels ?? null;
  const pct = (c: number) => `${Math.round(c * 100)}%`;

  return (
    <div>
      <div className="flex items-center gap-2 mb-3">
        <span className="text-[13px] font-semibold text-muted truncate">Путь решения · <b className="mono text-text">#{d.id.slice(0, 6)}</b> <CoinLink symbol={d.symbol} venue={d.venue} /></span>
        {position && <button className="ml-auto text-[12px] font-bold text-accent hover:underline whitespace-nowrap" onClick={() => openReplay(position)}>▶ Повтор</button>}
        <button className={`${position ? "ml-2" : "ml-auto"} text-[12px] font-bold text-accent hover:underline whitespace-nowrap`} onClick={() => open(d.id)}>Полный трейс →</button>
      </div>
      <div className="w-[56%] mx-auto max-md:w-full">
        <Node title="Market Data" sub={d.venue === "bybit" ? "Bybit" : d.venue}
          rows={[[`${d.symbol} ${d.timeframe}`, "●", "text-up"], [String(d.trigger?.kind ?? "закрытие свечи").replace("_", " "), new Date(d.ts).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })]]} />
      </div>
      <Link split />
      <div className="grid grid-cols-2 gap-6">
        <Node title="Агенты" sub={String(voters.length)}
          rows={voters.slice(0, 4).map((s) => [agentName(s.agent), `${s.stance === "neutral" ? "" : s.stance.toUpperCase() + " "}${pct(s.confidence)}`, STANCE_CLS[s.stance]])} />
        <Node title="Вето" sub={String(blockers.length)}
          rows={blockers.slice(0, 4).map((s) => [agentName(s.agent), s.rationale.slice(0, 22) || pct(s.confidence), "text-warn"])} />
      </div>
      <Link split={false} />
      <div className="w-[56%] mx-auto max-md:w-full">
        <Node title="Оркестратор" sub={d.side ? `${yes} из ${all}` : "нет сделки"}
          rows={[["Решение", sideLabel(d.side), sideCls(d.side)], ["Уверенность", d.confidence != null ? pct(d.confidence) : orch ? pct(orch.confidence) : "—"]]} />
      </div>
      <Link split />
      <div className="grid grid-cols-2 gap-6">
        <Node title="Risk Engine" sub={risk ? (risk.stance === "block" ? "ВЕТО" : "OK") : d.status === "rejected" ? "ОТКАЗ" : "—"}
          rows={[
            ["Стоп", lv ? fmtPrice(lv.stop_loss) : "—", "text-down"],
            ["Тейк", lv ? fmtPrice(lv.take_profit) : "—", "text-up"],
            ...(d.proposal ? [["R:R", num(d.proposal.rr, 2)] as [string, string]] : []),
          ]} />
        <Node title="Исполнение" sub={d.venue === "bybit" ? "Bybit" : d.venue}
          rows={[
            ["Ордер", d.order?.status?.toUpperCase() ?? (d.status === "no_trade" ? "—" : d.status), d.order?.status === "filled" ? "text-up" : "text-text"],
            (live?.realized_pnl ?? d.realized_pnl) ? ["PnL", `${signed((live?.realized_pnl ?? d.realized_pnl)!)}${d.r_multiple ? ` · ${signed(d.r_multiple, 2)}R` : ""}`, pnlClass(live?.realized_pnl ?? d.realized_pnl)]
              : ["Цена", d.order?.avg_price ? fmtPrice(d.order.avg_price) : "—"],
          ]} />
      </div>
      <div className="mt-4 px-3 py-2.5 rounded-xl bg-tint2 border border-dash flex items-center gap-2 text-[12.5px] font-semibold"><StatusPill status={live?.status ?? d.status} /><span className="truncate">{d.summary}</span></div>
    </div>
  );
}

// ---- footer ------------------------------------------------------------------------------

function StatusBar() {
  const agents = useStore((s) => s.agents);
  const pf = useStore((s) => s.portfolio);
  const ws = useStore((s) => s.wsConnected);
  const positions = useStore((s) => s.positions);
  const on = agents.filter((a) => a.enabled).length;
  const dayPnl = pf ? Number(pf.equity) - Number(pf.day_start_equity) : null;
  return (
    <div className="h-9 border-t border-line bg-panel flex items-center gap-8 px-6 text-[11.5px] font-semibold text-dim shrink-0 max-md:flex-wrap max-md:h-auto max-md:py-2 max-md:gap-x-4 max-md:gap-y-1 max-md:px-2">
      <span className="flex items-center gap-1.5"><span className={`w-1.5 h-1.5 rounded-full ${on ? "bg-up" : "bg-down"}`} />{on}/{agents.length} агентов включено</span>
      <span>PnL за день <span className={pnlClass(dayPnl)}>{dayPnl === null ? "—" : signed(dayPnl)}</span></span>
      <span>Позиции {positions.length}</span>
      <span className="flex items-center gap-1.5"><span className={`w-1.5 h-1.5 rounded-full ${ws ? "bg-up" : "bg-down"}`} />WS</span>
      <span className="ml-auto max-md:ml-0">© SWARM</span>
    </div>
  );
}
