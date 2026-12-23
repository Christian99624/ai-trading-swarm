"use client";

import { useEffect, useState } from "react";
import { AutoAddSwitch, LAB_COINS, LabLiveDialog, RemoveLabDialog } from "@/components/LabLive";
import { verdictPill } from "@/components/Lab";
import { RiskCell, RiskDialog } from "@/components/StrategyRisk";
import { api } from "@/lib/api";
import { ago, num, pnlClass, price as fmtPrice, signed } from "@/lib/format";
import { useStore } from "@/lib/store";
import type { DecisionDetail, NewsFeed, Stance, StrategyInfo } from "@/lib/types";
import { leaving } from "@/lib/motion";

const STANCE: Record<Stance, { label: string; cls: string }> = {
  long: { label: "LONG", cls: "text-up" },
  short: { label: "SHORT", cls: "text-down" },
  neutral: { label: "NEUTRAL", cls: "text-dim" },
  block: { label: "VETO", cls: "text-warn" },
  info: { label: "INFO", cls: "text-text" },
};

const SHORT_NAME: Record<string, string> = {
  market_analyst: "MA", entry: "EN", scalper: "SC", news: "NW", hedge: "HG", strategy: "ST", risk_manager: "RM",
  exit: "EX", orchestrator: "OR",
};

const STATUS: Record<string, string> = {
  no_trade: "нет сделки", proposed: "предложено", awaiting_user: "ждёт", submitted: "отправлено",
  executed: "в позиции", open: "в работе", rejected: "отклонено", expired: "истекло", closed: "закрыто",
};
const STATUS_PILL: Record<string, { cls: string; icon: string }> = {
  no_trade: { cls: "pill-off", icon: "·" }, proposed: { cls: "pill-wait", icon: "◔" }, awaiting_user: { cls: "pill-wait", icon: "◔" },
  submitted: { cls: "pill-run", icon: "◌" }, executed: { cls: "pill-run", icon: "◌" }, open: { cls: "pill-run", icon: "◌" }, closed: { cls: "pill-ok", icon: "✓" },
  rejected: { cls: "pill-no", icon: "✕" }, expired: { cls: "pill-off", icon: "◷" },
};

/** Decision status as a block-explorer pill: purple in progress, green done, white waiting, red refused. */
export function StatusPill({ status }: { status: string }) {
  const p = STATUS_PILL[status] ?? { cls: "pill-off", icon: "·" };
  return <span className={`pill ${p.cls}`}><span aria-hidden>{p.icon}</span>{STATUS[status] ?? status}</span>;
}

// ---- sidebar: Agent Control Center ----------------------------------------------------

