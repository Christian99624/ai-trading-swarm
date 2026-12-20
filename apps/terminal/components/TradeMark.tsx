"use client";

import { useEffect, useState } from "react";
import { StatusPill } from "@/components/Agents";
import { api } from "@/lib/api";
import { num, pnlClass, price as fmtPrice, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { AgentMarker, DecisionDetail, Position } from "@/lib/types";

/** What a trade mark on a chart stands for: an agent decision (entry or exit) or a position opened another way. */
export type MarkInfo =
  | { type: "agent"; mark: AgentMarker }
  | { type: "position"; pos: Position; kind: "entry" | "exit" };

const EXIT_REASON: Record<string, string> = {
  stop_loss: "стоп", take_profit: "тейк", manual: "вручную", breakeven: "безубыток", trailing_stop: "трейлинг",
  time_stop: "по времени", kill_switch: "kill switch", exit_agent: "агент выхода",
};
const reasonText = (r: string | null | undefined) => (r ? EXIT_REASON[r] ?? r.replace(/_/g, " ") : "выход");
const when = (iso: string) => new Date(iso).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

/** The agents that argued for the trade: the step that set the levels first, then the strongest votes for that side. */
function why(d: DecisionDetail) {
  const side = d.side === "long" || d.side === "buy" ? "long" : "short";
  const leveled = d.steps.filter((s) => s.output?.levels);
  const voters = d.steps.filter((s) => s.stance === side && !s.output?.levels).sort((a, b) => b.confidence - a.confidence);
  return [...leveled, ...voters].filter((s) => s.rationale).slice(0, 3);
}

/** Card shown next to a clicked trade mark: why the agents entered, the levels, and how it ended. */
export function TradeMarkCard({ info, x, y, onClose }: { info: MarkInfo; x: number; y: number; onClose: () => void }) {
  const openTrace = useStore((s) => s.setOpenDecision);
  const [d, setD] = useState<DecisionDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const id = info.type === "agent" ? info.mark.decision_id : null;
  useEffect(() => {
    setD(null); setErr(null);
    if (id) api.decision(id).then(setD).catch((e) => setErr((e as Error).message));
  }, [id]);

  // keep the card inside the chart: open to the left of marks on the right half, above marks in the lower half
  const style: React.CSSProperties = {
    left: x < 200 ? x + 12 : undefined, right: x >= 200 ? `calc(100% - ${x - 12}px)` : undefined,
    top: Math.max(6, y - 40),
  };

  let body: React.ReactNode;
  if (info.type === "position") {
    const p = info.pos;
    const net = p.net_pnl ?? String(Number(p.realized_pnl) - Number(p.fees));
    body = (
      <>
        <Head long={p.side === "buy"} title={info.kind === "entry" ? "Вход" : `Выход · ${reasonText(p.close_reason)}`}
          sub={`${p.source.startsWith("agent:") ? p.source.slice(6) : "вручную"} · ${when(info.kind === "entry" ? p.opened_at : p.closed_at ?? p.opened_at)}`} />
        <Levels rows={[["Вход", fmtPrice(p.avg_entry), ""], ["Стоп", fmtPrice(p.stop_loss), "text-down"],
          ["Тейк", fmtPrice(p.take_profit), "text-up"], ["Объём", num(p.qty, 4), ""]]} />
        {p.closed_at && <div className="mt-2 text-[12px]">Итог: <b className={`tabular-nums ${pnlClass(net)}`}>{signed(net)} USDT</b>
          {p.exit_price && <span className="text-dim"> · выход {fmtPrice(p.exit_price)}</span>}</div>}
        {!p.closed_at && <div className="mt-2 text-[12px] text-dim">Позиция открыта, не от агентов: причины входа нет.</div>}
      </>
    );
  } else {
    const m = info.mark;
    const long = m.side === "long" || m.side === "buy";
    const lv = d?.proposal ?? d?.steps.find((s) => s.output?.levels)?.output.levels ?? null;
    body = (
      <>
        <Head long={long} title={m.kind === "entry" ? `Вход ${long ? "LONG" : "SHORT"}` : `Выход · ${reasonText(m.reason)}`}
          sub={`${m.strategy ?? d?.strategy ?? "агенты"} · ${when(m.ts)}`} />
        {!d ? <div className="text-dim text-[12px] py-2">{err ? `не загрузилось: ${err}` : "загрузка…"}</div> : (
          <>
            <div className="mt-2 text-[12.5px] font-bold leading-snug">{d.summary}</div>
            {why(d).length > 0 && (
              <ul className="mt-1.5 space-y-1">
                {why(d).map((s) => (
                  <li key={s.order} className="text-[11.5px] text-ink2 leading-snug">
                    <b className="text-text">{s.agent}</b> <span className="text-dim tabular-nums">{Math.round(s.confidence * 100)}%</span> · {s.rationale}
                  </li>
                ))}
              </ul>
            )}
            <Levels rows={[["Вход", fmtPrice(d.order?.avg_price ?? m.price ?? lv?.entry ?? null), ""],
              ["Стоп", fmtPrice(lv?.stop_loss ?? null), "text-down"], ["Тейк", fmtPrice(lv?.take_profit ?? null), "text-up"],
              ["Консенсус", d.confidence !== null ? num(d.confidence, 2) : "—", ""]]} />
            <div className="mt-2 flex items-center gap-2 text-[12px]">
              <StatusPill status={d.status} />
              {d.r_multiple && <b className={`tabular-nums ${pnlClass(d.r_multiple)}`}>{signed(d.r_multiple, 2)}R</b>}
              {d.realized_pnl && <span className={`tabular-nums ${pnlClass(d.realized_pnl)}`}>{signed(d.realized_pnl)} USDT</span>}
            </div>
          </>
        )}
        <button className="btn mt-2.5 w-full bg-tint text-accent text-[12px]" onClick={() => { openTrace(m.decision_id); onClose(); }}>
          Весь путь решения →
        </button>
      </>
    );
  }

  return (
    <div className="absolute z-20 w-[300px] max-w-[calc(100%-12px)] panel p-3 shadow-xl" style={style}
      onMouseDown={(e) => e.stopPropagation()} onClick={(e) => e.stopPropagation()}>
      <button className="absolute right-2 top-1.5 text-dim hover:text-text" onClick={onClose} aria-label="закрыть">✕</button>
      {body}
    </div>
  );
}

function Head({ long, title, sub }: { long: boolean; title: string; sub: string }) {
  return (
    <div className="pr-5">
      <div className={`font-extrabold text-[13.5px] ${long ? "text-up" : "text-down"}`}>{long ? "▲" : "▼"} {title}</div>
      <div className="text-dim text-[11px] font-semibold mt-0.5">{sub}</div>
    </div>
  );
}

function Levels({ rows }: { rows: [string, string, string][] }) {
  return (
    <div className="mt-2 grid grid-cols-4 gap-px bg-line rounded-md overflow-hidden tabular-nums">
      {rows.map(([k, v, c]) => (
        <div key={k} className="bg-panel2 px-2 py-1.5">
          <div className="text-dim text-[10px] font-sans">{k}</div><div className={`text-[11.5px] ${c}`}>{v}</div>
        </div>
      ))}
    </div>
  );
}
