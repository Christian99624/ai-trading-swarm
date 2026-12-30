"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { notifyApi, type OfflineAccount, type StopAllResult, type StopPreview } from "@/lib/notify";
import { useStore } from "@/lib/store";
import { leaving } from "@/lib/motion";

const EXCHANGE = { demo: "Bybit (демо)", prop: "Bybit (проп)", hyperliquid: "Hyperliquid" };
const names = (offline: OfflineAccount[]) => offline.map((a) => EXCHANGE[a]).join(", ");

/** «Стоп всё»: one press closes every position at market, cancels resting limits and stops new entries.
 *  While trading is stopped the same place shows «Возобновить». */
export function StopAll() {
  const kill = useStore((s) => s.kill);
  const refreshStatus = useStore((s) => s.refreshStatus);
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<StopPreview | null>(null);
  const [busy, setBusy] = useState<"" | "all" | "entries" | "resume">("");
  const [result, setResult] = useState<StopAllResult | null>(null);
  const [error, setError] = useState("");

  async function openDialog() {
    setOpen(true); setResult(null); setError(""); setPreview(null);
    try { setPreview(await notifyApi.stopPreview()); } catch (e) { setError(String((e as Error).message)); }
  }

  async function stopAll() {
    setBusy("all"); setError("");
    try { setResult(await notifyApi.stopAll()); } catch (e) { setError(String((e as Error).message)); }
    setBusy(""); await refreshStatus();
  }

  async function stopEntries() {
    setBusy("entries"); setError("");
    try { await api.kill(false); setOpen(false); } catch (e) { setError(String((e as Error).message)); }
    setBusy(""); await refreshStatus();
  }

  async function resume() {
    setBusy("resume");
    try { await api.resume(); } finally { setBusy(""); await refreshStatus(); }
  }

  const left = result ? result.positions_left + result.orders_left + result.prop_left + result.hyperliquid_left : 0;

  return (
    <>
      {kill?.on && (
        <button onClick={resume} disabled={busy === "resume"} title={kill.reason}
          className="btn bg-warn text-white text-[12px] whitespace-nowrap max-md:px-2 max-md:text-[10px]">
          ▶ Возобновить<span className="max-md:hidden"> торговлю</span>
        </button>
      )}
      <button onClick={openDialog} title="Закрыть все позиции, снять лимитки и остановить новые входы"
        className="btn bg-down text-white text-[12px] whitespace-nowrap max-md:px-2 max-md:text-[10px]">
        ■ Стоп всё
      </button>

      {open && (
        <div ref={leaving} className="overlay fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4" onClick={() => !busy && setOpen(false)}>
          <div className="panel w-[420px] max-w-full p-5 space-y-4 shadow-2xl" onClick={(e) => e.stopPropagation()} role="dialog" aria-modal>
            {!result ? (
              <>
                <div>
                  <div className="text-[18px] font-extrabold tracking-[-0.02em]">Остановить всё?</div>
                  <div className="text-[13px] text-dim mt-1">Сработает сразу на всех счетах роя.</div>
                </div>
                <ul className="text-[13px] space-y-1.5">
                  <li className="flex gap-2"><span className="text-down font-bold">1</span>
                    Закрыть по рынку позиции на демо: <b className="tabular-nums">{preview ? preview.positions : "…"}</b></li>
                  {!!preview?.prop && <li className="flex gap-2"><span className="text-down font-bold">+</span>
                    <span>Закрыть все сделки на пропе, и ручные тоже: <b className="tabular-nums">{preview.prop}</b></span></li>}
                  {!!preview?.hyperliquid && <li className="flex gap-2"><span className="text-down font-bold">+</span>
                    <span>Закрыть все сделки роя на Hyperliquid, реальные деньги: <b className="tabular-nums">{preview.hyperliquid}</b></span></li>}
                  <li className="flex gap-2"><span className="text-down font-bold">2</span>
                    Снять лимитные ордера: <b className="tabular-nums">{preview ? preview.orders : "…"}</b></li>
                  <li className="flex gap-2"><span className="text-down font-bold">3</span>
                    {kill?.on ? "Новые входы уже запрещены и останутся запрещены" : "Запретить новые входы, пока не нажмёте «Возобновить»"}</li>
                </ul>
                {!!preview?.offline.length && <div className="text-[12px] text-down">Нет связи с {names(preview.offline)}: что там открыто
                  сейчас, не видно, и закрыть сразу не получится. Стопы остаются на бирже.</div>}
                {error && <div className="text-[12px] text-down">{error}</div>}
                <div className="space-y-2">
                  <button className="btn bg-down text-white w-full py-2.5" disabled={!!busy} onClick={stopAll}>
                    {busy === "all" ? "Закрываю…" : "Да, закрыть всё и остановить"}
                  </button>
                  {!kill?.on && <button className="btn border border-line bg-panel w-full" disabled={!!busy} onClick={stopEntries}>
                    {busy === "entries" ? "Останавливаю…" : "Только запретить новые входы"}
                  </button>}
                  <button className="btn text-dim w-full" disabled={!!busy} onClick={() => setOpen(false)}>Отмена</button>
                </div>
              </>
            ) : (
              <>
                <div className="text-[18px] font-extrabold tracking-[-0.02em]">{left || result.offline.length ? "Остановлено, но не всё закрылось" : "Всё остановлено"}</div>
                <ul className="text-[13px] space-y-1.5 tabular-nums">
                  <li>Демо: закрыто {result.positions_before - result.positions_left} из {result.positions_before}</li>
                  {result.prop_before > 0 && <li>Проп: закрыто {result.prop_before - result.prop_left} из {result.prop_before}</li>}
                  {result.hyperliquid_before > 0 && <li>Hyperliquid: закрыто {result.hyperliquid_before - result.hyperliquid_left} из {result.hyperliquid_before}</li>}
                  <li>Лимитки: снято {result.orders_before - result.orders_left} из {result.orders_before}</li>
                  <li>Новые входы запрещены</li>
                </ul>
                {!!result.offline.length && <div className="text-[12px] text-down">Нет связи с {names(result.offline)}: закрылись ли там позиции,
                  не видно. Когда связь вернётся, проверьте их и при необходимости нажмите «Стоп всё» ещё раз.</div>}
                {left > 0 && <div className="text-[12px] text-warn">
                  Остальное ещё закрывается или биржа не ответила. Проверьте позиции этого счёта через минуту; при необходимости нажмите «Стоп всё» ещё раз.
                </div>}
                <button className="btn bg-accent text-white w-full" onClick={() => setOpen(false)}>Готово</button>
              </>
            )}
          </div>
        </div>
      )}
    </>
  );
}
