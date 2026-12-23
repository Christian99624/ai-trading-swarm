"use client";

import { useEffect, useRef, useState } from "react";
import { CoinLink } from "@/components/CoinLink";
import { Tile } from "@/components/DemoVsTest";
import { api } from "@/lib/api";
import { pnlClass, price, signed } from "@/lib/format";
import { altEnd, howClosed, plot } from "@/lib/handsOff";
import type { HandsOff as Report, HandsOffRow, HandsVerdict } from "@/lib/types";
import { plural } from "@/lib/weekly";

const VERDICT: Record<HandsVerdict, [string, string]> = {
  helped: ["pill-ok", "помогло"], hurt: ["pill-no", "помешало"], same: ["pill-off", "одинаково"],
};
const when = (iso: string) => new Date(iso).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const clock = (iso: string) => new Date(iso).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
const day = (iso: string) => new Date(iso).toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit" });
const coin = (s: string) => s.replace(/USDT$/, "");
const trades = (n: number) => `${n} ${plural(n, "сделка", "сделки", "сделок")}`;

/** «Ручные закрытия»: trades the person closed by hand next to how they would have ended on their own. */
export function HandsOff({ days }: { days: number }) {
  const [data, setData] = useState<Report | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const detail = useRef<HTMLDivElement>(null);
  const show = (id: string) => {
    setOpen(id);
    // on a narrow screen the chart is above the list: bring it into view
    if (matchMedia("(max-width: 1279px)").matches) detail.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  };
  useEffect(() => {
    let live = true;
    const load = () => api.handsOff(days)
      .then((d) => { if (live) { setData(d); setErr(null); } })
      .catch((e: Error) => { if (live) setErr(e.message); });
    void load();
    const t = setInterval(load, 60_000);
    return () => { live = false; clearInterval(t); };
  }, [days]);

  if (!data) return <section className={`panel px-4 py-4 ${err ? "text-down" : "text-dim"}`}>{err ?? "считаю по свечам…"}</section>;
  const { done, running, together } = data;
  if (!data.rows.length) return <section className="panel px-4 py-6 text-dim">За период нет сделок роя, закрытых вручную.</section>;
  const shown = data.rows.find((r) => r.id === open) ?? data.rows.find((r) => r.alt.status === "done") ?? data.rows[0];

  return (
    <div className="space-y-4 max-md:space-y-3">
      <div className="grid grid-cols-4 gap-4 max-xl:grid-cols-2 max-md:gap-2">
        <Tile label="С вашим закрытием" value={signed(done.actual)} cls={pnlClass(done.actual)} sub={`${trades(done.trades)}, ${signed(done.actual_r, 1)}R`} />
        <Tile label="Если не трогать" value={signed(done.alt)} cls={pnlClass(done.alt)} sub={`те же сделки, ${signed(done.alt_r, 1)}R`} />
        <Tile label="Разница, USDT" value={signed(done.diff)} cls={pnlClass(done.diff)}
          sub={done.diff > 0 ? "вручную вышло лучше" : done.diff < 0 ? "вручную вышло хуже" : ""} />
        <Tile label="Помогло / помешало" value={`${done.helped} / ${done.hurt}`}
          sub={[done.same && `одинаково ${done.same}`, running.trades && `ещё шли бы ${running.trades}`].filter(Boolean).join(", ")} />
      </div>

      {(data.few || together) && (
        <section className="panel px-4 py-3 text-[12.5px] leading-snug flex gap-2">
          <span className="text-warn font-bold">!</span>
          <div className="space-y-1">
            {data.few && <div><b>Выводы делать рано:</b> законченных сравнений {done.trades}, а нужно хотя бы {data.enough}.</div>}
            {together && <div>{together.trades} из {done.trades} закончились бы за один ход рынка {day(together.from)}, с {clock(together.from)} до {clock(together.to)}.
              По сути это один случай, а не {together.trades}.</div>}
          </div>
        </section>
      )}

      <div className="grid grid-cols-[1.35fr_1fr] gap-4 items-start max-xl:grid-cols-1 max-md:gap-3">
        <section className="panel min-w-0 overflow-hidden max-xl:order-2">
          <div className="flex items-center gap-2 px-4 pt-3 pb-2 flex-wrap">
            <span className="font-bold text-[13px]">Сделки</span>
            <span className="text-dim text-[11.5px] font-semibold">USDT после комиссий, нажмите на строку, чтобы увидеть график</span>
            {err && <span className="text-down text-[11px]">{err}</span>}
          </div>
          <div className="overflow-x-auto">
            <table className="grid-table">
              <thead><tr><th>Монета</th><th className="max-md:hidden">Закрыли вы</th><th className="!text-right">Вышло</th><th className="!text-right">Не трогать</th><th className="!text-right max-md:hidden">Разница</th><th>Итог</th></tr></thead>
              <tbody>
                {data.rows.map((r) => (
                  <tr key={r.id} className={`cursor-pointer ${r.id === shown.id ? "bg-tint2" : ""}`} aria-selected={r.id === shown.id} onClick={() => show(r.id)}>
                    <td>
                      <button className="font-bold text-left" aria-label={`Показать ${coin(r.symbol)}, ${when(r.cuts[0].ts)}`}>{coin(r.symbol)}</button>{" "}
                      <span className={`text-[10.5px] font-bold ${r.side === "buy" ? "text-up" : "text-down"}`}>{r.side === "buy" ? "LONG" : "SHORT"}</span>
                      <div className="text-dim text-[11px]">{r.strategy}</div>
                    </td>
                    <td className="max-md:hidden"><span className="mono">{when(r.cuts[0].ts)}</span><div className="text-dim text-[11px]">{howClosed(r)}</div></td>
                    <td className={`mono text-right font-bold ${pnlClass(r.actual.net)}`}>{signed(r.actual.net, 0)}<div className="text-dim text-[11px] font-normal">{signed(r.actual.r)}R</div></td>
                    <td className={`mono text-right font-bold ${pnlClass(r.alt.net)}`}>{signed(r.alt.net, 0)}<div className="text-dim text-[11px] font-normal">{altEnd(r)}</div></td>
                    <td className={`mono text-right font-bold max-md:hidden ${pnlClass(r.diff)}`}>{signed(r.diff, 0)}</td>
                    <td>{r.alt.status === "running" ? <span className="pill pill-wait">идёт</span>
                      : r.verdict ? <span className={`pill ${VERDICT[r.verdict][0]}`}>{VERDICT[r.verdict][1]}</span> : <span className="text-dim">—</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
        <div ref={detail} className="min-w-0 max-xl:order-1"><Detail r={shown} /></div>
      </div>

      <section className="panel px-4 py-3 text-[12px] text-muted leading-relaxed">
        <b className="text-text">Как считаем.</b> С момента, когда вы впервые закрыли часть, всю или передвинули стоп или тейк, ведём сделку дальше по свечам целым объёмом:
        со стопом и тейком роя и с правилами выхода её стратегии. Комиссия и проскальзывание учтены, фандинг нет. Сделки, которые ещё шли бы, в итоги не входят.
        {data.reopened_net !== 0 && <> Не входит и то, что рой открыл те же монеты заново в течение 4 часов: {signed(data.reopened_net)} USDT. Теперь после ручного закрытия на монете пауза 4 часа.</>}
      </section>
    </div>
  );
}

const W = 520, H = 230;

function Detail({ r }: { r: HandsOffRow }) {
  const p = plot(r, W, H);
  const long = r.side === "buy";
  const endColor = (r.alt.net ?? 0) >= 0 ? "var(--color-up)" : "var(--color-down)";
  const Level = ({ at, color, label }: { at: number; color: string; label: string }) => p && (
    <g>
      <line x1={0} x2={W} y1={p.y(at)} y2={p.y(at)} stroke={color} strokeDasharray="3 4" strokeWidth={1} />
      <text x={4} y={p.y(at) + (p.y(at) < 18 ? 13 : -5)} fontSize={11} fontWeight={600} fill={color}>{label} {price(at)}</text>
    </g>
  );
  return (
    <section className="panel min-w-0 overflow-hidden">
      <div className="flex items-center gap-2 px-4 pt-3 pb-2 flex-wrap">
        <span className="font-bold text-[13px]"><CoinLink symbol={r.symbol} venue={r.venue}>{coin(r.symbol)}</CoinLink></span>
        <span className={`text-[11px] font-bold ${long ? "text-up" : "text-down"}`}>{long ? "LONG" : "SHORT"}</span>
        <span className="chip">{r.strategy}</span>
        <span className="text-dim text-[11.5px] font-semibold ml-auto">вход {when(r.opened_at)}</span>
      </div>
      {!p ? <div className="px-4 pb-4 text-dim">Свечей за это время нет.</div> : (
        <div className="px-4">
          <svg viewBox={`0 0 ${W} ${H}`} className="w-full h-auto" role="img" aria-label={`Цена ${coin(r.symbol)} до и после ручного закрытия`}>
            <Level at={r.entry} color="var(--color-dim)" label="вход" />
            {p.stop && <Level at={r.alt.stop} color="var(--color-down)" label="стоп" />}
            {p.target && r.alt.target != null && <Level at={r.alt.target} color="var(--color-up)" label="тейк" />}
            <polyline points={p.before} fill="none" stroke="var(--color-text)" strokeWidth={2} strokeLinejoin="round" />
            <polyline points={p.after} fill="none" stroke="var(--color-accent)" strokeWidth={2} strokeLinejoin="round" strokeDasharray="5 3" />
            {r.cuts.map((c) => <circle key={c.ts} cx={p.x(Date.parse(c.ts) / 1000)} cy={p.y(c.price)} r={5} fill="var(--color-panel)" stroke="var(--color-text)" strokeWidth={2.5}>
              <title>{`${when(c.ts)}: вы закрыли ${Math.round(c.share * 100)}% по ${price(c.price)}`}</title></circle>)}
            {r.alt.at && r.alt.price != null && <circle cx={p.x(Date.parse(r.alt.at) / 1000)} cy={p.y(r.alt.price)} r={5} fill={endColor}>
              <title>{`${when(r.alt.at)}: ${altEnd(r)}, ${price(r.alt.price)}`}</title></circle>}
          </svg>
          <div className="flex gap-4 flex-wrap text-[11.5px] text-muted font-semibold pt-1 pb-3">
            <span className="flex items-center gap-1.5"><i className="w-4 h-0.5 bg-text" />пока сделка шла</span>
            <span className="flex items-center gap-1.5"><i className="w-4 border-t-2 border-dashed border-accent" />после вашего закрытия</span>
            <span className="flex items-center gap-1.5"><i className="w-2.5 h-2.5 rounded-full border-2 border-text" />закрыли вы</span>
          </div>
        </div>
      )}
      <div className="grid grid-cols-2 gap-2 px-4 pb-3">
        <Box title="С вашим закрытием" net={r.actual.net} r={r.actual.r}>
          {r.cuts.map((c) => <div key={c.ts}>{when(c.ts)} · {Math.round(c.share * 100)}% по {price(c.price)}</div>)}
          {!r.closed_at && <div>остальное ещё открыто</div>}
        </Box>
        <Box title="Если не трогать" net={r.alt.net} r={r.alt.r}>
          {r.alt.at && r.alt.status === "done" && <div>{when(r.alt.at)} · {altEnd(r)} по {price(r.alt.price)}</div>}
          {r.alt.status === "running" && <div>ещё шла бы, цена {price(r.alt.price)}</div>}
          {r.alt.status === "no_data" && <div>нет свечей или истории стратегии</div>}
          {(r.alt.reason === "rule" || r.alt.own) && <div>{r.alt.text}</div>}
        </Box>
      </div>
      {(r.reopened || r.moved_levels) && (
        <div className="px-4 pb-4 text-[12px] text-muted space-y-1">
          {r.moved_levels && <div>Вы двигали стоп или тейк. В расчёте стоят уровни роя.</div>}
          {r.reopened && <div>В {clock(r.reopened.opened_at)} рой открыл монету заново: <b className={`mono ${pnlClass(r.reopened.net)}`}>{signed(r.reopened.net)}</b> USDT.</div>}
        </div>
      )}
    </section>
  );
}

function Box({ title, net, r, children }: { title: string; net: number | null; r: number | null; children: React.ReactNode }) {
  return (
    <div className="rounded-xl bg-panel2 px-3 py-2.5 min-w-0">
      <div className="text-[11px] text-dim font-semibold">{title}</div>
      <div className={`mono text-[16px] font-extrabold ${pnlClass(net)}`}>{signed(net)}</div>
      <div className="text-[11.5px] text-dim leading-snug">{r != null && <div>{signed(r)}R</div>}{children}</div>
    </div>
  );
}
