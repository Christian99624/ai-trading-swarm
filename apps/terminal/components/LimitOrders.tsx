"use client";

import { useEffect, useState } from "react";
import { CoinLink } from "@/components/CoinLink";
import { api } from "@/lib/api";
import { price as fmtPrice } from "@/lib/format";
import type { LimitOrder } from "@/lib/types";

const RESTING = ["new", "partially_filled"];

const STATUS: Record<string, [string, string]> = {
  new: ["в стакане", "pill-run"], partially_filled: ["частично", "pill-run"], filled: ["исполнена", "pill-ok"],
  canceled: ["снята", "pill-off"], expired: ["истекла", "pill-off"], rejected: ["отклонена", "pill-no"],
};

const when = (iso: string | null) => iso
  ? new Date(iso).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })
  : "—";

/** Limit orders of the bots: resting in the book first, then the last two days with how each ended. */
export function LimitOrders() {
  const [rows, setRows] = useState<LimitOrder[] | null>(null);
  useEffect(() => {
    const load = () => api.limitOrders(48).then(setRows).catch(() => setRows([]));
    void load();
    const t = setInterval(load, 20_000);
    return () => clearInterval(t);
  }, []);
  if (rows === null) return <div className="px-4 pb-4 text-dim">загрузка…</div>;
  if (!rows.length) return (
    <div className="px-4 pb-4 text-dim">
      лимитных ордеров за 48 часов не было. Лимитками входят sa_msb_ob_cf, ft_binhv45, ft_adxsma_trend, donchian и
      dual_thrust: ордер ставится по цене сигнала и снимается в конце свечи, если не исполнился.
    </div>
  );
  const resting = rows.filter((r) => RESTING.includes(r.status)).length;
  return (
    <>
      <div className="px-4 pb-2 text-dim text-[12px]">в стакане сейчас: <b>{resting}</b> · всего за 48 ч: {rows.length}</div>
      <table className="grid-table">
        <thead><tr><th>Инструмент</th><th>Сторона</th><th>Стратегия</th><th>Цена лимитки</th><th>Стоп / тейк</th>
          <th>Статус</th><th>Поставлена</th><th>Действует до</th></tr></thead>
        <tbody>
          {rows.map((r) => {
            const [label, cls] = STATUS[r.status] ?? [r.status, "pill-off"];
            return (
              <tr key={r.client_order_id}>
                <td><CoinLink symbol={r.symbol} venue={r.venue} /> <span className="text-dim">{r.venue}</span></td>
                <td className={r.side === "buy" ? "text-up" : "text-down"}>{r.side === "buy" ? "LONG" : "SHORT"}</td>
                <td><span className="chip">{(r.strategy ?? "—").replace(/^(lab|agents|system):/, "")}</span></td>
                <td className="tabular-nums">{r.price ? fmtPrice(r.price) : "—"}
                  {r.status === "filled" && r.avg_price && <span className="text-dim"> · исп. {fmtPrice(r.avg_price)}</span>}</td>
                <td className="tabular-nums text-dim">{r.stop_loss ? fmtPrice(r.stop_loss) : "—"} / {r.take_profit ? fmtPrice(r.take_profit) : "—"}</td>
                <td><span className={`pill ${cls}`}>{label}</span>
                  {r.reason && <div className="text-dim text-[11px] mt-0.5 max-w-[260px]">{r.reason}</div>}</td>
                <td className="text-dim">{when(r.created_at)}</td>
                <td className="text-dim">{RESTING.includes(r.status) ? when(r.valid_until) : "—"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </>
  );
}
