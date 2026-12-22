"use client";

import { useEffect, useState } from "react";
import { CoinLink } from "@/components/CoinLink";
import { Tile } from "@/components/DemoVsTest";
import { api } from "@/lib/api";
import { num, pnlClass, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { WeekRow, WeekTrade, WeeklyReport as Report } from "@/lib/types";
import { hourLabel, plural, shiftWeek, weekTitle } from "@/lib/weekly";

const name = (k: string) => (k === "manual" ? "Ручные сделки" : k);
const trades = (n: number) => `${n} ${plural(n, "сделка", "сделки", "сделок")}`;
const WEEKDAYS = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

/** «Недельный отчёт»: which strategies, coins and entry hours made and lost money in one calendar week. */
export function WeeklyReport() {
  const focus = useStore((s) => s.weekFocus);
  const [week, setWeek] = useState<string | null>(null); // null: the last finished week
  const [data, setData] = useState<Report | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!focus) return;
    setWeek(focus === "last" ? null : focus);
    useStore.getState().setWeekFocus(null);
  }, [focus]);
  useEffect(() => {
    let live = true;
    const load = () => api.analyticsWeekly(week)
      .then((d) => { if (live) { setData(d); setErr(null); } })
      .catch((e: Error) => { if (live) setErr(e.message); });
    void load();
    const t = setInterval(load, 60_000);
    return () => { live = false; clearInterval(t); };
  }, [week]);

  if (!data) return <section className={`panel px-4 py-4 ${err ? "text-down" : "text-dim"}`}>{err ?? "загрузка…"}</section>;
  const d = data;
  return (
    <div className="space-y-4 max-md:space-y-3">
      <div className="flex items-center gap-2 flex-wrap">
        <Arrow label="Предыдущая неделя" disabled={!d.first_week || d.week <= d.first_week} onClick={() => setWeek(shiftWeek(d.week, -1))}>‹</Arrow>
        <div className="text-[18px] font-extrabold tracking-[-0.02em] px-1">{weekTitle(d.week, d.last_day)}</div>
        <Arrow label="Следующая неделя" disabled={d.in_progress} onClick={() => setWeek(shiftWeek(d.week, 1))}>›</Arrow>
        {d.in_progress && <span className="pill pill-wait">неделя ещё идёт</span>}
        {err && <span className="text-down text-[11px]">{err}</span>}
      </div>

      <div className="grid grid-cols-5 gap-4 max-xl:grid-cols-3 max-md:grid-cols-2 max-md:gap-2">
        <Tile label="Итог, USDT" value={signed(d.net)} cls={pnlClass(d.net)}
          sub={d.prev ? `неделей раньше ${signed(d.prev.net)}` : "после комиссий"} />
        <Tile label="Сделок / в плюс" value={`${d.trades} / ${d.wins}`} sub={d.win_rate != null ? `винрейт ${(d.win_rate * 100).toFixed(0)}%` : ""} />
        <Tile label="Средний R" value={d.avg_r != null ? signed(d.avg_r) : "—"} cls={pnlClass(d.avg_r)}
          sub={d.profit_factor != null ? `profit factor ${d.profit_factor.toFixed(2)}` : ""} />
        <Tile label="Капитал" value={signed(d.equity_change)} cls={pnlClass(d.equity_change)}
          sub={d.equity_end != null && d.equity_change_pct != null ? `${signed(d.equity_change_pct * 100)}%, стало ${num(d.equity_end, 0)}` : ""} />
        <Tile label="Комиссии" value={num(d.fees)} sub="уже вычтены из итога" />
      </div>

      {!d.trades ? <section className="panel px-4 py-6 text-dim">За эту неделю закрытых сделок нет.</section> : <>
        <div className="grid grid-cols-3 gap-4 max-xl:grid-cols-1 max-md:gap-3">
          <Section title="Стратегии"><Ends {...d.top.strategy} show={(k) => name(String(k))} /><Bars rows={d.strategies} show={(k) => name(String(k))} /></Section>
          <Section title="Монеты"><Ends {...d.top.coin} show={String} /><Bars rows={d.coins} show={String} /></Section>
          <Section title="Часы входа" hint={d.tz}><Ends {...d.top.hour} words={["Лучший", "Худший"]} show={(k) => hourLabel(Number(k))} /><HourBars rows={d.hours} /></Section>
        </div>
        <div className="grid grid-cols-3 gap-4 max-xl:grid-cols-1 max-md:gap-3">
          <Section title="По дням" hint="по дню закрытия"><Days days={d.days} /></Section>
          <Section title="Лучшая и худшая сделка">
            <div className="px-4 pb-4 space-y-3">
              {d.best_trade && <TradeLine t={d.best_trade} />}
              {d.worst_trade && <TradeLine t={d.worst_trade} />}
            </div>
          </Section>
          <Section title="На что обратить внимание">
            <ul className="px-4 pb-4 space-y-2 text-[12.5px] leading-snug">
              {d.notes.map((n) => <li key={n} className="flex gap-2"><span className="text-down font-bold">!</span>{n}</li>)}
              {!d.notes.length && <li className="text-dim">Затяжных убытков и лишних комиссий на этой неделе не видно.</li>}
            </ul>
          </Section>
        </div>
      </>}
    </div>
  );
}

