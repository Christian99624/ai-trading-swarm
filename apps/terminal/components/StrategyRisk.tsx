"use client";

import { api } from "@/lib/api";
import { signed } from "@/lib/format";
import type { RiskShare, StrategyInfo } from "@/lib/types";
import { Modal, useSave } from "./LabLive";

const LABEL: Record<RiskShare["status"], string> = {
  full: "обычный риск", trial: "испытание", failed: "испытание не пройдено", weak: "слабый тест", owner: "полный, вручную",
  setup: "доля сетапа",
};
const pct = (v: number) => `${v.toLocaleString("en-US", { maximumFractionDigits: 2 })}%`;
const cut = (r: RiskShare) => r.status === "trial" || r.status === "failed" || r.status === "weak";

function TrialBar({ r }: { r: RiskShare }) {
  return (
    <div role="progressbar" aria-label="Испытательный срок" aria-valuenow={r.n} aria-valuemax={r.need}
      className="h-1 rounded-full bg-edge overflow-hidden">
      <div className="h-full rounded-full bg-accent" style={{ width: `${Math.min(100, (r.n / r.need) * 100)}%` }} />
    </div>
  );
}

/** Cell of the strategies table: risk per trade in % of the account and why it is that size. */
export function RiskCell({ r, onOpen }: { r: RiskShare; onOpen: () => void }) {
  return (
    <button onClick={onOpen} title={r.reason} className="text-left hover:text-accent min-w-[112px] block">
      <span className="tabular-nums font-semibold">{pct(r.account_pct)}</span>{" "}
      <span className={cut(r) ? "text-warn" : "text-dim"}>
        {LABEL[r.status]}{r.status === "trial" && ` ${r.n}/${r.need}`}
      </span>
      {r.status === "trial" && <TrialBar r={r} />}
    </button>
  );
}

const Row = ({ k, v }: { k: string; v: string }) => (
  <div className="flex justify-between gap-3"><span className="text-dim">{k}</span><span className="tabular-nums font-semibold">{v}</span></div>
);

export function RiskDialog({ s, onDone, onClose }: { s: StrategyInfo; onDone: () => void; onClose: () => void }) {
  const { busy, err, run } = useSave(onDone, onClose);
  const r = s.risk;
  const code = s.code.replace("lab:", "");
  const full = r.share > 0 ? (r.account_pct / r.share) * r.base : 0;
  return (
    <Modal title={`Риск: ${s.name}`} onClose={onClose}>
      <div className="flex items-baseline gap-2">
        <span className="text-[24px] font-extrabold tabular-nums tracking-[-0.02em]">{pct(r.account_pct)}</span>
        <span className="text-dim">счёта на сделку, {LABEL[r.status]}</span>
      </div>
      {r.status === "trial" && (<>
        <TrialBar r={r} />
        <div className="text-dim">Новая стратегия торгует с четвертью риска, пока не закроет {r.need} сделок. Сейчас {r.n}.
          Дальше полный риск ({pct(full)}), если в среднем она приносит {r.pass_r > 0 ? `не меньше ${signed(r.pass_r, 2)}R за сделку, это половина результата теста` : "больше нуля"}.</div>
      </>)}
      {r.status === "failed" && <div className="text-dim">За {r.n} сделок стратегия не показала нужного результата, поэтому риск остаётся
        четвертью. Проверка идёт после каждой сделки: когда среднее дойдёт до {signed(r.pass_r, 2)}R, риск вернётся к {pct(full)}.</div>}
      {r.status === "weak" && <div className="text-dim">В тесте на истории прибыль стратегии не отличается от нуля, поэтому она торгует с четвертью
        риска. Это пересчитывается после каждого ночного прогона лаборатории.</div>}
      {r.status === "full" && <div className="text-dim">Стратегия торгует со своей обычной долей: {r.reason}.</div>}
      {r.status === "owner" && <div className="text-dim">Вы включили полный риск сами. Испытательный срок и качество теста не учитываются.</div>}
      {r.status === "setup" && <div className="text-dim">У сетапов агентов постоянная доля: {pct(r.share * 100)} от риска счёта на сделку.</div>}
      {s.source === "lab" && (
        <div className="bg-panel2 rounded-lg p-2 space-y-1">
          <Row k="Среднее в тесте" v={r.test_r === null ? "нет данных" : `${signed(r.test_r, 2)}R`} />
          <Row k="Среднее на демо" v={r.avg_r === null ? "сделок ещё нет" : `${signed(r.avg_r, 2)}R, сделок ${r.n}`} />
        </div>
      )}
      <div className="text-dim">Если уже открыты похожие сделки в ту же сторону, новая будет ещё меньше. На Hyperliquid и пропе действует та же
        доля от риска, который задан для этих счетов.</div>
      {err && <div className="text-down">{err}</div>}
      <div className="flex justify-end gap-2">
        {s.source === "lab" && cut(r) && r.base > r.share && (
          <button className="btn bg-panel2 border border-line" disabled={busy} onClick={() => run(() => api.labRisk(code, true))}>
            Дать полный риск {pct(full)}</button>
        )}
        {r.status === "owner" && (
          <button className="btn bg-panel2 border border-line" disabled={busy} onClick={() => run(() => api.labRisk(code, false))}>
            Вернуть автоматический</button>
        )}
        <button className="btn bg-accent text-white" onClick={onClose}>Готово</button>
      </div>
    </Modal>
  );
}
