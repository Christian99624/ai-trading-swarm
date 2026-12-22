"use client";

import { useStore } from "@/lib/store";
import { coinVerdict } from "@/lib/verdict";
import { ago } from "@/lib/format";

const PILL = { up: "pill-ok", down: "pill-no", warn: "pill-wait", dim: "pill-off" } as const;

/** The swarm's view of the coin chosen on the charts: votes, and why it did or did not trade. */
export function CoinVerdictCard() {
  const symbol = useStore((s) => s.selection.symbol);
  const decisions = useStore((s) => s.decisions);
  const positions = useStore((s) => s.positions);
  const limits = useStore((s) => s.limits);
  const open = useStore((s) => s.setOpenDecision);
  const v = coinVerdict(symbol, decisions, positions, limits);
  const { long, short, neutral, veto } = v.votes;
  const total = long + short + neutral + veto;
  const parts = [[long, "bg-up", "text-up", "за лонг"], [short, "bg-down", "text-down", "за шорт"],
    [veto, "bg-warn", "text-warn", "запрет"], [neutral, "bg-faint", "text-dim", "нейтрально"]] as const;
  return (
    <div className="m-2 p-2.5 rounded-xl border border-dash bg-tint2 text-[11.5px]">
      <div className="flex items-center gap-2">
        <b className="text-[12.5px]">{symbol.replace(/USDT$/, "")} сейчас</b>
        {v.ts && <span className="text-[10px] text-dim">{ago(v.ts)} назад</span>}
        <span className={`pill ml-auto !py-1 !px-2 !text-[11px] ${PILL[v.tone]}`}>{v.label}</span>
      </div>
      {total > 0 && <>
        <div className="flex gap-0.5 h-1.5 mt-2 mb-1">
          {parts.map(([n, bg, , l]) => n > 0 && <span key={l} className={`rounded-full ${bg}`} style={{ flex: n }} />)}
        </div>
        <div className="flex flex-wrap gap-x-3 text-[10.5px]">
          {parts.map(([n, , fg, l]) => n > 0 && <span key={l} className={fg}>{n} {l}</span>)}
        </div>
      </>}
      <div className="mt-1.5 line-clamp-4 break-words" title={v.why}>{v.lead && <b>{v.lead}: </b>}{v.why}</div>
      {v.decisionId && <button className="mt-1 text-accent hover:underline" onClick={() => open(v.decisionId)}>Открыть путь решения →</button>}
    </div>
  );
}
