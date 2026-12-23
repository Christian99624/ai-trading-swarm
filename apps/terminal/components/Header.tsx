"use client";

import { useEffect, useState } from "react";
import { NotifyBell } from "./NotifyBell";
import { StopAll } from "./StopAll";
import { SwarmMark } from "./Brand";
import { num, pnlClass, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import { BybitDemoBadge } from "./BybitDemo";
import { AccountSwitch } from "./Hyro";
import { StopsCard, StopsMeter, StopsWarnings } from "./Stops";
import { hlFigures, hyroFigures, noLink, useAccount, useShown } from "@/lib/account";
import { leaving } from "@/lib/motion";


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
  useEffect(() => {
    const load = useStore.getState().refreshRisk;
    void load(); const t = setInterval(load, 10000); return () => clearInterval(t);
  }, []);
  return useStore((s) => s.risk);
}


const pct = (v: number | null, d = 2) => (v === null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(d)}%`);

function StatusDot({ ok, warn = false }: { ok: boolean; warn?: boolean }) {
  return <span className={`w-2 h-2 rounded-full shrink-0 ${ok ? "bg-up live-dot" : warn ? "bg-warn" : "bg-down"}`} />;
}

/** One chip instead of three: «Связь в норме»; tap shows each venue + WS + clock. */
function ConnChip({ compact = false }: { compact?: boolean }) {
  const { venues, ws, allOk: feedsOk } = usePf();
  const lost = useStore((s) => s.lostExchanges);
  const allOk = feedsOk && !lost.length;
  const [open, setOpen] = useState(false);
  const [clock, setClock] = useState("");
  useEffect(() => { const t = setInterval(() => setClock(new Date().toLocaleTimeString("en-GB")), 1000); return () => clearInterval(t); }, []);
  const bad = venues.filter((v) => !v.connected).map((v) => v.venue.toUpperCase());
  for (const x of lost) if (!bad.includes(x)) bad.push(x);
  if (!ws) bad.push("WS");
  return (
    <div className="relative">
      <button onClick={() => setOpen((o) => !o)}
        className={`flex items-center gap-2 h-8 rounded-[9px] border border-edge bg-panel font-semibold text-[12px] whitespace-nowrap ${compact ? "w-8 justify-center" : "px-3"}`}
        title="Связь с биржами">
        <StatusDot ok={allOk} />
        {!compact && <span className={allOk ? "text-ink2 max-[1800px]:hidden" : "text-down"}>{allOk ? "Связь в норме" : `Нет связи: ${bad.join(", ")}`}</span>}
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-30" onClick={() => setOpen(false)} />
          <div ref={leaving} className="pop absolute right-0 top-11 z-40 panel p-3 w-56 shadow-xl text-[12px] space-y-2">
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




function Shell({ children, className = "" }: { children: React.ReactNode; className?: string }) {
  const { kill } = usePf();
  return (
    <header className={`border-b border-line bg-panel pt-[env(safe-area-inset-top)] ${className}`}>
      {children}
      {kill?.on && <div className="px-6 max-md:px-3 py-1 bg-warn/10 text-warn text-[11px] font-semibold truncate" title={kill.reason}>⏸ Торговля остановлена: {kill.reason}</div>}
      <StopsWarnings />
    </header>
  );
}

/* Phone: two rows, stat cards swipe sideways. */
function Card({ label, value, sub, cls = "" }: { label: string; value: string; sub?: string; cls?: string }) {
  return (
    <div className="snap-start shrink-0 rounded-[11px] bg-soft px-3 py-1.5 min-w-[112px] max-md:min-w-[104px]">
      <div className="text-[10.5px] text-dim font-semibold whitespace-nowrap">{label}</div>
      <div className={`tabular-nums font-bold text-[14px] whitespace-nowrap ${cls}`}>{value}</div>
      {sub && <div className="text-[10px] text-dim whitespace-nowrap tabular-nums">{sub}</div>}
    </div>
  );
}

/* Desktop: Equity with today's PnL and how far the risk limits are. */
function Meter({ label, value, limit, compact = false, goal = false }: { label: string; value: number; limit: number; compact?: boolean; goal?: boolean }) {
  const u = limit ? Math.min(1, Math.max(0, value / limit)) : 0;
  // a loss limit turns red as it fills; a profit target (goal) fills in the accent colour, green when reached
  const col = goal ? (u >= 1 ? "bg-up" : "bg-accent") : u >= 0.8 ? "bg-down" : u >= 0.5 ? "bg-warn" : "bg-up";
  return (
    <div className={`flex flex-col gap-1 ${compact ? "flex-1 min-w-0" : "w-[170px] max-[1800px]:w-[156px]"}`}>
      <div className="flex justify-between text-[11px] font-semibold whitespace-nowrap gap-2">
        <span className="text-dim">{label}</span>
        <span className="tabular-nums text-ink2">{(value * 100).toFixed(1)}% <span className="text-dim">из {limit ? `${(limit * 100).toFixed(0)}%` : "—"}</span></span>
      </div>
      <div className="h-1.5 rounded-full bg-soft overflow-hidden"><div className={`bar h-full ${col} rounded-full`} style={{ width: `${Math.max(3, u * 100)}%` }} /></div>
    </div>
  );
}

/** Top bar. Desktop: Equity + PnL for the day + risk meters; phone: status row + swipeable stat cards. */
export function Header({ openAccounts }: { openAccounts: () => void }) {
  const { pf, dayPnl, dayPct, dd, kill } = usePf();
  const shown = useShown();
  const { hyro, hl } = useAccount();
  const own = shown === "hyro" ? hyro : shown === "hl" ? hl : null; // the copying account shown instead of the main one
  const hf = shown === "hyro" && hyro ? hyroFigures(hyro) : shown === "hl" && hl ? hlFigures(hl) : null;
  const hp = shown === "hyro" ? hyro?.progress ?? null : null;
  const unit = shown === "hl" ? "USDC" : "USDT";
  const vDayPnl = hf ? hf.dayPnl : dayPnl, vDayPct = hf ? hf.dayPct : dayPct;
  const risk = useRisk();
  const g = (n: string) => risk?.gauges.find((x) => x.name === n);
  const daily = g("daily_loss"), draw = g("drawdown");
  return (
    <Shell>
      <div className="flex items-center gap-7 max-[1800px]:gap-4 px-6 h-[66px] max-md:hidden [&>*]:shrink-0">
        <AccountSwitch pf={pf} />
        <div className="flex flex-col leading-tight whitespace-nowrap -ml-2">
          <span className="text-[11px] text-dim font-semibold">Equity, {unit}</span>
          <span className="flex items-baseline gap-2">
            <span className="tabular-nums font-bold text-[20px]">{hf ? num(hf.equity) : pf ? num(pf.equity) : "—"}</span>
            <span className={`tabular-nums text-[12.5px] font-bold ${pnlClass(vDayPnl)}`}>{vDayPnl !== null ? signed(vDayPnl) : "—"} <span className="max-[1340px]:hidden">({pct(vDayPct)})</span></span>
            <span className="text-[11px] text-dim max-[1800px]:hidden">за день</span>
          </span>
        </div>
        <div className="h-8 w-px bg-line max-[1800px]:hidden" />
        {/* a meter that does not fit wraps to a second line, which is cut off */}
        <div className="!shrink min-w-0 flex flex-wrap gap-x-7 max-[1800px]:gap-x-4 gap-y-4 h-[26px] overflow-hidden">
        {hf ? <>
          <Meter label="Дневной лимит" value={hf.dailyUsed} limit={hf.dailyLimit} />
          <Meter label="Общий лимит" value={hf.ddUsed} limit={hf.ddLimit} />
          {hp && Number(hp.target_amount) > 0 && <Meter goal label={`Цель · дней ${hp.days_traded}/${hp.min_days}`}
            value={Number(hp.counted_profit) / hf.initial} limit={Number(hp.target_pct)} />}
        </> : <>
          <Meter label="Убыток за день" value={daily ? Number(daily.value) : 0} limit={daily ? Number(daily.limit) : 0} />
          <Meter label="Просадка" value={draw ? Number(draw.value) : 0} limit={draw ? Number(draw.limit) : 0} />
        </>}
        </div>
        <StopsMeter openAccounts={openAccounts} />
        <div className="ml-auto flex items-center gap-2"><BybitDemoBadge /><ConnChip /><NotifyBell /><StopAll /></div>
      </div>
      <div className="hidden max-md:block">
        <div className="flex items-center gap-2 px-3 h-[48px]">
          <span className="text-accent shrink-0"><SwarmMark size={20} /></span>
          {!kill?.on && <span className="font-semibold text-[15px] max-[370px]:hidden">Swarm.</span>}
          <AccountSwitch pf={pf} short />
          <div className="ml-auto flex items-center gap-1.5"><ConnChip compact /><NotifyBell /><StopAll /></div>
        </div>
        <div className="flex gap-2 px-3 pb-2.5 overflow-x-auto no-scrollbar snap-x snap-mandatory scroll-px-3">
          {hf && own ? <>
            <Card label={`Equity, ${unit}`} value={num(hf.equity)} sub={`старт ${num(hf.initial, 0)}`} />
            <Card label="PnL за день" value={signed(hf.dayPnl)} sub={pct(hf.dayPct)} cls={pnlClass(hf.dayPnl)} />
            <StopsCard account={shown} onClick={openAccounts} />
            <Card label={shown === "hl" ? "Итог" : "Итог челленджа"} value={signed(hf.total)} sub={pct(hf.totalPct)} cls={pnlClass(hf.total)} />
            {hp && Number(hp.target_amount) > 0 && <Card label="Цель этапа" value={hp.passed ? "пройдена" : `${(Number(hp.done ?? 0) * 100).toFixed(0)}%`}
              sub={`дней ${hp.days_traded}/${hp.min_days}`} cls={hp.passed ? "text-up" : "text-accent"} />}
            <Card label="Дневной лимит" value={`${(hf.dailyUsed * 100).toFixed(2)}%`} sub={`из ${(hf.dailyLimit * 100).toFixed(0)}%`} cls={hf.dailyUsed > hf.dailyLimit / 2 ? "text-warn" : ""} />
            <Card label="Общий лимит" value={`${(hf.ddUsed * 100).toFixed(2)}%`} sub={`из ${(hf.ddLimit * 100).toFixed(0)}%`} cls={hf.ddUsed > hf.ddLimit / 2 ? "text-warn" : ""} />
            <Card label="Нереализ." value={signed(own.unrealized_pnl ?? (own.ok ? 0 : null))} sub={noLink(shown, own) ?? `${(own.positions ?? []).length} поз.`} cls={pnlClass(own.unrealized_pnl)} />
          </> : <>
          <Card label="Equity, USDT" value={pf ? num(pf.equity) : "—"} sub={pf ? `баланс ${num(pf.balance)}` : ""} />
          <Card label="PnL за день" value={dayPnl !== null ? signed(dayPnl) : "—"} sub={pct(dayPct)} cls={pnlClass(dayPnl)} />
          <StopsCard account="main" onClick={openAccounts} />
          <Card label="Нереализ." value={pf ? signed(pf.unrealized_pnl) : "—"} sub={pf ? `${pf.open_positions} поз.` : ""} cls={pnlClass(pf?.unrealized_pnl)} />
          <Card label="Реализ." value={pf ? signed(pf.realized_pnl) : "—"} cls={pnlClass(pf?.realized_pnl)} sub="всего" />
          <Card label="Просадка" value={dd !== null ? `${(dd * 100).toFixed(2)}%` : "—"} cls={dd && dd > 0.05 ? "text-warn" : ""}
            sub={draw ? `лимит ${(Number(draw.limit) * 100).toFixed(0)}%` : "от пика"} />
          <Card label="Убыток за день" value={daily ? `${(Number(daily.value) * 100).toFixed(2)}%` : "—"}
            sub={daily ? `лимит ${(Number(daily.limit) * 100).toFixed(0)}%` : ""} />
          <Card label="Комиссии" value={pf ? num(pf.fees) : "—"} sub="всего" />
          </>}
        </div>
      </div>
    </Shell>
  );
}