function Arrow({ label, disabled, onClick, children }: { label: string; disabled: boolean; onClick: () => void; children: React.ReactNode }) {
  return <button aria-label={label} title={label} disabled={disabled} onClick={onClick}
    className="btn border border-line bg-panel text-[16px] leading-none w-9 h-9 disabled:opacity-35">{children}</button>;
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="panel min-w-0 overflow-hidden">
      <div className="flex items-center gap-2 px-4 pt-3 pb-2">
        <span className="font-bold text-[13px]">{title}</span>
        {hint && <span className="text-dim text-[11.5px] font-semibold">{hint}</span>}
      </div>
      {children}
    </section>
  );
}

function Ends({ best, worst, show, words = ["Лучшая", "Худшая"] }: { words?: [string, string]; best: WeekRow | null; worst: WeekRow | null; show: (k: WeekRow["key"]) => string }) {
  const Cell = ({ label, r }: { label: string; r: WeekRow | null }) => (
    <div className="rounded-xl bg-panel2 px-3 py-2.5 min-w-0">
      <div className="text-[11px] text-dim font-semibold">{label}</div>
      <div className="text-[14px] font-extrabold truncate" title={r ? show(r.key) : undefined}>{r ? show(r.key) : "нет"}</div>
      {r && <div className={`mono text-[12.5px] font-bold ${pnlClass(r.net)}`}>{signed(r.net)}</div>}
      {r && <div className="text-[11px] text-dim">{trades(r.trades)}, в плюс {r.wins}</div>}
    </div>
  );
  return <div className="grid grid-cols-2 gap-2 px-4 pb-3"><Cell label={words[0]} r={best} /><Cell label={words[1]} r={worst} /></div>;
}

function Bars({ rows, show }: { rows: WeekRow[]; show: (k: WeekRow["key"]) => string }) {
  const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.net)));
  return (
    <div className="px-4 pb-4 space-y-1.5 max-h-[300px] overflow-y-auto">
      {rows.map((r) => (
        <div key={r.key} className="grid grid-cols-[140px_1fr_74px] items-center gap-2"
          title={[trades(r.trades), `в плюс ${r.wins}`, r.avg_r != null && `средний ${signed(r.avg_r)}R`,
            r.prev_net != null && `неделей раньше ${signed(r.prev_net)}`].filter(Boolean).join(" · ")}>
          <span className="flex gap-1.5 min-w-0 font-semibold"><span className="truncate">{show(r.key)}</span><span className="text-dim font-normal">{r.trades}</span></span>
          <div className="relative h-3.5">
            <div className="absolute left-1/2 top-0 bottom-0 w-px bg-line" />
            <div className={`absolute top-0 bottom-0 rounded ${r.net >= 0 ? "bg-up left-1/2" : "bg-down right-1/2"}`} style={{ width: `${(Math.abs(r.net) / max) * 50}%` }} />
          </div>
          <span className={`mono text-right font-semibold ${pnlClass(r.net)}`}>{signed(r.net)}</span>
        </div>
      ))}
    </div>
  );
}

