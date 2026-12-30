"use client";

import { useEffect, useState } from "react";
import { Tile } from "@/components/DemoVsTest";
import { api } from "@/lib/api";
import { plural } from "@/lib/propSim";
import { usd } from "@/lib/search";
import type { MarketHistory } from "@/lib/types";

const pct = (v: number, d = 0) => `${(v * 100).toFixed(d)}%`;
const signed = (v: number, d: number) => `${v > 0 ? "+" : ""}${pct(v, d)}`;
const when = (s: string) => new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const month = (s: string) => new Date(s).toLocaleDateString("ru-RU", { month: "2-digit", year: "numeric" });
type Report = NonNullable<MarketHistory["report"]>;

/** «Данные»: funding and liquidations the lab collects from Bybit for strategies to come. */
export function MarketHistoryPanel() {
  const [data, setData] = useState<MarketHistory | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    const load = () => api.marketHistory().then((d) => { setData(d); setErr(null); }).catch((e: Error) => setErr(e.message));
    void load();
    const t = setInterval(load, 60_000);
    return () => clearInterval(t);
  }, []);
  if (!data) return <div className={`panel px-4 py-4 text-[12px] ${err ? "text-down" : "text-dim"}`}>{err ?? "загрузка…"}</div>;
  const r = data.report;
  return (
    <div className="space-y-4 text-[12px] max-md:space-y-3">
      {data.run.state === "error" && <div className="panel px-4 py-3 text-down">Последнее обновление не удалось: {data.run.error}</div>}
      {r ? <Body r={r} /> : <div className="panel px-4 py-5 text-muted">Сбор ещё не начался. Он идёт сам, раз в 6 часов.</div>}
    </div>
  );
}

function Body({ r }: { r: Report }) {
  const withF = r.coins.filter((c) => c.funding), withL = r.coins.filter((c) => c.liquidations);
  const sum = (k: "long_24h" | "short_24h") => withL.reduce((s, c) => s + c.liquidations![k], 0);
  const days = Math.floor(r.liq_days), left = Math.max(0, Math.ceil(r.liq_goal_days - r.liq_days));
  const oldest = withF.map((c) => c.funding!.from).sort()[0];
  const failed = Object.keys(r.errors).length;
  return (
    <>
      <div className="grid grid-cols-4 gap-4 max-xl:grid-cols-2 max-md:gap-2">
        <Tile label="История фандинга" value={oldest ? `с ${month(oldest)}` : "—"} sub={`${withF.length} из ${r.coins.length} монет`} />
        <div className="panel px-4 py-3">
          <div className="text-[12px] text-dim font-semibold">Ликвидации собраны</div>
          <div className="text-[22px] font-extrabold tracking-[-0.02em] mt-1">{days} {plural(days, "день", "дня", "дней")}</div>
          <div className="h-1.5 rounded-full bg-soft overflow-hidden mt-1.5" aria-hidden>
            <div className="h-full bg-accent" style={{ width: pct(Math.min(1, r.liq_days / r.liq_goal_days)) }} /></div>
          <div className="text-dim text-[11.5px] font-semibold mt-1">{left ? `до первой проверки ещё ${left}` : "хватает для первой проверки"}</div>
        </div>
        <Tile label="Ликвидации лонгов, 24 ч" value={`$${usd(sum("long_24h"))}`} sub="цена падала" />
        <Tile label="Ликвидации шортов, 24 ч" value={`$${usd(sum("short_24h"))}`} sub="цена росла" />
      </div>
      <Hours rows={r.hours} />
      <section className="panel min-w-0 overflow-hidden">
        <div className="flex flex-wrap items-baseline gap-x-2 px-4 pt-3 pb-2">
          <span className="font-bold text-[13px]">По монетам</span>
          <span className="text-dim text-[11.5px] font-semibold">обновлено {when(r.generated_at)}, раз в 6 часов</span>
          {failed > 0 && <span className="text-warn text-[11.5px] font-semibold">фандинг не обновился у {failed} {plural(failed, "монеты", "монет", "монет")}</span>}
        </div>
        <div className="overflow-x-auto">
          <table className="grid-table">
            <thead><tr><th>Монета</th><th>Фандинг сейчас</th><th>В пересчёте на год</th><th>История с</th><th>Лонги, 7 дн.</th><th>Шорты, 7 дн.</th>
              <th>Крупнейшая</th><th>Пропуски</th></tr></thead>
            <tbody>{r.coins.map(({ symbol, funding: f, liquidations: q }) => (
              <tr key={symbol} className="tabular-nums">
                <td className="font-semibold">{symbol.replace("USDT", "")}</td>
                <td>{f ? `${signed(f.last, 4)} / ${f.interval_h} ч` : "—"}</td>
                <td>{f?.year != null ? signed(f.year, 1) : "—"}</td>
                <td>{f ? month(f.from) : "—"}</td>
                <td>{q ? `$${usd(q.long_7d)}` : "—"}</td><td>{q ? `$${usd(q.short_7d)}` : "—"}</td>
                <td>{q ? `$${usd(q.max_7d)}` : "—"}</td><td>{q ? pct(q.missing, 1) : "—"}</td>
              </tr>))}
            </tbody>
          </table>
        </div>
      </section>
      <div className="panel px-4 py-3 text-muted leading-relaxed">
        <b className="text-text">Зачем это.</b> Плюсовой фандинг значит, что за удержание лонга платят, и толпа стоит в лонгах. Каскад ликвидаций
        часто даёт резкий ход и отскок. Фандинг Bybit отдаёт за все годы, а архива ликвидаций у биржи нет, поэтому их можно только копить.
        Пока это только данные: на сделки они не влияют.
      </div>
    </>
  );
}

