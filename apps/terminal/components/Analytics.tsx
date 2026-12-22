"use client";

import { CoinLink } from "@/components/CoinLink";
import {
  AreaSeries, ColorType, CrosshairMode, LineSeries, createChart, type IChartApi, type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useRef, useState } from "react";
import { DemoVsTest } from "@/components/DemoVsTest";
import { EquityDaily } from "@/components/EquityDaily";
import { WeeklyReport } from "@/components/WeeklyReport";
import { api } from "@/lib/api";
import { CHART_FONT, applyChartFont } from "@/lib/chartFont";
import { num, pnlClass, signed } from "@/lib/format";
import type { AgentStat, AnalyticsSummary, EquityPoint, GroupStat, HourStat, Position } from "@/lib/types";
import { useStore } from "@/lib/store";
import { C, alpha, useTheme } from "@/lib/theme";

const PERIODS = [[1, "24ч"], [7, "7д"], [30, "30д"], [0, "Всё"]] as const;
const SOURCES = [["all", "Все сделки"], ["agents", "Агенты и лаборатория"], ["manual", "Ручные"]] as const;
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
  market_regime: "Market Regime", liquidity: "Liquidity", orchestrator: "Orchestrator", market_analyst: "Market Analyst", entry: "Entry", scalper: "Scalper", news: "News", hedge: "Hedge",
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

const TABS = [["overview", "Обзор"], ["weekly", "Недельный отчёт"], ["daily", "Капитал по дням"], ["strategies", "Демо против теста"], ["trades", "Сделки"], ["positions", "Открытые позиции"],
  ["decisions", "Решения агентов"]] as const;
type Tab = (typeof TABS)[number][0];

