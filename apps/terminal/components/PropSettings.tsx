"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { noLink, useAccount } from "@/lib/account";
import { num } from "@/lib/format";
import type { HyroConfig } from "@/lib/types";
import { ChallengeProgress } from "./Hyro";
import { slide } from "@/lib/motion";

/** HyroTrader programs as sold (shares of the initial balance); the form fills these in, every figure can be edited. */
const PROGRAMS: Record<string, { name: string; daily: number; max: number; days: number; targets: Partial<Record<HyroConfig["phase"], number>> }> = {
  two_step: { name: "Two-Step", daily: 0.05, max: 0.10, days: 4, targets: { "1": 0.10, "2": 0.05 } },
  one_step: { name: "One-Step", daily: 0.04, max: 0.06, days: 3, targets: { "1": 0.10 } },
  core: { name: "Core", daily: 0.03, max: 0.05, days: 4, targets: { "1": 0.10 } },
  instant: { name: "Instant", daily: 0.03, max: 0.05, days: 3, targets: {} },
};
const PHASES: { v: HyroConfig["phase"]; l: string }[] = [{ v: "1", l: "Этап 1" }, { v: "2", l: "Этап 2" }, { v: "funded", l: "Funded" }];

interface Form { program: string; phase: HyroConfig["phase"]; initial: string; target: string; daily: string; max: string;
  mode: HyroConfig["daily_mode"]; days: string; guard: boolean; risk: string }
/** Same choices as a user's own account on the site; "" = the main account's share. */
const RISKS: [string, string][] = [["", "как основной"], ["0.25", "0,25%"], ["0.5", "0,5%"], ["1", "1%"]];

const pct = (v: string | number) => String(+(Number(v) * 100).toFixed(2));
const fromConfig = (c: HyroConfig): Form => ({ program: c.program, phase: c.phase, initial: String(Number(c.initial) || ""),
  target: pct(c.target_pct), daily: pct(c.daily_pct), max: pct(c.max_pct), mode: c.daily_mode, days: String(c.min_days),
  guard: c.target_guard, risk: c.risk_pct ?? "" });

/** The form's figures for a program and phase as HyroTrader sells them. */
function presets(f: Form, program: string, phase: HyroConfig["phase"]): Form {
  const p = PROGRAMS[program];
  const ph = phase === "2" && !("2" in p.targets) ? "1" : phase;
  return { ...f, program, phase: ph, target: ph === "funded" ? "0" : pct(p.targets[ph] ?? 0), daily: pct(p.daily),
    max: pct(p.max), days: ph === "funded" ? "0" : String(p.days) };
}