export function AgentsPanel() {
  const agents = useStore((s) => s.agents);
  const st = useStore((s) => s.agentSettings);
  const kill = useStore((s) => s.kill);
  const refreshAgents = useStore((s) => s.refreshAgents);
  const [err, setErr] = useState<string | null>(null);

  async function act(fn: () => Promise<unknown>) {
    try { await fn(); setErr(null); await refreshAgents(); } catch (e) { setErr((e as Error).message); }
  }

  const running = !!st?.enabled && !kill?.on;
  return (
    <div className="panel">
      <div className="panel-title">
        Агенты
        <span className="ml-auto normal-case tracking-normal flex gap-1">
          <button className={`btn !px-1.5 !py-0 text-[10px] ${st?.enabled ? "bg-up/20 text-up" : "bg-line text-dim"}`}
            onClick={() => act(() => api.putAgentSettings({ enabled: !st?.enabled }))}>
            {st?.enabled ? "ON" : "OFF"}
          </button>
          <button className="btn !px-1.5 !py-0 text-[10px] bg-accent/20 text-accent"
            title="Auto: ордера агентов сразу идут в Risk Engine. Semi: каждое предложение ждёт подтверждения."
            onClick={() => act(() => api.putAgentSettings({ approval: st?.approval === "auto" ? "manual" : "auto" }))}>
            {st?.approval === "auto" ? "AUTO" : "SEMI"}
          </button>
        </span>
      </div>
      {st && (
        <div className="px-2 pt-1 text-[10px] text-dim flex gap-2">
          <span>{st.venue} · {st.timeframe}</span>
          <span className="ml-auto" title={st.llm.configured ? st.llm.model : "ключ Claude не задан: агенты работают на коде"}>
            LLM {st.llm.configured ? `$${num(st.llm.spent_today_usd, 2)} / $${num(st.llm.daily_budget_usd, 0)}` : "выкл"}
          </span>
        </div>
      )}
      <div className="py-1">
        {agents.length === 0 && <div className="px-2 text-dim text-[11px]">сервис агентов не запущен</div>}
        {agents.map((a) => {
          const on = a.enabled && running;
          const last = a.last;
          const fresh = last && Date.now() - new Date(last.ts).getTime() < 15 * 60_000;
          const locked = a.code === "risk_manager" || a.code === "orchestrator";
          return (
            <div key={a.code} className="group flex items-center gap-2 px-2 py-[3px] text-[11px]"
              title={`${a.role}${last ? `\n\nПоследнее: ${last.rationale}` : ""}`}>
              <span className={`w-1.5 h-1.5 rounded-full ${on ? (fresh ? "bg-up live-dot" : "bg-up") : a.enabled ? "bg-warn" : "bg-line"}`} />
              <span className={a.enabled ? "" : "text-dim line-through"}>{a.name}</span>
              {a.llm_enabled && <span className="text-[9px] px-1 rounded bg-accent/15 text-accent">LLM</span>}
              <span className="ml-auto text-[10px] truncate max-w-[110px]">
                {last ? <><span className={STANCE[last.stance].cls}>{STANCE[last.stance].label}</span>
                  <span className="text-dim"> {ago(last.ts)}</span></> : <span className="text-dim">—</span>}
              </span>
              {!locked && (
                <button className="hidden group-hover:inline text-[10px] text-dim hover:text-text"
                  onClick={() => act(() => api.patchAgent(a.code, { enabled: !a.enabled }))}>
                  {a.enabled ? "выкл" : "вкл"}
                </button>
              )}
            </div>
          );
        })}
      </div>
      {err && <div className="px-2 pb-1 text-down text-[10px]">{err}</div>}
    </div>
  );
}

// ---- sidebar: Semi-Auto proposals --------------------------------------------------------

export function ProposalsPanel() {
  const proposals = useStore((s) => s.proposals);
  const setOpen = useStore((s) => s.setOpenDecision);
  const [, tick] = useState(0);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    const t = setInterval(() => tick((x) => x + 1), 1000);
    return () => clearInterval(t);
  }, []);
  const live = proposals.filter((p) => new Date(p.expires_at).getTime() > Date.now());
  if (live.length === 0) return null;

  async function act(fn: () => Promise<unknown>) {
    try { await fn(); setErr(null); } catch (e) { setErr((e as Error).message); }
  }

  return (
    <div className="panel ring-1 ring-accent/60">
      <div className="panel-title text-accent">Предложения агентов ({live.length})</div>
      {live.map((p) => {
        const left = Math.max(0, Math.round((new Date(p.expires_at).getTime() - Date.now()) / 1000));
        const long = p.side === "buy";
        return (
          <div key={p.id} className="px-2 py-1.5 border-b border-line text-[11px] space-y-1">
            <div className="flex items-center gap-2">
              <span className={`font-semibold ${long ? "text-up" : "text-down"}`}>{long ? "LONG" : "SHORT"}</span>
              <span>{p.symbol}</span>
              <span className="text-dim">{p.strategy}</span>
              <span className="ml-auto text-dim tabular-nums">{left}с</span>
            </div>
            <div className="grid grid-cols-4 gap-1 tabular-nums text-[10px]">
              <span><span className="text-dim">qty </span>{num(p.qty, 4)}</span>
              <span><span className="text-dim">вх </span>{fmtPrice(p.entry)}</span>
              <span className="text-down"><span className="text-dim">SL </span>{fmtPrice(p.stop_loss)}</span>
              <span className="text-up"><span className="text-dim">TP </span>{fmtPrice(p.take_profit)}</span>
            </div>
            <div className="flex gap-1">
              <button className="btn flex-1 bg-up text-white !py-0.5" onClick={() => act(() => api.confirmProposal(p.id))}>
                Подтвердить
              </button>
              <button className="btn flex-1 bg-panel2 border border-line !py-0.5" onClick={() => act(() => api.rejectProposal(p.id))}>
                Отклонить
              </button>
              <button className="btn bg-panel2 border border-line !py-0.5" title="полный трейс решения"
                onClick={() => setOpen(p.decision_id)}>⋯</button>
            </div>
            <div className="text-[10px] text-dim">R:R {num(p.rr, 2)} · ордер пройдёт проверку Risk Engine</div>
          </div>
        );
      })}
      {err && <div className="px-2 py-1 text-down text-[10px]">{err}</div>}
    </div>
  );
}

