"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { num, pnlClass, signed } from "@/lib/format";
import type { HyroStatus } from "@/lib/types";

const PROGRAM: Record<string, string> = { two_step: "Two-Step", one_step: "One-Step", core: "Core", instant: "Instant" };
const GUARD: Record<string, string> = { ok: "торгует", block: "новые сделки на паузе", flatten: "всё закрыто" };

/** How much of a drawdown allowance is used: 0 at the reference equity, 1 at the floor. */
function Gauge({ label, equity, floor, span }: { label: string; equity: number; floor: number; span: number }) {
  const used = span > 0 ? Math.min(1, Math.max(0, 1 - (equity - floor) / span)) : 0;
  const tone = used > 0.7 ? "bg-down" : used > 0.4 ? "bg-warn" : "bg-up";
  return (
    <div>
      <div className="flex justify-between text-dim"><span>{label}</span>
        <span className="tabular-nums">до лимита {num(equity - floor)} USDT</span></div>
      <div className="h-1.5 rounded bg-line overflow-hidden"><div className={`h-full ${tone}`} style={{ width: `${used * 100}%` }} /></div>
    </div>
  );
}

/** Header badge for the HyroTrader prop sub-account that repeats the swarm's trades under the prop limits. */
export function HyroBadge() {
  const [st, setSt] = useState<HyroStatus | null>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = () => api.hyro().then((s) => alive && setSt(s)).catch(() => alive && setSt(null));
    load();
    const t = setInterval(load, 5000);
    return () => { alive = false; clearInterval(t); };
  }, []);

  if (!st?.enabled) return null;
  const eq = Number(st.equity ?? 0), init = Number(st.rules?.initial ?? 0);
  const dot = !st.ok ? "bg-down" : st.guard === "ok" && !st.halt ? "bg-up live-dot" : "bg-warn";
  return (
    <div className="relative">
      <button onClick={() => setOpen((o) => !o)} className="flex items-center gap-2 px-2 py-0.5 rounded border border-line text-[10px] max-md:w-full max-md:py-1"
        title="Проп-счёт HyroTrader повторяет сделки роя с лимитами просадки">
        <span className={`w-1.5 h-1.5 rounded-full ${dot}`} />
        <span className="tracking-widest text-dim">HYRO{st.dry_run ? " · ТЕСТ" : ""}</span>
        <span className="tabular-nums text-[12px]">{st.equity ? num(st.equity) : "—"}</span>
        {st.unrealized_pnl && <span className={`tabular-nums ${pnlClass(st.unrealized_pnl)}`}>{signed(st.unrealized_pnl)}</span>}
      </button>
      {open && (
        <div className="absolute right-0 top-8 z-30 panel p-2 w-[440px] space-y-2 shadow-xl text-[11px] max-md:left-0 max-md:right-auto max-md:w-full max-md:overflow-x-auto">
          <div className="flex justify-between">
            <span className="font-semibold">HyroTrader {PROGRAM[st.program ?? ""] ?? st.program} · {init ? num(init, 0) : "—"} USDT</span>
            <span className={st.guard === "ok" && !st.halt ? "text-up" : "text-warn"}>{st.halt ? "остановлен" : GUARD[st.guard ?? ""] ?? "—"}</span>
          </div>
          {st.dry_run && <div className="text-warn">Режим проверки: ордера не отправляются, видно только что было бы сделано.</div>}
          {st.halt && <div className="text-warn">{st.halt.reason}. {st.halt.until ? `Новые сделки с ${new Date(st.halt.until).toLocaleString("ru-RU")}` : "Новые сделки остановлены до ручного запуска."}</div>}
          {!st.halt && st.guard_reason && <div className="text-warn">{st.guard_reason}</div>}
          {st.kill_switch && <div className="text-warn">Kill switch включён: новые сделки не открываются.</div>}
          {st.error && <div className="text-warn break-words">{st.error}</div>}
          {st.floors && st.rules && st.day && (
            <div className="space-y-1.5">
              <Gauge label={`Дневная просадка ${(Number(st.rules.daily_pct) * 100).toFixed(0)}% (${st.rules.daily_mode === "swing" ? "от начала дня" : "от максимума дня"})`}
                equity={eq} floor={Number(st.floors.daily)} span={Number(st.rules.daily_pct) * init} />
              <Gauge label={`Общая просадка ${(Number(st.rules.max_pct) * 100).toFixed(0)}%`}
                equity={eq} floor={Number(st.floors.max)} span={Number(st.rules.max_pct) * init} />
              <div className="flex justify-between text-dim tabular-nums">
                <span>Риск открытых стопов: {num(st.open_risk ?? 0)}</span>
                <span>Объём: {num(st.gross_notional ?? 0, 0)} / {num(st.rules.max_notional, 0)}</span>
              </div>
              <div className="text-dim">Сброс дня: {new Date(st.day.reset_at).toLocaleString("ru-RU")} · риск сделки не больше {(Number(st.rules.risk_cap) * 100).toFixed(1)}% · масштаб ×{st.ratio ?? "—"}</div>
            </div>
          )}
          <table className="w-full tabular-nums">
            <thead className="text-dim text-[9px] uppercase"><tr>
              <th className="text-left">Монета</th><th>Сторона</th><th>Объём</th><th>Вход</th><th>SL</th><th>TP</th><th className="text-right">PnL</th>
            </tr></thead>
            <tbody>
              {(st.positions ?? []).map((p) => (
                <tr key={p.symbol} className={p.managed ? "" : "text-dim"} title={p.managed ? "" : "открыта не роем — не трогаем"}>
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
                <span>{a.kind === "skip" ? "пропуск" : a.kind}</span><span>{a.symbol}</span><span>{a.side}</span><span>{a.qty}</span>
                {(a.kind === "skip" || !a.ok) && <span className="truncate">{a.detail}</span>}
              </div>
            ))}
            {!(st.actions ?? []).length && <div className="text-dim">Пока ничего</div>}
          </div>
        </div>
      )}
    </div>
  );
}
