"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { num, pnlClass, price as fmtPrice, signed, time } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { MarketPulse, TapeTrade } from "@/lib/types";
import { hub } from "@/lib/ws";

const ROWS = 40;

/** 1 234 567 → «1.23 млн». */
function usd(v: number): string {
  return v >= 1e6 ? `${num(v / 1e6, 2)} млн` : v >= 1e3 ? `${num(v / 1e3, 1)} тыс` : num(v, 0);
}

/** Funding, open interest and liquidations of the selected coin. */
export function MarketPulsePanel() {
  const { venue, symbol } = useStore((s) => s.selection);
  const [p, setP] = useState<MarketPulse | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let alive = true;
    const load = () => api.pulse(venue, symbol).then((x) => { if (alive) { setP(x); setFailed(false); } })
      .catch(() => { if (alive) { setP(null); setFailed(true); } });
    void load();
    const t = setInterval(load, 15_000);
    return () => { alive = false; clearInterval(t); };
  }, [venue, symbol]);
  const funding = p?.funding_rate != null ? Number(p.funding_rate) * 100 : null;
  const oi = p?.oi_change_1h != null ? p.oi_change_1h * 100 : null;
  const cell = "bg-panel2 rounded-lg px-2 py-1.5 min-w-0";
  return (
    <div className="border-t border-line">
      <div className="panel-title">Рынок {failed && <span className="ml-auto text-[10px] font-normal text-dim">данных нет</span>}</div>
      <div className="grid grid-cols-2 gap-1.5 p-2 text-[10.5px] text-dim">
        <div className={cell} title="Ставка, которую лонги платят шортам (плюс) или шорты лонгам (минус)">
          Фандинг<div className="tabular-nums text-[11.5px] text-text">{funding === null ? "—" : `${signed(funding, 4)}%`}</div>
        </div>
        <div className={cell} title={p?.open_interest ? `Сейчас открыто ${num(p.open_interest, 0)} монет` : undefined}>
          Открытый интерес, 1ч<div className={`tabular-nums text-[11.5px] ${pnlClass(oi)}`}>{oi === null ? "—" : `${signed(oi)}%`}</div>
        </div>
        <div className={cell} title="Принудительно закрытые лонги за последний час, USDT">
          Ликвидации лонгов, 1ч<div className="tabular-nums text-[11.5px] text-down">{p ? usd(p.liq_long_1h) : "—"}</div>
        </div>
        <div className={cell} title="Принудительно закрытые шорты за последний час, USDT">
          Ликвидации шортов, 1ч<div className="tabular-nums text-[11.5px] text-up">{p ? usd(p.liq_short_1h) : "—"}</div>
        </div>
      </div>
    </div>
  );
}

/** Live trades of the selected coin, newest on top. Drawn 4 times a second however fast they come. */
export function TradeTape() {
  const { venue, symbol } = useStore((s) => s.selection);
  const [rows, setRows] = useState<TapeTrade[]>([]);
  useEffect(() => {
    let fresh: TapeTrade[] = [];
    setRows([]);
    const off = hub.subscribe([`market.trades.${venue}:${symbol}`], (_c, t: TapeTrade) => { fresh.unshift(t); });
    const t = setInterval(() => {
      if (!fresh.length) return;
      const add = fresh;
      fresh = [];
      setRows((old) => [...add, ...old].slice(0, ROWS));
    }, 250);
    return () => { off(); clearInterval(t); };
  }, [venue, symbol]);
  return (
    <div className="border-t border-line">
      <div className="panel-title">Лента сделок
        <span className="ml-auto text-[10px] font-normal text-dim"
          title="Крупная сделка: от 50 тыс. USDT на BTC и ETH, от 10 тыс. на остальных монетах. Мелкие показаны выборочно.">крупные выделены</span>
      </div>
      <div className="py-1">
        {rows.length === 0 && <div className="px-2 text-dim text-[11px]">жду сделок…</div>}
        {rows.map((t, i) => (
          <div key={`${t.trade_id}:${rows.length - i}`} className={`grid grid-cols-[62px_1fr_auto] gap-2 px-2 tabular-nums text-[11px] leading-[17px] ${t.big ? "bg-tint font-bold" : ""}`}>
            <span className="text-dim">{time(t.ts)}</span>
            <span className={t.side === "buy" ? "text-up" : "text-down"}>{fmtPrice(t.price)}</span>
            <span>{t.big ? `${usd(Number(t.price) * Number(t.qty))} USDT` : num(t.qty, 3)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}
