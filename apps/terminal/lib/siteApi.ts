/** Accounts API of the public site (services/accounts), always on the same origin. */
export class SiteError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

export function errorText(status: number, detail: unknown): string {
  if (typeof detail === "string" && detail) return detail;
  if (status === 422) return "Проверьте, всё ли заполнено верно";
  return "Сервер не отвечает. Попробуйте ещё раз.";
}

async function call<T>(path: string, body?: unknown): Promise<T> {
  let r: Response;
  try {
    r = await fetch(`/auth/${path}`, {
      method: body === undefined ? "GET" : "POST", cache: "no-store",
      headers: body === undefined ? undefined : { "content-type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new SiteError(0, "Нет связи с сервером");
  }
  const data = await r.json().catch(() => null);
  if (!r.ok) throw new SiteError(r.status, errorText(r.status, data?.detail));
  return data as T;
}

export interface CodeSent { id: string; resend_s: number }
/** `null` = never chosen: the first letter on blue. */
export interface AvatarLook { color: AvatarColor; icon: AvatarIcon }
export type AvatarColor = "blue" | "violet" | "pink" | "red" | "orange" | "green" | "teal" | "slate";
export type AvatarIcon = "letter" | "swarm" | "trend" | "candles" | "bolt" | "shield" | "target" | "star" | "diamond" | "moon";
export type Me = { role: "owner"; name: string; avatar?: AvatarLook | null } | UserMe;
export interface UserMe { role: "user"; name: string; email: string; created_at: string; avatar?: AvatarLook | null }
export interface DemoAccount {
  name: string; key_hint: string; equity: string; ip_bound: boolean; key_expires_at: string | null; checked_at: string;
  trading: Trading;
}
export type RiskPct = "0.25" | "0.5" | "1";
export type DailyLossPct = "2" | "3" | "5";
export interface TradingSettings { on: boolean; risk_pct: RiskPct; daily_loss_pct: DailyLossPct }
/** `r`: 30-day result on the swarm's own account, in risked amounts. */
export interface SwarmStrategy { code: string; name: string; trades: number; wins: number; r: number }
/** One line of the rating. Percent of the account at `Rating.risk_pct` risked per trade. */
export interface RatedStrategy {
  code: string; name: string; timeframe: string | null; sides: "long" | "short" | "both" | null;
  demo: { trades: number; wins: number; return_pct: number; drawdown_pct: number };
  history: { trades: number; since: string | null; year_pct: number; drawdown_pct: number } | null;
}
export interface Rating { days: number; min_trades: number; risk_pct: number; strategies: RatedStrategy[] }
/** The swarm on the user's account. `stale`: the trading service hasn't looked at it for over two minutes. */
export interface Trading extends TradingSettings {
  available: boolean; stopping: boolean; stale: boolean; active: number; error: string | null; paused: boolean; limit_hit: boolean;
  equity: string | null; day_pnl: string | null;
  strategies: SwarmStrategy[];
  /** null = every strategy of the swarm */
  chosen: string[] | null;
  positions: { symbol: string; side: "buy" | "sell"; qty: string; entry: string; mark: string; upnl: string; stop_loss: string | null; take_profit: string | null }[];
  trades: { id: string; symbol: string; side: "buy" | "sell"; status: "closed" | "skipped" | "failed"; note: string; strategy: string | null; at: string; pnl: string | null }[];
}
export interface Demo { available: boolean; server_ip: string | null; account: DemoAccount | null }

export const site = {
  config: () => call<{ signup_open: boolean }>("config"),
  signup: (b: { email: string; password: string; adult_and_terms: boolean; demo_risk: boolean }) => call<CodeSent>("signup", b),
  verify: (id: string, code: string) => call<unknown>("verify", { id, code }),
  resend: (id: string) => call<{ resend_s: number }>("resend", { id }),
  login: (login: string, password: string) => call<{ home: string }>("login", { login, password }),
  logout: () => call<unknown>("logout", {}),
  reset: (email: string) => call<CodeSent>("reset", { email }),
  resetConfirm: (id: string, code: string, password: string) => call<unknown>("reset/confirm", { id, code, password }),
  me: () => call<Me>("me"),
  setAvatar: (look: AvatarLook) => call<{ avatar: AvatarLook }>("avatar", look),
  demo: () => call<Demo>("demo"),
  connectDemo: (name: string, api_key: string, api_secret: string) => call<Demo>("demo", { name, api_key, api_secret }),
  disconnectDemo: () => call<Demo>("demo/delete", {}),
  setTrading: (b: TradingSettings) => call<Demo>("demo/trading", b),
  setStrategies: (codes: string[] | null) => call<Demo>("demo/strategies", { codes }),
  rating: () => call<Rating>("strategies"),
  connectStrategy: (code: string, on: boolean) => call<Demo>("demo/strategy", { code, on }),
  stopAll: () => call<Demo>("demo/stop", {}),
  password: (current: string, password: string) => call<unknown>("password", { current, password }),
  remove: (current: string) => call<unknown>("delete", { current }),
};

/** Russian plural: 1 сделка, 2 сделки, 5 сделок. */
export function tradesWord(n: number): string {
  const d = n % 10, h = n % 100;
  if (d === 1 && h !== 11) return `${n} сделка`;
  return d >= 2 && d <= 4 && (h < 12 || h > 14) ? `${n} сделки` : `${n} сделок`;
}
