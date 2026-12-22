"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { num, pnlClass, signed } from "@/lib/format";
import type { HlStatus } from "@/lib/types";

function state(st: HlStatus): [string, boolean] {
  if (!st.ok) return ["нет связи", false];
  if (st.halt) return ["остановлен", false];
  if (st.paused) return ["новые сделки выключены вами", false];
  if (st.kill_switch) return ["«Стоп всё» включён", false];
  if (st.day?.hit) return ["дневной лимит, пауза до 00:00 UTC", false];
  return st.live ? ["торгует реальными деньгами", true] : ["проверка без ордеров", true];
}

/** The Hyperliquid account in the header's account menu: figures, limits, pause and the latest actions. */
export function HyperliquidRow() {
  const [st, setSt] = useState<HlStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const load = () => api.hyperliquid().then(setSt).catch(() => {});
    load();
    const t = setInterval(load, 5000);
    return () => clearInterval(t);
  }, []);
  const on = !!st?.enabled;
  async function toggle() {
    if (!st) return;
    setBusy(true);
    try { setSt(await api.hyperliquidPause(!st.paused)); } catch { /* the 5 s poll shows the real state */ } finally { setBusy(false); }
  }
  const [label, good] = st ? state(st) : ["", false];
  return (
    <div>
      <button disabled={!on} onClick={() => setOpen((o) => !o)}
        className={`w-full flex items-center gap-2.5 px-2.5 py-2 rounded-[9px] text-left hover:bg-soft ${on ? "" : "opacity-50"}`}>
        <span className={`w-3.5 text-center text-dim transition-transform ${open ? "rotate-90" : ""}`}>›</span>
        <span className="flex flex-col leading-tight min-w-0">
          <span className="font-semibold text-[12.5px]">Hyperliquid{st?.testnet ? " · тестовая сеть" : ""}</span>
          <span className="text-[10.5px] text-dim truncate">{on ? label : "не подключён"}</span>
        </span>
        <span className="ml-auto tabular-nums font-semibold text-[12.5px]">{on && st?.address && st.equity ? num(st.equity) : "—"}</span>
      </button>
      {open && on && st && (
        <div className="px-2.5 pb-2 space-y-2 text-[11px]">
          <div className="flex items-center justify-between gap-2">
            <span className={`font-semibold ${good ? "text-up" : "text-warn"}`}>{label}</span>
            <button disabled={busy} onClick={toggle}
              className={`h-7 px-3 rounded-[8px] border font-semibold text-[11.5px] ${st.paused ? "border-up text-up" : "border-edge text-ink2"}`}>
              {st.paused ? "Включить торговлю" : "Пауза"}</button>
          </div>
          {!st.address && <div className="text-dim">Кошелёк не подключён (Настройки профиля): расчёт идёт на условные {num(st.equity ?? 0, 0)} USDC.</div>}
          {st.halt && <div className="text-warn">{st.halt.reason}</div>}
          {st.error && <div className="text-warn break-words">{st.error}</div>}
          {st.day && <div className="text-dim tabular-nums">Риск {st.risk_pct}% на сделку · день: стоп на {num(st.day.floor)} · всего: стоп на {num(st.floor ?? 0)} USDC</div>}
          {!!st.missing?.length && <div className="text-dim">Нет на Hyperliquid: {st.missing.join(", ")}</div>}
          {st.agent_until && <div className="text-dim">Ключ действует до {new Date(st.agent_until).toLocaleDateString("ru-RU")}</div>}
          {(st.positions ?? []).map((p) => (
            <div key={p.symbol} className={`flex gap-2 tabular-nums ${p.managed ? "" : "text-dim"}`} title={p.managed ? "открыта роем" : "открыта не роем: рой её не трогает"}>
              <span className="font-semibold">{p.symbol}</span>
              <span className={p.side === "Buy" ? "text-up" : "text-down"}>{p.side === "Buy" ? "LONG" : "SHORT"}</span>
              <span>{num(p.value ?? 0)} USDC</span>
              <span className={`ml-auto ${pnlClass(p.unrealized_pnl)}`}>{signed(p.unrealized_pnl ?? 0)}</span>
            </div>
          ))}
          <div className="max-h-32 overflow-auto space-y-0.5">
            {(st.actions ?? []).map((a, i) => (
              <div key={i} className={`flex gap-2 ${a.ok ? "" : "text-down"}`} title={a.detail}>
                <span className="text-dim">{new Date(a.ts).toLocaleTimeString("en-GB")}</span>
                <span>{a.kind === "skip" ? "пропуск" : a.kind}</span><span>{a.symbol}</span><span>{a.side}</span>
                <span className="truncate">{a.detail}</span>
              </div>
            ))}
            {!(st.actions ?? []).length && <div className="text-dim">Сделок пока нет</div>}
          </div>
        </div>
      )}
    </div>
  );
}
