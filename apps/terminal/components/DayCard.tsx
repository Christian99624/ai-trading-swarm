"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { hlFigures, hyroFigures, useAccount } from "@/lib/account";
import { dayTiles } from "@/lib/dayTiles";
import { num, pnlClass, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { DayRow } from "@/lib/types";

const DAYS = 28;
const dateText = (iso: string) => new Date(`${iso}T12:00:00Z`).toLocaleDateString("ru-RU", { day: "numeric", month: "long" });

/** What the day has earned or lost so far, and a tile for each of the last four weeks. Days are UTC, like the
 *  daily loss limit and the header. */
export function DayCard() {
  const pf = useStore((s) => s.portfolio);
  const hyro = useAccount((s) => s.hyro), hl = useAccount((s) => s.hl);
  const [days, setDays] = useState<DayRow[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const load = () => api.analyticsDaily(DAYS, "UTC").then((d) => { setDays(d.days); setFailed(false); }, () => setFailed(true));
    void load();
    const t = setInterval(load, 300_000);
    return () => clearInterval(t);
  }, []);
  const start = Number(pf?.day_start_equity ?? 0);
  const today = pf && start ? Number(pf.equity) - start : null;
  const prop = hyro?.enabled ? hyroFigures(hyro) : null;
  const real = hl?.enabled && hl.address && hl.ok ? hlFigures(hl) : null;
  const tiles = dayTiles(days ?? [], today, new Date(), DAYS);
  const resets = new Date(new Date().setUTCHours(0, 0, 0, 0)).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  return (
    <section className="panel p-5 flex gap-8 max-lg:flex-col max-lg:gap-5">
      <div className="shrink-0 w-[230px] max-lg:w-auto">
        <h2 className="font-extrabold text-[15px]">Результат за сегодня</h2>
        <div className={`mt-3 text-[32px] leading-none font-bold tabular-nums tracking-[-0.04em] ${pnlClass(today)}`}>{today === null ? "—" : signed(today)}</div>
        <div className="mt-2 text-dim">USDT{today !== null && <> · <span className="tabular-nums">{signed((today / start) * 100)}%</span></>} · Bybit Demo</div>
        {prop && <div className="mt-3 pt-3 border-t border-line flex justify-between gap-3"><span className="text-muted">HyroTrader</span><b className={`tabular-nums ${pnlClass(prop.dayPnl)}`}>{signed(prop.dayPnl)}</b></div>}
        {real && <div className="mt-3 pt-3 border-t border-line flex justify-between gap-3"><span className="text-muted">Hyperliquid</span><b className={`tabular-nums ${pnlClass(real.dayPnl)}`}>{signed(real.dayPnl)}</b></div>}
      </div>
      <div className="min-w-0 flex-1">
        <div className="grid grid-cols-14 max-md:grid-cols-7 gap-1.5">
          {tiles.map((t) => (
            <div key={t.date} title={`${dateText(t.date)}: ${t.change === null ? "нет данных" : `${signed(t.change)} USDT`}`}
              className={`h-[50px] rounded-[9px] grid content-center justify-items-center gap-0.5 ${t.today ? "outline-2 outline-accent outline-offset-1" : ""}`}
              style={{ background: t.change ? `color-mix(in srgb, var(--color-${t.change > 0 ? "up" : "down"}) ${t.strength}%, var(--color-panel))` : "var(--color-soft)" }}>
              <span className="text-[10.5px] text-muted font-semibold">{Number(t.date.slice(8))}</span>
              <span className="text-[11px] font-bold tabular-nums tracking-[-0.04em]">{t.change === null ? "·" : `${t.change > 0 ? "+" : ""}${num(t.change, 0)}`}</span>
            </div>
          ))}
        </div>
        <div className="mt-3 text-[11.5px] text-dim">{failed && !days ? "Прошлые дни не загрузились. Попробуем ещё раз через пять минут." : `Изменение баланса Bybit Demo по дням, USDT, вместе с открытыми сделками. Новый день начинается в ${resets}.`}</div>
      </div>
    </section>
  );
}
