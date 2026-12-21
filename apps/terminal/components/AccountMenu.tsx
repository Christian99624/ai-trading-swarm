"use client";

import { useEffect, useRef, useState } from "react";
import { type Me, site } from "@/lib/siteApi";

let cached: Promise<Me | null> | null = null;
/** Who is signed in. Null when the accounts service is not in front of the dashboard (local run, SSH tunnel). */
const fetchMe = () => (cached ??= site.me().catch(() => { cached = null; return null; }));

const WIDTH = 204;

/** The signed-in account with «Выйти» behind it. `compact` shows the letter only. */
export function AccountMenu({ compact = false, className = "" }: { compact?: boolean; className?: string }) {
  const [me, setMe] = useState<Me | null>(null);
  // fixed position: the sidebar scrolls and would cut the panel off
  const [at, setAt] = useState<React.CSSProperties | null>(null);
  const [error, setError] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => { void fetchMe().then(setMe); }, []);
  useEffect(() => {
    if (!at) return;
    const close = () => setAt(null);
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { close(); button.current?.focus(); } };
    window.addEventListener("keydown", key);
    window.addEventListener("resize", close);
    return () => { window.removeEventListener("keydown", key); window.removeEventListener("resize", close); };
  }, [at]);
  if (!me) return null;

  const role = me.role === "owner" ? "Владелец" : "Пользователь";
  function open() {
    const r = button.current!.getBoundingClientRect();
    const left = Math.max(8, Math.min(r.left, window.innerWidth - WIDTH - 8));
    setError(null);
    setAt(r.top > window.innerHeight / 2 ? { left, bottom: window.innerHeight - r.top + 6 } : { left, top: r.bottom + 6 });
  }
  async function logout() {
    try { await site.logout(); window.location.assign("/welcome"); } catch (e) { setError((e as Error).message); }
  }
  return (
    <>
      <button ref={button} onClick={() => (at ? setAt(null) : open())} aria-haspopup="menu" aria-expanded={!!at}
        aria-label={`Аккаунт ${me.name}`} title={compact ? `${me.name} · ${role}` : undefined}
        className={`flex items-center gap-2.5 text-left ${compact ? "justify-center" : "w-full p-2.5 rounded-xl bg-panel border border-line hover:border-edge"} ${className}`}>
        <span className="w-[28px] h-[28px] shrink-0 rounded-[8px] bg-accent text-white grid place-items-center text-[12.5px] font-extrabold" aria-hidden>
          {me.name.slice(0, 1).toUpperCase()}
        </span>
        {!compact && <>
          <span className="min-w-0 leading-tight">
            <span className="block font-bold truncate">{me.name}</span>
            <span className="block text-[11px] text-dim font-semibold">{role}</span>
          </span>
          <span className="ml-auto text-dim" aria-hidden>⋯</span>
        </>}
      </button>
      {at && <>
        <div className="fixed inset-0 z-[90]" onClick={() => setAt(null)} />
        <div role="menu" aria-label="Аккаунт" style={{ ...at, width: WIDTH }}
          className="fixed z-[91] p-1.5 rounded-xl bg-panel border border-edge shadow-lg text-[12.5px]">
          {compact && <div className="px-2.5 pt-1.5 pb-2 leading-tight">
            <div className="font-bold truncate">{me.name}</div>
            <div className="text-[11px] text-dim font-semibold">{role}</div>
          </div>}
          <button role="menuitem" autoFocus onClick={logout} className="w-full text-left px-2.5 py-2 rounded-[8px] font-bold hover:bg-soft">Выйти</button>
          {error && <div role="alert" className="px-2.5 py-1.5 text-down font-semibold">{error}</div>}
        </div>
      </>}
    </>
  );
}
