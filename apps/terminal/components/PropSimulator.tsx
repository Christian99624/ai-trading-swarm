"use client";

import { useEffect, useState } from "react";
import { Tile } from "@/components/DemoVsTest";
import { api } from "@/lib/api";
import { num } from "@/lib/format";
import { currentVariant, daysText, plural, share, spreadText } from "@/lib/propSim";
import type { PropMonth, PropReport, PropSimulator, PropVariant } from "@/lib/types";

const pct = (v: number, d = 0) => `${(v * 100).toFixed(d)}%`;
const when = (s: string) => new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const monthName = (m: string) => new Date(`${m}-15T12:00:00Z`).toLocaleDateString("ru-RU", { month: "long", year: "numeric" });
const REASONS: [keyof PropVariant["reasons"], string, string][] = [
  ["stopped", "Уткнулся в защиту у общей просадки", "лимит не нарушен, но запаса на новые сделки не осталось"],
  ["daily", "Нарушил дневную просадку", "цена проскочила стоп"],
  ["max", "Нарушил общую просадку", "цена проскочила стоп"],
  ["inactive", "30 дней без сделок", "челлендж закрывается за неактивность"],
];
const KINDS = [
  ["passed", "прошёл", "var(--color-up)"], ["failed", "не прошёл", "var(--color-down)"],
  ["slow", "не успел за срок", "var(--color-faint)"], ["open", "ещё шёл в конце истории", "var(--color-line)"],
] as const;

/** «Челлендж»: a Two-Step challenge started on every day of the history, traded by today's strategies. */
export function PropSimulatorPanel() {
  const [data, setData] = useState<PropSimulator | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = () => api.propSimulator().then((d) => { setData(d); setErr(null); }).catch((e: Error) => setErr(e.message));
  const busy = data?.run.state === "running" || !!data?.run.requested;
  useEffect(() => {
    void load();
    const t = setInterval(load, busy ? 3_000 : 60_000);
    return () => clearInterval(t);
  }, [busy]);

  if (!data) return <div className={`panel px-4 py-4 text-[12px] ${err ? "text-down" : "text-dim"}`}>{err ?? "загрузка…"}</div>;
  const start = () => api.propSimulatorRun().then(load).catch((e: Error) => setErr(e.message));
  return (
    <div className="space-y-4 text-[12px] max-md:space-y-3">
      <RunBar data={data} busy={busy} onStart={start} />
      {err && <div className="panel px-4 py-3 text-down">{err}</div>}
      {data.report ? <Report r={data.report} /> : (
        <div className="panel px-4 py-5 text-muted leading-relaxed">
          Расчёта ещё не было. Симулятор возьмёт стратегии, которые торгуют сейчас, и начнёт челлендж с каждого дня истории Bybit с 2024 года.
        </div>
      )}
    </div>
  );
}

function RunBar({ data: { run, report }, busy, onStart }: { data: PropSimulator; busy: boolean; onStart: () => void }) {
  return (
    <div className="panel px-4 py-2.5 flex flex-wrap items-center gap-x-4 gap-y-1.5">
      <button className="btn bg-accent text-white" disabled={busy || !run.available} onClick={onStart}
        title={run.available ? "Займёт около 15 минут, торговле не мешает" : "Сервис лаборатории не запущен"}>
        {busy ? "Считаю…" : "▶ Посчитать"}</button>
      {run.state === "running" ? (
        <span className="flex items-center gap-2" role="status">
          <span className="inline-block w-40 h-2 bg-soft rounded-full overflow-hidden">
            <span className="bar block h-full bg-accent" style={{ width: `${run.progress ?? 0}%` }} /></span>
          {run.progress ?? 0}% · {run.step}
        </span>
      ) : run.requested ? <span role="status">в очереди: начнётся, когда лаборатория освободится</span>
        : run.state === "error" ? <span className="text-down">ошибка: {run.error}</span>
          : report && <span><span className="text-up">✓ готово</span> {when(report.generated_at)}</span>}
      <span className="text-dim ml-auto">{run.available ? "пересчитывается каждую ночь" : "сервис лаборатории не отвечает"}</span>
    </div>
  );
}