/** "Анализ": period and source in the page heading, then tabs so each question has its own screen. */
export function AnalyticsPanel({ hero, positions, decisions }: {
  hero: (controls: React.ReactNode) => React.ReactNode; positions: React.ReactNode; decisions: React.ReactNode;
}) {
  const [days, setDays] = useState<number>(30);
  const [source, setSource] = useState<Source>("all");
  const [tab, setTab] = useState<Tab>("overview");
  const weekFocus = useStore((st) => st.weekFocus);
  useEffect(() => { if (weekFocus) setTab("weekly"); }, [weekFocus]);
  const [sum, setSum] = useState<AnalyticsSummary | null>(null);
  const [eq, setEq] = useState<EquityPoint[]>([]);
  const [strat, setStrat] = useState<GroupStat[]>([]);
  const [inst, setInst] = useState<GroupStat[]>([]);
  const [exits, setExits] = useState<GroupStat[]>([]);
  const [hours, setHours] = useState<HourStat[]>([]);
  const [agents, setAgents] = useState<AgentStat[]>([]);
  const [err, setErr] = useState<string | null>(null);
  const openPositions = useStore((st) => st.positions);
  const closed = useStore((st) => st.trades);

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
  const totalDecisions = Object.values(sum?.decisions ?? {}).reduce((a, b) => a + b, 0);
  const since = days ? Date.now() - days * 86400_000 : 0;
  const periodTrades = closed.filter((t) => t.closed_at && new Date(t.closed_at).getTime() >= since
    && (source === "all" || (source === "manual" ? t.source === "manual" : t.source !== "manual")));
  const badge: Partial<Record<Tab, number>> = {
    strategies: strat.length, trades: s?.trades, positions: openPositions.length, decisions: totalDecisions,
  };

  return (
    <div className="text-[12px]">
      {hero(
        <div className="flex items-center gap-3 flex-wrap">
          {err && <span className="text-down text-[11px]">{err}</span>}
          {tab !== "weekly" && <>
            <Seg items={PERIODS} value={days} onChange={setDays} />
            <Seg items={SOURCES} value={source} onChange={setSource} />
          </>}
        </div>,
      )}
      <div className="px-6 pb-6 space-y-4 max-md:px-2 max-md:space-y-3">
        <div className="panel flex px-2 overflow-x-auto no-scrollbar">
          {TABS.map(([k, label]) => (
            <button key={k} onClick={() => setTab(k)} data-active={tab === k} className="tab whitespace-nowrap flex items-center gap-1.5">
              {label}
              {badge[k] != null && <span className={`text-[10.5px] rounded-full px-1.5 ${tab === k ? "bg-tint text-accent" : "bg-soft text-dim"}`}>{badge[k]}</span>}
            </button>
          ))}
        </div>

        {tab === "overview" && (<>
          <div className="grid grid-cols-6 gap-4 max-xl:grid-cols-3 max-md:grid-cols-2 max-md:gap-2">
            <Tile label="Чистый PnL" value={s ? signed(s.net_pnl) : "—"} cls={pnlClass(s?.net_pnl)} sub={s ? `после комиссий ${num(s.fees)}` : ""} />
            <Tile label="Доходность" value={pct(e?.return_pct, 2)} cls={pnlClass(e?.return_pct)} sub={e?.start ? `с ${num(e.start, 0)} за ${e.days} дн.` : ""} />
            <Tile label="Винрейт" value={pct(s?.win_rate)} sub={s ? `${s.wins} прибыльных из ${s.trades}` : ""} />
            <Tile label="Profit factor" value={ratio(s?.profit_factor)} sub="прибыль / убыток" />
            <Tile label="Макс. просадка" value={e ? `−${pct(e.max_drawdown_pct, 2)}` : "—"} cls={e && e.max_drawdown_pct > 0 ? "text-down" : ""}
              sub={e ? `сейчас −${pct(e.current_drawdown_pct, 2)}` : ""} />
            <div className="panel px-4 py-3">
              <div className="text-[12px] text-muted font-semibold">Качество</div>
              <div className="grid grid-cols-1 gap-y-0.5 mt-1.5 text-[12px] text-muted font-semibold">
                <span className="flex justify-between gap-1">Sharpe<b className="mono text-text font-semibold">{ratio(e?.sharpe)}</b></span>
                <span className="flex justify-between gap-1">Sortino<b className="mono text-text font-semibold">{ratio(e?.sortino)}</b></span>
                <span className="flex justify-between gap-1">Ожидание<b className={`mono font-semibold ${pnlClass(s?.expectancy) || "text-text"}`}>{s?.expectancy == null ? "—" : signed(s.expectancy)}</b></span>
                <span className="flex justify-between gap-1">Ср. R<b className={`mono font-semibold ${pnlClass(s?.avg_r) || "text-text"}`}>{s?.avg_r == null ? "—" : s.avg_r.toFixed(2)}</b></span>
              </div>
            </div>
          </div>

          <div className="grid grid-cols-[2fr_1fr] gap-4 max-xl:grid-cols-1">
            <Card title="Капитал и просадка" hint="весь счёт, USDT">
              <EquityChart points={eq} />
              <div className="px-4 pt-2 text-[11px] text-dim font-semibold">Просадка от пика</div>
              <DrawdownChart points={eq} />
            </Card>
            <Card title="Куда уходят сигналы" hint={days ? `${days} дн.` : "всё время"}><Funnel sum={sum} /></Card>
          </div>

          <div className="grid grid-cols-3 gap-4 max-xl:grid-cols-1">
            <Card title="PnL по стратегиям" hint="USDT"><StrategyBars rows={strat} /></Card>
            <Card title="PnL по часу входа" hint="UTC · где теряем"><Hours rows={hours} /></Card>
            <Card title="Лучшие и худшие сделки"><BestWorst rows={periodTrades} /></Card>
          </div>
        </>)}

        {tab === "strategies" && (
          <div className="grid grid-cols-1 gap-4">
            <DemoVsTest days={days} />
            <div className="grid grid-cols-2 gap-4 max-xl:grid-cols-1">
              <Card title="По стратегиям" hint="за период"><GroupTable rows={strat} names={STRATEGY_NAMES} /></Card>
              <Card title="По причине выхода"><GroupTable rows={exits} names={EXIT_NAMES} /></Card>
            </div>
          </div>
        )}

        {tab === "daily" && <EquityDaily days={days} />}

        {tab === "weekly" && <WeeklyReport />}

        {tab === "trades" && (
          <div className="grid grid-cols-[1fr_1.4fr] gap-4 max-xl:grid-cols-1">
            <Card title="По монетам"><GroupTable rows={inst} /></Card>
            <Card title="Закрытые сделки" hint={`${periodTrades.length} за период`}><TradesTable rows={periodTrades} /></Card>
          </div>
        )}

        {tab === "positions" && <Card title="Открытые позиции" hint="стоп ▮  вход │  цена ●  тейк ▮">{positions}</Card>}

        {tab === "decisions" && (
          <div className="grid grid-cols-[1.3fr_1fr] gap-4 max-xl:grid-cols-1">
            <Card title="Как голосуют агенты" hint="«за» = голосовал за сторону сделки"><AgentsTable rows={agents} /></Card>
            <Card title="Последние решения" hint="клик открывает трейс">{decisions}</Card>
          </div>
        )}
      </div>
    </div>
  );
}

