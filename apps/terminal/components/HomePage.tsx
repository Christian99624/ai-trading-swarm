"use client";

import { useEffect, useMemo, useState } from "react";
import { StatusPill } from "@/components/Agents";
import { PageHero } from "@/components/Brand";
import { api } from "@/lib/api";
import { num, pnlClass, price as fmtPrice, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { AnalyticsSummary, DecisionDetail, DecisionSummary, Stance } from "@/lib/types";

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
const STATUS_FILTER: [string, string][] = [["trades", "Все сделки"], ["open", "Открытые"], ["closed", "Закрытые"]];
const PERIODS: [number, string][] = [[1, "24ч"], [7, "7д"], [30, "30д"]];

function ago(ts: string): string {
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

const sideCls = (s: string | null) => (s === "long" || s === "buy" ? "text-up" : s === "short" || s === "sell" ? "text-down" : "text-dim");
const sideLabel = (s: string | null) => (s === "long" || s === "buy" ? "LONG" : s === "short" || s === "sell" ? "SHORT" : "—");

// ---- page ------------------------------------------------------------------------------

/** "Главная": the swarm's live decisions as a block-explorer feed, with the path of the selected one. */
export function HomePage() {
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
  useEffect(() => {
    const load = () => Promise.all(["submitted", "executed", "closed"].map((st) => api.decisions({ status: st, limit: 300 })))
      .then((ls) => setFetched(ls.flat())).catch(() => {});
    load();
    const t = setInterval(load, 30_000);
    return () => clearInterval(t);
  }, []);
  const trades = useMemo(() => {
    const by = new Map<string, DecisionSummary>();
    for (const d of fetched) by.set(d.id, d);
    for (const d of decisions) if (isTrade(d)) by.set(d.id, d);
    return [...by.values()].sort((a, b) => b.ts.localeCompare(a.ts));
  }, [fetched, decisions]);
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
      <PageHero index="I.01" crumb="ГЛАВНАЯ / РЕШЕНИЯ РОЯ / LIVE" title="Решения роя" tail=", открытые и закрытые сделки и путь каждой" />
      <StatsStrip />
      <div className="flex-1 grid grid-cols-[minmax(0,1fr)_minmax(420px,0.55fr)] max-xl:grid-cols-1">
        <section className="px-4 py-3 border-r border-line min-w-0 max-xl:border-r-0 max-md:px-2">
          <div className="flex items-center gap-x-5 gap-y-2 flex-wrap mb-2">
            <span className="flex items-center gap-2 text-[12.5px]"><span className="w-1.5 h-1.5 rounded-full bg-up live-dot" />Сделки роя</span>
            <input className="input !w-56 !bg-panel max-md:!w-full" placeholder="Поиск: монета, стратегия, id"
              value={query} onChange={(e) => setQuery(e.target.value)} />
            <div className="ml-auto flex items-center gap-4 text-[11px] text-dim max-md:ml-0 max-md:flex-wrap max-md:gap-2">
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
            <table className="grid-table text-[12px]">
              <thead><tr><th>Статус</th><th>ID</th><th>Инструмент</th><th>Стратегия</th><th>Агенты</th><th>R</th><th>PnL</th><th className="!text-right">Время</th></tr></thead>
              <tbody>
                {rows.slice(0, 120).map((d) => {
                  const [yes, all] = votes(d);
                  return (
                    <tr key={d.id} onClick={() => setSel(d.id)}
                      className={`cursor-pointer ${d.id === current ? "[&>td]:!bg-[#161616]" : ""}`}>
                      <td><StatusPill status={d.status} /></td>
                      <td className="tabular-nums text-dim" title={d.id}>#{d.id.slice(0, 6)}</td>
                      <td className="!py-2">
                        <span className="inline-flex items-center justify-center w-4 h-4 rounded bg-[#1f1f1f] text-[9px] text-[#aaa] mr-2 align-[-3px]">{d.symbol[0]}</span>
                        {d.symbol}{d.side && <span className={`ml-2 text-[10.5px] mono ${sideCls(d.side)}`}>{sideLabel(d.side)}</span>}
                      </td>
                      <td className="mono">{d.strategy ?? <span className="text-dim">—</span>}</td>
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
          <div className="mt-2 text-[10.5px] text-dim">отклонённые и пустые сигналы скрыты: они в «Анализ → Решения»</div>
        </section>
        <aside className="px-4 py-3 min-w-0 max-md:px-2">
          {current ? <DecisionPath id={current} /> : <div className="text-dim mono text-[10.5px]">// ПУТЬ РЕШЕНИЯ</div>}
        </aside>
      </div>
      <StatusBar />
    </div>
  );
}

function Select({ label, value, onChange, items }: {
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
    ["Win rate 30д", wr == null ? "—" : `${(wr * 100).toFixed(1)}%`, <span key="w" className="text-dim text-[10.5px]">{month ? `${month.summary.trades} сделок` : ""}</span>],
  ];
  return (
    <div className="grid grid-cols-5 mx-4 border-b border-line max-lg:grid-cols-3 max-md:grid-cols-2 max-md:mx-2">
      {items.map(([label, value, viz], i) => (
        <div key={label} className={`flex items-end justify-between gap-2 py-3.5 pr-4 ${i < 4 ? "border-r border-line mr-4 max-md:mr-2 max-md:pr-2" : ""}`}>
          <div className="min-w-0">
            <div className="text-[10.5px] text-dim whitespace-nowrap">{label}</div>
            <div className="text-[22px] font-light tabular-nums mt-1 max-md:text-[18px]">{value}</div>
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
  return <svg width={90} height={28}><path d={d} fill="none" stroke="#ededed" strokeWidth={1.2} /></svg>;
}

function Bars({ v }: { v: number[] }) {
  const vals = v.length ? v : [0];
  const max = Math.max(1, ...vals);
  return (
    <svg width={vals.length * 8} height={28}>
      {vals.map((x, i) => {
        const h = 3 + (x / max) * 24;
        return <rect key={i} x={i * 8} y={28 - h} width={3} height={h} fill="#3a3a3a" />;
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
    <div className={`bg-[#141414] border border-[#242424] rounded-lg w-full ${className}`}>
      <div className="h-3.5 border-b border-[#1e1e1e] flex gap-[3px] px-1.5 items-center">
        <i className="w-[3px] h-[3px] rounded-full bg-[#3a3a3a]" /><i className="w-[3px] h-[3px] rounded-full bg-[#3a3a3a]" />
        <i className="w-[3px] h-[3px] rounded-full bg-[#3a3a3a]" />
      </div>
      <div className="px-3 pt-2 pb-1.5 text-[12px] font-medium">{title}{sub && <span className="text-dim font-normal"> / {sub}</span>}</div>
      {rows.length === 0 && <div className="mx-2 mb-2 px-2 py-1.5 rounded bg-[#1b1b1b] text-[11px] text-dim">нет</div>}
      {rows.map(([k, v, cls], i) => (
        <div key={i} className="mx-2 mb-1.5 px-2 py-1.5 rounded bg-[#1b1b1b] flex justify-between gap-2 text-[11px] text-[#bdbdbd]">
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
        <div className="absolute left-1/4 right-1/4 top-1/2 border-t border-dashed border-[#4a4a4a]" />
        <div className="absolute left-1/4 top-1/2 h-1/2 dotted-v" /><div className="absolute right-1/4 top-1/2 h-1/2 dotted-v" />
        <span className="absolute left-1/4 bottom-0 -translate-x-1/2 w-[5px] h-[5px] rounded-full bg-text" />
        <span className="absolute right-1/4 bottom-0 translate-x-1/2 w-[5px] h-[5px] rounded-full bg-text" />
      </>) : (<>
        <div className="absolute left-1/2 top-1/2 h-1/2 dotted-v" />
        <span className="absolute left-1/2 bottom-0 -translate-x-1/2 w-[5px] h-[5px] rounded-full bg-text" />
      </>)}
    </div>
  );
}

function DecisionPath({ id }: { id: string }) {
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
        <span className="mono text-[10.5px] text-dim truncate">// ПУТЬ РЕШЕНИЯ / #{d.id.slice(0, 6)} {d.symbol}</span>
        <button className="ml-auto mono text-[10.5px] text-dim hover:text-text whitespace-nowrap" onClick={() => open(d.id)}>полный трейс →</button>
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
            d.realized_pnl ? ["PnL", `${signed(d.realized_pnl)}${d.r_multiple ? ` · ${signed(d.r_multiple, 2)}R` : ""}`, pnlClass(d.realized_pnl)]
              : ["Цена", d.order?.avg_price ? fmtPrice(d.order.avg_price) : "—"],
          ]} />
      </div>
      <div className="mt-4 text-[12px] text-[#bdbdbd] leading-relaxed">{d.summary}</div>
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
    <div className="h-9 border-t border-line flex items-center gap-8 px-4 mono text-[10.5px] text-dim shrink-0 max-md:flex-wrap max-md:h-auto max-md:py-2 max-md:gap-x-4 max-md:gap-y-1 max-md:px-2">
      <span className="flex items-center gap-1.5"><span className={`w-1.5 h-1.5 rounded-full ${on ? "bg-up" : "bg-down"}`} />{on}/{agents.length} агентов включено</span>
      <span>PnL за день <span className={pnlClass(dayPnl)}>{dayPnl === null ? "—" : signed(dayPnl)}</span></span>
      <span>Позиции {positions.length}</span>
      <span className="flex items-center gap-1.5"><span className={`w-1.5 h-1.5 rounded-full ${ws ? "bg-up" : "bg-down"}`} />WS</span>
      <span className="ml-auto max-md:ml-0">© SWARM</span>
    </div>
  );
}
