"use client";

import { useEffect, useMemo, useState } from "react";
import { Tile } from "@/components/DemoVsTest";
import { api } from "@/lib/api";
import { num, pnlClass, signed } from "@/lib/format";
import type { DailyReport, DayRow } from "@/lib/types";

/** Categorical slots in fixed order (validated palette); a theme may override them with --series-N. */
const SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2"];
const OTHER = "Прочие";
const colorOf = (i: number) => (i < SERIES.length ? `var(--series-${i + 1}, ${SERIES[i]})` : "var(--color-dim)");
const pct = (v: number | null | undefined, d = 2) => (v == null ? "—" : `${(v * 100).toFixed(d)}%`);
const label = (k: string) => k.replace(/^lab:/, "");
const dayName = (iso: string) => new Date(`${iso}T12:00:00Z`).toLocaleDateString("ru-RU", { day: "2-digit", month: "short" });
const tz = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

/** «Капитал по дням»: equity at each day's close, drawdown from the peak, and which strategy made each day. */
export function EquityDaily({ days }: { days: number }) {
  const [data, setData] = useState<DailyReport | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    const load = () => api.analyticsDaily(days || 0, tz())
      .then((d) => { if (live) { setData(d); setErr(null); } })
      .catch((e: Error) => { if (live) setErr(e.message); });
    void load();
    const t = setInterval(load, 60_000);
    return () => { live = false; clearInterval(t); };
  }, [days]);

  // colour follows the strategy: biggest |PnL| over the period gets the first slot, the tail folds into «Прочие»
  const keys = useMemo(() => {
    const s = [...(data?.strategies ?? [])].sort((a, b) => Math.abs(b.net_pnl) - Math.abs(a.net_pnl));
    return s.length > SERIES.length + 1 ? [...s.slice(0, SERIES.length).map((x) => x.strategy), OTHER] : s.map((x) => x.strategy);
  }, [data]);
  const fold = (by: Record<string, number>) => {
    const out: Record<string, number> = {};
    for (const [k, v] of Object.entries(by)) {
      const kk = keys.includes(k) ? k : OTHER;
      out[kk] = (out[kk] ?? 0) + v;
    }
    return out;
  };

  if (err) return <section className="panel px-4 py-4 text-down">{err}</section>;
  if (!data) return <section className="panel px-4 py-4 text-dim">загрузка…</section>;
  const rows = data.days;
  const withEq = rows.filter((r) => r.equity != null);
  const up = withEq.filter((r) => (r.change ?? 0) > 0).length, down = withEq.filter((r) => (r.change ?? 0) < 0).length;
  const last = withEq[withEq.length - 1];

  return (
    <div className="space-y-4 max-md:space-y-3">
      <div className="grid grid-cols-4 gap-4 max-xl:grid-cols-2 max-md:gap-2">
        <Tile label="Капитал на закрытии дня" value={last?.equity != null ? num(last.equity, 0) : "—"}
          sub={last ? `${dayName(last.date)} · ${data.tz}` : ""} />
        <Tile label="Дней в плюсе / минусе" value={`${up} / ${down}`} sub={`из ${withEq.length} дней`} />
        <Tile label="Худший день" value={data.worst_day?.change != null ? signed(data.worst_day.change) : "—"}
          cls={pnlClass(data.worst_day?.change)} sub={data.worst_day ? `${dayName(data.worst_day.date)} · ${pct(data.worst_day.change_pct)}` : ""} />
        <Tile label="Макс. просадка" value={`−${pct(data.max_drawdown_pct)}`} cls={data.max_drawdown_pct > 0 ? "text-down" : ""}
          sub={last ? `сейчас −${pct(last.drawdown_pct)}` : ""} />
      </div>

      <Section title="Капитал и просадка по дням" hint={`закрытие дня, ${data.tz}`}>
        {withEq.length ? <EquityDays rows={rows} /> : <div className="px-4 pb-4 text-dim">нет снимков капитала за период</div>}
      </Section>

      <Section title="PnL по дням и стратегиям" hint="закрытые сделки, по дню закрытия, USDT">
        {rows.some((r) => r.trades) ? <>
          <Legend keys={keys} />
          <StackedDays rows={rows} keys={keys} fold={fold} />
        </> : <div className="px-4 pb-4 text-dim">закрытых сделок за период нет</div>}
      </Section>

      <div className="grid grid-cols-[1fr_1.6fr] gap-4 max-xl:grid-cols-1">
        <Section title="Итог по стратегиям" hint="за период">
          <Totals data={data} keys={keys} />
        </Section>
        <Section title="Дни" hint="новые сверху">
          <DayTable rows={rows} keys={keys} />
        </Section>
      </div>
    </div>
  );
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }) {
  return (
    <section className="panel min-w-0 overflow-hidden">
      <div className="flex items-center gap-2 px-4 pt-3 pb-2">
        <span className="font-bold text-[13px]">{title}</span>
        {hint && <span className="text-dim text-[11.5px] font-semibold">{hint}</span>}
      </div>
      <div className="overflow-x-auto">{children}</div>
    </section>
  );
}

