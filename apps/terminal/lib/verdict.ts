import type { DecisionSummary, Order, Position } from "./types";

/** What the swarm thinks about one coin right now, in words a person can read without opening the trace. */
export interface CoinVerdict {
  label: string;
  tone: "up" | "down" | "warn" | "dim";
  /** Heading before `why`: «Почему не вошли», «Почему вошли»… */
  lead: string;
  why: string;
  votes: { long: number; short: number; neutral: number; veto: number };
  decisionId: string | null;
  ts: string | null;
}

const NAME: Record<string, string> = {
  market_analyst: "Market Analyst", entry: "Entry Agent", scalper: "Scalper Agent", news: "News Agent",
  hedge: "Hedge Agent", strategy: "Strategy Agent", risk_manager: "Risk Manager", session: "Session Agent",
  portfolio: "Portfolio Agent", positioning: "Positioning Agent",
};

/** The orchestrator's summary line in plain words. */
export function explain(summary: string): string {
  const veto = /^вето (\w+): (?:вето: )?([\s\S]*)$/.exec(summary);
  if (veto) return `${NAME[veto[1]] ?? veto[1]} запретил вход: ${veto[2]}`;
  const weak = /^слабый консенсус (-?[\d.]+) < ([\d.]+)([\s\S]*)$/.exec(summary);
  if (weak) return `агенты не договорились: общая оценка ${weak[1]}, для входа нужно ${weak[2]}${weak[3]}`;
  if (summary.startsWith("нет сетапа: ")) {
    const why = summary.slice("нет сетапа: ".length);
    return why.startsWith("нет сетапа") ? "нет точки входа на последней закрытой свече" : `нет точки входа: ${why}`;
  }
  return summary;
}

const IN_TRADE = new Set(["submitted", "executed", "open"]);

export function coinVerdict(symbol: string, decisions: DecisionSummary[], positions: Position[], limits: Order[]): CoinVerdict {
  const mine = decisions.filter((d) => d.symbol === symbol).sort((a, b) => b.ts.localeCompare(a.ts));
  const position = positions.find((p) => p.symbol === symbol);
  const limit = limits.find((o) => o.symbol === symbol);
  // with a position or a resting limit the decision to explain is the one that opened it, not the latest round
  const order = position ? null : limit;
  const d = position ? mine.find((x) => IN_TRADE.has(x.status))
    : order ? mine.find((x) => x.client_order_id === order.client_order_id) : mine[0];

  const votes = { long: 0, short: 0, neutral: 0, veto: 0 };
  for (const s of d?.steps ?? []) {
    if (s.stance === "block") votes.veto += 1;
    else if (s.stance !== "info") votes[s.stance] += 1;
  }
  const base = { votes, decisionId: d?.id ?? null, ts: d?.ts ?? null };
  const side = (s: string) => (s === "buy" ? "LONG" : "SHORT");

  if (position) {
    return { ...base, label: `в позиции ${side(position.side)}`, tone: position.side === "buy" ? "up" : "down",
      lead: "Почему вошли", why: d ? explain(d.summary) : position.source.startsWith("manual") ? "ручной ордер"
        : "решение старше последних записей, оно есть в «Решения AI»" };
  }
  if (order) {
    return { ...base, label: `лимит ${side(order.side)} ждёт`, tone: "warn", lead: "Почему выставлен",
      why: d ? explain(d.summary) : order.source.startsWith("manual") ? "ручной ордер" : `стратегия ${order.strategy ?? order.source}` };
  }
  if (!d) return { ...base, label: "нет данных", tone: "dim", lead: "", why: "агенты ещё не проверяли эту монету" };
  if (d.status === "awaiting_user" || d.status === "proposed") {
    return { ...base, label: "ждёт вас", tone: "warn", lead: "Предложение", why: explain(d.summary) };
  }
  if (d.status === "rejected") return { ...base, label: "отказ", tone: "down", lead: "Почему не вошли", why: explain(d.summary) };
  if (d.status === "expired") return { ...base, label: "истекло", tone: "dim", lead: "Почему не вошли", why: `время на вход вышло. ${explain(d.summary)}` };
  if (d.status === "closed") return { ...base, label: "сделка закрыта", tone: "dim", lead: "Почему входили", why: explain(d.summary) };
  if (d.status !== "no_trade") return { ...base, label: "вход отправлен", tone: "warn", lead: "Почему входим", why: explain(d.summary) };
  return { ...base, label: "нет сделки", tone: votes.veto ? "warn" : "dim", lead: "Почему не вошли", why: explain(d.summary) };
}
