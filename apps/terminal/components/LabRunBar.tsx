"use client";

import { useEffect, useRef, useState } from "react";
import { Modal, useSave } from "@/components/LabLive";
import { api } from "@/lib/api";
import type { LabRun } from "@/lib/types";

const when = (s?: string | null) =>
  s ? new Date(s).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";
const span = (sec?: number) => {
  if (sec == null) return "—";
  const m = Math.round(sec / 60);
  return m < 1 ? "меньше минуты" : m < 60 ? `${m} мин` : `${Math.floor(m / 60)} ч ${m % 60} мин`;
};

/** "Запустить тест" and the state of the lab service, shown in the lab and in every "Тест <tf>" tab. */
export function LabRunBar({ onDone }: { onDone: () => void }) {
  const [run, setRun] = useState<LabRun | null>(null);
  const [asking, setAsking] = useState(false);
  const last = useRef<string | undefined>(undefined);
  const done = useRef(onDone);
  useEffect(() => { done.current = onDone; });

  const load = () => api.labRun().then((r) => {
    setRun(r);
    // a run that finished while the page is open: show its results
    if (last.current !== undefined && r.finished_at && r.finished_at !== last.current) done.current();
    last.current = r.finished_at ?? "";
  }).catch(() => {});
  const busy = run?.state === "running" || !!run?.requested;
  useEffect(() => {
    void load();
    const t = setInterval(load, busy ? 5_000 : 30_000);
    return () => clearInterval(t);
  }, [busy]);

  if (!run) return null;
  return (
    <div className="panel px-4 py-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px]">
      <button className="btn bg-accent text-white shadow-[0_6px_16px_color-mix(in_srgb,var(--color-accent)_25%,transparent)]" disabled={busy || !run.available}
        title={run.available ? "Свежие свечи Bybit, все стратегии и таймфреймы" : "Сервис лаборатории не запущен"}
        onClick={() => setAsking(true)}>{busy ? "Тест идёт…" : "▶ Запустить тест"}</button>
      {busy ? (
        <span className="flex items-center gap-2" role="status">
          <span className="inline-block w-48 h-2 bg-soft rounded-full overflow-hidden">
            <span className="bar block h-full bg-accent" style={{ width: `${run.state === "running" ? run.progress ?? 0 : 0}%` }} />
          </span>
          {run.state === "running" ? `${run.progress ?? 0}% · ${run.step ?? ""} · с ${when(run.started_at)}` : "в очереди"}
        </span>
      ) : (
        <span>
          {run.state === "never" && <span className="text-dim">новых прогонов ещё не было</span>}
          {run.state === "ok" && <><span className="text-up">✓ готово</span> {when(run.finished_at)} · занял {span(run.duration_s)}</>}
          {run.state === "error" && <span className="text-down">ошибка {when(run.finished_at)}: {run.error}</span>}
        </span>
      )}
      {!busy && !!run.added?.length && <span className="text-up">добавлены в торговлю: {run.added.join(", ")}</span>}
      <span className="text-dim ml-auto">
        {run.available ? `следующий ночной прогон: ${when(run.next_run_at)}` : "сервис лаборатории не отвечает"}</span>
      {asking && <StartDialog onClose={() => setAsking(false)} onStarted={load} minutes={run.duration_s} />}
    </div>
  );
}

function StartDialog({ onClose, onStarted, minutes }: { onClose: () => void; onStarted: () => void; minutes?: number }) {
  const { busy, err, run } = useSave(onStarted, onClose);
  return (
    <Modal title="Запустить тест лаборатории" onClose={onClose}>
      <div className="text-dim">
        Скачаются свежие свечи Bybit, и все стратегии пересчитаются на всех таймфреймах.
        {minutes ? ` Прошлый прогон занял ${span(minutes)}.` : " Это может занять больше часа."} Торговле тест не мешает.
      </div>
      <div className="text-dim">Если включено автодобавление, новые стратегии с вердиктом PASS сразу попадут в торговлю.</div>
      {err && <div className="text-down">{err}</div>}
      <div className="flex justify-end gap-2">
        <button className="btn bg-panel2 border border-line" onClick={onClose}>Отмена</button>
        <button className="btn bg-accent/15 text-accent border border-accent/40" disabled={busy}
          onClick={() => run(() => api.labStart())}>Запустить</button>
      </div>
    </Modal>
  );
}
