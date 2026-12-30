"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { num, pnlClass, signed } from "@/lib/format";
import type { BybitDemoStatus } from "@/lib/types";
import { leaving } from "@/lib/motion";

/** Header badge for the Bybit demo account that follows the paper account (services/bybit_demo). */
export function BybitDemoBadge() {
  const [st, setSt] = useState<BybitDemoStatus | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = () => api.bybitDemo().then((s) => alive && setSt(s)).catch(() => alive && setSt(null));
    load();
    const t = setInterval(load, 5000);
    return () => { alive = false; clearInterval(t); };
  }, []);

  if (!st?.enabled) return null;
  const dot = st.ok && !st.error ? "bg-up live-dot" : st.ok ? "bg-warn" : "bg-down";
  return (
    <div className="relative">
      <button onClick={() => setOpen((o) => !o)} className="flex items-center gap-2 px-2 py-0.5 rounded border border-line text-[10px] max-md:w-full max-md:py-1"
        title="Демо-счёт Bybit повторяет сделки paper-счёта">
        <span className={`w-1.5 h-1.5 rounded-full ${dot}`} />
        <span className="tracking-widest text-dim">BYBIT DEMO</span>
        <span className="tabular-nums text-[12px]">{st.equity ? num(st.equity) : "—"}</span>
        {st.unrealized_pnl && <span className={`tabular-nums ${pnlClass(st.unrealized_pnl)}`}>{signed(st.unrealized_pnl)}</span>}
      </button>
      {open && (
        <div ref={leaving} className="pop absolute right-0 top-8 z-30 panel p-2 w-[420px] space-y-2 shadow-xl text-[11px] max-md:left-0 max-md:right-auto max-md:w-full max-md:overflow-x-auto">
          <div className="flex justify-between text-dim">
            <span>Доступно: {st.available ? num(st.available) : "—"} USDT</span>
            <span>Масштаб к paper: ×{st.ratio ?? "—"}</span>
          </div>
          {st.kill_switch && <div className="text-warn">Kill switch включён: новые сделки на демо не открываются.</div>}
          {st.error && <div className="text-warn break-words">{st.error}</div>}
          <table className="w-full tabular-nums">
            <thead className="text-dim text-[9px] uppercase"><tr>
              <th className="text-left">Монета</th><th>Сторона</th><th>Объём</th><th>Вход</th><th>SL</th><th>TP</th><th className="text-right">PnL</th>
            </tr></thead>
            <tbody>
              {(st.positions ?? []).map((p) => (
                <tr key={p.symbol} className={p.managed ? "" : "text-dim"} title={p.managed ? "" : "открыта не платформой — не трогаем"}>
                  <td>{p.symbol}</td>
                  <td className={p.side === "Buy" ? "text-up" : "text-down"}>{p.side === "Buy" ? "LONG" : "SHORT"}</td>
                  <td className="text-center">{p.size}</td><td className="text-center">{p.avg_price ? num(p.avg_price) : "—"}</td>
                  <td className="text-center">{p.stop_loss && p.stop_loss !== "0" ? p.stop_loss : "—"}</td>
                  <td className="text-center">{p.take_profit && p.take_profit !== "0" ? p.take_profit : "—"}</td>
                  <td className={`text-right ${pnlClass(p.unrealized_pnl)}`}>{p.unrealized_pnl ? signed(p.unrealized_pnl) : "—"}</td>
                </tr>
              ))}
              {!(st.positions ?? []).length && <tr><td colSpan={7} className="text-dim py-1">Нет открытых позиций</td></tr>}
            </tbody>
          </table>
          <div className="text-dim text-[9px] uppercase">Последние действия</div>
          <div className="max-h-40 overflow-auto space-y-0.5">
            {(st.actions ?? []).map((a, i) => (
              <div key={i} className={`flex gap-2 ${a.ok ? "" : "text-down"}`} title={a.detail}>
                <span className="text-dim">{new Date(a.ts).toLocaleTimeString("en-GB")}</span>
                <span>{a.kind}</span><span>{a.symbol}</span><span>{a.side}</span><span>{a.qty}</span>
                {!a.ok && <span className="truncate">{a.detail}</span>}
              </div>
            ))}
            {!(st.actions ?? []).length && <div className="text-dim">Пока ничего</div>}
          </div>
        </div>
      )}
    </div>
  );
}
