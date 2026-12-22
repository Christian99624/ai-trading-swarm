"use client";

import { useState } from "react";
import { type DailyLossPct, type Demo, type RiskPct, site, type Trading, type TradingSettings } from "@/lib/siteApi";
import { Message, useAction } from "./Form";
import { slide } from "@/lib/motion";

export const money = (v: string | number, signed = false) => Number(v).toLocaleString("ru-RU", {
  minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: signed ? "exceptZero" : "auto",
});
const tone = (v: string) => (Number(v) > 0 ? "text-up" : Number(v) < 0 ? "text-down" : "");
const SIDE = { buy: "Лонг", sell: "Шорт" };
const pct = (v: string) => `${v.replace(".", ",")}%`;

/** The swarm on the user's demo account: on/off, own risk, «Стоп всё», open trades and the latest results. */
export function TradingCard({ t, offline, onChange }: { t: Trading; offline: boolean; onChange: (d: Demo) => void }) {
  const [ask, setAsk] = useState<"start" | "stop" | null>(null);
  const { busy, error, run } = useAction();
  const save = (b: Partial<TradingSettings>) => run(async () => {
    onChange(await site.setTrading({ on: t.on, risk_pct: t.risk_pct, daily_loss_pct: t.daily_loss_pct, ...b }));
    setAsk(null);
  });
  const stop = () => run(async () => { onChange(await site.stopAll()); setAsk(null); });
  const canStop = t.on || t.active > 0 || t.stopping;
  if (!t.available && !canStop && !t.trades.length) {
    return <section className="site-card"><h3>Торговля роя</h3><p>Рой пока не торгует на счетах пользователей. Ничего делать не нужно.</p></section>;
  }
  const [label, pill] = t.stopping ? ["Закрывает сделки", "pill-wait"] : t.on ? ["Включена", "pill-ok"] : ["Выключена", "pill-off"];
  return (
    <section className="site-card">
      <div className="flex items-center justify-between gap-4 mb-4"><h3>Торговля роя</h3><span className={`pill ${pill}`}>{label}</span></div>
      <Notice t={t} offline={offline} />
      {t.day_pnl !== null && <div className="kv"><span>Результат за день</span><b className={`font-mono ${tone(t.day_pnl)}`}>{money(t.day_pnl, true)} USDT</b></div>}
      <Choice<RiskPct> label="Риск на сделку" hint="Столько баланса теряется, если сработает стоп" value={t.risk_pct}
        options={["0.25", "0.5", "1"]} disabled={busy} onPick={(risk_pct) => save({ risk_pct })} />
      <Choice<DailyLossPct> label="Лимит потерь за день" hint="После него новых сделок нет до 00:00 UTC" value={t.daily_loss_pct}
        options={["2", "3", "5"]} disabled={busy} onPick={(daily_loss_pct) => save({ daily_loss_pct })} />
      <Message error={error} />
      <div className="pt-4 border-t border-line">
        {ask === "start" && <>
          <p className="text-[14px] mb-3">Рой будет сам открывать и закрывать сделки на вашем демо-счёте, без подтверждения каждой. Повторяются только новые сделки, плечо на монете станет 5x. Результат может отличаться от счёта роя.</p>
          <div className="flex flex-wrap gap-3">
            <button className="site-btn small" disabled={busy} onClick={() => save({ on: true })}>Включить торговлю</button>
            <button className="site-btn small ghost" onClick={() => setAsk(null)}>Отмена</button>
          </div>
        </>}
        {ask === "stop" && <>
          <p className="text-[14px] mb-3">Рой закроет все свои сделки по рынку и больше не откроет новых. Позиции, которые вы открыли сами, останутся.</p>
          <div className="flex flex-wrap gap-3">
            <button className="site-btn small stop" disabled={busy} onClick={stop}>Закрыть сделки и остановить</button>
            <button className="site-btn small ghost" onClick={() => setAsk(null)}>Отмена</button>
          </div>
        </>}
        {ask === null && (
          <div className="flex flex-wrap gap-3">
            {canStop && <button className="site-btn small stop" disabled={busy} onClick={() => setAsk("stop")}>Стоп всё</button>}
            {t.on && <button className="site-btn small ghost" disabled={busy} onClick={() => save({ on: false })}>Не открывать новые</button>}
            {!t.on && !t.stopping && t.available && <button className="site-btn small" disabled={busy} onClick={() => setAsk("start")}>Включить торговлю</button>}
          </div>
        )}
      </div>
      {!!t.positions.length && <>
        <h4 className="trades-h">Открытые сделки</h4>
        {t.positions.map((p) => (
          <div key={p.symbol} className="kv trade">
            <span><b>{p.symbol}</b> {SIDE[p.side]} {p.qty}<small>вход {p.entry}{p.stop_loss && ` · стоп ${p.stop_loss}`}{p.take_profit && ` · цель ${p.take_profit}`}</small></span>
            <b className={`font-mono ${tone(p.upnl)}`}>{money(p.upnl, true)}</b>
          </div>
        ))}
      </>}
      {!!t.trades.length && <>
        <h4 className="trades-h">Последние сделки</h4>
        {t.trades.map((x) => (
          <div key={x.id} className="kv trade">
            <span><b>{x.symbol}</b> {SIDE[x.side]}<small>{new Date(x.at).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}{x.strategy && ` · ${x.strategy}`}{x.note && ` · ${x.note}`}</small></span>
            {x.status === "closed" ? <b className={`font-mono ${x.pnl ? tone(x.pnl) : ""}`}>{x.pnl ? money(x.pnl, true) : "считаем"}</b>
              : <span className="text-dim text-[13.5px]">{x.status === "skipped" ? "Пропущена" : "Не открылась"}</span>}
          </div>
        ))}
      </>}
    </section>
  );
}

