"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { signed } from "@/lib/format";
import type { LiveVsLab, LiveVsLabRow } from "@/lib/types";

const pct = (v: number | null | undefined) => (v == null ? "—" : `${(v * 100).toFixed(0)}%`);
const ratio = (v: number | null | undefined) =>
  v == null ? "—" : !Number.isFinite(v) || v >= 999 ? "∞" : v.toFixed(2);
const rr = (v: number | null | undefined) => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(2)}R`);
const tone = (v: number | null | undefined) => (v == null ? "text-dim" : v > 0 ? "text-up" : v < 0 ? "text-down" : "text-dim");

type Verdict = "below" | "worse" | "ok" | "few" | "none" | "nolab";

/** One word for the row: is the strategy trading the way it was tested? */
function verdictOf(r: LiveVsLabRow, minTrades: number): Verdict {
  if (!r.live.trades) return "none";
  if (!r.lab) return "nolab";
  if (r.check.below_test) return "below";
  if (r.live.trades < minTrades) return "few";
  return (r.gap.avg_r ?? 0) < 0 ? "worse" : "ok";
}

const VERDICT: Record<Verdict, [string, string, string]> = {
  below: ["pill-no", "хуже теста", "демо заметно хуже теста: столько потерь тест не допускает (правило автопаузы)"],
  worse: ["pill-wait", "ниже теста", "средний R на демо ниже теста, но в пределах случайного разброса"],
  ok: ["pill-ok", "как в тесте", "демо не хуже теста по среднему R"],
  few: ["pill-off", "мало сделок", "сделок пока слишком мало, чтобы сравнивать"],
  none: ["pill-off", "ждёт сделок", "в торговле, закрытых сделок за период нет"],
  nolab: ["pill-off", "нет теста", "у этой стратегии нет результата лаборатории"],
};

/** «Демо против теста»: per strategy the demo PF, win rate and average R beside the lab's out-of-sample numbers. */
export function DemoVsTest({ days }: { days: number }) {
  const [data, setData] = useState<LiveVsLab | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    const load = () => api.liveVsLab(days)
      .then((d) => { if (live) { setData(d); setErr(null); } })
      .catch((e: Error) => { if (live) setErr(e.message); });
    void load();
    const t = setInterval(load, 60_000);
    return () => { live = false; clearInterval(t); };
  }, [days]);

  if (err) return <section className="panel px-4 py-4 text-down">{err}</section>;
  if (!data) return <section className="panel px-4 py-4 text-dim">загрузка…</section>;
  const rows = data.strategies;
  const verdicts = rows.map((r) => verdictOf(r, data.min_trades));
  const count = (v: Verdict) => verdicts.filter((x) => x === v).length;
  const traded = rows.filter((r) => r.live.trades > 0);
  const rs = rows.flatMap((r) => [r.live.avg_r, r.lab?.avg_r]).filter((v): v is number => v != null);
  const span = Math.max(1, ...rs.map(Math.abs));

  return (
    <div className="space-y-4 max-md:space-y-3">
      <div className="grid grid-cols-4 gap-4 max-xl:grid-cols-2 max-md:gap-2">
        <Tile label="Стратегий в торговле" value={String(rows.length)} sub={`${traded.length} с закрытыми сделками`} />
        <Tile label="Как в тесте" value={String(count("ok"))} cls={count("ok") ? "text-up" : ""} sub="средний R не ниже теста" />
        <Tile label="Ниже теста" value={String(count("worse") + count("below"))} cls={count("worse") + count("below") ? "text-warn" : ""}
          sub={count("below") ? `${count("below")} заметно хуже, кандидаты на автопаузу` : "в пределах разброса"} />
        <Tile label="Мало данных" value={String(count("few") + count("none"))}
          sub={`сравнение надёжно от ${data.min_trades} сделок`} />
      </div>

      <section className="panel min-w-0 overflow-hidden">
        <div className="flex items-center gap-2 px-4 pt-3 pb-2 flex-wrap">
          <span className="font-bold text-[13px]">Демо против теста</span>
          <span className="text-dim text-[11.5px] font-semibold">
            демо: сделки на счёте {data.days ? `за ${data.days} дн.` : "за всё время"} · тест: out-of-sample 2024+ с комиссиями
          </span>
        </div>
        {!rows.length ? <div className="px-4 pb-4 text-dim">стратегий в торговле нет</div> : (
          <div className="overflow-x-auto">
            <table className="grid-table">
              <thead>
                <tr>
                  <th>Стратегия</th><th>Итог</th>
                  <th className="!text-right">Сделок<br /><span className="font-normal">демо · тест</span></th>
                  <th className="!text-right">PF<br /><span className="font-normal">демо · тест</span></th>
                  <th className="!text-right">Винрейт<br /><span className="font-normal">демо · тест</span></th>
                  <th className="!text-right">Ср. R<br /><span className="font-normal">демо · тест</span></th>
                  <th title="● демо  ○ тест, шкала общая для всех строк">Ср. R на шкале</th>
                  <th className="!text-right">PnL демо</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r, i) => {
                  const [cls, word, why] = VERDICT[verdicts[i]];
                  return (
                    <tr key={r.strategy}>
                      <td>
                        <b className="font-bold">{r.name}</b>{" "}
                        <span className="text-dim">{r.kind === "lab" ? `лаборатория${r.lab?.timeframe ? ` · ${r.lab.timeframe}` : ""}` : "агенты"}</span>
                        {r.enabled === false && <div className="text-[11px] text-warn truncate max-w-[260px]" title={r.note ?? ""}>{r.note ?? "выключена"}</div>}
                      </td>
                      <td><span className={`pill ${cls}`} title={`${why}${r.check.t != null ? ` · t = ${r.check.t.toFixed(1)}` : ""}`}>{word}</span></td>
                      <td className="text-right tabular-nums">{r.live.trades} <span className="text-dim">· {r.lab?.trades ?? "—"}</span></td>
                      <Pair a={ratio(r.live.profit_factor)} b={ratio(r.lab?.profit_factor)} gap={r.gap.profit_factor} />
                      <Pair a={pct(r.live.win_rate)} b={pct(r.lab?.win_rate)} gap={r.gap.win_rate} />
                      <Pair a={rr(r.live.avg_r)} b={rr(r.lab?.avg_r)} gap={r.gap.avg_r} />
                      <td><RScale live={r.live.trades ? r.live.avg_r : null} lab={r.lab?.avg_r ?? null} span={span} /></td>
                      <td className={`text-right tabular-nums ${tone(r.live.net_pnl)}`}>{r.live.trades ? signed(r.live.net_pnl) : "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <div className="px-4 py-3 text-[11.5px] text-dim leading-relaxed border-t border-line">
          R считается одинаково в демо и в тесте: результат сделки в долях риска до стопа. Сетапы агентов сравниваются
          с их копией в лаборатории (ag_*), стратегии лаборатории с тем таймфреймом, на котором торгуют.
          «Хуже теста» включается по правилу автопаузы: от {data.min_trades} сделок, средний R ниже нуля и ниже теста
          больше чем на {data.t_limit} стандартные ошибки. Автопауза считает сделки с момента включения стратегии,
          поэтому здесь итог может отличаться.
        </div>
      </section>
    </div>
  );
}

function Pair({ a, b, gap }: { a: string; b: string; gap: number | null }) {
  return (
    <td className="text-right tabular-nums">
      <span className={gap == null ? "" : gap >= 0 ? "text-up font-semibold" : "text-down font-semibold"}>{a}</span>
      <span className="text-dim"> · {b}</span>
    </td>
  );
}

/** Demo (filled) and test (hollow) average R on one scale shared by every row, zero in the middle. */
function RScale({ live, lab, span }: { live: number | null; lab: number | null; span: number }) {
  const W = 160, H = 20, X = (v: number) => 8 + ((v + span) / (2 * span)) * (W - 16);
  return (
    <svg width={W} height={H} role="img" aria-label={`демо ${rr(live)}, тест ${rr(lab)}`}>
      <line x1={8} x2={W - 8} y1={H / 2} y2={H / 2} stroke="var(--color-line)" strokeWidth={2} />
      <line x1={X(0)} x2={X(0)} y1={3} y2={H - 3} stroke="var(--color-dim)" strokeWidth={1} />
      {live != null && lab != null && (
        <line x1={X(lab)} x2={X(live)} y1={H / 2} y2={H / 2} strokeWidth={2}
          stroke={live >= lab ? "var(--color-up)" : "var(--color-down)"} />
      )}
      {lab != null && <circle cx={X(lab)} cy={H / 2} r={4.5} fill="var(--color-panel)" stroke="var(--color-text)" strokeWidth={2}><title>тест {rr(lab)}</title></circle>}
      {live != null && <circle cx={X(live)} cy={H / 2} r={4.5} fill="var(--color-accent)" stroke="var(--color-panel)" strokeWidth={2}><title>демо {rr(live)}</title></circle>}
    </svg>
  );
}

export function Tile({ label, value, sub, cls = "" }: { label: string; value: string; sub?: string; cls?: string }) {
  return (
    <div className="panel px-4 py-3">
      <div className="text-[12px] text-dim font-semibold">{label}</div>
      <div className={`text-[22px] font-extrabold tracking-[-0.02em] mt-1 ${cls}`}>{value}</div>
      {sub && <div className="text-dim text-[11.5px] font-semibold mt-0.5">{sub}</div>}
    </div>
  );
}
