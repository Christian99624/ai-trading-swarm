"use client";

import { useEffect, useState } from "react";
import { LabPanel } from "@/components/Lab";
import { api } from "@/lib/api";
import type { LabCell, LabMatrix, LabResults } from "@/lib/types";
import { C, alpha, useTheme } from "@/lib/theme";

const pct = (v: number | null | undefined, d = 1) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);

function cellColor(c?: LabCell) {
  if (!c || c.pf == null || c.trades < 30) return "var(--color-soft)";
  const v = c.pf;
  if (v < 1) return alpha(C.down, +((0.12 + Math.min(1, (1 - v) * 2.5) * 0.45).toFixed(2)));
  return alpha(C.up, +((0.12 + Math.min(1, (v - 1) * 1.2) * 0.5).toFixed(2)));
}

/** One "Тест <tf>" tab: every lab strategy re-run on this timeframe, plus the strategy x timeframe map. */
export function TestPage({ tf }: { tf: string }) {
  useTheme((s) => s.theme);  // heatmap colours come from the palette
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
    <div className="space-y-3 text-[12px]">
      <div className="grid grid-cols-6 gap-3 max-md:grid-cols-2">
        <Kpi label="Таймфрейм" value={tf} sub="все стратегии пересчитаны на нём" />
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
          <div className="panel p-4">
            <div className="flex items-start justify-between gap-4 mb-3 max-md:flex-col max-md:gap-2">
              <div>
                <div className="text-[15px] font-semibold">Profit factor OOS · стратегия × таймфрейм</div>
                <div className="text-dim text-[11.5px] mt-0.5">Сортировка по Sharpe на {tf}. Рамка — родной таймфрейм стратегии.
                  Лучший таймфрейм, выбранный по этой карте, — тоже подгонка.</div>
              </div>
              <div className="flex items-center gap-2 text-[11px] text-dim shrink-0">
                {[["< 1", 0.8], ["1–1.2", 1.1], ["1.2–1.5", 1.35], ["> 1.5", 1.8]].map(([l, v]) => (
                  <span key={String(l)} className="flex items-center gap-1">
                    <span className="w-3 h-3 rounded-[4px] inline-block"
                      style={{ background: cellColor({ pf: v as number, trades: 99 } as never) }} />{l}</span>
                ))}
                <span className="flex items-center gap-1"><span className="w-3 h-3 rounded-[4px] inline-block bg-panel2 border border-line" />{"< 30 сделок"}</span>
              </div>
            </div>
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-x-8">
              {[rows.slice(0, Math.ceil(rows.length / 2)), rows.slice(Math.ceil(rows.length / 2))].map((part, k) => (
                <Heat key={k} rows={part} tfs={matrix?.timeframes ?? []} tf={tf} />
              ))}
            </div>
          </div>
          <div className="min-w-0"><LabPanel tf={tf} onFresh={load} /></div>
        </>
      )}
    </div>
  );
}

function Heat({ rows, tfs, tf }: { rows: LabMatrix["rows"]; tfs: string[]; tf: string }) {
  return (
    <table className="w-full">
      <thead><tr>
        <th className="text-left text-dim font-medium text-[11px] pb-1">Стратегия</th>
        {tfs.map((t) => (
          <th key={t} className={`text-center font-medium text-[11px] pb-1 ${t === tf ? "text-accent" : "text-dim"}`}>{t}</th>
        ))}
      </tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.code}>
            <td className="pr-3 whitespace-nowrap font-semibold text-[12px]" title={r.name}>{r.code}</td>
            {tfs.map((t) => {
              const c = r.cells[t];
              return (
                <td key={t} className="p-[3px] w-[13%]">
                  <div className={`h-[26px] rounded-[6px] flex items-center justify-center text-[11px] font-mono tabular-nums text-text ${
                    r.native === t ? "outline outline-2 outline-accent" : ""} ${t === tf ? "ring-1 ring-accent/40" : ""}`}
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
    <div className="panel px-4 py-3.5">
      <div className="text-dim text-[12px] font-medium">{label}</div>
      <div className={`text-[22px] font-bold tracking-tight tabular-nums mt-1 ${cls}`}>{value}</div>
      {sub && <div className="text-dim text-[11px] truncate mt-0.5">{sub}</div>}
    </div>
  );
}