// ---- bottom tab: Decision Log -------------------------------------------------------------

export function DecisionLog() {
  const decisions = useStore((s) => s.decisions);
  const setOpen = useStore((s) => s.setOpenDecision);
  const [tradesOnly, setTradesOnly] = useState(false);
  const rows = tradesOnly ? decisions.filter((d) => d.status !== "no_trade") : decisions;
  return (
    <div>
      <div className="flex items-center gap-3 px-2 py-1 text-[10px] text-dim border-b border-line">
        <label className="flex items-center gap-1 cursor-pointer">
          <input type="checkbox" checked={tradesOnly} onChange={(e) => setTradesOnly(e.target.checked)} />
          только сделки
        </label>
        <span className="ml-auto">MA Market Analyst · EN Entry · SC Scalper · NW News · HG Hedge · ST Strategy · RM Risk</span>
      </div>
      {rows.length === 0 ? <div className="p-3 text-dim text-[11px]">решений пока нет: агенты решают на закрытии каждой свечи</div> : (
        <table className="grid-table text-[11px]">
          <thead><tr><th>Время</th><th>Инструмент</th><th>Статус</th><th>Голоса агентов</th><th>Итог</th><th>R</th></tr></thead>
          <tbody>
            {rows.map((d) => (
              <tr key={d.id} className="cursor-pointer hover:bg-panel2" onClick={() => setOpen(d.id)}>
                <td className="tabular-nums text-dim">{new Date(d.ts).toLocaleTimeString("en-GB")}</td>
                <td>{d.symbol} {d.side && <span className={d.side === "long" ? "text-up" : "text-down"}>{d.side.toUpperCase()}</span>}</td>
                <td><StatusPill status={d.status} /></td>
                <td className="space-x-1">
                  {d.steps.map((s) => (
                    <span key={s.agent} className={`chip ${STANCE[s.stance].cls}`}
                      title={`${s.agent}: ${s.stance} ${Math.round(s.confidence * 100)}%`}>{SHORT_NAME[s.agent] ?? s.agent}</span>
                  ))}
                </td>
                <td className="max-w-[520px] truncate" title={d.summary}>{d.summary}</td>
                <td className={`tabular-nums ${pnlClass(d.r_multiple)}`}>{d.r_multiple ? signed(d.r_multiple, 2) : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

// ---- modal: full decision trace -----------------------------------------------------------

export function DecisionTrace() {
  const id = useStore((s) => s.openDecision);
  const setOpen = useStore((s) => s.setOpenDecision);
  const [d, setD] = useState<DecisionDetail | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    setD(null);
    if (id) api.decision(id).then(setD).catch((e) => setErr((e as Error).message));
  }, [id]);
  if (!id) return null;
  return (
    <div ref={leaving} className="overlay fixed inset-0 bg-[#0f172955] backdrop-blur-[3px] z-50 flex items-center justify-center" onClick={() => setOpen(null)}>
      <div className="panel !bg-bg w-[880px] max-w-[calc(100vw-12px)] max-h-[85vh] flex flex-col max-md:max-h-[92dvh]" onClick={(e) => e.stopPropagation()}>
        <div className="panel-title">
          Трейс решения {d && `· ${d.symbol} · ${new Date(d.ts).toLocaleString("en-GB")}`}
          <button className="ml-auto text-dim hover:text-text normal-case" onClick={() => setOpen(null)}>✕</button>
        </div>
        {!d ? <div className="p-4 text-dim">{err ?? "загрузка…"}</div> : (
          <div className="overflow-auto p-4 space-y-4 text-[11.5px]">
            <div className="flex gap-3 flex-wrap items-center">
              <StatusPill status={d.status} />
              {d.strategy && <span className="chip">{d.strategy}</span>}
              {d.confidence !== null && <span className="text-dim">консенсус <span className="text-text tabular-nums">{num(d.confidence, 2)}</span></span>}
              {d.r_multiple && <span className={`tabular-nums ${pnlClass(d.r_multiple)}`}>{signed(d.r_multiple, 2)}R · {signed(d.realized_pnl)} USDT</span>}
            </div>
            <div className="text-[20px] font-extrabold tracking-[-0.02em] leading-snug">{d.summary}</div>
            {d.proposal && (
              <div className="grid grid-cols-5 gap-px bg-line rounded-md overflow-hidden tabular-nums max-md:grid-cols-2">
                {[["Сторона", d.proposal.side === "buy" ? "LONG" : "SHORT", d.proposal.side === "buy" ? "text-up" : "text-down"],
                  ["Объём", num(d.proposal.qty, 4), ""], ["Вход", fmtPrice(d.proposal.entry), ""],
                  ["Стоп", fmtPrice(d.proposal.stop_loss), "text-down"], ["Тейк", fmtPrice(d.proposal.take_profit), "text-up"],
                ].map(([k, v, c]) => (
                  <div key={k} className="bg-panel2 px-3 py-2">
                    <div className="text-dim text-[10.5px] font-sans">{k}</div><div className={`text-[13px] ${c}`}>{v}</div>
                  </div>
                ))}
              </div>
            )}
            <div>
              <div className="text-[12px] font-bold text-muted mb-2">
                Путь решения · {d.steps.length} шагов{d.order ? " → исполнение" : ""}
              </div>
              <div className="relative pl-5">
                <div className="absolute left-[5px] top-3 bottom-3 dotted-v" />
                {d.steps.map((s) => (
                  <div key={s.order} className="relative mb-2">
                    <span className="absolute -left-[18px] top-[16px] w-[7px] h-[7px] rounded-full bg-accent" />
                    <div className="bg-panel border border-line rounded-xl shadow-[0_1px_3px_#0f172910]">
                      <div className="px-3 py-2">
                        <div className="flex items-center gap-2">
                          <span className="font-bold">{s.agent}</span>
                          <span className="text-dim">/</span>
                          <span className={`mono ${STANCE[s.stance].cls}`}>{STANCE[s.stance].label}</span>
                          <span className="chip tabular-nums">{Math.round(s.confidence * 100)}%</span>
                          {typeof s.output.vote === "number" && <span className="chip tabular-nums">голос {signed(s.output.vote, 3)}</span>}
                          <span className="ml-auto text-dim tabular-nums text-[10.5px]">{s.latency_ms} мс
                            {s.llm_model ? ` · ${s.llm_model} ${s.llm_input_tokens}/${s.llm_output_tokens} tok $${num(s.llm_cost_usd ?? 0, 4)}` : ""}
                          </span>
                        </div>
                        <div className="mt-1 text-ink2">{s.rationale}</div>
                        {s.error && <div className="text-down mt-1">ошибка: {s.error}</div>}
                        {s.output.data && Object.keys(s.output.data).length > 0 && (
                          <details className="mt-1">
                            <summary className="text-dim cursor-pointer">данные</summary>
                            <pre className="text-[10px] text-dim whitespace-pre-wrap">{JSON.stringify(s.output.data, null, 1)}</pre>
                          </details>
                        )}
                      </div>
                    </div>
                  </div>
                ))}
                {d.order && (
                  <div className="relative">
                    <span className="absolute -left-[18px] top-[14px] w-[7px] h-[7px] rounded-full bg-up" />
                    <div className="bg-panel border border-line rounded-xl shadow-[0_1px_3px_#0f172910] px-3 py-2 flex items-center gap-2">
                      <span className="font-medium">Исполнение</span><span className="text-dim">/ {d.venue}</span>
                      <span className="chip">{d.order.status}</span>
                      {d.order.avg_price && <span className="tabular-nums">@ {fmtPrice(d.order.avg_price)}</span>}
                      {d.order.reason && <span className="text-dim">{d.order.reason}</span>}
                    </div>
                  </div>
                )}
              </div>
            </div>
            {d.messages.length > 0 && (
              <details>
                <summary className="text-dim cursor-pointer">Сообщения агентов ({d.messages.length})</summary>
                {d.messages.map((m, i) => (
                  <div key={i} className="flex gap-2 py-0.5">
                    <span className="text-dim tabular-nums">{new Date(m.ts).toLocaleTimeString("en-GB")}</span>
                    <span>{m.from} → {m.to}</span><span className="text-accent">{m.kind}</span>
                    <span className="text-dim truncate">{JSON.stringify(m.content)}</span>
                  </div>
                ))}
              </details>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

// ---- bottom tabs: strategies and news -----------------------------------------------------

export function StrategiesTable() {
  const [rows, setRows] = useState<StrategyInfo[]>([]);
  const [edit, setEdit] = useState<StrategyInfo | null>(null);
  const [removing, setRemoving] = useState<StrategyInfo | null>(null);
  const [risk, setRisk] = useState<StrategyInfo | null>(null);
  const [auto, setAuto] = useState<boolean | null>(null);
  // Coins the lab tests (LAB_SYMBOLS on the server); the built-in list is only a fallback while it loads.
  const [labCoins, setLabCoins] = useState<string[]>(LAB_COINS);
  useEffect(() => {
    void api.labResults().then((d) => { if (d.live?.symbols?.length) setLabCoins(d.live.symbols); }).catch(() => {});
  }, []);
  const load = () => {
    void api.strategies().then(setRows).catch(() => {});
    void api.labLive().then((d) => setAuto(d.auto_add)).catch(() => {});
  };
  useEffect(() => {
    load();
    const t = setInterval(load, 30_000);
    return () => clearInterval(t);
  }, []);
  const lab = (r: StrategyInfo) => r.code.replace("lab:", "");
  return (
    <div>
    <div className="px-2 py-1 border-b border-line text-[11px] flex flex-wrap gap-x-4 gap-y-1">
      {auto !== null && <AutoAddSwitch on={auto} onChange={load} />}
      <span className="text-dim">Добавить стратегию: вкладка «Лаборатория», кнопка «+»</span>
    </div>
    {edit && <LabLiveDialog code={lab(edit)} name={edit.name} verdict={edit.verdict} reasons={[]} editing
      timeframe={edit.timeframe ?? ""} all={[...new Set([...labCoins, ...(edit.symbols ?? [])])]} initial={edit.symbols ?? []} onClose={() => setEdit(null)}
      onSave={(s) => api.labSymbols(lab(edit), s)} onDone={load} />}
    {risk && <RiskDialog s={risk} onClose={() => setRisk(null)} onDone={load} />}
    {removing && <RemoveLabDialog code={lab(removing)} name={removing.name} onClose={() => setRemoving(null)} onDone={load} />}
    <table className="grid-table text-[11px]">
      <thead><tr><th>Стратегия</th><th className="max-md:hidden">Риск на сделку</th><th>Источник</th><th>Вердикт</th><th>TF</th><th>Монеты</th><th>Статус</th><th>Сделок</th><th>Винрейт</th><th>Ожидание</th><th>PnL</th><th></th></tr></thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.code}>
            <td>{r.name} <span className="text-dim">{lab(r)}</span>
              <div className="md:hidden"><RiskCell r={r.risk} onOpen={() => setRisk(r)} /></div></td>
            <td className="max-md:hidden"><RiskCell r={r.risk} onOpen={() => setRisk(r)} /></td>
            <td className={r.source === "lab" ? "text-accent" : "text-dim"}>{r.source === "lab" ? "Лаборатория" : "Агенты"}
              {r.added_by === "agent:lab" && <span className="text-dim"> · авто</span>}</td>
            <td>{r.verdict ? <span className={verdictPill(r.verdict)}>{r.verdict}</span> : <span className="text-dim">—</span>}</td>
            <td className="text-dim">{r.timeframe ?? "—"}</td>
            <td className="text-dim">{r.symbols ? r.symbols.map((x) => x.replace("USDT", "")).join(" ") : "все"}</td>
            <td className={r.enabled ? "text-up" : "text-down"} title={r.disabled_reason ?? ""}>
              {r.enabled ? "включена" : `отключена${r.disabled_reason ? ` · ${r.disabled_reason}` : ""}`}
            </td>
            <td className="tabular-nums">{r.trades}</td>
            <td className="tabular-nums">{r.winrate === null ? "—" : `${Math.round(r.winrate * 100)}%`}</td>
            <td className={`tabular-nums ${pnlClass(r.avg_r)}`}>{r.avg_r === null ? "—" : `${signed(r.avg_r, 2)}R`}</td>
            <td className={`tabular-nums ${pnlClass(r.net_pnl)}`}>{signed(r.net_pnl)}</td>
            <td>
              <button className="btn bg-panel2 border border-line !py-0.5"
                onClick={() => api.patchStrategy(r.code, !r.enabled).then(load)}>{r.enabled ? "Отключить" : "Включить"}</button>
              {r.source === "lab" && (<>
                {" "}<button className="btn bg-panel2 border border-line !py-0.5" onClick={() => setEdit(r)}>Монеты</button>
                {" "}<button className="btn bg-panel2 border border-line !py-0.5 text-down"
                  onClick={() => setRemoving(r)}>Убрать</button>
              </>)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
    </div>
  );
}

export function NewsTable() {
  const [feed, setFeed] = useState<NewsFeed | null>(null);
  useEffect(() => {
    const load = () => api.news().then(setFeed).catch(() => {});
    void load();
    const t = setInterval(load, 60_000);
    return () => clearInterval(t);
  }, []);
  if (!feed) return <div className="p-3 text-dim">загрузка…</div>;
  return (
    <div>
      <div className="px-2 py-1 text-[10px] text-dim border-b border-line">
        RSS: CoinDesk, Cointelegraph, Decrypt{feed.ts ? ` · обновлено ${new Date(feed.ts).toLocaleTimeString("en-GB")}` : ""}
        {feed.failed.length > 0 && <span className="text-warn"> · недоступны: {feed.failed.join(", ")}</span>}
      </div>
      {feed.items.length === 0 ? <div className="p-3 text-dim text-[11px]">лент нет: сервис агентов не запущен или источники недоступны</div> : (
        <table className="grid-table text-[11px]">
          <tbody>
            {feed.items.map((n) => (
              <tr key={n.url + n.ts}>
                <td className="tabular-nums text-dim">{ago(n.ts)}</td>
                <td className="text-dim">{n.source}</td>
                <td><a href={n.url} target="_blank" rel="noreferrer" className="hover:text-accent">{n.title}</a></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