function Report({ r }: { r: PropReport }) {
  const v = currentVariant(r);
  if (!v || !v.starts) return <div className="panel px-4 py-4 text-dim">Истории мало: нужен хотя бы месяц свечей.</div>;
  const rules = r.rules;
  const orders = r.orders ?? 1; // counts add up all the replays, so shares are averages over them
  const starts = v.starts / orders;
  const fails = REASONS.filter(([k]) => v.reasons[k] > 0);
  return (
    <>
      <div className="grid grid-cols-4 gap-4 max-xl:grid-cols-2 max-md:gap-2">
        <Tile label="Прошёл обе фазы" value={share(v.passed, v.starts)} sub={v.spread ? `в среднем, разброс от ${spreadText(v.spread)}` : `${v.passed} из ${starts} стартов`} />
        <Tile label="Обычно за" value={daysText(v.days.median)}
          sub={v.days.p25 != null ? `половина за ${v.days.p25}–${v.days.p75} · фаза 1 за ${v.phase1_median}` : "не прошёл ни разу"} />
        <Tile label="Не прошёл" value={share(v.failed, v.starts)} sub={`из них ${share(v.failed_phase1, v.failed)} в фазе 1`} />
        <Tile label="Не успел" value={share(v.unfinished, v.starts)} sub={`за ${daysText(v.horizon)}, без нарушений`} />
      </div>

      <div className="grid grid-cols-2 gap-4 max-xl:grid-cols-1">
        <Section title="К какому дню это решается" hint="доля всех стартов">
          <table className="grid-table">
            <thead><tr><th>Прошло дней</th><th>Прошёл</th><th>Не прошёл</th><th className="w-[45%]" /></tr></thead>
            <tbody>{v.by_day.map((d) => (
              <tr key={d.days}>
                <td>{d.days}</td>
                <td className="tabular-nums font-semibold">{share(d.passed, v.starts)}</td>
                <td className="tabular-nums font-semibold">{share(d.failed, v.starts)}</td>
                <td><div className="flex gap-[2px] h-2.5 min-w-[90px] rounded-[4px] bg-soft overflow-hidden" aria-hidden>
                  <div style={{ width: `${(d.passed / v.starts) * 100}%`, background: "var(--color-up)" }} />
                  <div style={{ width: `${(d.failed / v.starts) * 100}%`, background: "var(--color-down)" }} />
                </div></td>
              </tr>))}
            </tbody>
          </table>
        </Section>
        <Section title="Если менять размер сделок" hint={`риск сделки всегда не больше ${pct(rules.risk_cap, 1)}`}>
          <table className="grid-table">
            <thead><tr><th>Размер</th><th>Прошёл</th><th>Не прошёл</th><th className="max-md:hidden">Не успел</th><th className="max-md:hidden">Обычно за</th>
              {v.spread && <th className="w-[30%]">Прошёл в каждом из {orders} расчётов</th>}</tr></thead>
            <tbody>{r.variants.map((x) => (
              <tr key={x.size} className="tabular-nums">
                <td className="font-semibold">×{x.size}{x === v && <span className="chip ml-2">сейчас</span>}</td>
                <td className="font-semibold">{share(x.passed, x.starts)}</td><td>{share(x.failed, x.starts)}</td>
                <td className="max-md:hidden">{share(x.unfinished, x.starts)}</td><td className="max-md:hidden">{daysText(x.days.median)}</td>
                {x.spread && <td><Spread each={x.spread} mean={x.passed / x.starts} /></td>}
              </tr>))}
            </tbody>
          </table>
          {v.spread && <div className="px-4 py-3 text-muted leading-relaxed">
            Сигналы часто приходят одновременно, а места на счёте хватает не всем. Какие сделки возьмёт рой, решает порядок, поэтому
            история прогнана {orders} раз со случайным порядком. Каждая точка на шкале от 0 до 100% показывает один расчёт, черта показывает среднее. Чем шире точки разошлись, тем больше
            решает везение.
          </div>}
        </Section>
      </div>

      <Section title="Исход по месяцу старта" hint="доля стартов этого месяца">
        <Months rows={r.months} />
      </Section>

      <div className="grid grid-cols-2 gap-4 max-xl:grid-cols-1">
        <Section title="Почему не прошёл">
          {fails.length ? <table className="grid-table"><tbody>{fails.map(([k, name, why]) => (
            <tr key={k}><td className="!whitespace-normal"><div className="font-semibold">{name}</div><div className="text-dim">{why}</div></td>
              <td className="text-right tabular-nums font-semibold">{share(v.reasons[k], v.failed)}</td></tr>))}
          </tbody></table> : <div className="px-4 pb-4 text-dim">провалов не было</div>}
          <div className="px-4 py-3 text-muted leading-relaxed">
            Правила: цели {rules.targets.map((t) => pct(t)).join(" и ")}, просадка {pct(rules.daily_pct)} в день
            ({rules.daily_mode === "swing" ? "от начала дня" : "от максимума дня"}) и {pct(rules.max_pct)} всего, минимум {rules.min_days} торговых
            дня в каждой фазе, один день даёт не больше {pct(rules.day_cap)} цели. Счёт {num(rules.initial, 0)} USDT.
            Риск на сделку {rules.own_risk == null ? "как на основном счёте" : `${pct(rules.own_risk, 2)} проп-счёта`}, защита
            цели {rules.target_guard ? "включена" : "выключена"}: берётся из настроек профиля.
          </div>
        </Section>
        <Section title="Что торговало" hint={`${orders > 1 ? "в среднем " : ""}${r.trades} ${plural(r.trades, "сделка", "сделки", "сделок")} с ${r.start.slice(0, 10)} по ${r.end.slice(0, 10)}`}>
          <table className="grid-table">
            <thead><tr><th>Стратегия</th><th>TF</th><th>Риск</th><th className="!text-right">Сделок</th></tr></thead>
            <tbody>{r.strategies.map((s) => (
              <tr key={s.code}><td className="font-semibold">{s.code}</td><td>{s.timeframe}</td>
                <td className="tabular-nums">{pct(s.risk, 2)}</td><td className="text-right tabular-nums">{s.trades}</td></tr>))}
            </tbody>
          </table>
          {r.excluded.length > 0 && <details className="px-4 py-3">
            <summary className="cursor-pointer font-semibold text-accent">Не вошли в расчёт: {r.excluded.length}</summary>
            <ul className="mt-1.5 space-y-1 text-muted">{r.excluded.map((x) => <li key={x.code}><b>{x.code}</b>: {x.reason}</li>)}</ul>
          </details>}
        </Section>
      </div>

      <div className="panel px-4 py-3 text-muted leading-relaxed">
        <b className="text-text">Это оценка, а не обещание.</b> Стратегии отбирали по этим же годам, поэтому в жизни результат, скорее всего, будет хуже.
        Соседние старты видят почти один и тот же рынок: {starts} {plural(starts, "старт", "старта", "стартов")} не равны {starts} независимым попыткам.
        Дни проверки между фазами не посчитаны.
        {r.source !== "bybit" && <span className="text-warn"> Расчёт сделан не на свечах Bybit, а на {r.source}.</span>}
        {!r.lots && <span className="text-warn"> Шаг объёма Bybit получить не удалось: мелкие сделки посчитаны без округления.</span>}
      </div>
    </>
  );
}