/** Columns either side of zero: green up, red down. */
function Columns({ items, height }: { items: { key: string; net: number; title: string }[]; height: number }) {
  const max = Math.max(1e-9, ...items.map((i) => Math.abs(i.net)));
  return (
    <div className="grid gap-[3px]" style={{ gridTemplateColumns: `repeat(${items.length}, 1fr)` }}>
      {items.map((i) => (
        <div key={i.key} className="relative hover:bg-panel2 rounded-sm" style={{ height }} title={i.title}>
          <div className="absolute left-0 right-0 top-1/2 border-t border-line" />
          {i.net !== 0 && <div className={`absolute left-[15%] right-[15%] rounded-sm ${i.net > 0 ? "bg-up" : "bg-down"}`}
            style={{ [i.net > 0 ? "bottom" : "top"]: "50%", height: `${(Math.abs(i.net) / max) * 48}%` }} />}
        </div>
      ))}
    </div>
  );
}

function HourBars({ rows }: { rows: WeekRow[] }) {
  const by = new Map(rows.map((r) => [Number(r.key), r]));
  return (
    <div className="px-4 pb-4">
      <Columns height={150} items={Array.from({ length: 24 }, (_, h) => {
        const r = by.get(h);
        return { key: String(h), net: r?.net ?? 0, title: r ? `${hourLabel(h)} · ${trades(r.trades)} · ${signed(r.net)}` : `${hourLabel(h)} · сделок нет` };
      })} />
      <div className="relative h-4 text-dim text-[10.5px] mono mt-1">
        {[0, 6, 12, 18, 23].map((h) => <span key={h} className="absolute -translate-x-1/2" style={{ left: `${((h + 0.5) / 24) * 100}%` }}>{String(h).padStart(2, "0")}</span>)}
      </div>
    </div>
  );
}

function Days({ days }: { days: Report["days"] }) {
  return (
    <div className="px-4 pb-4">
      <Columns height={110} items={days.map((x, i) => ({ key: x.date, net: x.net, title: `${WEEKDAYS[i]} · ${trades(x.trades)} · ${signed(x.net)}` }))} />
      <div className="grid grid-cols-7 gap-[3px] text-center mt-1">
        {days.map((x, i) => (
          <div key={x.date} className="min-w-0">
            <div className="text-dim text-[11px] font-semibold">{WEEKDAYS[i]}</div>
            <div className={`mono text-[11px] font-semibold ${pnlClass(x.net)}`}>{x.trades ? signed(x.net, 0) : "—"}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

function TradeLine({ t }: { t: WeekTrade }) {
  const when = new Date(t.closed_at).toLocaleString("ru-RU", { weekday: "short", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  return (
    <div className="flex items-center gap-3">
      <div className="min-w-0 flex-1">
        <div className="font-semibold text-[13px]"><CoinLink symbol={t.symbol} venue={t.venue}>{t.symbol.replace(/USDT$/, "")}</CoinLink>{" "}
          <span className={`text-[11px] font-bold ${t.side === "long" ? "text-up" : "text-down"}`}>{t.side.toUpperCase()}</span></div>
        <div className="text-dim text-[11.5px] truncate">{name(t.strategy)}, закрыта {when}</div>
      </div>
      <div className="text-right">
        <div className={`mono font-bold ${pnlClass(t.net)}`}>{signed(t.net)}</div>
        {t.r != null && <div className="mono text-dim text-[11.5px]">{signed(t.r)}R</div>}
      </div>
    </div>
  );
}
