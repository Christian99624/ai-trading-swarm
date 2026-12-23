// Phone notifications (Web Push), morning summary and «Стоп всё»: API calls and browser push plumbing.
import { API_URL } from "./api";

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`${API_URL}/api/v1${path}`, {
    ...init, headers: { "content-type": "application/json", ...(init?.headers ?? {}) }, cache: "no-store",
  });
  if (!r.ok) {
    let detail: unknown = r.statusText;
    try { detail = (await r.json()).detail ?? detail; } catch { /* not json */ }
    throw new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
  }
  return r.json() as Promise<T>;
}

export type Category = "entries" | "exits" | "pauses" | "failures" | "keys" | "summary" | "weekly";
export interface NotifyPrefs extends Record<Category, boolean> { summary_hour: number; tz: string }
export interface NotifyConfig {
  public_key: string; prefs: NotifyPrefs; categories: Record<Category, string>;
  devices: { device: string; endpoint: string; created_at?: string }[];
}
export interface NotifyItem { ts: string; category: Category | "test"; title: string; body: string; url: string; pushed: number }
/** warn: a problem seen, but not for long enough to report (or a key that ends within two weeks). */
export type HealthState = "ok" | "warn" | "down";
export interface HealthRow { id: string; name: string; state: HealthState; detail: string; since: string | null; open?: number | null }
export interface HealthKey { id: string; name: string; state: HealthState; until: string | null; days: number | null }
export interface HealthInfo { ts: string | null; stale: boolean; exchanges: HealthRow[]; services: HealthRow[]; keys: HealthKey[] }
export interface SummaryStrategy { strategy: string; trades: number; wins: number; net: number; avg_r: number | null }
export interface Summary {
  label: string; since: string; until: string; created_at: string; net: number; trades: number; wins: number; entries: number;
  equity_start: number | null; equity_end: number | null; equity_change: number | null;
  strategies: SummaryStrategy[]; problems: string[];
  open_positions: { symbol: string; side: string; strategy: string; entry: number; opened_at: string }[];
  trade_list: { symbol: string; side: string; strategy: string; net: number; r: number | null; reason: string; closed_at: string }[];
}
export interface StopAllResult { positions_before: number; orders_before: number; positions_left: number; orders_left: number;
  hyperliquid_before: number; hyperliquid_left: number; offline: OfflineAccount[] }
/** Accounts whose exchange does not answer now: what is open there is unknown. */
export type OfflineAccount = "demo" | "prop" | "hyperliquid";
/** What «Стоп всё» would close; prop_manual: prop trades changed by hand, which it leaves open. */
export interface StopPreview { positions: number; orders: number; hyperliquid: number; prop_manual: number; offline: OfflineAccount[] }

export const notifyApi = {
  config: () => call<NotifyConfig>("/notify/config"),
  subscribe: (sub: PushSubscriptionJSON, device: string) =>
    call<{ ok: boolean }>("/notify/subscribe", { method: "POST", body: JSON.stringify({ ...sub, device }) }),
  unsubscribe: (endpoint: string) => call<{ ok: boolean }>("/notify/unsubscribe", { method: "POST", body: JSON.stringify({ endpoint }) }),
  prefs: (p: Partial<NotifyPrefs>) => call<NotifyPrefs>("/notify/prefs", { method: "PUT", body: JSON.stringify(p) }),
  test: () => call<{ ok: boolean }>("/notify/test", { method: "POST" }),
  history: () => call<NotifyItem[]>("/notify/history?limit=60"),
  health: () => call<HealthInfo>("/notify/health"),
  summary: () => call<Summary | Record<string, never>>("/notify/summary"),
  runSummary: () => call<Summary>("/notify/summary/run", { method: "POST" }),
  stopPreview: () => call<StopPreview>("/system/stop-all"),
  stopAll: () => call<StopAllResult>("/system/stop-all", { method: "POST", body: JSON.stringify({ confirm: "STOP" }) }),
};

/** The worst state of all rows; a silent notifier counts as down: nobody would send a push. */
export function healthState(h: HealthInfo | null): HealthState {
  if (!h) return "ok";
  if (h.stale) return "down";
  const all = [...h.exchanges, ...h.services, ...h.keys].map((r) => r.state);
  return all.includes("down") ? "down" : all.includes("warn") ? "warn" : "ok";
}

/** Exchanges with an account that does not answer: ["BYBIT"]. Old news (a silent notifier) says nothing. */
export function lostExchanges(h: HealthInfo): string[] {
  if (h.stale) return [];
  return [...new Set(h.exchanges.filter((e) => e.state === "down").map((e) => e.name.split(",")[0].toUpperCase()))];
}

/** "3 дня", "21 день", "84 дня" */
export function daysWord(n: number): string {
  const d = n % 10, t = n % 100;
  return `${n} ${d === 1 && t !== 11 ? "день" : d >= 2 && d <= 4 && (t < 12 || t > 14) ? "дня" : "дней"}`;
}

// ---- browser side ----------------------------------------------------------------------

export function pushSupported(): boolean {
  return typeof window !== "undefined" && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
}

export function isIOS(): boolean {
  if (typeof navigator === "undefined") return false;
  return /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
}

/** Opened from the Home Screen icon. iPhone delivers web push only there. */
export function isStandalone(): boolean {
  if (typeof window === "undefined") return false;
  return window.matchMedia("(display-mode: standalone)").matches || (navigator as { standalone?: boolean }).standalone === true;
}

export function deviceName(): string {
  const ua = navigator.userAgent;
  const os = /iPhone/.test(ua) ? "iPhone" : /iPad/.test(ua) ? "iPad" : /Android/.test(ua) ? "Android"
    : /Mac OS X/.test(ua) ? "Mac" : /Windows/.test(ua) ? "Windows" : "Linux";
  const br = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "";
  return [os, isStandalone() ? "приложение" : br].filter(Boolean).join(" · ");
}

function keyBytes(b64url: string): Uint8Array<ArrayBuffer> {
  const pad = "=".repeat((4 - (b64url.length % 4)) % 4);
  const raw = atob((b64url + pad).replace(/-/g, "+").replace(/_/g, "/"));
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

export async function registration(): Promise<ServiceWorkerRegistration | null> {
  if (!pushSupported()) return null;
  return (await navigator.serviceWorker.getRegistration("/")) ?? navigator.serviceWorker.register("/sw.js", { scope: "/" });
}

export async function currentSubscription(): Promise<PushSubscription | null> {
  const reg = await registration();
  return reg ? reg.pushManager.getSubscription() : null;
}

/** Ask permission (must run from a tap), subscribe this browser and register it on the server. */
export async function enablePush(publicKey: string): Promise<void> {
  if (!pushSupported()) throw new Error("этот браузер не умеет push-уведомления");
  const perm = await Notification.requestPermission();
  if (perm !== "granted") throw new Error("уведомления запрещены в настройках браузера для этого сайта");
  const reg = await registration();
  if (!reg) throw new Error("не удалось запустить service worker");
  await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  const key = keyBytes(publicKey);
  if (sub) {
    const old = sub.options.applicationServerKey;
    const same = old && new Uint8Array(old).every((b, i) => b === key[i]);
    if (!same) { await sub.unsubscribe(); sub = null; }
  }
  sub ??= await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key });
  await notifyApi.subscribe(sub.toJSON(), deviceName());
}

export async function disablePush(): Promise<void> {
  const sub = await currentSubscription();
  if (!sub) return;
  await notifyApi.unsubscribe(sub.endpoint).catch(() => undefined);
  await sub.unsubscribe();
}