/** The one thing the user has to know now, the most serious first. */
function Notice({ t, offline }: { t: Trading; offline: boolean }) {
  const [text, bad] = offline ? ["Нет связи с сайтом, данные ниже могли устареть. Обновите страницу.", true]
    : t.stale ? ["Сервис торговли не отвечает больше двух минут. Если нужно закрыть сделки сейчас, сделайте это на Bybit.", true]
    : t.error ? [t.error + (t.active ? " Открытые сделки можно закрыть на Bybit." : ""), true]
    : t.on && t.limit_hit ? ["Дневной лимит потерь достигнут. Новые сделки начнутся после 00:00 UTC.", true]
    : t.on && t.paused ? ["Рой сейчас на паузе и новых сделок не открывает.", false]
    : t.on && t.chosen?.length === 0 ? ["Выбранные стратегии сейчас не торгуют. Выберите другие в блоке «Стратегии».", true]
    : t.on && !t.active ? ["Рой ждёт новую сделку. Уже открытые сделки роя не повторяются.", false]
    : !t.on && !t.stopping && t.active ? ["Новых сделок не будет. Открытые рой доведёт до конца.", false] : [null, false];
  return text ? <div className={`notice ${bad ? "bad" : ""}`} role={bad ? "alert" : "status"}>{text}</div> : null;
}

function Choice<T extends string>({ label, hint, value, options, disabled, onPick }: {
  label: string; hint: string; value: T; options: T[]; disabled: boolean; onPick: (v: T) => void;
}) {
  return (
    <div className="kv choice">
      <span>{label}<small>{hint}</small></span>
      <div role="group" aria-label={label} className="flex shrink-0 bg-soft rounded-[9px] p-[3px] text-[13.5px] font-bold">
        {options.map((o) => (
          <button key={o} disabled={disabled} aria-pressed={o === value} onClick={() => o !== value && onPick(o)}
            ref={o === value ? slide : undefined} className={`px-3 py-1.5 rounded-[7px] cursor-pointer ${o === value ? "seg-on" : "text-muted hover:text-text"}`}>{pct(o)}</button>
        ))}
      </div>
    </div>
  );
}
