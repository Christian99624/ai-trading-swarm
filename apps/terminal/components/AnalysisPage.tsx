"use client";

import { CoinLink } from "@/components/CoinLink";
import { useEffect, useState } from "react";
import { AnalyticsPanel } from "@/components/Analytics";
import { PageHero } from "@/components/Brand";
import { StatusPill } from "@/components/Agents";
import { api } from "@/lib/api";
import { price as fmtPrice, pnlClass, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { GroupStat, LabResults, Position } from "@/lib/types";

const ratio = (v: number | null | undefined) => (v == null ? "—" : !Number.isFinite(v) ? "∞" : v.toFixed(2));
const pct = (v: number | null | undefined, d = 0) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);

/** Top-level "Анализ" page: account analytics plus live positions, strategies vs their backtest, decision feed. */
export function AnalysisPage() {
  return (
    <AnalyticsPanel
      hero={(controls) => (
        <PageHero index="II.01" crumb="АНАЛИЗ / СЧЁТ BYBIT DEMO" title="Анализ" tail=" · как идёт торговля">{controls}</PageHero>
      )}
      positions={<OpenPositions />} strategies={<StrategiesVsBacktest />} decisions={<DecisionFeed />} />
  );
}

export function RangeBar({ p }: { p: Position }) {
  const long = p.side === "buy";
  const e = Number(p.avg_entry), m = Number(p.mark ?? p.avg_entry);
  const sl = p.stop_loss ? Number(p.stop_loss) : null, tp = p.take_profit ? Number(p.take_profit) : null;
  const vals = [e, m, sl, tp].filter((v): v is number => v !== null && Number.isFinite(v));
  const lo = Math.min(...vals), hi = Math.max(...vals), r = hi - lo || 1;
  const W = 220;
  const X = (v: number) => 5 + ((v - lo) / r) * W;
  const good = (m - e) * (long ? 1 : -1) >= 0;
  return (
    <svg width={W + 10} height={22} aria-label="стоп, вход, цена, тейк">
      <line x1={5} y1={11} x2={W + 5} y2={11} stroke="var(--color-line)" strokeWidth={4} />
      <line x1={X(e)} y1={11} x2={X(m)} y2={11} stroke={good ? "var(--color-up)" : "var(--color-down)"} strokeWidth={4} />
      {sl !== null && <rect x={X(sl) - 1} y={3} width={2} height={16} fill="var(--color-down)"><title>стоп {fmtPrice(sl)}</title></rect>}
      {tp !== null && <rect x={X(tp) - 1} y={3} width={2} height={16} fill="var(--color-up)"><title>тейк {fmtPrice(tp)}</title></rect>}
      <rect x={X(e) - 1} y={5} width={2} height={12} fill="var(--color-text)"><title>вход {fmtPrice(e)}</title></rect>
      <circle cx={X(m)} cy={11} r={4} fill="var(--color-accent)"><title>цена {fmtPrice(m)}</title></circle>
    </svg>
  );
}