function Card({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="panel min-w-0 overflow-hidden">
      <div className="flex items-center gap-2 px-4 pt-3 pb-2">
        <span className="font-bold text-[13px]">{title}</span>
        {hint && <span className="text-dim text-[11.5px] font-semibold">{hint}</span>}
      </div>
      <div className="overflow-x-auto">{children}</div>
    </section>
  );
}

/** Net PnL per strategy as bars either side of zero, best on top. */
function StrategyBars({ rows }: { rows: GroupStat[] }) {
  if (!rows.length) return <div className="px-4 pb-4 text-dim">сделок за период нет</div>;
  const sorted = [...rows].sort((a, b) => b.net_pnl - a.net_pnl).slice(0, 9);
  const max = Math.max(1e-9, ...sorted.map((r) => Math.abs(r.net_pnl)));
  return (
    <div className="px-4 pb-4 space-y-1.5">
      {sorted.map((r) => (
        <div key={r.key} className="grid grid-cols-[130px_1fr_70px] items-center gap-2" title={`${r.trades} сделок · винрейт ${pct(r.win_rate, 0)} · PF ${ratio(r.profit_factor)}`}>
          <span className="truncate font-semibold">{r.key.replace(/^lab:/, "")}</span>
          <div className="relative h-3.5">
            <div className="absolute left-1/2 top-0 bottom-0 w-px bg-line" />
            <div className={`absolute top-0 bottom-0 rounded ${r.net_pnl >= 0 ? "bg-up/85 left-1/2" : "bg-down/85 right-1/2"}`}
              style={{ width: `${(Math.abs(r.net_pnl) / max) * 50}%` }} />
          </div>
          <span className={`mono text-right font-semibold ${pnlClass(r.net_pnl)}`}>{signed(r.net_pnl)}</span>
        </div>
      ))}
    </div>
  );
}

