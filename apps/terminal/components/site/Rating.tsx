"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ThemeToggle } from "@/components/TopNav";
import { connected, rank, type SortBy } from "@/lib/rating";
import { type Demo, type RatedStrategy, type Rating, site, SiteError, type Trading, tradesWord } from "@/lib/siteApi";
import { initTheme } from "@/lib/theme";
import { Message, useAction } from "./Form";
import { Footer, Logo } from "./Shell";
import { slide } from "@/lib/motion";

const num = (v: number, signed = false) => v.toLocaleString("ru-RU", { minimumFractionDigits: 1, maximumFractionDigits: 1, signDisplay: signed ? "exceptZero" : "auto" });
const tone = (v: number) => (v > 0 ? "text-up" : v < 0 ? "text-down" : "");
const SIDES = { long: "только лонг", short: "только шорт", both: "лонг и шорт" };
const SORTS: [SortBy, string][] = [["demo", "Доходность"], ["drawdown", "Просадка"], ["history", "На истории"]];

/** Every strategy of the swarm with return and drawdown; one button connects it to the user's demo account. */
export function RatingPage() {
  const [rating, setRating] = useState<Rating | null>(null);
  const [demo, setDemo] = useState<Demo | null>(null); // stays null for the owner, who has no user account
  const [owner, setOwner] = useState(false);
  const [by, setBy] = useState<SortBy>("demo");
  const [ask, setAsk] = useState<string | null>(null);
  const load = useAction();
  const act = useAction();
  useEffect(() => {
    initTheme();
    void load.run(async () => {
      try {
        const me = await site.me();
        const [r, d] = await Promise.all([site.rating(), me.role === "owner" ? null : site.demo()]);
        setOwner(me.role === "owner");
        setDemo(d);
        setRating(r);
      } catch (e) {
        if (e instanceof SiteError && e.status === 401) window.location.replace("/login");
        else throw e;
      }
    });
  }, []);
  const t = demo?.account?.trading ?? null;
  const toggle = (code: string, on: boolean) => act.run(async () => { setDemo(await site.connectStrategy(code, on)); setAsk(null); });
  return (
    <div className="site">
      <header className="site-w site-top">
        <Logo href={owner ? "/" : "/profile"} />
        <nav>
          <Link href={owner ? "/" : "/profile"}>{owner ? "Дашборд" : "Профиль"}</Link>
          <ThemeToggle />
        </nav>
      </header>
      <main className="site-w profile">
        <h1 className="!mb-2">Рейтинг стратегий</h1>
        <Message error={load.error} />
        {rating && <>
          <p className="max-w-[700px] mb-5">Результат в процентах счёта, если рисковать {rating.risk_pct}% на сделку. При риске 0,5% и прибыль, и просадка примерно вдвое меньше.</p>
          <Banner owner={owner} demo={demo} t={t} />
          <section className="site-card rating">
            <div className="rate-top">
              <div role="group" aria-label="Порядок" className="flex bg-soft rounded-[9px] p-[3px] text-[13.5px] font-bold">
                {SORTS.map(([v, label]) => (
                  <button key={v} aria-pressed={v === by} onClick={() => setBy(v)}
                    ref={v === by ? slide : undefined} className={`px-3.5 py-2 rounded-[7px] cursor-pointer ${v === by ? "seg-on" : "text-muted hover:text-text"}`}>{label}</button>
                ))}
              </div>
            </div>
            <div className="rate rate-head" aria-hidden>
              <span /><span>Стратегия</span><span>Демо-счёт роя, {rating.days} дней</span><span>Тест на истории</span><span />
            </div>
            {rank(rating.strategies, by, rating.min_trades).map(({ s, place }) => (
              <Row key={s.code} s={s} place={place} few={s.demo.trades < rating.min_trades}>
                {t && (t.available || t.on) && <Action t={t} s={s} asking={ask === s.code} busy={act.busy}
                  onAsk={(v) => setAsk(v ? s.code : null)} onToggle={(on) => toggle(s.code, on)} />}
                {ask === s.code && t && <Confirm t={t} s={s} busy={act.busy} error={act.error} onYes={() => toggle(s.code, true)} onNo={() => setAsk(null)} />}
              </Row>
            ))}
            {!rating.strategies.length && <p className="py-4">Сейчас у роя нет включённых стратегий.</p>}
            {ask === null && act.error && <div className="pt-4"><Message error={act.error} /></div>}
            <div className="site-cap !mt-0 pt-4 border-t border-line">
              {by === "history" ? "Место получают стратегии, у которых есть тест на истории. "
                : `Место получают стратегии, у которых не меньше ${rating.min_trades} закрытых сделок за ${rating.days} дней. `}
              Просадка это самое большое падение от максимума.
              Тест на истории учитывает комиссии и проскальзывание. Прошлые результаты не гарантируют будущих.
            </div>
          </section>
        </>}
      </main>
      <Footer />
    </div>
  );
}

