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
export type Me = { role: "owner"; name: string } | UserMe;
export interface UserMe { role: "user"; name: string; email: string; created_at: string }
export interface DemoAccount {
  name: string; key_hint: string; equity: string; ip_bound: boolean; key_expires_at: string | null; checked_at: string;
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
  demo: () => call<Demo>("demo"),
  connectDemo: (name: string, api_key: string, api_secret: string) => call<Demo>("demo", { name, api_key, api_secret }),
  disconnectDemo: () => call<Demo>("demo/delete", {}),
  password: (current: string, password: string) => call<unknown>("password", { current, password }),
  remove: (current: string) => call<unknown>("delete", { current }),
};