/** Share passed in every replay on a 0-100% scale, with the average marked. */
function Spread({ each, mean }: { each: number[]; mean: number }) {
  return (
    <div className="flex items-center gap-3">
      <div className="relative flex-1 min-w-[90px] max-md:min-w-[56px] h-4" aria-hidden>
        <div className="absolute inset-x-0 top-1/2 h-px bg-line" />
        {each.map((x, i) => <span key={i} className="absolute top-1/2 w-2 h-2 -mt-1 -ml-1 rounded-full bg-accent opacity-55" style={{ left: `${x * 100}%` }} />)}
        <span className="absolute inset-y-0 w-0.5 -ml-px bg-text" style={{ left: `${mean * 100}%` }} />
      </div>
      <span className="w-[62px] text-right font-semibold whitespace-nowrap">{spreadText(each, "–")}</span>
    </div>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="panel min-w-0 overflow-hidden">
      <div className="flex flex-wrap items-baseline gap-x-2 px-4 pt-3 pb-2">
        <span className="font-bold text-[13px]">{title}</span>
        {hint && <span className="text-dim text-[11.5px] font-semibold">{hint}</span>}
      </div>
      <div className="overflow-x-auto">{children}</div>
    </section>
  );
}

function Months({ rows }: { rows: PropMonth[] }) {
  const [at, setAt] = useState<number | null>(null);
  const used = KINDS.filter(([k]) => rows.some((r) => r[k] > 0));
  const h = at != null ? rows[at] : null;
  const say = (r: PropMonth) => used.filter(([k]) => r[k]).map(([k, name]) => `${name} ${share(r[k], r.passed + r.failed + r.slow + r.open)}`).join(", ");
  return (
    <div className="px-4 pb-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pb-2 text-[11.5px] font-semibold min-h-[34px]">
        {used.map(([k, name, color]) => (
          <span key={k} className="flex items-center gap-1.5"><span className="inline-block w-2.5 h-2.5 rounded-[3px]" style={{ background: color }} />{name}</span>
        ))}
        <span className="ml-auto text-muted max-md:ml-0" aria-live="polite">
          {h ? `${monthName(h.month)}: ${say(h)}` : ""}</span>
      </div>
      <div className="flex items-stretch gap-[3px] h-[150px]" onPointerLeave={() => setAt(null)}>
        {rows.map((r, i) => {
          const all = r.passed + r.failed + r.slow + r.open;
          return (
            <button key={r.month} type="button" onPointerEnter={() => setAt(i)} onFocus={() => setAt(i)} onClick={() => setAt(i)}
              aria-label={`${monthName(r.month)}: ${say(r)}`}
              className={`flex-1 min-w-0 flex flex-col-reverse gap-[2px] rounded-[4px] overflow-hidden ${at != null && at !== i ? "opacity-60" : ""}`}>
              {used.map(([k, , color]) => r[k] > 0 && <span key={k} className="block w-full" style={{ height: `${(r[k] / all) * 100}%`, background: color }} />)}
            </button>
          );
        })}
      </div>
      <div className="flex gap-[3px] mt-1 text-[10px] text-dim">
        {rows.map((r, i) => <span key={r.month} className="flex-1 min-w-0 whitespace-nowrap overflow-visible">
          {r.month.endsWith("-01") || i === 0 ? r.month.slice(0, 4) : r.month.endsWith("-07") ? <span className="max-md:hidden">июль</span> : ""}</span>)}
      </div>
    </div>
  );
}