function Banner({ owner, demo, t }: { owner: boolean; demo: Demo | null; t: Trading | null }) {
  if (owner) return <div className="notice">Так рейтинг видят пользователи. Кнопки «Подключить» есть только у них.</div>;
  if (!t) {
    return demo?.available ? <div className="notice">Чтобы подключать стратегии, <Link href="/profile" className="site-link">добавьте демо-счёт Bybit</Link>.</div> : null;
  }
  if (t.stopping) return <div className="notice">Рой закрывает сделки на вашем счёте. Подключить стратегию можно будет через минуту.</div>;
  if (!t.available && !t.on) return <div className="notice">Рой пока не торгует на счетах пользователей.</div>;
  return null;
}

function Row({ s, place, few, children }: { s: RatedStrategy; place: number | null; few: boolean; children: React.ReactNode }) {
  const about = [s.timeframe && `свечи ${s.timeframe}`, s.sides && SIDES[s.sides]].filter(Boolean).join(", ");
  return (
    <div className="rate">
      <span className="rate-n" aria-label={place ? `Место ${place}` : "Без места"}>{place ?? "–"}</span>
      <div className="rate-name"><b>{s.name}</b>{about && <small>{about}</small>}</div>
      <Result title="Демо-счёт роя" value={s.demo.trades ? s.demo.return_pct : null} drawdown={s.demo.drawdown_pct}
        note={s.demo.trades ? `${tradesWord(s.demo.trades)}${few ? ", пока мало" : ""}` : "ещё нет сделок"} />
      <Result title="Тест на истории" value={s.history?.year_pct ?? null} unit=" в год" drawdown={s.history?.drawdown_pct ?? 0}
        note={s.history ? `${tradesWord(s.history.trades)}${s.history.since ? ` с ${s.history.since.slice(0, 4)} года` : ""}` : "нет теста"} />
      {children}
    </div>
  );
}

function Result({ title, value, unit = "", drawdown, note }: { title: string; value: number | null; unit?: string; drawdown: number; note: string }) {
  return (
    <div className="rate-res">
      <em>{title}</em>
      {value !== null && <div><b className={`font-mono ${tone(value)}`}>{num(value, true)}%</b>{unit}<span>просадка <b className="font-mono">{num(drawdown)}%</b></span></div>}
      <small>{note}</small>
    </div>
  );
}

function Action({ t, s, asking, busy, onAsk, onToggle }: {
  t: Trading; s: RatedStrategy; asking: boolean; busy: boolean; onAsk: (v: boolean) => void; onToggle: (on: boolean) => void;
}) {
  if (asking) return <span />;
  if (connected(t, s.code)) {
    return <div className="rate-act"><span className="pill pill-ok">Подключена</span><button className="site-link" disabled={busy} onClick={() => onToggle(false)}>Отключить</button></div>;
  }
  // the first strategy also starts trading on the account, so it asks once; the next ones connect at once
  return <div className="rate-act"><button className="site-btn small" disabled={busy || t.stopping} onClick={() => (t.on ? onToggle(true) : onAsk(true))}>Подключить</button></div>;
}

function Confirm({ t, s, busy, error, onYes, onNo }: { t: Trading; s: RatedStrategy; busy: boolean; error: string | null; onYes: () => void; onNo: () => void }) {
  const pct = (v: string) => `${v.replace(".", ",")}%`;
  return (
    <div className="rate-ask">
      <p>Рой начнёт сам открывать и закрывать на вашем демо-счёте сделки стратегии «{s.name}», пока только её. Риск {pct(t.risk_pct)} на сделку, лимит потерь {pct(t.daily_loss_pct)} в день, плечо 5x. Риск и лимит меняются в профиле.</p>
      <Message error={error} />
      <div className="flex flex-wrap gap-3">
        <button className="site-btn small" disabled={busy} onClick={onYes}>Подключить и начать торговлю</button>
        <button className="site-btn small ghost" disabled={busy} onClick={onNo}>Отмена</button>
      </div>
    </div>
  );
}