function OpenPositions() {
  const positions = useStore((s) => s.positions);
  const decisions = useStore((s) => s.decisions);
  if (!positions.length) return <div className="px-4 pb-4 text-dim">открытых позиций нет</div>;
  const strategyOf = (p: Position) =>
    decisions.find((d) => d.symbol === p.symbol && d.status === "open")?.strategy ?? p.source;
  return (
    <table className="grid-table">
      <thead><tr><th>Инструмент</th><th>Сторона</th><th>Стратегия</th><th>Стоп · вход · цена · тейк</th><th>PnL</th><th>Открыта</th></tr></thead>
      <tbody>
        {positions.map((p) => {
          const e = Number(p.avg_entry), m = Number(p.mark ?? p.avg_entry);
          const ch = ((m - e) / e) * (p.side === "buy" ? 1 : -1);
          return (
            <tr key={p.id}>
              <td><CoinLink symbol={p.symbol} venue={p.venue} /> <span className="text-dim">{p.venue}</span></td>
              <td className={p.side === "buy" ? "text-up" : "text-down"}>{p.side === "buy" ? "LONG" : "SHORT"}</td>
              <td><span className="chip">{strategyOf(p).replace(/^(lab|agents):/, "")}</span></td>
              <td><RangeBar p={p} /></td>
              <td className={`tabular-nums ${pnlClass(ch)}`}>{signed(ch * 100)}%
                <span className="text-dim"> {p.unrealized_pnl ? signed(p.unrealized_pnl) : ""}</span></td>
              <td className="text-dim">{new Date(p.opened_at).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function StrategiesVsBacktest() {
  const [rows, setRows] = useState<GroupStat[]>([]);
  const [lab, setLab] = useState<LabResults | null>(null);
  useEffect(() => {
    const load = () => api.analyticsGroup("by-strategy", 0, "agents").then(setRows).catch(() => setRows([]));
    void load();
    api.labResults().then(setLab).catch(() => setLab(null));
    const t = setInterval(load, 60_000);
    return () => clearInterval(t);
  }, []);
  if (!rows.length) return <div className="px-4 pb-4 text-dim">сделок агентов пока нет</div>;
  return (
    <table className="grid-table">
      <thead><tr><th>Стратегия</th><th>Сделок</th><th>Винрейт</th><th>PF</th><th>PnL</th>
        <th title="бэктест, out-of-sample 2024+">PF бэктеста</th><th title="бэктест, out-of-sample">Винрейт бэктеста</th><th>Лаб.</th></tr></thead>
      <tbody>
        {rows.map((r) => {
          const code = r.key.replace(/^lab:/, "");
          const bt = lab?.strategies.find((s) => s.code === code);
          return (
            <tr key={r.key}>
              <td><b className="font-bold">{code}</b> <span className="text-dim">{bt ? "лаборатория" : "агенты"}</span></td>
              <td className="tabular-nums">{r.trades}</td>
              <td className="tabular-nums">{pct(r.win_rate)}</td>
              <td className="tabular-nums">{ratio(r.profit_factor)}</td>
              <td className={`tabular-nums ${pnlClass(r.net_pnl)}`}>{signed(r.net_pnl)}</td>
              <td className="tabular-nums text-dim">{ratio(bt?.out_of_sample.profit_factor)}</td>
              <td className="tabular-nums text-dim">{pct(bt?.out_of_sample.win_rate)}</td>
              <td>{bt ? <span className={`pill ${bt.verdict === "PASS" ? "pill-ok" : bt.verdict === "WATCH" ? "pill-wait" : "pill-no"}`}>{bt.verdict}</span> : <span className="text-dim">—</span>}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}


function DecisionFeed() {
  const decisions = useStore((s) => s.decisions);
  const open = useStore((s) => s.setOpenDecision);
  if (!decisions.length) return <div className="px-4 pb-4 text-dim">решений пока нет</div>;
  return (
    <div className="px-3 pb-3 space-y-0.5 max-h-[600px] overflow-auto">
      {decisions.slice(0, 60).map((d) => {
        const tone = d.side === "buy" || d.side === "long" ? "text-up" : d.side === "sell" || d.side === "short" ? "text-down" : "text-dim";
        return (
          <button key={d.id} onClick={() => open(d.id)}
            className="w-full text-left grid grid-cols-[42px_104px_1fr] gap-2 py-1 items-center border-b border-line hover:bg-panel2">
            <span className="text-dim tabular-nums">{new Date(d.ts).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}</span>
            <span><StatusPill status={d.status} /></span>
            <span className="truncate">
              <span className={tone}>{d.side ? (d.side === "buy" || d.side === "long" ? "LONG " : "SHORT ") : ""}</span>
              {d.symbol} <span className="text-dim">{d.strategy ?? ""} · {d.summary}</span>
            </span>
          </button>
        );
      })}
    </div>
  );
}
