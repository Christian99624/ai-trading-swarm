"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { num } from "@/lib/format";
import { hlLimitFigures } from "@/lib/hlLimits";
import type { HlLimits, HlStatus } from "@/lib/types";

const FIELDS: [keyof HlLimits, string, string][] = [
  ["risk_pct", "Риск на сделку", "%"], ["daily_loss_pct", "Дневной лимит убытка", "%"],
  ["max_loss_pct", "Общий лимит убытка", "%"], ["max_positions", "Позиций одновременно", "шт."],
  ["max_notional", "Общий объём", "× баланс"],
];
const shown = (st: HlStatus) => Object.fromEntries(FIELDS.map(([k]) => [k, String(Number(st[k] ?? 0))])) as HlLimits;
const usd = (v: number, d = 2) => (Number.isFinite(v) ? `${num(v, d)} USDC` : "—");

/** Risk of the Hyperliquid account in «Настройки профиля», saved by the owner; for new trades only. */
export function HyperliquidLimits({ st }: { st: HlStatus }) {
  const now = shown(st), key = JSON.stringify(now);
  const [f, setF] = useState<HlLimits | null>(null); // null: nothing edited, follow the server
  const [sent, setSent] = useState<string | null>(null); // saved, the service picks it up within seconds
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  useEffect(() => { if (sent === key) { setF(null); setSent(null); setDone(true); } }, [sent, key]);
  const v = f ?? now;
  const x = hlLimitFigures(v, st);
  const dirty = !!f && JSON.stringify(f) !== (sent ?? key);
  const hint: Record<keyof HlLimits, string> = {
    risk_pct: `на стопе теряется ≈ ${usd(x.risk)}`, daily_loss_pct: `новых сделок нет ниже ${usd(x.dayFloor)}, до 00:00 UTC`,
    max_loss_pct: `ниже ${usd(x.floor)} рой закроет всё и остановится`, max_positions: "", max_notional: `до ${usd(x.size, 0)}`,
  };

  async function save() {
    setBusy(true); setErr(null); setDone(false);
    try {
      const got = await api.hyperliquidLimits(v);
      const clean = Object.fromEntries(FIELDS.map(([k]) => [k, String(Number(got[k]))])) as HlLimits;
      setF(clean); setSent(JSON.stringify(clean));
    } catch (e) { setErr((e as Error).message.replace(/^\d{3}: /, "")); } finally { setBusy(false); }
  }

  return (
    <form className="border-t border-line pt-3 mt-1" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <div className="font-bold text-[13px] pb-1">Риск и лимиты</div>
      {FIELDS.map(([k, label, unit]) => (
        <label key={k} className="flex items-center justify-between gap-4 py-2 border-t border-line text-[13px]">
          <span className="flex flex-col leading-tight min-w-0"><span className="text-muted">{label}</span>
            {hint[k] && <span className="text-[11px] text-dim tabular-nums">{hint[k]}</span>}</span>
          <span className="flex items-center gap-1.5 shrink-0">
            <input className="input !w-[76px] text-right tabular-nums" inputMode="decimal" value={v[k]}
              onChange={(e) => { setF({ ...v, [k]: e.target.value }); setErr(null); setDone(false); }} />
            <span className="text-dim w-[58px]">{unit}</span></span>
        </label>
      ))}
      <div className={`rounded-[10px] bg-soft p-3 my-2 text-[12px] leading-snug tabular-nums ${x.overDaily ? "text-warn" : "text-muted"}`}>
        Если сработают все стопы сразу: ≈ {usd(x.allUsd)} ({num(x.all, 1)}% счёта)
        {x.overTotal ? ", это не меньше общего лимита: рой остановится." : x.overDaily ? ", это не меньше дневного лимита." : "."}
        {x.fitStop > 0 && Number(v.max_positions) > 1 && ` Все ${v.max_positions} поместятся в объём, если стопы не ближе ≈ ${num(x.fitStop, 1)}% от цены.`}
      </div>
      <div className="flex items-center gap-3 flex-wrap">
        <button type="submit" disabled={busy || !dirty}
          className="btn bg-accent text-white px-4 h-9 rounded-[9px] font-bold disabled:opacity-50">{busy ? "Сохраняю…" : "Сохранить"}</button>
        {dirty && <button type="button" className="text-[12px] text-dim underline" onClick={() => { setF(null); setSent(null); setErr(null); }}>отменить</button>}
        {err ? <span role="status" className="text-[12px] text-down">{err}</span>
          : !dirty && (sent || done) && <span role="status" className="text-[12px] text-up">{done ? "Сохранено, уже действует." : "Сохранено, применяю…"}</span>}
      </div>
      <p className="text-[11.5px] text-dim pt-2 pb-3 leading-snug">Действует для новых сделок. Размер, стоп и тейк открытых не меняются.</p>
    </form>
  );
}