function Legend({ keys }: { keys: string[] }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 px-4 pb-2 text-[11.5px] font-semibold">
      {keys.map((k, i) => (
        <span key={k} className="flex items-center gap-1.5">
          <span className="inline-block w-2.5 h-2.5 rounded-[3px]" style={{ background: colorOf(i) }} />{label(k)}
        </span>
      ))}
    </div>
  );
}

const W = 900, PAD_L = 64, PAD_R = 12;

function useHover() {
  const [i, setI] = useState<number | null>(null);
  return { i, setI };
}

/** Index of the day under the pointer, from the pointer's x in the SVG's own units. */
function pick(e: React.PointerEvent<SVGSVGElement>, n: number) {
  const box = e.currentTarget.getBoundingClientRect();
  const x = ((e.clientX - box.left) / box.width) * W;
  return Math.max(0, Math.min(n - 1, Math.floor(((x - PAD_L) / (W - PAD_L - PAD_R)) * n)));
}

function ticks(lo: number, hi: number, n = 4) {
  if (hi === lo) return [lo];
  const step = (hi - lo) / n;
  return Array.from({ length: n + 1 }, (_, k) => lo + k * step);
}

function EquityDays({ rows }: { rows: DayRow[] }) {
  const { i, setI } = useHover();
  const H1 = 200, H2 = 80, GAP = 18, n = rows.length;
  const eq = rows.map((r) => r.equity);
  const vals = eq.filter((v): v is number => v != null);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  const pad = (hi - lo) * 0.08 || Math.max(1, hi * 0.002);
  lo -= pad; hi += pad;
  const maxDd = Math.max(0.001, ...rows.map((r) => r.max_drawdown_pct ?? 0));
  const bw = (W - PAD_L - PAD_R) / n;
  const X = (k: number) => PAD_L + bw * (k + 0.5);
  const Y = (v: number) => 8 + (1 - (v - lo) / (hi - lo)) * (H1 - 16);
  const Yd = (v: number) => H1 + GAP + (v / maxDd) * (H2 - 4);
  const path = rows.map((r, k) => (r.equity == null ? "" : `${k && rows[k - 1].equity != null ? "L" : "M"}${X(k)},${Y(r.equity)}`)).join("");
  const h = i != null ? rows[i] : null;
  return (
    <div className="relative px-2 pb-3 min-w-[656px]">
      <svg viewBox={`0 0 ${W} ${H1 + GAP + H2 + 18}`} className="w-full min-w-[640px] h-auto" role="img" aria-label="капитал и просадка по дням"
        onPointerMove={(e) => setI(pick(e, n))} onPointerLeave={() => setI(null)}>
        {ticks(lo, hi).map((t) => (
          <g key={t}>
            <line x1={PAD_L} x2={W - PAD_R} y1={Y(t)} y2={Y(t)} stroke="var(--color-line)" />
            <text x={PAD_L - 6} y={Y(t) + 3} textAnchor="end" fontSize={10} fill="var(--color-dim)">{num(t, 0)}</text>
          </g>
        ))}
        <path d={path} fill="none" stroke="var(--color-accent)" strokeWidth={2} strokeLinejoin="round" />
        {n <= 60 && rows.map((r, k) => r.equity != null && (
          <circle key={r.date} cx={X(k)} cy={Y(r.equity)} r={i === k ? 4.5 : 2.5} fill="var(--color-accent)" stroke="var(--color-panel)" strokeWidth={1.5} />
        ))}
        <text x={PAD_L - 6} y={H1 + GAP + 4} textAnchor="end" fontSize={10} fill="var(--color-dim)">0%</text>
        <text x={PAD_L - 6} y={H1 + GAP + H2} textAnchor="end" fontSize={10} fill="var(--color-dim)">−{pct(maxDd, 1)}</text>
        <line x1={PAD_L} x2={W - PAD_R} y1={H1 + GAP} y2={H1 + GAP} stroke="var(--color-line)" />
        {rows.map((r, k) => r.max_drawdown_pct != null && r.max_drawdown_pct > 0 && (
          <g key={r.date}>
            <rect x={X(k) - bw * 0.35} width={bw * 0.7} y={H1 + GAP} height={Yd(r.max_drawdown_pct) - H1 - GAP}
              rx={2} fill="var(--color-down)" opacity={0.28} />
            <rect x={X(k) - bw * 0.35} width={bw * 0.7} y={H1 + GAP} height={Yd(r.drawdown_pct ?? 0) - H1 - GAP}
              rx={2} fill="var(--color-down)" />
          </g>
        ))}
        {rows.map((r, k) => (n <= 14 || k % Math.ceil(n / 10) === 0) && (
          <text key={r.date} x={X(k)} y={H1 + GAP + H2 + 14} textAnchor="middle" fontSize={10} fill="var(--color-dim)">{dayName(r.date)}</text>
        ))}
        {i != null && <line x1={X(i)} x2={X(i)} y1={4} y2={H1 + GAP + H2} stroke="var(--color-dim)" strokeDasharray="3 3" />}
      </svg>
      <div className="px-3 text-[11px] text-dim font-semibold">
        Просадка от пика: <span className="inline-block w-2.5 h-2.5 rounded-[3px] align-middle bg-down" /> на закрытии дня
        {" "}<span className="inline-block w-2.5 h-2.5 rounded-[3px] align-middle bg-down/30 ml-2" /> самая глубокая внутри дня
      </div>
      {h && (
        <Tip x={X(i!) / W}>
          <div className="font-bold">{dayName(h.date)}</div>
          <Row k="Капитал" v={num(h.equity, 2)} />
          <Row k="За день" v={`${signed(h.change)} (${pct(h.change_pct)})`} cls={pnlClass(h.change)} />
          <Row k="Просадка" v={`−${pct(h.drawdown_pct)} · макс. −${pct(h.max_drawdown_pct)}`} />
          <Row k="Сделок закрыто" v={String(h.trades)} />
        </Tip>
      )}
    </div>
  );
}