/** Liquidations of all coins by hour, a week: longs up, shorts down, on one scale. */
function Hours({ rows }: { rows: Report["hours"] }) {
  const [at, setAt] = useState<number | null>(null);
  const top = Math.max(1, ...rows.map((r) => Math.max(r[1], r[2])));
  const h = at == null ? null : rows[at];
  const newDay = (i: number) => i > 0 && new Date(rows[i][0]).getDate() !== new Date(rows[i - 1][0]).getDate();
  return (
    <section className="panel px-4 py-3">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 min-h-[24px]">
        <span className="font-bold text-[13px]">Ликвидации по часам, 7 дней</span>
        <span className="flex items-center gap-1.5 text-[11.5px] font-semibold"><i className="w-2.5 h-2.5 rounded-[3px] bg-down" />лонги</span>
        <span className="flex items-center gap-1.5 text-[11.5px] font-semibold"><i className="w-2.5 h-2.5 rounded-[3px] bg-accent" />шорты</span>
        <span className="ml-auto text-muted text-[11.5px] font-semibold tabular-nums" aria-live="polite">
          {h ? (h[3] ? `${when(h[0])}: лонги $${usd(h[1])}, шорты $${usd(h[2])}` : `${when(h[0])}: сбор не работал`) : `верх шкалы $${usd(top)} за час`}</span>
      </div>
      <div className="flex h-[180px] mt-2" onPointerLeave={() => setAt(null)}>
        {rows.map((r, i) => (
          <div key={r[0]} onPointerEnter={() => setAt(i)}
            className={`flex-1 min-w-0 flex flex-col ${newDay(i) ? "border-l border-line" : ""} ${at === i ? "bg-soft" : ""} ${r[3] ? "" : "bg-row"}`}>
            <div className="flex-1 flex items-end border-b border-line px-[0.5px]"><div className="w-full rounded-t-[2px] bg-down" style={{ height: `${(r[1] / top) * 100}%` }} /></div>
            <div className="flex-1 px-[0.5px]"><div className="w-full rounded-b-[2px] bg-accent" style={{ height: `${(r[2] / top) * 100}%` }} /></div>
          </div>
        ))}
      </div>
      <div className="flex text-[10.5px] text-dim mt-1">
        {rows.map((r, i) => <span key={r[0]} className="flex-1 min-w-0 whitespace-nowrap overflow-visible">
          {newDay(i) && i < rows.length - 12 ? new Date(r[0]).toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" }) : ""}</span>)}
      </div>
    </section>
  );
}
