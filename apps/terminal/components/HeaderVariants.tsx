"use client";

import { useEffect, useState } from "react";
import { NotifyBell } from "./NotifyBell";
import { StopAll } from "./StopAll";
import { SwarmMark } from "./Brand";
import { api } from "@/lib/api";
import { num, pnlClass, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { BybitDemoStatus, RiskOverview } from "@/lib/types";

/* Header mock-ups A/B/C for choosing a layout (?hdr=a|b|c). */

function usePf() {
  const pf = useStore((s) => s.portfolio);
  const venues = useStore((s) => s.venues);
  const ws = useStore((s) => s.wsConnected);
  const kill = useStore((s) => s.kill);
  const dayPnl = pf ? Number(pf.equity) - Number(pf.day_start_equity) : null;
  const dayPct = pf && Number(pf.day_start_equity) ? (dayPnl! / Number(pf.day_start_equity)) * 100 : null;
  const dd = pf ? (Number(pf.equity_peak) - Number(pf.equity)) / Number(pf.equity_peak) : null;
  const allOk = venues.length > 0 && venues.every((v) => v.connected) && ws;
  return { pf, venues, ws, kill, dayPnl, dayPct, dd, allOk };
}

function useRisk() {
  const [r, setR] = useState<RiskOverview | null>(null);
  useEffect(() => {
    const load = () => api.riskOverview().then(setR).catch(() => undefined);
    load(); const t = setInterval(load, 15000); return () => clearInterval(t);
  }, []);
  return r;
}

function useDemo() {
  const [st, setSt] = useState<BybitDemoStatus | null>(null);
  useEffect(() => { api.bybitDemo().then(setSt).catch(() => undefined); }, []);
  return st;
}

const pct = (v: number | null, d = 2) => (v === null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(d)}%`);

function StatusDot({ ok, warn = false }: { ok: boolean; warn?: boolean }) {
  return <span className={`w-2 h-2 rounded-full shrink-0 ${ok ? "bg-up live-dot" : warn ? "bg-warn" : "bg-down"}`} />;
}

/** One chip instead of three: «Связь в норме»; tap shows each venue + WS + clock. */
function ConnChip({ compact = false }: { compact?: boolean }) {
  const { venues, ws, allOk } = usePf();
  const [open, setOpen] = useState(false);
  const [clock, setClock] = useState("");
  useEffect(() => { const t = setInterval(() => setClock(new Date().toLocaleTimeString("en-GB")), 1000); return () => clearInterval(t); }, []);
  const bad = venues.filter((v) => !v.connected).map((v) => v.venue.toUpperCase());
  if (!ws) bad.push("WS");
  return (
    <div className="relative">
      <button onClick={() => setOpen((o) => !o)}
        className={`flex items-center gap-2 h-8 rounded-[9px] border border-edge bg-panel font-semibold text-[12px] whitespace-nowrap ${compact ? "w-8 justify-center" : "px-3"}`}
        title="Связь с биржами">
        <StatusDot ok={allOk} />
        {!compact && <span className={allOk ? "text-ink2" : "text-down"}>{allOk ? "Связь в норме" : `Нет связи: ${bad.join(", ")}`}</span>}
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-30" onClick={() => setOpen(false)} />
          <div className="absolute right-0 top-11 z-40 panel p-3 w-56 shadow-xl text-[12px] space-y-2">
            {venues.map((v) => (
              <div key={v.venue} className="flex items-center gap-2">
                <StatusDot ok={v.connected} /><span className="font-semibold">{v.venue.toUpperCase()}</span>
                <span className="ml-auto text-dim tabular-nums">{v.heartbeat_age_s ?? "—"} с назад</span>
              </div>
            ))}
            <div className="flex items-center gap-2"><StatusDot ok={ws} /><span className="font-semibold">Живые данные (WS)</span></div>
            <div className="text-dim tabular-nums border-t border-line pt-2">Время сервера {clock}</div>
          </div>
        </>
      )}
    </div>
  );
}

function ModePill({ short = false }: { short?: boolean }) {
  const { pf } = usePf();
  const label = pf?.mode === "demo" ? (short ? "DEMO" : "BYBIT DEMO") : (pf?.mode?.toUpperCase() ?? "PAPER");
  return (
    <span className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-up/10 text-up font-bold text-[11px] whitespace-nowrap" title="режим счёта">
      <span className="w-1.5 h-1.5 rounded-full bg-up" />{label}
    </span>
  );
}

function Mini({ label, value, cls = "" }: { label: string; value: string; cls?: string }) {
  return (
    <div className="flex flex-col leading-tight gap-0.5 min-w-0">
      <span className="text-[11px] text-dim font-semibold whitespace-nowrap">{label}</span>
      <span className={`tabular-nums font-semibold text-[13px] whitespace-nowrap ${cls}`}>{value}</span>
    </div>
  );
}

function AllStats({ cols = "grid-cols-3" }: { cols?: string }) {
  const { pf, dayPnl, dd } = usePf();
  return (
    <div className={`grid ${cols} gap-x-3 gap-y-3`}>
      <Mini label="Баланс" value={pf ? num(pf.balance) : "—"} />
      <Mini label="Нереализ." value={pf ? signed(pf.unrealized_pnl) : "—"} cls={pnlClass(pf?.unrealized_pnl)} />
      <Mini label="Реализ." value={pf ? signed(pf.realized_pnl) : "—"} cls={pnlClass(pf?.realized_pnl)} />
      <Mini label="PnL за день" value={dayPnl !== null ? signed(dayPnl) : "—"} cls={pnlClass(dayPnl)} />
      <Mini label="Комиссии" value={pf ? num(pf.fees) : "—"} />
      <Mini label="Просадка" value={dd !== null ? `${(dd * 100).toFixed(2)}%` : "—"} cls={dd && dd > 0.05 ? "text-warn" : ""} />
    </div>
  );
}

function Shell({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  const { kill } = usePf();
  return (
    <header className={`border-b border-line bg-panel pt-[env(safe-area-inset-top)] ${className}`}>
      {children}
      {kill?.on && <div className="px-6 max-md:px-3 py-1 bg-warn/10 text-warn text-[11px] font-semibold truncate" title={kill.reason}>⏸ Торговля остановлена: {kill.reason}</div>}
    </header>
  );
}

/* ───────────── A: compact, one row; details on tap ───────────── */
export function HeaderA() {
  const { pf, dayPnl, dayPct } = usePf();
  const demo = useDemo();
  const [open, setOpen] = useState(false);
  return (
    <Shell>
      {/* desktop */}
      <div className="flex items-center gap-6 px-6 h-[62px] max-md:hidden">
        <ModePill />
        <div className="flex items-baseline gap-2.5">
          <span className="text-[11px] text-dim font-semibold">Equity</span>
          <span className="tabular-nums font-bold text-[20px]">{pf ? num(pf.equity) : "—"}</span>
          <span className="text-[11px] text-dim">USDT</span>
          <span className={`pill ${dayPnl === null || dayPnl === 0 ? "pill-off" : dayPnl > 0 ? "pill-ok" : "pill-no"} tabular-nums`}>
            {dayPnl !== null ? signed(dayPnl) : "—"} · {pct(dayPct)} сегодня</span>
        </div>
        <div className="h-8 w-px bg-line" />
        <div className="flex items-center gap-6">
          <Mini label="Нереализ." value={pf ? signed(pf.unrealized_pnl) : "—"} cls={pnlClass(pf?.unrealized_pnl)} />
          <Mini label="Реализ." value={pf ? signed(pf.realized_pnl) : "—"} cls={pnlClass(pf?.realized_pnl)} />
          <button onClick={() => setOpen((o) => !o)} className="text-[12px] font-semibold text-accent whitespace-nowrap">
            {open ? "Скрыть ▴" : "Ещё ▾"}</button>
        </div>
        <div className="ml-auto flex items-center gap-2">
          <ConnChip />
          <NotifyBell />
          <StopAll />
        </div>
      </div>
      {open && (
        <div className="px-6 py-3 border-t border-line flex items-center gap-8 bg-panel2 max-md:hidden">
          <Mini label="Баланс" value={pf ? num(pf.balance) : "—"} />
          <Mini label="PnL за день" value={dayPnl !== null ? signed(dayPnl) : "—"} cls={pnlClass(dayPnl)} />
          <Mini label="Комиссии" value={pf ? num(pf.fees) : "—"} />
          <Mini label="Просадка" value={pf ? `${((Number(pf.equity_peak) - Number(pf.equity)) / Number(pf.equity_peak) * 100).toFixed(2)}%` : "—"} />
          <Mini label="Открыто позиций" value={pf ? String(pf.open_positions) : "—"} />
          {demo?.enabled && <Mini label="Доступно на Bybit" value={demo.available ? num(demo.available) : "—"} />}
        </div>
      )}
      {/* phone */}
      <div className="hidden max-md:flex items-center gap-2 px-3 h-[56px]">
        <span className="text-accent shrink-0"><SwarmMark size={22} /></span>
        <button onClick={() => setOpen((o) => !o)} className="flex flex-col items-start leading-tight min-w-0 text-left">
          <span className="flex items-center gap-1 text-[10.5px] text-dim font-semibold">Equity · DEMO <span className="text-[9px]">{open ? "▴" : "▾"}</span></span>
          <span className="tabular-nums font-bold text-[17px]">{pf ? num(pf.equity) : "—"}</span>
        </button>
        <span className={`tabular-nums text-[12px] font-bold ${pnlClass(dayPnl)}`}>{pct(dayPct)}</span>
        <div className="ml-auto flex items-center gap-1.5">
          <ConnChip compact />
          <NotifyBell />
          <StopAll />
        </div>
      </div>
      {open && (
        <div className="hidden max-md:block px-3 pb-3 pt-1 border-t border-line bg-panel2">
          <div className="pt-2"><AllStats /></div>
        </div>
      )}
    </Shell>
  );
}

/* ───────────── B: two rows on phone, swipeable stat cards ───────────── */
function Card({ label, value, sub, cls = "" }: { label: string; value: string; sub?: string; cls?: string }) {
  return (
    <div className="snap-start shrink-0 rounded-[11px] bg-soft px-3 py-1.5 min-w-[112px] max-md:min-w-[104px]">
      <div className="text-[10.5px] text-dim font-semibold whitespace-nowrap">{label}</div>
      <div className={`tabular-nums font-bold text-[14px] whitespace-nowrap ${cls}`}>{value}</div>
      {sub && <div className="text-[10px] text-dim whitespace-nowrap tabular-nums">{sub}</div>}
    </div>
  );
}

export function HeaderB() {
  const { pf, dayPnl, dayPct, dd } = usePf();
  const cards = (
    <>
      <Card label="Equity, USDT" value={pf ? num(pf.equity) : "—"} sub={pf ? `баланс ${num(pf.balance)}` : ""} />
      <Card label="PnL за день" value={dayPnl !== null ? signed(dayPnl) : "—"} sub={pct(dayPct)} cls={pnlClass(dayPnl)} />
      <Card label="Нереализ." value={pf ? signed(pf.unrealized_pnl) : "—"} sub={pf ? `${pf.open_positions} поз.` : ""} cls={pnlClass(pf?.unrealized_pnl)} />
      <Card label="Реализ." value={pf ? signed(pf.realized_pnl) : "—"} cls={pnlClass(pf?.realized_pnl)} sub="всего" />
      <Card label="Просадка" value={dd !== null ? `${(dd * 100).toFixed(2)}%` : "—"} sub="от пика" cls={dd && dd > 0.05 ? "text-warn" : ""} />
      <Card label="Комиссии" value={pf ? num(pf.fees) : "—"} sub="всего" />
    </>
  );
  return (
    <Shell>
      <div className="flex items-center gap-3 px-6 h-[72px] max-md:hidden">
        <ModePill />
        <div className="flex gap-2 overflow-x-auto no-scrollbar">{cards}</div>
        <div className="ml-auto flex items-center gap-2"><ConnChip /><NotifyBell /><StopAll /></div>
      </div>
      <div className="hidden max-md:block">
        <div className="flex items-center gap-2 px-3 h-[48px]">
          <span className="text-accent shrink-0"><SwarmMark size={20} /></span>
          <span className="font-semibold text-[15px]">Swarm.</span>
          <ModePill short />
          <div className="ml-auto flex items-center gap-1.5"><ConnChip compact /><NotifyBell /><StopAll /></div>
        </div>
        <div className="flex gap-2 px-3 pb-2.5 overflow-x-auto no-scrollbar snap-x snap-mandatory scroll-px-3">{cards}</div>
      </div>
    </Shell>
  );
}

/* ───────────── C: main number + risk meters ───────────── */
function Meter({ label, value, limit, compact = false }: { label: string; value: number; limit: number; compact?: boolean }) {
  const u = limit ? Math.min(1, value / limit) : 0;
  const col = u >= 0.8 ? "bg-down" : u >= 0.5 ? "bg-warn" : "bg-up";
  return (
    <div className={`flex flex-col gap-1 ${compact ? "flex-1 min-w-0" : "w-[170px]"}`}>
      <div className="flex justify-between text-[11px] font-semibold whitespace-nowrap gap-2">
        <span className="text-dim">{label}</span>
        <span className="tabular-nums text-ink2">{(value * 100).toFixed(1)}% <span className="text-dim">из {(limit * 100).toFixed(0)}%</span></span>
      </div>
      <div className="h-1.5 rounded-full bg-soft overflow-hidden"><div className={`h-full ${col} rounded-full`} style={{ width: `${Math.max(3, u * 100)}%` }} /></div>
    </div>
  );
}

export function HeaderC() {
  const { pf, dayPnl, dayPct } = usePf();
  const risk = useRisk();
  const g = (n: string) => risk?.gauges.find((x) => x.name === n);
  const daily = g("daily_loss"), dd = g("drawdown");
  const meters = (compact: boolean) => (
    <>
      <Meter compact={compact} label="Убыток за день" value={daily ? Number(daily.value) : 0} limit={daily ? Number(daily.limit) : 0.05} />
      <Meter compact={compact} label="Просадка" value={dd ? Number(dd.value) : 0} limit={dd ? Number(dd.limit) : 0.1} />
    </>
  );
  return (
    <Shell>
      <div className="flex items-center gap-7 px-6 h-[66px] max-md:hidden">
        <ModePill />
        <div className="flex flex-col leading-tight whitespace-nowrap">
          <span className="text-[11px] text-dim font-semibold">Equity, USDT</span>
          <span className="flex items-baseline gap-2">
            <span className="tabular-nums font-bold text-[20px]">{pf ? num(pf.equity) : "—"}</span>
            <span className={`tabular-nums text-[12.5px] font-bold ${pnlClass(dayPnl)}`}>{dayPnl !== null ? signed(dayPnl) : "—"} ({pct(dayPct)})</span>
            <span className="text-[11px] text-dim">за день</span>
          </span>
        </div>
        <div className="h-8 w-px bg-line" />
        {meters(false)}
        <div className="ml-auto flex items-center gap-2"><ConnChip /><NotifyBell /><StopAll /></div>
      </div>
      <div className="hidden max-md:block px-3 pb-2.5">
        <div className="flex items-center gap-2 h-[54px]">
          <div className="flex flex-col leading-tight min-w-0">
            <span className="text-[10.5px] text-dim font-semibold">Equity · BYBIT DEMO</span>
            <span className="flex items-baseline gap-1.5">
              <span className="tabular-nums font-bold text-[18px]">{pf ? num(pf.equity) : "—"}</span>
              <span className={`tabular-nums text-[12px] font-bold ${pnlClass(dayPnl)}`}>{pct(dayPct)}</span>
            </span>
          </div>
          <div className="ml-auto flex items-center gap-1.5"><ConnChip compact /><NotifyBell /><StopAll /></div>
        </div>
        <div className="flex gap-4">{meters(true)}</div>
      </div>
    </Shell>
  );
}
