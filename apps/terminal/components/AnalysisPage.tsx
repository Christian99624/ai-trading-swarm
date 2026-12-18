"use client";

import { useEffect, useState } from "react";
import { AnalyticsPanel } from "@/components/Analytics";
import { StatusPill } from "@/components/Agents";
import { api } from "@/lib/api";
import { price as fmtPrice, pnlClass, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { GroupStat, LabResults, Position } from "@/lib/types";
import { C } from "@/lib/theme";

const ratio = (v: number | null | undefined) => (v == null ? "—" : !Number.isFinite(v) ? "∞" : v.toFixed(2));
const pct = (v: number | null | undefined, d = 0) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);

/** Top-level "Анализ" page: account analytics plus live positions, strategies vs their backtest, decision feed. */
export function AnalysisPage() {
  return (
    <AnalyticsPanel>
      <div className="grid grid-cols-1 xl:grid-cols-[1.3fr_1.1fr_0.9fr] gap-2">
        <Box title="Открытые позиции" hint="стоп ▮  вход │  цена ●  тейк ▮"><OpenPositions /></Box>
        <Box title="Стратегии в paper" hint="сравнение с бэктестом"><StrategiesVsBacktest /></Box>
        <Box title="Решения агентов" hint="● live"><DecisionFeed /></Box>
      </div>
    </AnalyticsPanel>
  );
}

function Box({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="panel min-w-0">
      <div className="panel-title"><span>{title}</span>{hint && <span className="ml-auto text-dim normal-case tracking-normal">{hint}</span>}</div>
      <div className="p-2 overflow-auto">{children}</div>
    </div>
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
      <line x1={5} y1={11} x2={W + 5} y2={11} stroke={C.line} strokeWidth={4} />
      <line x1={X(e)} y1={11} x2={X(m)} y2={11} stroke={good ? C.up : C.down} strokeWidth={4} />
      {sl !== null && <rect x={X(sl) - 1} y={3} width={2} height={16} fill={C.down}><title>стоп {fmtPrice(sl)}</title></rect>}
      {tp !== null && <rect x={X(tp) - 1} y={3} width={2} height={16} fill={C.up}><title>тейк {fmtPrice(tp)}</title></rect>}
      <rect x={X(e) - 1} y={5} width={2} height={12} fill="#fff"><title>вход {fmtPrice(e)}</title></rect>
      <circle cx={X(m)} cy={11} r={4} fill={C.accent}><title>цена {fmtPrice(m)}</title></circle>
    </svg>
  );
}

function OpenPositions() {
  const positions = useStore((s) => s.positions);
  const decisions = useStore((s) => s.decisions);
  if (!positions.length) return <div className="text-dim">открытых позиций нет</div>;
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
              <td>{p.symbol} <span className="text-dim">{p.venue}</span></td>
              <td className={p.side === "buy" ? "text-up" : "text-down"}>{p.side === "buy" ? "LONG" : "SHORT"}</td>
              <td><span className="border border-accent/60 text-accent px-1 rounded-sm text-[10px]">{strategyOf(p)}</span></td>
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
  if (!rows.length) return <div className="text-dim">сделок агентов пока нет</div>;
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
              <td>{code} <span className="text-dim">{bt ? "лаборатория" : "агенты"}</span></td>
              <td className="tabular-nums">{r.trades}</td>
              <td className="tabular-nums">{pct(r.win_rate)}</td>
              <td className="tabular-nums">{ratio(r.profit_factor)}</td>
              <td className={`tabular-nums ${pnlClass(r.net_pnl)}`}>{signed(r.net_pnl)}</td>
              <td className="tabular-nums text-dim">{ratio(bt?.out_of_sample.profit_factor)}</td>
              <td className="tabular-nums text-dim">{pct(bt?.out_of_sample.win_rate)}</td>
              <td className={bt ? (bt.verdict === "PASS" ? "text-up" : bt.verdict === "WATCH" ? "text-accent" : "text-down") : "text-dim"}>
                {bt?.verdict ?? "—"}</td>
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
  if (!decisions.length) return <div className="text-dim">решений пока нет</div>;
  return (
    <div className="space-y-0.5 max-h-[300px] overflow-auto">
      {decisions.slice(0, 60).map((d) => {
        const tone = d.side === "buy" || d.side === "long" ? "text-up" : d.side === "sell" || d.side === "short" ? "text-down" : "text-dim";
        return (
          <button key={d.id} onClick={() => open(d.id)}
            className="w-full text-left grid grid-cols-[42px_104px_1fr] gap-2 py-1 items-center border-b border-[#161616] hover:bg-panel2">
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
