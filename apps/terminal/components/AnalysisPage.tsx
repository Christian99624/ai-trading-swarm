"use client";

import { useEffect, useState } from "react";
import { AnalyticsPanel } from "@/components/Analytics";
import { api } from "@/lib/api";
import { price as fmtPrice, pnlClass, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { GroupStat, LabResults, Position } from "@/lib/types";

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
      <div className="panel-title justify-between"><span>{title}</span>{hint && <span className="text-accent normal-case tracking-normal">{hint}</span>}</div>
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
      <line x1={5} y1={11} x2={W + 5} y2={11} stroke="#25252a" strokeWidth={4} />
      <line x1={X(e)} y1={11} x2={X(m)} y2={11} stroke={good ? "#22c55e" : "#ef4444"} strokeWidth={4} />
      {sl !== null && <rect x={X(sl) - 1} y={3} width={2} height={16} fill="#ef4444"><title>стоп {fmtPrice(sl)}</title></rect>}
      {tp !== null && <rect x={X(tp) - 1} y={3} width={2} height={16} fill="#22c55e"><title>тейк {fmtPrice(tp)}</title></rect>}
      <rect x={X(e) - 1} y={5} width={2} height={12} fill="#fff"><title>вход {fmtPrice(e)}</title></rect>
      <circle cx={X(m)} cy={11} r={4} fill="#ff7a1a"><title>цена {fmtPrice(m)}</title></circle>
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

const STATUS: Record<string, string> = {
  no_trade: "без сделки", proposed: "предложено", awaiting_user: "ждёт вас", submitted: "отправлено",
  rejected: "отклонено", expired: "истекло", executed: "исполнено", open: "в работе", closed: "закрыта",
};

function DecisionFeed() {
  const decisions = useStore((s) => s.decisions);
  const open = useStore((s) => s.setOpenDecision);
  if (!decisions.length) return <div className="text-dim">решений пока нет</div>;
  return (
    <div className="space-y-0.5 max-h-[300px] overflow-auto">
      {decisions.slice(0, 60).map((d) => {
        const tone = d.side === "buy" ? "text-up" : d.side === "sell" ? "text-down" : "text-dim";
        return (
          <button key={d.id} onClick={() => open(d.id)}
            className="w-full text-left grid grid-cols-[42px_78px_1fr] gap-2 py-0.5 border-b border-[#18181b] hover:bg-panel2">
            <span className="text-dim tabular-nums">{new Date(d.ts).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" })}</span>
            <span className="text-accent truncate">{STATUS[d.status] ?? d.status}</span>
            <span className="truncate">
              <span className={tone}>{d.side ? (d.side === "buy" ? "LONG " : "SHORT ") : ""}</span>
              {d.symbol} <span className="text-dim">{d.strategy ?? ""} · {d.summary}</span>
            </span>
          </button>
        );
      })}
    </div>
  );
}