function StackedDays({ rows, keys, fold }: { rows: DayRow[]; keys: string[]; fold: (b: Record<string, number>) => Record<string, number> }) {
  const { i, setI } = useHover();
  const H = 220, n = rows.length, mid = H / 2;
  const per = rows.map((r) => fold(Object.fromEntries(Object.entries(r.by_strategy).map(([k, v]) => [k, v.pnl]))));
  const ext = Math.max(1, ...per.map((p) => Math.max(
    Object.values(p).filter((v) => v > 0).reduce((a, b) => a + b, 0),
    -Object.values(p).filter((v) => v < 0).reduce((a, b) => a + b, 0))));
  const bw = (W - PAD_L - PAD_R) / n;
  const X = (k: number) => PAD_L + bw * k;
  const S = (v: number) => (v / ext) * (mid - 10);
  const h = i != null ? rows[i] : null;
  return (
    <div className="relative px-2 pb-3 min-w-[656px]">
      <svg viewBox={`0 0 ${W} ${H + 18}`} className="w-full min-w-[640px] h-auto" role="img" aria-label="PnL по дням и стратегиям"
        onPointerMove={(e) => setI(pick(e, n))} onPointerLeave={() => setI(null)}>
        {[ext, ext / 2, 0, -ext / 2, -ext].map((t) => (
          <g key={t}>
            <line x1={PAD_L} x2={W - PAD_R} y1={mid - S(t)} y2={mid - S(t)} stroke={t === 0 ? "var(--color-dim)" : "var(--color-line)"} />
            <text x={PAD_L - 6} y={mid - S(t) + 3} textAnchor="end" fontSize={10} fill="var(--color-dim)">{signed(t, 0)}</text>
          </g>
        ))}
        {i != null && <rect x={X(i)} y={2} width={bw} height={H - 4} fill="var(--color-panel2)" />}
        {per.map((p, k) => {
          let pos = 0, neg = 0;
          const w = Math.max(2, bw * 0.66), x = X(k) + (bw - w) / 2;
          return keys.map((key, ci) => {
            const v = p[key];
            if (!v) return null;
            const hgt = Math.abs(S(v));
            const y = v > 0 ? mid - S(pos) - hgt : mid + S(-neg);
            if (v > 0) pos += v; else neg += v;
            // 2px surface gap between stacked segments
            return <rect key={`${k}-${key}`} x={x} width={w} y={y + 1} height={Math.max(0.5, hgt - 2)} rx={2} fill={colorOf(ci)} />;
          });
        })}
        {rows.map((r, k) => (n <= 14 || k % Math.ceil(n / 10) === 0) && (
          <text key={r.date} x={X(k) + bw / 2} y={H + 14} textAnchor="middle" fontSize={10} fill="var(--color-dim)">{dayName(r.date)}</text>
        ))}
      </svg>
      {h && (
        <Tip x={(X(i!) + bw / 2) / W}>
          <div className="font-bold">{dayName(h.date)} · {signed(h.realized)}</div>
          {keys.map((k, ci) => {
            const v = per[i!][k];
            return v ? (
              <div key={k} className="flex items-center gap-1.5 justify-between">
                <span className="flex items-center gap-1.5"><span className="inline-block w-2 h-2 rounded-[2px]" style={{ background: colorOf(ci) }} />{label(k)}</span>
                <b className={`mono ${pnlClass(v)}`}>{signed(v)}</b>
              </div>
            ) : null;
          })}
          {!h.trades && <div className="text-dim">сделок не было</div>}
        </Tip>
      )}
    </div>
  );
}

