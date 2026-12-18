"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { BybitDemoBadge } from "./BybitDemo";
import { SwarmMark } from "./Brand";
import { num, pnlClass, signed } from "@/lib/format";
import { useStore } from "@/lib/store";

function Stat({ label, value, cls = "" }: { label: string; value: string; cls?: string }) {
  return (
    <div className="flex flex-col leading-tight gap-0.5">
      <span className="text-[11px] text-dim font-semibold whitespace-nowrap">{label}</span>
      <span className={`tabular-nums font-semibold text-[14px] max-md:text-[12px] whitespace-nowrap ${cls}`}>{value}</span>
    </div>
  );
}

export function Header() {
  const pf = useStore((s) => s.portfolio);
  const venues = useStore((s) => s.venues);
  const kill = useStore((s) => s.kill);
  const ws = useStore((s) => s.wsConnected);
  const refreshStatus = useStore((s) => s.refreshStatus);
  const [clock, setClock] = useState("");
  const [confirm, setConfirm] = useState(false);

  useEffect(() => {
    const t = setInterval(() => setClock(new Date().toLocaleTimeString("en-GB")), 1000);
    return () => clearInterval(t);
  }, []);

  const dayPnl = pf ? Number(pf.equity) - Number(pf.day_start_equity) : null;
  const dd = pf ? (Number(pf.equity_peak) - Number(pf.equity)) / Number(pf.equity_peak) : null;

  async function toggleKill(flatten: boolean) {
    if (kill?.on) await api.resume(); else await api.kill(flatten);
    setConfirm(false);
    await refreshStatus();
  }

  return (
    <header className="flex items-center gap-6 px-6 h-[62px] border-b border-line bg-panel
      max-md:flex-wrap max-md:h-auto max-md:gap-x-2 max-md:gap-y-1.5 max-md:px-2 max-md:py-1.5">
      <div className="hidden max-md:flex items-center gap-2.5 min-w-0">
        <span className="text-accent shrink-0"><SwarmMark size={20} /></span>
        <div className="leading-none min-w-0">
          <div className="font-medium text-[15px] whitespace-nowrap">Swarm.</div>
          <div className="text-[10.5px] text-dim mt-1 whitespace-nowrap max-md:hidden">terminal beta</div>
        </div>
      </div>
      <span className="flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-[#e6f7ee] text-up font-bold text-[11px] whitespace-nowrap"
        title="режим счёта">
        <span className="w-1.5 h-1.5 rounded-full bg-up" />
        {pf?.mode === "demo" ? "BYBIT DEMO" : (pf?.mode?.toUpperCase() ?? "PAPER")}
      </span>
      <div className="contents max-md:order-last max-md:grid max-md:grid-cols-4 max-md:gap-x-2 max-md:gap-y-1 max-md:w-full">
        <Stat label="Equity, USDT" value={pf ? num(pf.equity) : "—"} />
        <Stat label="Баланс" value={pf ? num(pf.balance) : "—"} />
        <Stat label="Нереализ." value={pf ? signed(pf.unrealized_pnl) : "—"} cls={pnlClass(pf?.unrealized_pnl)} />
        <Stat label="Реализ." value={pf ? signed(pf.realized_pnl) : "—"} cls={pnlClass(pf?.realized_pnl)} />
        <Stat label="PnL за день" value={dayPnl !== null ? signed(dayPnl) : "—"} cls={pnlClass(dayPnl)} />
        <Stat label="Комиссии" value={pf ? num(pf.fees) : "—"} />
        <Stat label="Просадка" value={dd !== null ? `${(dd * 100).toFixed(2)}%` : "—"} cls={dd && dd > 0.05 ? "text-warn" : ""} />
      </div>
      <div className="ml-auto max-md:order-last max-md:ml-0 max-md:w-full"><BybitDemoBadge /></div>
      <div className="flex items-center gap-3 text-[11px] font-semibold text-[#4a5468] max-md:ml-auto max-md:gap-2">
        {venues.map((v) => (
          <span key={v.venue} className="flex items-center gap-1" title={`heartbeat ${v.heartbeat_age_s ?? "—"}s`}>
            <span className={`w-1.5 h-1.5 rounded-full ${v.connected ? "bg-up live-dot" : "bg-down"}`} />
            {v.venue.toUpperCase()}
          </span>
        ))}
        <span className="flex items-center gap-1">
          <span className={`w-1.5 h-1.5 rounded-full ${ws ? "bg-up live-dot" : "bg-down"}`} />WS
        </span>
        <span className="tabular-nums text-dim max-md:hidden">{clock}</span>
      </div>
      <div className="relative">
        <button onClick={() => (kill?.on ? toggleKill(false) : setConfirm((c) => !c))}
          className={`btn text-[12px] whitespace-nowrap max-md:px-2 max-md:text-[10px] ${kill?.on ? "bg-warn text-white" : "border border-[#ffd3d3] bg-[#fff7f7] text-down hover:bg-[#ffecec]"}`}>
          {kill?.on ? <>▶ Resume<span className="max-md:hidden"> trading</span></> : <>■ Kill<span className="max-md:hidden"> switch</span></>}
        </button>
        {confirm && !kill?.on && (
          <div className="absolute right-0 top-11 z-20 panel p-3 w-64 space-y-1.5 shadow-xl">
            <div className="text-[11px]">Остановить торговлю и снять все ордера?</div>
            <button className="btn bg-down text-white w-full" onClick={() => toggleKill(false)}>Остановить</button>
            <button className="btn bg-down/60 text-white w-full" onClick={() => toggleKill(true)}>Остановить и закрыть позиции</button>
          </div>
        )}
      </div>
      {kill?.on && <span className="text-warn text-[10px] max-w-48 truncate max-md:order-last max-md:max-w-full max-md:w-full" title={kill.reason}>{kill.reason}</span>}
    </header>
  );
}
