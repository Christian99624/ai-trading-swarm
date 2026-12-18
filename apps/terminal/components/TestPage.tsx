"use client";

import { useEffect, useState } from "react";
import { LabPanel } from "@/components/Lab";
import { api } from "@/lib/api";
import type { LabCell, LabMatrix, LabResults } from "@/lib/types";

const pct = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);

function cellColor(c?: LabCell) {
  if (!c || c.pf == null || c.trades < 30) return "#1a1a1d";
  const v = c.pf;
  if (v < 1) return `rgba(239,68,68,${(0.25 + Math.min(1, (1 - v) * 2.5) * 0.6).toFixed(2)})`;
  return `rgba(34,197,94,${(0.25 + Math.min(1, (v - 1) * 1.2) * 0.65).toFixed(2)})`;
}

/** One "Тест <tf>" tab: every lab strategy re-run on this timeframe, plus the strategy x timeframe map. */
export function TestPage({ tf }: { tf: string }) {
  const [doc, setDoc] = useState<LabResults | null>(null);
  const [matrix, setMatrix] = useState<LabMatrix | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const load = () => {
    api.labResults(tf).then((d) => { setDoc(d); setErr(null); }).catch((e) => setErr((e as Error).message));
    api.labMatrix().then(setMatrix).catch(() => setMatrix(null));
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { setDoc(null); setErr(null); load(); }, [tf]);

  const counts = { PASS: 0, WATCH: 0, REJECT: 0 } as Record<string, number>;
  doc?.strategies.forEach((s) => { counts[s.verdict] += 1; });
  const rows = (matrix?.rows ?? [])
    .map((r) => ({ ...r, score: r.cells[tf]?.sharpe ?? -99 }))
    .sort((a, b) => b.score - a.score);

  return (
    <div className="p-1.5 space-y-1.5 text-[11px]">
      <div className="grid grid-cols-6 gap-1.5 max-md:grid-cols-3">
        <Kpi label="Таймфрейм" value={tf} cls="text-accent" sub="все стратегии пересчитаны на нём" />
        <Kpi label="Монеты" value={doc ? String(doc.symbols.length) : "—"}
          sub={doc?.symbols.map((s) => s.replace("USDT", "")).join(" ") ?? ""} />
        <Kpi label="Период" value={doc ? `${doc.start.slice(0, 4)} → ${doc.end.slice(0, 4)}` : "—"}
          sub={doc ? `IS до ${doc.oos_start.slice(0, 4)} · OOS ${doc.oos_start.slice(0, 4)}+` : ""} />
        <Kpi label="Вердикты" value={doc ? `${counts.PASS} · ${counts.WATCH} · ${counts.REJECT}` : "—"}
          sub="PASS · WATCH · REJECT" />
        <Kpi label="Издержки" value={doc ? pct(doc.costs.taker + doc.costs.slippage, 2) : "—"}
          sub="комиссия taker + проскальзывание" />
        <Kpi label="Посчитано" value={doc ? doc.generated_at.slice(0, 10) : err ? "нет данных" : "…"}
          cls={err ? "text-down" : ""} sub={doc ? `${doc.generated_at.slice(11, 16)} UTC` : ""} />
      </div>
      {err ? (
        <div className="panel p-3 text-dim">{err}</div>
      ) : (
        <>
          <div className="panel p-2">
            <div className="text-dim text-[10px] uppercase tracking-wider mb-1 flex gap-3 max-md:flex-col max-md:gap-1">
              <span><span className="text-accent">◆</span> Profit factor OOS · стратегия × таймфрейм</span>
              <span className="normal-case tracking-normal">сортировка по Sharpe на {tf}; серым — меньше 30 сделок;
                рамка — родной таймфрейм; лучший таймфрейм, выбранный по этой карте, — тоже подгонка</span>
            </div>
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-x-6">
              {[rows.slice(0, Math.ceil(rows.length / 2)), rows.slice(Math.ceil(rows.length / 2))].map((part, k) => (
                <Heat key={k} rows={part} tfs={matrix?.timeframes ?? []} tf={tf} />
              ))}
            </div>
          </div>
          <div className="panel min-w-0"><LabPanel tf={tf} onFresh={load} /></div>
        </>
      )}
    </div>
  );
}

function Heat({ rows, tfs, tf }: { rows: LabMatrix["rows"]; tfs: string[]; tf: string }) {
  return (
    <table className="w-full">
      <thead><tr>
        <th className="text-left text-dim font-normal text-[9px] uppercase">Стратегия</th>
        {tfs.map((t) => (
          <th key={t} className={`text-center font-normal text-[9px] ${t === tf ? "text-accent" : "text-dim"}`}>{t}</th>
        ))}
      </tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.code}>
            <td className="pr-2 whitespace-nowrap" title={r.name}>{r.code}</td>
            {tfs.map((t) => {
              const c = r.cells[t];
              return (
                <td key={t} className="p-[2px] w-[13%]">
                  <div className={`h-[17px] flex items-center justify-center text-[9px] tabular-nums text-black/90 ${
                    r.native === t ? "outline outline-1 outline-accent" : ""} ${t === tf ? "ring-1 ring-white/30" : ""}`}
                    style={{ background: cellColor(c) }}
                    title={c ? `${t}: PF ${c.pf?.toFixed(2) ?? "—"} · Sharpe ${c.sharpe?.toFixed(2) ?? "—"} · `
                      + `${c.trades} сделок · доход ${pct(c.return_pct)} · DD ${pct(c.max_drawdown)} · ${c.verdict}`
                      : "ещё не посчитано"}>
                    {c?.pf != null && c.trades > 0 ? c.pf.toFixed(2) : "—"}
                  </div>
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Kpi({ label, value, sub, cls = "" }: { label: string; value: string; sub?: string; cls?: string }) {
  return (
    <div className="panel px-2.5 py-1.5">
      <div className="text-dim text-[9px] uppercase tracking-widest">{label}</div>
      <div className={`text-[17px] tabular-nums ${cls}`}>{value}</div>
      {sub && <div className="text-dim text-[9px] truncate">{sub}</div>}
    </div>
  );
}
