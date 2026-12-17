"use client";

import {
  AreaSeries, ColorType, CrosshairMode, LineSeries, createChart, type IChartApi, type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { CHART_FONT, applyChartFont } from "@/lib/chartFont";
import { num, pnlClass, signed } from "@/lib/format";
import type { AgentStat, AnalyticsSummary, EquityPoint, GroupStat, HourStat } from "@/lib/types";

const PERIODS = [[1, "24ч"], [7, "7д"], [30, "30д"], [0, "всё"]] as const;
const SOURCES = [["all", "все"], ["agents", "агенты"], ["manual", "ручные"]] as const;
type Source = (typeof SOURCES)[number][0];

const STRATEGY_NAMES: Record<string, string> = {
  trend_pullback: "Откат по тренду", range_reversion: "Отбой во флэте", breakout: "Пробой уровня",
  liquidation_fade: "Каскад ликвидаций", funding_reversal: "Экстремальный фандинг",
  session_breakout: "Открытие сессии", vwap_reversion: "Возврат к VWAP", manual: "Ручные сделки",
};
const EXIT_NAMES: Record<string, string> = {
  stop_loss: "Стоп-лосс", take_profit: "Тейк-профит", manual: "Вручную", agent_exit: "Exit Agent",
  "kill switch flatten": "Kill Switch", flatten: "Закрытие всех", system: "Система",
};
const AGENT_NAMES: Record<string, string> = {
  market_analyst: "Market Analyst", entry: "Entry", scalper: "Scalper", news: "News", hedge: "Hedge",
  strategy: "Strategy", risk_manager: "Risk Manager", exit: "Exit",
};
const STATUS_NAMES: Record<string, string> = {
  no_trade: "без сделки", proposed: "предложено", awaiting_user: "ждёт вас", submitted: "отправлено",
  rejected: "отклонено", expired: "истекло", executed: "исполнено", open: "в работе",
};

const pct = (v: number | null | undefined, d = 1) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(d)}%`);
const ratio = (v: number | null | undefined) =>
  v === null || v === undefined ? "—" : !Number.isFinite(v) ? "∞" : v.toFixed(2);
const dur = (s: number | null) => {
  if (s === null) return "—";
  if (s < 3600) return `${Math.round(s / 60)}м`;
  return s < 86400 ? `${(s / 3600).toFixed(1)}ч` : `${(s / 86400).toFixed(1)}д`;
};

export function AnalyticsPanel({ children }: { children?: React.ReactNode } = {}) {
  const [days, setDays] = useState<number>(30);
  const [source, setSource] = useState<Source>("all");
  const [sum, setSum] = useState<AnalyticsSummary | null>(null);
  const [eq, setEq] = useState<EquityPoint[]>([]);
  const [strat, setStrat] = useState<GroupStat[]>([]);
  const [inst, setInst] = useState<GroupStat[]>([]);
  const [exits, setExits] = useState<GroupStat[]>([]);
  const [hours, setHours] = useState<HourStat[]>([]);
  const [agents, setAgents] = useState<AgentStat[]>([]);
  const [err, setErr] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    const load = async () => {
      try {
        const [s, e, st, i, ex, h, ag] = await Promise.all([
          api.analyticsSummary(days, source), api.analyticsEquity(days), api.analyticsGroup("by-strategy", days, source),
          api.analyticsGroup("by-instrument", days, source), api.analyticsGroup("by-exit", days, source),
          api.analyticsHours(days, source), api.analyticsAgents(days),
        ]);
        if (!live) return;
        setSum(s); setEq(e.points); setStrat(st); setInst(i); setExits(ex); setHours(h); setAgents(ag); setErr(null);
      } catch (e) {
        if (live) setErr((e as Error).message);
      }
    };
    void load();
    const t = setInterval(load, 30000);
    return () => { live = false; clearInterval(t); };
  }, [days, source]);

  const s = sum?.summary;
  const e = sum?.equity;
  return (
    <div className="p-2 space-y-3 text-[11px]">
      <div className="flex items-center gap-4 max-md:flex-wrap max-md:gap-2">
        <Seg items={PERIODS} value={days} onChange={setDays} />
        <Seg items={SOURCES} value={source} onChange={setSource} />
        <span className="text-dim">график и просадка по всему счёту, остальное по выбранным сделкам</span>
        {err && <span className="text-down">{err}</span>}
      </div>

      <div className="grid grid-cols-5 xl:grid-cols-10 gap-2 max-md:grid-cols-2">
        <Tile label="Чистый PnL" value={s ? signed(s.net_pnl) : "—"} cls={pnlClass(s?.net_pnl)} sub="USDT, после комиссий" />
        <Tile label="Доходность" value={pct(e?.return_pct, 2)} cls={pnlClass(e?.return_pct)} sub={`за ${e?.days ?? 0} дн.`} />
        <Tile label="Сделок" value={s ? String(s.trades) : "—"} sub={s ? `${s.wins} / ${s.losses} (+/−)` : ""} />
        <Tile label="Винрейт" value={pct(s?.win_rate)} />
        <Tile label="Profit factor" value={ratio(s?.profit_factor)} sub="прибыль / убыток" />
        <Tile label="Ожидание" value={s?.expectancy == null ? "—" : signed(s.expectancy)} cls={pnlClass(s?.expectancy)} sub="USDT на сделку" />
        <Tile label="Средний R" value={s?.avg_r == null ? "—" : s.avg_r.toFixed(2)} cls={pnlClass(s?.avg_r)} sub="сделки агентов" />
        <Tile label="Макс. просадка" value={pct(e?.max_drawdown_pct, 2)} cls={e && e.max_drawdown_pct > 0 ? "text-down" : ""} sub={`сейчас ${pct(e?.current_drawdown_pct, 2)}`} />
        <Tile label="Sharpe" value={ratio(e?.sharpe)} sub={e?.sharpe == null ? "нужно ≥ 7 дней" : "дневной, годовой"} />
        <Tile label="Sortino" value={ratio(e?.sortino)} sub={`серия убытков ${s?.max_loss_streak ?? 0}`} />
      </div>

      <div className="grid grid-cols-1 xl:grid-cols-[3fr_2fr] gap-3">
        <div className="space-y-1">
          <Title>Кривая equity, USDT</Title>
          <EquityChart points={eq} />
          <Title>Просадка от пика</Title>
          <DrawdownChart points={eq} />
        </div>
        <div className="space-y-3">
          <Title>Воронка решений</Title>
          <Funnel sum={sum} />
          <Title>PnL по часу входа (UTC)</Title>
          <Hours rows={hours} />
        </div>
      </div>

      {children}

      <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
        <div><Title>По стратегиям</Title><GroupTable rows={strat} names={STRATEGY_NAMES} /></div>
        <div><Title>По инструментам</Title><GroupTable rows={inst} /></div>
        <div><Title>По агентам</Title><AgentsTable rows={agents} /></div>
        <div><Title>По причине выхода</Title><GroupTable rows={exits} names={EXIT_NAMES} /></div>
      </div>
    </div>
  );
}

function Seg<T extends string | number>({ items, value, onChange }: {
  items: readonly (readonly [T, string])[]; value: T; onChange: (v: T) => void;
}) {
  return (
    <div className="flex border border-line rounded overflow-hidden">
      {items.map(([v, label]) => (
        <button key={String(v)} onClick={() => onChange(v)}
          className={`px-2 py-0.5 ${v === value ? "bg-accent text-black font-semibold" : "text-dim hover:text-text"}`}>
          {label}
        </button>
      ))}
    </div>
  );
}

function Title({ children }: { children: React.ReactNode }) {
  return <div className="text-dim text-[10px] uppercase tracking-wider mb-1">{children}</div>;
}

function Tile({ label, value, sub, cls = "" }: { label: string; value: string; sub?: string; cls?: string }) {
  return (
    <div className="bg-panel2 border border-line rounded px-2 py-1.5">
      <div className="text-dim text-[10px] uppercase tracking-wider">{label}</div>
      <div className={`text-[15px] tabular-nums ${cls}`}>{value}</div>
      {sub && <div className="text-dim text-[10px]">{sub}</div>}
    </div>
  );
}

const CHART_OPTS = {
  autoSize: true,
  layout: { background: { type: ColorType.Solid, color: "#0d0d0f" }, textColor: "#7c7c86", fontSize: 10,
    fontFamily: CHART_FONT, attributionLogo: false },
  grid: { vertLines: { visible: false }, horzLines: { color: "#16161a" } },
  crosshair: { mode: CrosshairMode.Magnet },
  rightPriceScale: { borderColor: "#25252a" },
  timeScale: { borderColor: "#25252a", timeVisible: true, secondsVisible: false },
} as const;

function useChart(build: (c: IChartApi) => (pts: EquityPoint[]) => void, points: EquityPoint[]) {
  const box = useRef<HTMLDivElement>(null);
  const setter = useRef<((pts: EquityPoint[]) => void) | null>(null);
  const chart = useRef<IChartApi | null>(null);
  useEffect(() => {
    if (!box.current) return;
    const c = createChart(box.current, CHART_OPTS);
    chart.current = c;
    setter.current = build(c);
    const cancelFont = applyChartFont(c);
    return () => { cancelFont(); c.remove(); chart.current = null; setter.current = null; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  useEffect(() => {
    setter.current?.(points);
    chart.current?.timeScale().fitContent();
  }, [points]);
  return box;
}

function EquityChart({ points }: { points: EquityPoint[] }) {
  const box = useChart((c) => {
    const s = c.addSeries(LineSeries, { color: "#ff7a1a", lineWidth: 2, priceLineVisible: false });
    return (pts) => s.setData(pts.map((p) => ({ time: p.ts as UTCTimestamp, value: p.equity })));
  }, points);
  return (
    <div className="relative">
      <div ref={box} className="h-48 border border-line rounded" />
      {points.length === 0 && <Overlay text="нет снимков equity за период" />}
    </div>
  );
}

function DrawdownChart({ points }: { points: EquityPoint[] }) {
  const box = useChart((c) => {
    const s = c.addSeries(AreaSeries, {
      lineColor: "#ef4444", topColor: "rgba(239,68,68,0.05)", bottomColor: "rgba(239,68,68,0.35)", lineWidth: 2,
      invertFilledArea: true, priceLineVisible: false,
      priceFormat: { type: "custom", formatter: (v: number) => `${v.toFixed(2)}%`, minMove: 0.01 },
    });
    return (pts) => s.setData(pts.map((p) => ({ time: p.ts as UTCTimestamp, value: -p.drawdown_pct * 100 })));
  }, points);
  return <div ref={box} className="h-20 border border-line rounded" />;
}

function Overlay({ text }: { text: string }) {
  return <div className="absolute inset-0 flex items-center justify-center text-dim pointer-events-none">{text}</div>;
}

function Funnel({ sum }: { sum: AnalyticsSummary | null }) {
  if (!sum) return <div className="text-dim">загрузка…</div>;
  const entries = Object.entries(sum.decisions).sort((a, b) => b[1] - a[1]);
  const total = entries.reduce((a, [, v]) => a + v, 0);
  const vetoes = Object.entries(sum.vetoes).sort((a, b) => b[1] - a[1]);
  if (!total) return <div className="text-dim">решений за период нет</div>;
  const traded = (sum.decisions.executed ?? 0) + (sum.decisions.open ?? 0) + (sum.decisions.closed ?? 0);
  const vetoTotal = vetoes.reduce((a, [, v]) => a + v, 0);
  return (
    <div className="space-y-1">
      <Hourglass total={total} traded={traded} vetoes={vetoTotal} rejected={sum.decisions.rejected ?? 0} />
      {entries.map(([k, v]) => (
        <div key={k} className="grid grid-cols-[110px_1fr_48px] items-center gap-2" title={`${STATUS_NAMES[k] ?? k}: ${v} из ${total}`}>
          <span className="text-dim">{STATUS_NAMES[k] ?? k}</span>
          <div className="h-2 bg-panel2 rounded"><div className="h-2 rounded bg-accent" style={{ width: `${(v / total) * 100}%` }} /></div>
          <span className="tabular-nums text-right">{v}</span>
        </div>
      ))}
      {vetoes.length > 0 && (
        <div className="text-dim pt-1">
          Вето: {vetoes.map(([k, v]) => `${AGENT_NAMES[k] ?? k} ${v}`).join(" · ")}
        </div>
      )}
    </div>
  );
}

/** Decision funnel drawn as an hourglass: every decision enters at the top, the trades leave at the bottom. */
function Hourglass({ total, traded, vetoes, rejected }: { total: number; traded: number; vetoes: number; rejected: number }) {
  let seed = 7;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const outShare = Math.max(0.12, Math.min(1, traded / Math.max(1, total)) ** 0.35);
  const lines = Array.from({ length: 220 }, () => {
    const y = 12 + rnd() * 196;
    const top = y < 110;
    const t = Math.abs(y - 110) / 98;
    const spread = (16 + t * 210) * (top ? 1 : outShare);
    return { x: 260 + (rnd() - 0.5) * 2 * spread, y, o: 0.05 + rnd() * 0.14 };
  });
  return (
    <svg viewBox="0 0 520 220" className="w-full h-auto max-h-64" role="img" aria-label="воронка решений">
      {lines.map((l, i) => (
        <line key={i} x1={260 + (l.x - 260) * 0.12} y1={110} x2={l.x} y2={l.y} stroke="#ffd9b8" strokeOpacity={l.o} />
      ))}
      <ellipse cx={260} cy={12} rx={230} ry={9} fill="none" stroke="#ff7a1a" strokeOpacity={0.45} />
      <ellipse cx={260} cy={208} rx={230 * outShare} ry={9} fill="none" stroke="#ff7a1a" strokeOpacity={0.45} />
      <circle cx={260} cy={110} r={5} fill="#fff" />
      <text x={6} y={34} fill="#9a9aa3" fontSize={11}>IN · {total} решений</text>
      <text x={6} y={200} fill="#9a9aa3" fontSize={11}>OUT · {traded} сделок</text>
      <text x={292} y={106} fill="#ff7a1a" fontSize={11}>RISK ENGINE · {rejected} отказов</text>
      <text x={292} y={121} fill="#7c7c86" fontSize={10}>вето агентов {vetoes}</text>
    </svg>
  );
}

function Hours({ rows }: { rows: HourStat[] }) {
  const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.net_pnl)));
  if (!rows.some((r) => r.trades)) return <div className="text-dim">сделок за период нет</div>;
  return (
    <div>
      <div className="grid grid-cols-24 gap-[2px] h-16 items-center" style={{ gridTemplateColumns: "repeat(24, 1fr)" }}>
        {rows.map((r) => {
          const h = (Math.abs(r.net_pnl) / max) * 50;
          return (
            <div key={r.hour} className="relative h-16 hover:bg-panel2 rounded-sm"
              title={`${String(r.hour).padStart(2, "0")}:00 UTC · сделок ${r.trades} · PnL ${signed(r.net_pnl)} · винрейт ${pct(r.win_rate, 0)}`}>
              <div className="absolute left-0 right-0 top-1/2 border-t border-line" />
              {r.trades > 0 && (
                <div className={`absolute left-[15%] right-[15%] rounded-sm ${r.net_pnl >= 0 ? "bg-up" : "bg-down"}`}
                  style={r.net_pnl >= 0 ? { bottom: "50%", height: `${h}%` } : { top: "50%", height: `${h}%` }} />
              )}
            </div>
          );
        })}
      </div>
      <div className="flex justify-between text-dim text-[10px] tabular-nums"><span>00</span><span>06</span><span>12</span><span>18</span><span>23</span></div>
    </div>
  );
}

function GroupTable({ rows, names = {} }: { rows: GroupStat[]; names?: Record<string, string> }) {
  if (!rows.length) return <div className="text-dim">сделок за период нет</div>;
  return (
    <table className="grid-table">
      <thead><tr><th></th><th>Сделок</th><th>Винрейт</th><th>PF</th><th>Ср. R</th><th>Ср. время</th><th>PnL</th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.key}>
            <td>{names[r.key] ?? r.key} {names[r.key] && <span className="text-dim">{r.key}</span>}</td>
            <td className="tabular-nums">{r.trades}</td>
            <td className="tabular-nums">{pct(r.win_rate, 0)}</td>
            <td className="tabular-nums">{ratio(r.profit_factor)}</td>
            <td className={`tabular-nums ${pnlClass(r.avg_r)}`}>{r.avg_r == null ? "—" : r.avg_r.toFixed(2)}</td>
            <td className="tabular-nums text-dim">{dur(r.avg_duration_s)}</td>
            <td className={`tabular-nums ${pnlClass(r.net_pnl)}`}>{signed(r.net_pnl)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function AgentsTable({ rows }: { rows: AgentStat[] }) {
  if (!rows.length) return <div className="text-dim">агенты ещё не запускались</div>;
  return (
    <table className="grid-table">
      <thead><tr>
        <th>Агент</th><th>Запусков</th><th title="голосовал за сторону сделки">За</th><th>Винрейт «за»</th>
        <th title="голосовал против, но сделка открылась; «прав» = сделка убыточна">Против (прав)</th>
        <th>Вето</th><th>Ошибок</th><th>Задержка</th><th>LLM, $</th>
      </tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.agent}>
            <td>{AGENT_NAMES[r.agent] ?? r.agent}</td>
            <td className="tabular-nums">{r.runs}</td>
            <td className="tabular-nums">{r.votes_with || "—"}</td>
            <td className="tabular-nums">{pct(r.win_rate_with, 0)}</td>
            <td className="tabular-nums">{r.votes_against ? `${r.votes_against} (${r.right_against})` : "—"}</td>
            <td className="tabular-nums">{r.vetoes || "—"}</td>
            <td className={`tabular-nums ${r.errors ? "text-down" : "text-dim"}`}>{r.errors || "—"}</td>
            <td className="tabular-nums text-dim">{num(r.avg_latency_ms, 0)} мс</td>
            <td className="tabular-nums text-dim">{r.llm_cost_usd ? r.llm_cost_usd.toFixed(3) : "—"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
