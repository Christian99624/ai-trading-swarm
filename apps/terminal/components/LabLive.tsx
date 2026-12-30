"use client";

import { useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import type { LabStrategy } from "@/lib/types";
import { leaving } from "@/lib/motion";

/** Coins the lab tested (LAB_SYMBOLS on the server, which checks the choice again). */
/** Fallback coin list until the server's LAB_SYMBOLS arrive from /lab/results. */
export const LAB_COINS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "LTCUSDT", "ZECUSDT", "LINKUSDT", "TAOUSDT", "HYPEUSDT"];

export function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  return (
    <div ref={leaving} className="overlay fixed inset-0 z-50 bg-[#0f172955] backdrop-blur-[3px] flex items-center justify-center p-3" onClick={onClose}>
      <div role="dialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}
        className="bg-panel border border-line rounded p-3 w-[460px] max-w-full space-y-2 text-[12px]">
        <div className="text-[13px]">{title}</div>
        {children}
      </div>
    </div>
  );
}

export function useSave(onDone: () => void, onClose: () => void) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const run = async (f: () => Promise<unknown>) => {
    setBusy(true); setErr(null);
    try { await f(); onDone(); onClose(); } catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  return { busy, err, run };
}

/** Confirm adding a lab strategy to trading, or change the coins of one that already trades. */
export function LabLiveDialog({ code, name, verdict, reasons, timeframe, all, initial, risk, perSymbol, editing, noStop, note,
  onSave, onDone, onClose }: {
  code: string; name: string; verdict: LabStrategy["verdict"] | null; reasons: string[]; timeframe: string; noStop?: boolean; note?: string;
  all: string[]; initial: string[]; risk?: number; perSymbol?: LabStrategy["per_symbol"]; editing?: boolean;
  onSave: (symbols: string[]) => Promise<unknown>; onDone: () => void; onClose: () => void;
}) {
  const [syms, setSyms] = useState<string[]>(initial);
  const { busy, err, run } = useSave(onDone, onClose);
  const cls = verdict === "PASS" ? "text-up" : verdict === "REJECT" ? "text-down" : "text-accent";
  return (
    <Modal title={editing ? `Монеты: ${name}` : `Добавить в торговлю: ${name}`} onClose={onClose}>
      <div className="text-dim">
        {code} · {timeframe}{verdict && <> · вердикт <span className={cls}>{verdict}</span></>}
        {risk != null && <> · риск {(risk * 100).toFixed(0)}% счёта на сделку</>}
      </div>
      {note && !editing && <div className="border border-accent/40 bg-tint2 rounded p-2">{note}</div>}
      {verdict === "REJECT" && !editing && (
        <div className="border border-down/50 bg-down/10 text-down rounded p-2">
          Стратегия не прошла отбор лаборатории{reasons.length ? `: ${reasons.join("; ")}` : ""}. Высок риск, что она будет терять
          деньги. Включить можно.
        </div>
      )}
      {!editing && (
        <div className="border border-accent/40 bg-accent/5 rounded p-2">
          <b>Испытательный срок.</b> Первые 30 сделок пройдут с четвертью риска. Полный риск стратегия получит, если в среднем
          покажет хотя бы половину результата теста. Включить его раньше можно во вкладке «Стратегии».
        </div>
      )}
      {noStop && !editing && (
        <div className="text-dim">У стратегии нет стопа: в торговлю пойдёт её вариант со стопом 3 ATR ({code}_stop), те же входы и выходы.</div>
      )}
      {verdict === "WATCH" && !editing && (
        <div className="text-dim">WATCH: прошла отбор на 2024+, но не все условия PASS{reasons.length ? `: ${reasons.join("; ")}` : ""}.</div>
      )}
      <div className="flex flex-wrap gap-1">
        {all.map((s) => {
          const on = syms.includes(s);
          const o = perSymbol?.[s]?.out_of_sample;
          return (
            <button key={s} aria-pressed={on} title={o ? `в тесте 2024+: ${o.trades} сделок, ${(o.return_pct * 100).toFixed(1)}%` : ""}
              className={`btn border !py-1 ${on ? "border-accent text-accent" : "border-line text-dim"}`}
              onClick={() => setSyms(on ? syms.filter((x) => x !== s) : [...syms, s])}>{s.replace("USDT", "")}</button>
          );
        })}
      </div>
      {!editing && <div className="text-dim">Отмечены монеты, где стратегия была в плюсе в тесте 2024+. Если таких нет, отмечены все.</div>}
      {err && <div className="text-down">{err}</div>}
      <div className="flex justify-end gap-2">
        <button className="btn bg-panel2 border border-line" onClick={onClose}>Отмена</button>
        <button className="btn bg-up/20 text-up border border-up/40" disabled={busy || syms.length === 0}
          onClick={() => run(() => onSave(syms))}>{editing ? "Сохранить" : "Добавить"}</button>
      </div>
    </Modal>
  );
}

export function RemoveLabDialog({ code, name, onDone, onClose }: {
  code: string; name: string; onDone: () => void; onClose: () => void;
}) {
  const { busy, err, run } = useSave(onDone, onClose);
  return (
    <Modal title={`Убрать из торговли: ${name}`} onClose={onClose}>
      <div className="text-dim">
        Новых сделок по {code} не будет. Открытая позиция останется со своим стопом и тейком и закроется по правилам стратегии.
        Вернуть можно кнопкой «+» в Лаборатории.
      </div>
      {err && <div className="text-down">{err}</div>}
      <div className="flex justify-end gap-2">
        <button className="btn bg-panel2 border border-line" onClick={onClose}>Отмена</button>
        <button className="btn bg-down/20 text-down border border-down/40" disabled={busy}
          onClick={() => run(() => api.labRemove(code))}>Убрать</button>
      </div>
    </Modal>
  );
}

export function AutoAddSwitch({ on, onChange }: { on: boolean; onChange: () => void }) {
  const [busy, setBusy] = useState(false);
  return (
    <label className="inline-flex items-center gap-2 cursor-pointer font-semibold" title="Действует для новых прогонов лаборатории">
      <input type="checkbox" className="sr-only peer" checked={on} disabled={busy} onChange={async () => {
        setBusy(true);
        try { await api.labAutoAdd(!on); onChange(); } catch { /* the switch keeps its state */ } finally { setBusy(false); }
      }} />
      <span aria-hidden className={`relative w-8 h-[18px] rounded-full transition-colors ${on ? "bg-accent" : "bg-edge"}`}>
        <span className={`absolute top-[2px] w-[14px] h-[14px] rounded-full bg-white shadow left-[2px] transition-transform ${on ? "translate-x-[14px]" : ""}`} />
      </span>
      Автодобавлять PASS
    </label>
  );
}
