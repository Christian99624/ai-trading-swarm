"use client";

import { useState } from "react";
import { useAccount } from "@/lib/account";
import { api } from "@/lib/api";
import { num } from "@/lib/format";
import type { BybitDemoAction, HlStatus } from "@/lib/types";

/** What the account is doing now, and whether that is fine. */
export function hlState(st: HlStatus): [string, boolean] {
  if (!st.ok) return ["нет связи с Hyperliquid", false];
  if (st.halt) return ["остановлен", false];
  if (st.paused) return ["новые сделки выключены вами", false];
  if (st.kill_switch) return ["«Стоп всё» включён", false];
  if (st.day?.hit) return ["дневной лимит, пауза до 00:00 UTC", false];
  return st.live ? ["торгует реальными деньгами", true] : ["проверка без ордеров", true];
}

const KIND: Record<string, string> = { open: "вход", close: "выход", reduce: "часть", skip: "пропуск", manual: "вручную", protect: "стоп/тейк" };

export function ActionLog({ actions }: { actions: BybitDemoAction[] }) {
  return (
    <div className="max-h-32 overflow-auto space-y-0.5 text-[11px]">
      {actions.map((a, i) => (
        <div key={i} className={`flex gap-2 ${a.ok ? "" : "text-down"}`} title={a.detail}>
          <span className="text-dim">{new Date(a.ts).toLocaleTimeString("en-GB")}</span>
          <span>{KIND[a.kind] ?? a.kind}</span><span>{a.symbol}</span><span>{a.side}</span>
          <span className="truncate">{a.detail}</span>
        </div>
      ))}
      {!actions.length && <div className="text-dim">Пока ничего</div>}
    </div>
  );
}

/** Under the account switch: limits, pause and the latest actions. */
export function HlDetails({ st }: { st: HlStatus }) {
  const setHl = useAccount((s) => s.setHl);
  const [busy, setBusy] = useState(false);
  const [label, good] = hlState(st);
  async function toggle() {
    setBusy(true);
    try { setHl(await api.hyperliquidPause(!st.paused)); } catch { /* the 5 s poll shows the real state */ } finally { setBusy(false); }
  }
  return (
    <div className="space-y-2 text-[11px]">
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
      <div className="text-dim text-[9px] uppercase">Последние действия</div>
      <ActionLog actions={st.actions ?? []} />
    </div>
  );
}