/** «Проп-челлендж» in «Настройки профиля»: which challenge the prop account is on and how it is passed or lost. */
export function PropSettings() {
  const hyro = useAccount((s) => s.hyro);
  const [f, setF] = useState<Form | null>(null);
  const [saved, setSaved] = useState<Form | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    api.hyroConfig().then((c) => { const x = fromConfig(c); setF(c.saved || Number(c.initial) ? x : presets({ ...x, initial: "5000" }, x.program, x.phase)); setSaved(x); })
      .catch(() => setMsg({ ok: false, text: "Сервер не ответил: настройки челленджа сейчас недоступны." }));
  }, []);
  if (!f) return <section className="panel p-5"><h2 className="font-extrabold text-[15px] mb-2">Проп-челлендж</h2>
    <div className="text-[13px] text-dim">{msg?.text ?? "загрузка…"}</div></section>;

  const set = (patch: Partial<Form>) => { setF({ ...f, ...patch }); setMsg(null); };
  const dirty = JSON.stringify(f) !== JSON.stringify(saved);
  const p = PROGRAMS[f.program] ?? PROGRAMS.two_step;
  const initial = Number(f.initial) || 0;
  const base = Number(hyro?.equity) || initial;
  const riskUsd = f.risk && base ? `${num((base * Number(f.risk)) / 100, 0)} USDT` : "";
  const usd = (share: string) => (initial && Number(share) ? `${num((initial * Number(share)) / 100, 0)} USDT` : "");

  async function save() {
    if (!f) return;
    setBusy(true);
    try {
      const c = await api.hyroConfigSave({ program: f.program, phase: f.phase, initial: f.initial,
        target_pct: String(Number(f.target) / 100), daily_pct: String(Number(f.daily) / 100), max_pct: String(Number(f.max) / 100),
        daily_mode: f.mode, min_days: Number(f.days), target_guard: f.guard, risk_pct: f.risk || null });
      const x = fromConfig(c);
      setF(x); setSaved(x);
      setMsg({ ok: true, text: "Сохранено. Рой применит настройки в течение 30 секунд." });
    } catch (e) {
      setMsg({ ok: false, text: (e as Error).message });
    } finally { setBusy(false); }
  }

  const field = "input !w-[120px] text-right tabular-nums";
  return (
    <section className="panel p-5">
      <div className="flex items-center justify-between mb-2 gap-2">
        <h2 className="font-extrabold text-[15px]">Проп-челлендж HyroTrader</h2>
        <span className={`text-[11.5px] font-semibold ${noLink("hyro", hyro) ? "text-warn" : hyro?.enabled ? "text-up" : "text-dim"}`}>
          {hyro?.enabled ? noLink("hyro", hyro) ?? (hyro.dry_run ? "подключён · проверка без ордеров" : "подключён · торгует") : "ключи не введены"}</span>
      </div>
      {hyro?.enabled && hyro.progress && <div className="rounded-[10px] bg-soft p-3 mb-3"><ChallengeProgress st={hyro} /></div>}

      <Row label="Программа">
        <select className="input !w-[160px]" value={f.program} onChange={(e) => set(presets(f, e.target.value, f.phase))}>
          {Object.entries(PROGRAMS).map(([k, v]) => <option key={k} value={k}>{v.name}</option>)}
        </select>
      </Row>
      <Row label="Этап">
        <div className="flex bg-soft rounded-[9px] p-[3px] text-[11.5px] font-bold" role="group" aria-label="Этап">
          {PHASES.filter((x) => x.v !== "2" || "2" in p.targets).map((x) => (
            <button key={x.v} aria-pressed={f.phase === x.v} onClick={() => set(presets(f, f.program, x.v))}
              ref={f.phase === x.v ? slide : undefined} className={`px-3 py-1 rounded-[7px] ${f.phase === x.v ? "seg-on" : "text-muted hover:text-text"}`}>{x.l}</button>
          ))}
        </div>
      </Row>
      <Row label="Баланс челленджа" hint="как в кабинете HyroTrader">
        <input className={field} inputMode="decimal" value={f.initial} onChange={(e) => set({ initial: e.target.value })} /> <span className="text-dim">USDT</span>
      </Row>
      <Row label="Цель прибыли" hint={usd(f.target)}>
        <input className={field} inputMode="decimal" value={f.target} onChange={(e) => set({ target: e.target.value })} /> <span className="text-dim">%</span>
      </Row>
      <Row label="Дневной лимит убытка" hint={usd(f.daily)}>
        <input className={field} inputMode="decimal" value={f.daily} onChange={(e) => set({ daily: e.target.value })} /> <span className="text-dim">%</span>
      </Row>
      <Row label="Считается">
        <div className="flex bg-soft rounded-[9px] p-[3px] text-[11.5px] font-bold" role="group" aria-label="Как считается дневной лимит">
          {([["trailing", "от максимума дня"], ["swing", "от начала дня"]] as const).map(([v, l]) => (
            <button key={v} aria-pressed={f.mode === v} onClick={() => set({ mode: v })}
              ref={f.mode === v ? slide : undefined} className={`px-2.5 py-1 rounded-[7px] ${f.mode === v ? "seg-on" : "text-muted hover:text-text"}`}>{l}</button>
          ))}
        </div>
      </Row>
      <Row label="Общий лимит убытка" hint={usd(f.max)}>
        <input className={field} inputMode="decimal" value={f.max} onChange={(e) => set({ max: e.target.value })} /> <span className="text-dim">%</span>
      </Row>
      <Row label="Минимум торговых дней" hint="день засчитывается, если закрыта сделка от 5% баланса с движением от 1%">
        <input className={field} inputMode="numeric" value={f.days} onChange={(e) => set({ days: e.target.value })} />
      </Row>
      <Row label="Риск на сделку" hint={f.risk
        ? `столько баланса пропа теряется на стопе${riskUsd ? `: ≈ ${riskUsd}` : ""}`
        : "доля сделки как на основном счёте"}>
        <div className="flex bg-soft rounded-[9px] p-[3px] text-[11.5px] font-bold" role="group" aria-label="Риск на сделку">
          {RISKS.map(([v, l]) => (
            <button key={v || "main"} aria-pressed={f.risk === v} onClick={() => set({ risk: v })}
              ref={f.risk === v ? slide : undefined} className={`px-2.5 py-1 rounded-[7px] whitespace-nowrap ${f.risk === v ? "seg-on" : "text-muted hover:text-text"}`}>{l}</button>
          ))}
        </div>
      </Row>
      <Row label="Защита цели" hint="у 70% цели размер ×0,5, у 90% ×0,25">
        <button role="switch" aria-checked={f.guard} onClick={() => set({ guard: !f.guard })}
          className={`w-10 h-6 rounded-full p-[3px] transition ${f.guard ? "bg-accent" : "bg-edge"}`}>
          <span className={`block w-[18px] h-[18px] rounded-full bg-white transition ${f.guard ? "translate-x-4" : ""}`} />
        </button>
      </Row>

      <div className="flex items-center gap-3 pt-3 border-t border-line">
        <button className="btn bg-accent text-white px-4 h-9 rounded-[9px] font-bold disabled:opacity-50" disabled={busy || !dirty} onClick={save}>
          {busy ? "Сохраняю…" : "Сохранить"}</button>
        {dirty && saved && <button className="text-[12px] text-dim underline" onClick={() => { setF(saved); setMsg(null); }}>отменить</button>}
        {msg && <span role="status" className={`text-[12px] ${msg.ok ? "text-up" : "text-down"}`}>{msg.text}</span>}
      </div>
      <p className="text-[11.5px] text-dim pt-2 leading-snug">
        Новый этап или другой баланс начинают прогресс заново: торговые дни и лучший день считаются с нуля.
        Ключи субсчёта вводятся скриптом hyro-keys.sh на Mac, в браузере их не храним.</p>
    </section>
  );
}

function Row({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-4 py-2 border-t border-line text-[13px]">
      <span className="flex flex-col leading-tight"><span className="text-muted">{label}</span>
        {hint && <span className="text-[11px] text-dim tabular-nums">{hint}</span>}</span>
      <span className="flex items-center gap-1.5">{children}</span>
    </div>
  );
}
