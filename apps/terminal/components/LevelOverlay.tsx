"use client";

import { defaultSl, defaultTp, money, movePct, netPnlAt, pnlAt, type LevelKind } from "@/lib/levels";
import { price as fmtPrice, pnlClass, signed } from "@/lib/format";
import type { Position } from "@/lib/types";
import type { DragState, PendingLevel } from "./useLevelDrag";

/** Position box on a chart pane: stop / take with their USDT result, the live drag tooltip, save status. */
export function LevelOverlay({ position: p, mark, feeTaker, dragView, pending, confirm, cancel, saving, error,
  clearError, addLevel }: {
  position: Position; mark: number | null; feeTaker: number;
  dragView: DragState | null; pending: PendingLevel | null; confirm: () => void; cancel: () => void;
  saving: LevelKind | null; error: string | null;
  clearError: () => void; addLevel: (kind: LevelKind, price: number) => void;
}) {
  const long = p.side === "buy";
  const entry = Number(p.avg_entry);
  const sl = p.stop_loss != null ? Number(p.stop_loss) : null;
  const risk = sl != null ? Math.abs(entry - sl) : null;
  const rOf = (px: number) => (risk ? (Math.abs(px - entry) / risk) * (pnlAt(p, px) >= 0 ? 1 : -1) : null);

  const row = (kind: LevelKind) => {
    const v = kind === "sl" ? p.stop_loss : p.take_profit;
    const name = kind === "sl" ? "Стоп" : "Тейк";
    if (v == null) {
      return (
        <button className="text-dim hover:text-text underline decoration-dotted" onClick={() =>
          addLevel(kind, kind === "sl" ? defaultSl(p) : defaultTp(p))}>+ {name.toLowerCase()}</button>
      );
    }
    const px = Number(v);
    const usd = pnlAt(p, px);
    return (
      <div className="flex gap-1.5 items-baseline tabular-nums">
        <span className={kind === "sl" ? "text-down" : "text-up"}>{name}</span>
        <span>{fmtPrice(px)}</span>
        <span className={`font-semibold ${pnlClass(usd)}`}>{money(usd)} USDT</span>
        <span className="text-dim max-md:hidden">{signed(movePct(p, px))}%</span>
        {saving === kind && <span className="text-dim">сохраняю…</span>}
      </div>
    );
  };

  const tpR = p.take_profit != null ? rOf(Number(p.take_profit)) : null;
  return (
    <>
      <div className="absolute left-2 top-2 z-10 text-[10px] leading-[1.35] bg-panel/85 px-1.5 py-0.5 rounded border border-line pointer-events-auto"
        title="Линии стопа и тейка на графике можно тянуть мышкой или пальцем: после «Подтвердить» новый уровень уходит на Bybit">
        <div>
          <span className={long ? "text-up" : "text-down"}>{long ? "LONG" : "SHORT"} {p.qty}</span>{" "}
          <span className={pnlClass(p.unrealized_pnl)}>{signed(p.unrealized_pnl)} USDT</span>
        </div>
        {row("sl")}
        {row("tp")}
        {tpR != null && !pending && <div className="text-dim">тейк/стоп {tpR.toFixed(1)}R</div>}
        {pending && !dragView && <Confirm p={p} pd={pending} feeTaker={feeTaker} onOk={confirm} onCancel={cancel} />}
        {error && (
          <div className="text-down max-w-[260px]">
            {error} <button className="text-dim underline" onClick={clearError}>ок</button>
          </div>
        )}
      </div>
      {dragView && (
        <div className="absolute right-[72px] z-20 -translate-y-1/2 pointer-events-none text-[11px] bg-panel border border-line rounded px-2 py-1 shadow tabular-nums"
          style={{ top: Math.max(dragView.y, 44) }}>
          <div>
            <span className={dragView.kind === "sl" ? "text-down" : "text-up"}>
              {dragView.kind === "sl" ? "Стоп" : "Тейк"}
            </span>{" "}
            {fmtPrice(dragView.price)}
          </div>
          <div className={`font-semibold ${pnlClass(pnlAt(p, dragView.price))}`}>
            {money(pnlAt(p, dragView.price))} USDT <span className="font-normal text-dim">
              ({signed(movePct(p, dragView.price))}%)</span>
          </div>
          <div className="text-dim">
            с комиссией {money(netPnlAt(p, dragView.price, feeTaker))} USDT
            {dragView.kind === "tp" && rOf(dragView.price) != null && ` · ${rOf(dragView.price)!.toFixed(1)}R`}
          </div>
          {mark != null && <div className="text-dim">цена сейчас {fmtPrice(mark)}</div>}
        </div>
      )}
    </>
  );
}

/** The unconfirmed new level: old → new, its USDT, and the two buttons. Nothing goes to Bybit before «Подтвердить». */
function Confirm({ p, pd, feeTaker, onOk, onCancel }: {
  p: Position; pd: PendingLevel; feeTaker: number; onOk: () => void; onCancel: () => void;
}) {
  const name = pd.kind === "sl" ? "стоп" : "тейк";
  const usd = pnlAt(p, pd.price);
  return (
    <div className="mt-1 pt-1 border-t border-line space-y-1">
      <div className="tabular-nums">
        <span className="text-dim">{pd.before == null ? `Новый ${name}` : `Перенести ${name}`}</span>{" "}
        {pd.before != null && <><span className="text-dim line-through">{fmtPrice(pd.before)}</span> → </>}
        <span className="font-semibold">{fmtPrice(pd.price)}</span>{" "}
        <span className={`font-semibold ${pnlClass(usd)}`}>{money(usd)} USDT</span>
        <span className="text-dim"> · с комиссией {money(netPnlAt(p, pd.price, feeTaker))}</span>
      </div>
      <div className="flex gap-1.5">
        <button className="btn !py-0.5 !px-2 bg-accent text-white rounded" onClick={onOk}>Подтвердить</button>
        <button className="btn !py-0.5 !px-2 bg-panel2 border border-line rounded" onClick={onCancel}>Отмена</button>
        <span className="text-dim self-center max-md:hidden">Enter / Esc</span>
      </div>
    </div>
  );
}
