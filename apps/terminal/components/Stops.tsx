"use client";

import { useState } from "react";
import { type AccountView, noLink, useAccount } from "@/lib/account";
import { num } from "@/lib/format";
import { leaving } from "@/lib/motion";
import { ACCOUNT_NAME, hlStops, hyroStops, mainStops, pc, type StopsRisk, stopsTone, stopsWarning, type Tone } from "@/lib/stops";
import { useStore } from "@/lib/store";

const TEXT: Record<Tone, string> = { ok: "text-text", warn: "text-warn", bad: "text-down" };
const BAR: Record<Tone, string> = { ok: "bg-up", warn: "bg-warn", bad: "bg-down" };
const ACCOUNTS: AccountView[] = ["main", "hyro", "hl"];
export const unitOf = (a: AccountView) => (a === "hl" ? "USDC" : "USDT");
const HINT = "Сколько счёт потеряет от текущей цены, если все открытые позиции закроются по своим стопам. Без комиссий и проскальзывания.";

/** The risk of every connected account; null while it is not known. */
export function useStops(): Record<AccountView, StopsRisk | null> {
  const pf = useStore((s) => s.portfolio), positions = useStore((s) => s.positions), risk = useStore((s) => s.risk);
  const hyro = useAccount((s) => s.hyro), hl = useAccount((s) => s.hl);
  return { main: mainStops(pf, positions, risk), hyro: hyroStops(hyro), hl: hlStops(hl) };
}

/** Accounts to show: the main one and the connected others. */
export function useConnected(): AccountView[] {
  const hyro = useAccount((s) => !!s.hyro?.enabled), hl = useAccount((s) => !!s.hl?.enabled);
  return ACCOUNTS.filter((a) => a === "main" || (a === "hyro" ? hyro : hl));
}

export const lossText = (r: StopsRisk, unit: string) => `${r.loss > 0 ? "−" : ""}${num(r.loss)} ${unit}`;

/** Daily limit as a bar: what is lost today, then what all stops would add. */
export function StopsBar({ r }: { r: StopsRisk }) {
  const w = (v: number) => `${r.limit > 0 ? Math.min(100, Math.max(0, (v / r.limit) * 100)) : 0}%`;
  return (
    <div className="h-2 rounded-full bg-soft overflow-hidden flex">
      <div className="bar h-full bg-dim shrink-0" style={{ width: w(r.used) }} />
      <div className={`bar h-full ${BAR[stopsTone(r)]}`} style={{ width: w(r.pct) }} />
    </div>
  );
}

/** Account risk in words and as a bar, for the drop-down and for «Счета». */
export function StopsSummary({ account, r }: { account: AccountView; r: StopsRisk }) {
  const unit = unitOf(account);
  return (
    <div className="space-y-1.5">
      <div className="flex items-baseline justify-between gap-2 tabular-nums">
        <span className={`font-bold text-[15px] ${TEXT[stopsTone(r)]}`}>{lossText(r, unit)}</span>
        <span className="text-[12px] font-semibold">{pc(r.pct)} <span className="text-dim">из {pc(r.limit)} за день</span></span>
      </div>
      <StopsBar r={r} />
      <div className="text-[11px] text-dim">
        {r.used >= 0.0005 && <>Уже потеряно сегодня {pc(r.used)}. </>}
        {r.positions ? <>Останется <span className="tabular-nums">{num(r.after)}</span> {unit}.</> : "Открытых позиций нет."}
      </div>
      {r.over && <div className="text-[11.5px] font-semibold text-down">{r.over === "total" ? "Счёт дойдёт до общего лимита убытка." : "Дневной лимит будет превышен."}</div>}
      {r.noStop > 0 && <div className="text-[11.5px] font-semibold text-down">Без стопа: {r.noStop}. Потеря по ним не ограничена.</div>}
    </div>
  );
}

/** Desktop header: possible loss of each account; a press shows the amounts and opens «Счета». */
export function StopsMeter({ openAccounts }: { openAccounts: () => void }) {
  const stops = useStops(), shown = useConnected();
  const hyro = useAccount((s) => s.hyro), hl = useAccount((s) => s.hl);
  const [open, setOpen] = useState(false);
  return (
    <div className="relative">
      <button onClick={() => setOpen((o) => !o)} title={HINT} className="flex flex-col gap-0.5 text-left whitespace-nowrap">
        <span className="text-[11px] text-dim font-semibold">Если сработают все стопы</span>
        <span className="flex items-center gap-3 max-[1800px]:gap-2.5 text-[12px] font-semibold">
          {shown.map((a) => {
            const r = stops[a], tone = r ? stopsTone(r) : "ok";
            return (
              <span key={a} className="flex items-center gap-1.5">
                <span className={`w-1.5 h-1.5 rounded-full max-[1800px]:hidden ${r ? BAR[tone] : "bg-faint"}`} />
                <span className="text-ink2">{a === "hl" ? "HL" : ACCOUNT_NAME[a]}</span>
                <span className={`tabular-nums font-bold ${TEXT[tone]}`}>{r ? `${r.loss > 0 ? "−" : ""}${pc(r.pct)}` : "—"}</span>
              </span>
            );
          })}
        </span>
      </button>
      {open && (
        <>
          <div className="fixed inset-0 z-30" onClick={() => setOpen(false)} />
          <div ref={leaving} className="pop absolute left-0 top-11 z-40 panel p-4 w-[360px] shadow-xl space-y-4">
            {shown.map((a) => (
              <div key={a}>
                <div className="font-bold text-[12.5px] mb-1">{ACCOUNT_NAME[a]}</div>
                {stops[a] ? <StopsSummary account={a} r={stops[a]} />
                  : <div className="text-[11.5px] text-warn">{(a === "hyro" ? noLink("hyro", hyro) : a === "hl" ? noLink("hl", hl) : null) ?? "данных пока нет"}: риск не виден</div>}
              </div>
            ))}
            <div className="text-[11px] text-dim">{HINT}</div>
            <button className="btn bg-accent text-white w-full" onClick={() => { setOpen(false); openAccounts(); }}>Открыть «Счета»</button>
          </div>
        </>
      )}
    </div>
  );
}

/** Phone header: the same figure of the chosen account as one of the swipeable cards. */
export function StopsCard({ account, onClick }: { account: AccountView; onClick: () => void }) {
  const r = useStops()[account];
  return (
    <button onClick={onClick} title={HINT} className="snap-start shrink-0 rounded-[11px] bg-soft px-3 py-1.5 min-w-[104px] text-left">
      <div className="text-[10.5px] text-dim font-semibold whitespace-nowrap">Все стопы</div>
      <div className={`tabular-nums font-bold text-[14px] whitespace-nowrap ${r ? TEXT[stopsTone(r)] : ""}`}>{r ? `${r.loss > 0 ? "−" : ""}${num(r.loss)}` : "—"}</div>
      <div className="text-[10px] text-dim whitespace-nowrap tabular-nums">{r ? `${pc(r.pct)} из ${pc(r.limit)}` : "нет данных"}</div>
    </button>
  );
}

/** Under the header, on every page: accounts whose limits would not survive all their stops. */
export function StopsWarnings() {
  const stops = useStops();
  return ACCOUNTS.map((a) => {
    const r = stops[a], text = stopsWarning(a, r, r ? lossText(r, unitOf(a)) : "");
    return text && <div key={a} role="status" className="fade-in px-6 max-md:px-3 py-1 bg-down/10 text-down text-[11.5px] font-semibold">⚠ {text}</div>;
  });
}
