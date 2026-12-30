"use client";

import Link from "next/link";
import { useState } from "react";
import { type Demo, site, type SwarmStrategy, type Trading, tradesWord } from "@/lib/siteApi";
import { Message, useAction } from "./Form";
import { slide } from "@/lib/motion";

/** Which strategies of the swarm open trades on this account: all of them, or the ones the user ticked. */
export function StrategiesCard({ t, onChange }: { t: Trading; onChange: (d: Demo) => void }) {
  const [draft, setDraft] = useState<string[] | null>(t.chosen);
  const { busy, error, run } = useAction();
  if (!t.strategies.length) return null;
  const all = t.strategies.map((s) => s.code);
  const key = (c: string[] | null) => (c ? [...c].sort().join() : "all");
  const changed = key(draft) !== key(t.chosen);
  const toggle = (code: string) => setDraft((d) => (d ?? all).includes(code) ? (d ?? all).filter((c) => c !== code) : [...(d ?? all), code]);
  const save = () => run(async () => onChange(await site.setStrategies(draft)));
  return (
    <section className="site-card">
      <h3>Стратегии</h3>
      <p>Рой открывает на вашем счёте сделки только этих стратегий. <Link href="/strategies" className="site-link">Сравнить в рейтинге</Link></p>
      <div role="group" aria-label="Какие стратегии" className="flex bg-soft rounded-[9px] p-[3px] text-[13.5px] font-bold my-4">
        {([["Все стратегии роя", null], ["Выбрать самому", draft ?? all]] as const).map(([label, v]) => {
          const on = (v === null) === (draft === null);
          return <button key={label} aria-pressed={on} disabled={busy} onClick={() => setDraft(v)}
            ref={on ? slide : undefined} className={`flex-1 py-2 rounded-[7px] cursor-pointer ${on ? "seg-on" : "text-muted hover:text-text"}`}>{label}</button>;
        })}
      </div>
      {!changed && t.chosen?.length === 0 && <div className="notice bad" role="alert">Выбранные стратегии сейчас не торгуют. Выберите другие.</div>}
      {t.strategies.map((s) => <Row key={s.code} s={s} fixed={draft === null} on={draft === null || draft.includes(s.code)} busy={busy} onToggle={() => toggle(s.code)} />)}
      <div className="site-cap !mt-0 pt-3 border-t border-line">
        Результаты за 30 дней на счёте роя. R это риск одной сделки: при риске 1% результат +3 R близок к +3% счёта. Прошлые результаты не гарантируют будущих.
      </div>
      {(changed || error) && <div className="mt-4">
        <Message error={error} />
        {draft?.length === 0 && <p className="text-[14px] mb-3">Отметьте хотя бы одну стратегию. Чтобы рой не торговал совсем, выключите торговлю.</p>}
        {draft === null && <p className="text-[14px] mb-3">Новые стратегии роя тоже будут торговать на вашем счёте.</p>}
        <div className="flex flex-wrap gap-3">
          <button className="site-btn small" disabled={busy || draft?.length === 0} onClick={save}>Сохранить выбор</button>
          <button className="site-btn small ghost" disabled={busy} onClick={() => setDraft(t.chosen)}>Отмена</button>
        </div>
      </div>}
    </section>
  );
}

function Row({ s, fixed, on, busy, onToggle }: { s: SwarmStrategy; fixed: boolean; on: boolean; busy: boolean; onToggle: () => void }) {
  return (
    <label className="kv strategy">
      <span>
        {!fixed && <input type="checkbox" checked={on} disabled={busy} onChange={onToggle} />}
        <span className={on ? "text-text" : "text-dim"}>{s.name}</span>
      </span>
      <span className="font-mono text-[13.5px]">
        {s.trades ? <><span className="text-dim">{tradesWord(s.trades)}</span> <b className={s.r > 0 ? "text-up" : s.r < 0 ? "text-down" : ""}>{s.r.toLocaleString("ru-RU", { minimumFractionDigits: 1, signDisplay: "exceptZero" })} R</b></>
          : <span className="text-dim">ещё нет сделок</span>}
      </span>
    </label>
  );
}
