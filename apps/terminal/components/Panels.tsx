"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { num, price as fmtPrice } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { Book } from "@/lib/types";
import { hub } from "@/lib/ws";

export function OrderBookPanel() {
  const sel = useStore((s) => s.selection);
  const [book, setBook] = useState<Book | null>(null);
  useEffect(() => {
    setBook(null);
    api.book(sel.venue, sel.symbol).then(setBook).catch(() => {});
    return hub.subscribe([`market.book.${sel.venue}:${sel.symbol}`], (_c, b) => setBook(b));
  }, [sel.venue, sel.symbol]);

  const rows = 10;
  const asks = (book?.asks ?? []).slice(0, rows).reverse();
  const bids = (book?.bids ?? []).slice(0, rows);
  const max = Math.max(1, ...[...asks, ...bids].map((l) => Number(l.qty)));
  const spread = book?.asks[0] && book?.bids[0] ? Number(book.asks[0].price) - Number(book.bids[0].price) : null;

  const Row = ({ p, q, side }: { p: string; q: string; side: "ask" | "bid" }) => (
    <div className="relative flex justify-between px-2 tabular-nums text-[11px] leading-[17px]">
      <div className={`absolute inset-y-0 right-0 ${side === "ask" ? "bg-down/15" : "bg-up/15"}`}
        style={{ width: `${(Number(q) / max) * 100}%` }} />
      <span className={`relative ${side === "ask" ? "text-down" : "text-up"}`}>{fmtPrice(p)}</span>
      <span className="relative">{num(q, 3)}</span>
    </div>
  );

  return (
    <div className="panel">
      <div className="panel-title">Стакан · {sel.symbol}</div>
      {!book ? <div className="p-3 text-dim text-[11px]">нет живого стакана</div> : (
        <div className="py-1">
          {asks.map((l) => <Row key={"a" + l.price} p={l.price} q={l.qty} side="ask" />)}
          <div className="text-center text-[10px] text-dim py-0.5 border-y border-line my-0.5">
            спред {spread !== null ? fmtPrice(spread) : "—"}
          </div>
          {bids.map((l) => <Row key={"b" + l.price} p={l.price} q={l.qty} side="bid" />)}
        </div>
      )}
    </div>
  );
}

export function EventLog() {
  const log = useStore((s) => s.log);
  const tone = { up: "text-up", down: "text-down", warn: "text-warn", dim: "text-dim" } as const;
  return (
    <div className="panel flex flex-col min-h-0 flex-1 max-md:flex-none max-md:h-80">
      <div className="panel-title">Журнал событий</div>
      <div className="overflow-auto flex-1 min-h-0 py-1">
        {log.length === 0 && <div className="px-2 text-dim text-[11px]">событий пока нет</div>}
        {log.map((e) => (
          <div key={e.id} className="flex gap-2 px-2 text-[11px] leading-[18px]">
            <span className="text-dim tabular-nums">{new Date(e.ts).toLocaleTimeString("en-GB")}</span>
            <span className={`px-1 rounded text-[9px] uppercase self-center ${e.kind === "risk" ? "bg-warn/20 text-warn" : e.kind === "order" ? "bg-accent/20 text-accent" : e.kind === "agent" ? "bg-up/15 text-up" : e.kind === "bot" ? "bg-accent/10 text-dim" : "bg-line text-dim"}`}>{e.kind}</span>
            <span className={tone[e.tone]}>{e.text}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

/** Terminal side rail: agents, order book and event log as tabs instead of a tall stack; proposals stay on top. */
export function SideRail({ agents, proposals, log }: { agents: React.ReactNode; proposals: React.ReactNode; log: React.ReactNode }) {
  const [tab, setTab] = useState<"agents" | "book" | "log">("agents");
  const logCount = useStore((s) => s.log.length);
  return (
    <div className="flex flex-col gap-3 min-h-0 h-full max-md:h-auto">
      {proposals}
      <div className="panel flex flex-col min-h-0 flex-1 overflow-hidden max-md:flex-none">
        <div className="flex border-b border-line px-2 shrink-0">
          {([["agents", "Агенты"], ["book", "Стакан"], ["log", "Журнал"]] as const).map(([k, l]) => (
            <button key={k} className="tab flex items-center gap-1.5" data-active={tab === k} onClick={() => setTab(k)}>
              {l}{k === "log" && logCount > 0 && <span className="text-[10.5px] rounded-full px-1.5 bg-[#f2f4f8] text-dim">{logCount}</span>}
            </button>
          ))}
        </div>
        <div className="embed flex-1 min-h-0 overflow-auto flex flex-col">
          {tab === "agents" && agents}
          {tab === "book" && <OrderBookPanel />}
          {tab === "log" && log}
        </div>
      </div>
    </div>
  );
}