function BestWorst({ rows }: { rows: Position[] }) {
  const pnl = (t: Position) => Number(t.net_pnl ?? t.realized_pnl);
  if (!rows.length) return <div className="px-4 pb-4 text-dim">сделок за период нет</div>;
  const sorted = [...rows].sort((a, b) => pnl(b) - pnl(a));
  const pick = sorted.length <= 6 ? sorted : [...sorted.slice(0, 3), ...sorted.slice(-3)];
  return (
    <table className="grid-table">
      <tbody>
        {pick.map((t) => (
          <tr key={t.id}>
            <td><CoinLink symbol={t.symbol} venue={t.venue}>{t.symbol.replace(/USDT$/, "")}</CoinLink> <span className={`text-[11px] font-bold ${t.side === "buy" ? "text-up" : "text-down"}`}>{t.side === "buy" ? "LONG" : "SHORT"}</span></td>
            <td><span className="chip">{t.source.replace(/^(lab|agents):/, "")}</span></td>
            <td className={`mono text-right font-bold ${pnlClass(pnl(t))}`}>{signed(pnl(t))}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function TradesTable({ rows }: { rows: Position[] }) {
  if (!rows.length) return <div className="px-4 pb-4 text-dim">сделок за период нет</div>;
  const pnl = (t: Position) => Number(t.net_pnl ?? t.realized_pnl);
  return (
    <div className="max-h-[560px] overflow-auto">
      <table className="grid-table">
        <thead><tr><th>Закрыта</th><th>Монета</th><th>Сторона</th><th>Стратегия</th><th>Выход</th><th className="!text-right">PnL</th></tr></thead>
        <tbody>
          {[...rows].sort((a, b) => (b.closed_at ?? "").localeCompare(a.closed_at ?? "")).slice(0, 200).map((t) => (
            <tr key={t.id}>
              <td className="text-dim mono">{new Date(t.closed_at ?? t.opened_at).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}</td>
              <td><CoinLink symbol={t.symbol} venue={t.venue}>{t.symbol.replace(/USDT$/, "")}</CoinLink></td>
              <td className={`font-bold text-[11px] ${t.side === "buy" ? "text-up" : "text-down"}`}>{t.side === "buy" ? "LONG" : "SHORT"}</td>
              <td><span className="chip">{t.source.replace(/^(lab|agents):/, "")}</span></td>
              <td className="text-dim">{EXIT_NAMES[t.close_reason ?? ""] ?? t.close_reason ?? "—"}</td>
              <td className={`mono text-right font-bold ${pnlClass(pnl(t))}`}>{signed(pnl(t))}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Seg<T extends string | number>({ items, value, onChange }: {
  items: readonly (readonly [T, string])[]; value: T; onChange: (v: T) => void;
}) {
  return (
    <div className="flex bg-soft rounded-[9px] p-[3px] font-semibold">
      {items.map(([v, label]) => (
        <button key={String(v)} onClick={() => onChange(v)}
          className={`px-2.5 py-1 rounded-[7px] ${v === value ? "seg-on" : "text-muted hover:text-text"}`}>
          {label}
        </button>
      ))}
    </div>
  );
}

function Tile({ label, value, sub, cls = "" }: { label: string; value: string; sub?: string; cls?: string }) {
  return (
    <div className="panel px-4 py-3">
      <div className="text-[12px] text-muted font-semibold">{label}</div>
      <div className={`text-[22px] font-extrabold tracking-[-0.02em] mt-1 ${cls}`}>{value}</div>
      {sub && <div className="text-dim text-[11.5px] font-semibold mt-0.5">{sub}</div>}
    </div>
  );
}

const chartOpts = () => ({
  autoSize: true,
  layout: { background: { type: ColorType.Solid, color: C.chart }, textColor: C.dim, fontSize: 10,
    fontFamily: CHART_FONT, attributionLogo: false },
  grid: { vertLines: { visible: false }, horzLines: { color: C.grid } },
  crosshair: { mode: CrosshairMode.Magnet },
  rightPriceScale: { borderColor: C.line },
  timeScale: { borderColor: C.line, timeVisible: true, secondsVisible: false },
});

/** A small chart that is built again when the theme changes (colours are fixed at creation). */
function useChart(build: (c: IChartApi) => (pts: EquityPoint[]) => void, points: EquityPoint[]) {
  const box = useRef<HTMLDivElement>(null);
  const setter = useRef<((pts: EquityPoint[]) => void) | null>(null);
  const chart = useRef<IChartApi | null>(null);
  const latest = useRef(points);
  latest.current = points;
  const theme = useTheme((s) => s.theme);
  useEffect(() => {
    if (!box.current) return;
    const c = createChart(box.current, chartOpts());
    chart.current = c;
    setter.current = build(c);
    setter.current(latest.current);
    c.timeScale().fitContent();
    const cancelFont = applyChartFont(c);
    return () => { cancelFont(); c.remove(); chart.current = null; setter.current = null; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [theme]);
  useEffect(() => {
    setter.current?.(points);
    chart.current?.timeScale().fitContent();
  }, [points]);
  return box;
}

function EquityChart({ points }: { points: EquityPoint[] }) {
  const box = useChart((c) => {
    const s = c.addSeries(LineSeries, { color: C.accent, lineWidth: 2, priceLineVisible: false });
    return (pts) => s.setData(pts.map((p) => ({ time: p.ts as UTCTimestamp, value: p.equity })));
  }, points);
  return (
    <div className="relative">
      <div ref={box} className="h-64 mx-2" />
      {points.length === 0 && <Overlay text="нет снимков equity за период" />}
    </div>
  );
}

function DrawdownChart({ points }: { points: EquityPoint[] }) {
  const box = useChart((c) => {
    const s = c.addSeries(AreaSeries, {
      lineColor: C.down, topColor: alpha(C.down, 0.05), bottomColor: alpha(C.down, 0.3), lineWidth: 2,
      invertFilledArea: true, priceLineVisible: false,
      priceFormat: { type: "custom", formatter: (v: number) => `${v.toFixed(2)}%`, minMove: 0.01 },
    });
    return (pts) => s.setData(pts.map((p) => ({ time: p.ts as UTCTimestamp, value: -p.drawdown_pct * 100 })));
  }, points);
  return <div ref={box} className="h-24 mx-2 mb-2" />;
}

function Overlay({ text }: { text: string }) {
  return <div className="absolute inset-0 flex items-center justify-center text-dim pointer-events-none">{text}</div>;
}

/** Where the signals go: every stage keeps fewer of them; the vetoes say who stopped the rest. */
function Funnel({ sum }: { sum: AnalyticsSummary | null }) {
  if (!sum) return <div className="px-4 pb-4 text-dim">загрузка…</div>;
  const d = sum.decisions;
  const total = Object.values(d).reduce((a, b) => a + b, 0);
  if (!total) return <div className="px-4 pb-4 text-dim">решений за период нет</div>;
  const setups = total - (d.no_trade ?? 0);
  const passed = setups - (d.rejected ?? 0) - (d.expired ?? 0);
  const traded = (d.executed ?? 0) + (d.open ?? 0) + (d.closed ?? 0) + (d.submitted ?? 0);
  const stages: [string, number, string][] = [
    ["Решений агентов", total, "var(--color-dash)"], ["Был сетап", setups, "color-mix(in srgb, var(--color-accent) 45%, var(--color-panel))"], ["Прошли риск и вето", passed, "color-mix(in srgb, var(--color-accent) 75%, var(--color-panel))"],
    ["Исполнено", traded, "var(--color-accent)"],
  ];
  const vetoes = Object.entries(sum.vetoes).sort((a, b) => b[1] - a[1]);
  return (
    <div className="px-4 pb-4">
      <div className="space-y-2.5">
        {stages.map(([label, v, color]) => (
          <div key={label}>
            <div className="flex justify-between text-[12px] font-semibold text-ink2">
              <span>{label}</span>
              <span><b className="mono text-text">{v}</b><span className="text-dim ml-1.5">{((v / total) * 100).toFixed(v / total < 0.1 ? 1 : 0)}%</span></span>
            </div>
            <div className="h-2 rounded-full bg-soft mt-1 overflow-hidden">
              <div className="h-full rounded-full" style={{ width: `${Math.max(1.5, (v / total) * 100)}%`, background: color }} />
            </div>
          </div>
        ))}
      </div>
      <div className="flex flex-wrap gap-1.5 items-center mt-4 text-[11.5px] font-semibold text-muted">
        <span>Отказы:</span>
        {(d.rejected ?? 0) > 0 && <span className="pill pill-no">Risk Engine {d.rejected}</span>}
        {(d.expired ?? 0) > 0 && <span className="pill pill-off">истекло {d.expired}</span>}
        {vetoes.map(([k, v]) => <span key={k} className="pill pill-wait">{AGENT_NAMES[k] ?? k} {v}</span>)}
        {!vetoes.length && !(d.rejected ?? 0) && <span className="text-dim">нет</span>}
      </div>
    </div>
  );
}

function Hours({ rows }: { rows: HourStat[] }) {
  const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.net_pnl)));
  if (!rows.some((r) => r.trades)) return <div className="px-4 pb-4 text-dim">сделок за период нет</div>;
  return (
    <div className="px-4 pb-4">
      <div className="grid gap-[3px] h-44 items-center" style={{ gridTemplateColumns: "repeat(24, 1fr)" }}>
        {rows.map((r) => {
          const h = (Math.abs(r.net_pnl) / max) * 48;
          return (
            <div key={r.hour} className="relative h-44 hover:bg-panel2 rounded-sm"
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
      <div className="flex justify-between text-dim text-[10.5px] mono mt-1"><span>00</span><span>06</span><span>12</span><span>18</span><span>23</span></div>
    </div>
  );
}

function GroupTable({ rows, names = {} }: { rows: GroupStat[]; names?: Record<string, string> }) {
  if (!rows.length) return <div className="px-4 pb-4 text-dim">сделок за период нет</div>;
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
  if (!rows.length) return <div className="px-4 pb-4 text-dim">агенты ещё не запускались</div>;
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
            <td className="font-semibold">{AGENT_NAMES[r.agent] ?? r.agent}</td>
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
