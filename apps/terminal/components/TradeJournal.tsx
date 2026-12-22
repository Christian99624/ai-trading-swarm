"use client";

import { useEffect, useMemo, useState } from "react";
import { CoinLink } from "@/components/CoinLink";
import { api } from "@/lib/api";
import { pnlClass, signed } from "@/lib/format";
import { usedTags, useNotes } from "@/lib/notes";
import { filterTrades, tagStats, type TradeFilter } from "@/lib/replay";
import { useStore } from "@/lib/store";
import type { Position } from "@/lib/types";
import { NoteCell } from "./TradeNote";

const SHOW: [TradeFilter["show"], string][] = [["all", "Все"], ["win", "Прибыльные"], ["loss", "Убыточные"], ["noted", "С заметкой"], ["bare", "Без заметки"]];

/** Closed trades with notes and tags: find the ones with a tag, see what each tag costs, open the replay. */
export function TradeJournal({ days, source, exitNames }: { days: number; source: string; exitNames: Record<string, string> }) {
  const newest = useStore((s) => s.trades[0]?.id);
  const notes = useNotes((s) => s.notes);
  const openReplay = useNotes((s) => s.openReplay);
  const [all, setAll] = useState<Position[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [f, setF] = useState<TradeFilter>({ query: "", tag: "", show: "all" });
  useEffect(() => {
    api.trades(2000).then((t) => { setAll(t); setErr(null); }).catch((e) => setErr((e as Error).message));
  }, [newest]);

  const period = useMemo(() => {
    const since = days ? Date.now() - days * 86400_000 : 0;
    return (all ?? []).filter((t) => t.closed_at && new Date(t.closed_at).getTime() >= since
      && (source === "all" || (source === "manual") === !t.decision_id));
  }, [all, days, source]);
  const rows = filterTrades(period, notes, f);
  const stats = tagStats(period, notes);
  const total = rows.reduce((a, t) => a + Number(t.net_pnl ?? 0), 0);

  return (
    <section className="panel min-w-0 overflow-hidden">
      <div className="flex items-center gap-2 px-4 pt-3 pb-2 flex-wrap">
        <span className="font-bold text-[13px]">Закрытые сделки</span>
        <span className="text-dim text-[11.5px] font-semibold">нажмите на сделку, чтобы посмотреть повтор и оставить заметку</span>
      </div>
      <div className="flex items-center gap-2 px-4 pb-3 flex-wrap">
        <input className="input !w-56 max-md:!w-full !font-sans" placeholder="Монета, стратегия, текст заметки" aria-label="Поиск по сделкам"
          value={f.query} onChange={(e) => setF({ ...f, query: e.target.value })} />
        <select className="input !w-auto !font-sans" aria-label="Какие сделки" value={f.show}
          onChange={(e) => setF({ ...f, show: e.target.value as TradeFilter["show"] })}>
          {SHOW.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <select className="input !w-auto !font-sans" aria-label="Тег" value={f.tag} onChange={(e) => setF({ ...f, tag: e.target.value })}>
          <option value="">Любой тег</option>
          {usedTags(notes).map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        <span className="ml-auto text-[12px] text-dim font-semibold">{rows.length} из {period.length} · <b className={`mono ${pnlClass(total)}`}>{signed(total)} USDT</b></span>
      </div>
      {stats.length > 0 && (
        <div className="px-4 pb-3 flex gap-2 flex-wrap">
          {stats.map((s) => (
            <button key={s.tag} onClick={() => setF({ ...f, tag: f.tag === s.tag ? "" : s.tag })} aria-pressed={f.tag === s.tag}
              className={`text-left rounded-xl border px-3 py-2 ${f.tag === s.tag ? "border-accent bg-tint2" : "border-line bg-panel2 hover:bg-hover"}`}>
              <span className="block font-bold text-[12px]">{s.tag}</span>
              <span className="block text-[11.5px] text-muted">
                <b className={`mono ${pnlClass(s.pnl)}`}>{signed(s.pnl)}</b> · сделок {s.trades} · в плюс {s.wins}{s.r !== null && ` · ср. ${signed(s.r, 2)}R`}
              </span>
            </button>
          ))}
        </div>
      )}
      {err && <div className="px-4 pb-3 text-down">не загрузилось: {err}</div>}
      {rows.length === 0 ? (
        <div className="px-4 pb-4 text-dim">{all === null ? (err ? "" : "загрузка…") : period.length ? "по фильтру ничего не найдено" : "сделок за период нет"}</div>
      ) : (
        <div className="max-h-[560px] overflow-auto">
          <table className="grid-table">
            <thead><tr><th>Закрыта</th><th>Монета</th><th>Сторона</th><th>Стратегия</th><th>Выход</th><th className="!text-right">R</th><th className="!text-right">PnL</th><th>Заметка</th><th /></tr></thead>
            <tbody>
              {rows.slice(0, 300).map((t) => (
                <tr key={t.id} className="cursor-pointer" onClick={() => openReplay(t.id)}>
                  <td className="text-dim mono">{new Date(t.closed_at!).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}</td>
                  <td><CoinLink symbol={t.symbol} venue={t.venue}>{t.symbol.replace(/USDT$/, "")}</CoinLink></td>
                  <td className={`font-bold text-[11px] ${t.side === "buy" ? "text-up" : "text-down"}`}>{t.side === "buy" ? "LONG" : "SHORT"}</td>
                  <td><span className="chip">{(t.strategy ?? "вручную").replace(/^lab:/, "")}</span></td>
                  <td className="text-dim">{exitNames[t.close_reason ?? ""] ?? t.close_reason ?? "—"}</td>
                  <td className={`mono text-right ${pnlClass(t.r_multiple)}`}>{t.r_multiple == null ? "—" : signed(t.r_multiple, 2)}</td>
                  <td className={`mono text-right font-bold ${pnlClass(t.net_pnl)}`}>{signed(t.net_pnl)}</td>
                  <td><NoteCell id={t.id} /></td>
                  <td><button className="text-accent font-bold text-[12px]" aria-label={`Повтор сделки ${t.symbol}`}>▶ Повтор</button></td>
                </tr>
              ))}
            </tbody>
          </table>
          {rows.length > 300 && <div className="px-4 py-2 text-dim">показаны 300 последних, остальные найдёт поиск</div>}
        </div>
      )}
    </section>
  );
}
