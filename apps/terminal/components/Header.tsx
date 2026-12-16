"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { BybitDemoBadge } from "./BybitDemo";
import { num, pnlClass, signed } from "@/lib/format";
import { useStore } from "@/lib/store";

function Stat({ label, value, cls = "" }: { label: string; value: string; cls?: string }) {
  return (
    <div className="flex flex-col leading-tight">
      <span className="text-[9px] uppercase tracking-widest text-dim">{label}</span>
      <span className={`tabular-nums text-[13px] ${cls}`}>{value}</span>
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
    <header className="flex items-center gap-5 px-3 h-12 border-b border-line bg-panel">
      <div className="flex items-center gap-2">
        <div className="w-7 h-7 rounded bg-accent text-black font-bold flex items-center justify-center">AS</div>
        <div className="leading-tight">
          <div className="font-semibold tracking-wide">AI TRADING SWARM <span className="text-dim">// TERMINAL</span></div>
          <div className="text-[9px] text-dim tracking-widest">{pf?.mode === "demo" ? "BYBIT DEMO ACCOUNT" : "PAPER"} · REAL MARKET DATA · RISK-GATED</div>
        </div>
      </div>
      <span className="px-2 py-0.5 rounded border border-accent text-accent text-[10px] tracking-widest">
        {pf?.mode?.toUpperCase() ?? "PAPER"}
      </span>
      <Stat label="Equity" value={pf ? num(pf.equity) : "—"} />
      <Stat label="Balance" value={pf ? num(pf.balance) : "—"} />
      <Stat label="Unrealized" value={pf ? signed(pf.unrealized_pnl) : "—"} cls={pnlClass(pf?.unrealized_pnl)} />
      <Stat label="Realized" value={pf ? signed(pf.realized_pnl) : "—"} cls={pnlClass(pf?.realized_pnl)} />
      <Stat label="Day PnL" value={dayPnl !== null ? signed(dayPnl) : "—"} cls={pnlClass(dayPnl)} />
      <Stat label="Fees" value={pf ? num(pf.fees) : "—"} />
      <Stat label="Drawdown" value={dd !== null ? `${(dd * 100).toFixed(2)}%` : "—"} cls={dd && dd > 0.05 ? "text-warn" : ""} />
      <div className="ml-auto"><BybitDemoBadge /></div>
      <div className="flex items-center gap-3 text-[10px]">
        {venues.map((v) => (
          <span key={v.venue} className="flex items-center gap-1" title={`heartbeat ${v.heartbeat_age_s ?? "—"}s`}>
            <span className={`w-1.5 h-1.5 rounded-full ${v.connected ? "bg-up live-dot" : "bg-down"}`} />
            {v.venue.toUpperCase()}
          </span>
        ))}
        <span className="flex items-center gap-1">
          <span className={`w-1.5 h-1.5 rounded-full ${ws ? "bg-up live-dot" : "bg-down"}`} />WS
        </span>
        <span className="tabular-nums text-dim">{clock}</span>
      </div>
      <div className="relative">
        <button onClick={() => (kill?.on ? toggleKill(false) : setConfirm((c) => !c))}
          className={`btn text-[11px] ${kill?.on ? "bg-warn text-black" : "bg-down text-white"}`}>
          {kill?.on ? "RESUME TRADING" : "KILL SWITCH"}
        </button>
        {confirm && !kill?.on && (
          <div className="absolute right-0 top-9 z-20 panel p-2 w-60 space-y-1 shadow-xl">
            <div className="text-[11px]">Остановить торговлю и снять все ордера?</div>
            <button className="btn bg-down text-white w-full" onClick={() => toggleKill(false)}>Остановить</button>
            <button className="btn bg-down/60 text-white w-full" onClick={() => toggleKill(true)}>Остановить и закрыть позиции</button>
          </div>
        )}
      </div>
      {kill?.on && <span className="text-warn text-[10px] max-w-48 truncate" title={kill.reason}>{kill.reason}</span>}
    </header>
  );
}
