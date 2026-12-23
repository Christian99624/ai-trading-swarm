"use client";

/**
 * Pop-up that must be confirmed before a position change reaches the exchange: a stop / take moved on the chart or in
 * «Позиции», and a market close. Used by the chart (LevelOverlay) and the positions table (BottomTabs).
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { followerName } from "@/lib/account";
import { money, movePct, pnlAt } from "@/lib/levels";
import { price as fmtPrice, pnlClass, signed } from "@/lib/format";
import type { Position } from "@/lib/types";
import { leaving } from "@/lib/motion";

export interface LevelChange { kind: "sl" | "tp"; before: number | null; after: number | null }

export function ConfirmDialog({ title, subtitle, children, okText = "Применить", danger, onOk, onCancel,
  note = "Изменение уйдёт на биржу сразу после нажатия." }: {
  title: string; subtitle?: ReactNode; children?: ReactNode; okText?: string; danger?: boolean; note?: string;
  /** May throw: the error is shown in the dialog and it stays open. */
  onOk: () => Promise<void> | void; onCancel: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const okRef = useRef<HTMLButtonElement>(null);
  useEffect(() => { okRef.current?.focus(); }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !busy) { e.stopPropagation(); onCancel(); } };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [busy, onCancel]);
  const ok = async () => {
    setBusy(true); setErr(null);
    try { await onOk(); } catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  if (typeof document === "undefined") return null;
  return createPortal(
    <div ref={leaving} className="overlay fixed inset-0 z-[60] flex items-center justify-center bg-black/40 p-4"
      onMouseDown={(e) => { if (e.target === e.currentTarget && !busy) onCancel(); }}>
      <div className="panel w-[400px] max-w-full p-5 space-y-3 shadow-2xl text-[13px]" role="dialog" aria-modal>
        <div>
          <div className="text-[17px] font-extrabold tracking-[-0.02em]">{title}</div>
          {subtitle && <div className="text-dim mt-0.5">{subtitle}</div>}
        </div>
        {children}
        {err && <div className="text-down">Не получилось: {err}</div>}
        <div className="flex gap-2 justify-end pt-1">
          <button className="btn bg-panel2 border border-line px-3" disabled={busy} onClick={onCancel}>Отмена</button>
          <button ref={okRef} className={`btn px-3 text-white ${danger ? "bg-down" : "bg-accent"}`} disabled={busy}
            onClick={ok}>{busy ? "Отправляю…" : okText}</button>
        </div>
        <div className="text-dim text-[11px]">{note}</div>
      </div>
    </div>,
    document.body,
  );
}

/** One row per changed level: old → new price, and what closing there would give in USDT. */
export function LevelChanges({ p, changes }: { p: Position; changes: LevelChange[] }) {
  return (
    <div className="space-y-1.5 tabular-nums">
      {changes.map((c) => {
        const name = c.kind === "sl" ? "Стоп" : "Тейк";
        const usd = c.after != null ? pnlAt(p, c.after) : null;
        return (
          <div key={c.kind} className="flex flex-wrap gap-x-2 items-baseline border border-line rounded px-2.5 py-1.5">
            <span className={`font-bold ${c.kind === "sl" ? "text-down" : "text-up"}`}>{name}</span>
            <span className="text-dim line-through">{c.before != null ? fmtPrice(c.before) : "нет"}</span>
            <span>→</span>
            <span className="font-semibold">{c.after != null ? fmtPrice(c.after) : "убрать"}</span>
            {usd != null && <span className={`ml-auto font-semibold ${pnlClass(usd)}`}>{money(usd)} USDT</span>}
            {c.after != null && <span className="text-dim w-full text-[11.5px]">
              {signed(movePct(p, c.after))}% от входа {fmtPrice(p.avg_entry)}
              {c.before != null && `, было ${money(pnlAt(p, c.before))} USDT`}
            </span>}
          </div>
        );
      })}
    </div>
  );
}

export function PositionLine({ p }: { p: Position }) {
  return (
    <span>
      {followerName(p) && <b className="text-accent">{followerName(p)} · </b>}
      <b>{p.symbol.replace(/USDT$/, "")}</b>{" "}
      <span className={p.side === "buy" ? "text-up" : "text-down"}>{p.side === "buy" ? "LONG" : "SHORT"}</span>{" "}
      {p.qty} · вход {fmtPrice(p.avg_entry)}
    </span>
  );
}