function Tip({ x, children }: { x: number; children: React.ReactNode }) {
  const right = x > 0.6;
  return (
    <div className="absolute top-2 z-10 panel px-3 py-2 text-[11.5px] space-y-0.5 min-w-[180px] pointer-events-none shadow-sm"
      style={right ? { right: `${(1 - x) * 100 + 2}%` } : { left: `${x * 100 + 2}%` }}>
      {children}
    </div>
  );
}

function Row({ k, v, cls = "" }: { k: string; v: string; cls?: string }) {
  return <div className="flex justify-between gap-3"><span className="text-dim">{k}</span><b className={`mono ${cls}`}>{v}</b></div>;
}

function Totals({ data, keys }: { data: DailyReport; keys: string[] }) {
  const rows = data.strategies;
  if (!rows.length) return <div className="px-4 pb-4 text-dim">сделок за период нет</div>;
  const max = Math.max(1e-9, ...rows.map((r) => Math.abs(r.net_pnl)));
  return (
    <div className="px-4 pb-4 space-y-1.5">
      {rows.map((r) => {
        const ci = keys.indexOf(r.strategy);
        return (
          <div key={r.strategy} className="grid grid-cols-[14px_130px_1fr_80px] items-center gap-2" title={`${r.trades} сделок`}>
            <span className="inline-block w-2.5 h-2.5 rounded-[3px]" style={{ background: colorOf(ci < 0 ? keys.length - 1 : ci) }} />
            <span className="truncate font-semibold">{label(r.strategy)} <span className="text-dim font-normal">{r.trades}</span></span>
            <div className="relative h-3.5">
              <div className="absolute left-1/2 top-0 bottom-0 w-px bg-line" />
              <div className={`absolute top-0 bottom-0 rounded ${r.net_pnl >= 0 ? "bg-up left-1/2" : "bg-down right-1/2"}`}
                style={{ width: `${(Math.abs(r.net_pnl) / max) * 50}%` }} />
            </div>
            <span className={`mono text-right font-semibold ${pnlClass(r.net_pnl)}`}>{signed(r.net_pnl)}</span>
          </div>
        );
      })}
    </div>
  );
}

function DayTable({ rows, keys }: { rows: DayRow[]; keys: string[] }) {
  const list = [...rows].reverse();
  return (
    <div className="max-h-[420px] overflow-auto">
      <table className="grid-table">
        <thead><tr><th>День</th><th className="!text-right">Капитал</th><th className="!text-right">За день</th>
          <th className="!text-right">Просадка</th><th className="!text-right">Сделок</th><th>Стратегии</th></tr></thead>
        <tbody>
          {list.map((r) => (
            <tr key={r.date}>
              <td className="mono text-dim">{dayName(r.date)}</td>
              <td className="mono text-right">{num(r.equity, 0)}</td>
              <td className={`mono text-right font-semibold ${pnlClass(r.change)}`}>{signed(r.change)}</td>
              <td className="mono text-right text-dim">{r.drawdown_pct ? `−${pct(r.drawdown_pct)}` : "0%"}</td>
              <td className="mono text-right">{r.trades || "—"}</td>
              <td className="whitespace-normal">
                <div className="flex flex-wrap gap-1">
                  {Object.entries(r.by_strategy).sort((a, b) => b[1].pnl - a[1].pnl).map(([k, v]) => {
                    const ci = keys.indexOf(k);
                    return (
                      <span key={k} className="chip gap-1" title={`${v.trades} сделок, ${v.wins} в плюс${v.r != null ? `, ${v.r.toFixed(2)}R` : ""}`}>
                        <span className="inline-block w-2 h-2 rounded-[2px]" style={{ background: colorOf(ci < 0 ? keys.length - 1 : ci) }} />
                        {label(k)} <b className={pnlClass(v.pnl)}>{signed(v.pnl, 0)}</b>
                      </span>
                    );
                  })}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
