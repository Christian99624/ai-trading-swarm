"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { num } from "@/lib/format";
import { useStore } from "@/lib/store";

const MAX_RISK = 5, MAX_POSITIONS = 50; // the server's own ceilings (LimitsIn in services/gateway)
type Form = { risk: string; positions: string };
const n = (v: string) => Number(v.trim().replace(",", ".") || NaN);
const from = (l: Record<string, string>): Form => ({ risk: String(+(Number(l.risk_per_trade) * 100).toFixed(4)), positions: String(Number(l.max_open_positions)) });

/** Risk of the main (demo) account in «Настройки профиля»; for new trades only. */
export function DemoRisk() {
  const equity = useStore((s) => Number(s.portfolio?.equity ?? 0));
  const [f, setF] = useState<Form | null>(null);
  const [saved, setSaved] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  useEffect(() => {
    api.limits().then((l) => { setF(from(l)); setSaved(from(l)); })
      .catch(() => setMsg({ ok: false, text: "Сервер не ответил: риск демо сейчас недоступен." }));
  }, []);
  const set = (p: Partial<Form>) => { setF((x) => x && { ...x, ...p }); setMsg(null); };
  const dirty = JSON.stringify(f) !== JSON.stringify(saved);

  async function save() {
    if (!f) return;
    const risk = n(f.risk), pos = n(f.positions);
    if (!(risk >= 0.1 && risk <= MAX_RISK)) return setMsg({ ok: false, text: `Риск на сделку: от 0,1 до ${MAX_RISK}%` });
    if (!(Number.isInteger(pos) && pos >= 1 && pos <= MAX_POSITIONS)) return setMsg({ ok: false, text: `Число позиций: целое от 1 до ${MAX_POSITIONS}` });
    setBusy(true);
    try {
      const now = await api.limits(); // the other limits stay as they are on the server at this moment
      const l = from(await api.putLimits({ ...now, risk_per_trade: String(+(risk / 100).toFixed(6)), max_open_positions: String(pos) }));
      setF(l); setSaved(l);
      setMsg({ ok: true, text: "Сохранено, действует для новых сделок." });
    } catch (e) { setMsg({ ok: false, text: (e as Error).message.replace(/^\d{3}: /, "") }); } finally { setBusy(false); }
  }

  const row = "flex items-center justify-between gap-4 py-2 border-t border-line text-[13px]";
  return (
    <section className="panel p-5">
      <h2 className="font-extrabold text-[15px] mb-2">Риск на Bybit Demo</h2>
      {f && (
        <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <label className={row}>
            <span className="flex flex-col leading-tight min-w-0"><span className="text-muted">Риск на сделку</span>
              <span className="text-[11px] text-dim tabular-nums">на стопе теряется до {equity && n(f.risk) ? `${num((equity * n(f.risk)) / 100, 0)} USDT` : "—"}</span></span>
            <span className="flex items-center gap-1.5 shrink-0"><input className="input !w-[76px] text-right tabular-nums" inputMode="decimal"
              value={f.risk} onChange={(e) => set({ risk: e.target.value })} /><span className="text-dim w-[24px]">%</span></span>
          </label>
          <label className={row}>
            <span className="text-muted">Позиций одновременно</span>
            <span className="flex items-center gap-1.5 shrink-0"><input className="input !w-[76px] text-right tabular-nums" inputMode="numeric"
              value={f.positions} onChange={(e) => set({ positions: e.target.value })} /><span className="text-dim w-[24px]">шт.</span></span>
          </label>
          <div className="flex items-center gap-3 flex-wrap pt-3 border-t border-line">
            <button type="submit" disabled={busy || !dirty}
              className="btn bg-accent text-white px-4 h-9 rounded-[9px] font-bold disabled:opacity-50">{busy ? "Сохраняю…" : "Сохранить"}</button>
            {dirty && <button type="button" className="text-[12px] text-dim underline" onClick={() => { setF(saved); setMsg(null); }}>отменить</button>}
          </div>
          <p className="text-[11.5px] text-dim pt-2 leading-snug">
            Это наибольший риск: сделки агентов обычно берут от него часть, стратегии из Лаборатории могут брать весь.
            Открытые сделки не меняются. Если на пропе выбрано «как основной», размер сделок там меняется вместе с демо.</p>
        </form>
      )}
      {msg && <div role="status" className={`text-[12px] pt-2 ${msg.ok ? "text-up" : "text-down"}`}>{msg.text}</div>}
    </section>
  );
}
