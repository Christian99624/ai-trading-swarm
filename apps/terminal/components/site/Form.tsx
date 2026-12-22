"use client";

import { useEffect, useState } from "react";
import { site } from "@/lib/siteApi";

/** Runs a request; keeps its error text and whether it is still going. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try { await fn(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return { busy, error, run };
}

export function Field({ label, ...input }: { label: string } & React.InputHTMLAttributes<HTMLInputElement>) {
  return <label className="field">{label}<div className="field-box"><input {...input} /></div></label>;
}

export function PasswordField({ label, value, onChange, fresh = false, secret = false }: {
  label: string; value: string; onChange: (v: string) => void; fresh?: boolean; secret?: boolean;
}) {
  const [show, setShow] = useState(false);
  return (
    <div className="field">
      <label>{label}
        <div className="field-box has-toggle">
          <input type={show ? "text" : "password"} value={value} onChange={(e) => onChange(e.target.value)} required
            autoComplete={secret ? "off" : fresh ? "new-password" : "current-password"} minLength={fresh ? 10 : undefined} maxLength={200}
            placeholder={fresh ? "Не короче 10 символов" : undefined} autoCapitalize="none" spellCheck={false} />
          <button type="button" className="field-toggle" aria-pressed={show} onClick={() => setShow(!show)}>{show ? "Скрыть" : "Показать"}</button>
        </div>
      </label>
    </div>
  );
}

export function CodeField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <label className="field">Код
      <div className="field-box">
        <input className="code" value={value} onChange={(e) => onChange(e.target.value.replace(/\D/g, "").slice(0, 6))}
          inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required autoFocus />
      </div>
    </label>
  );
}

export function Message({ error, good }: { error?: string | null; good?: string | null }) {
  if (error) return <div className="form-msg bad" role="alert">{error}</div>;
  if (good) return <div className="form-msg good" role="status">{good}</div>;
  return null;
}

/** "Send again", available once the wait is over. */
export function Resend({ id, wait }: { id: string; wait: number }) {
  const [left, setLeft] = useState(wait);
  const { busy, error, run } = useAction();
  useEffect(() => {
    if (left <= 0) return;
    const t = setTimeout(() => setLeft(left - 1), 1000);
    return () => clearTimeout(t);
  }, [left]);
  return (
    <div className="form-alt">
      <Message error={error} />
      {left > 0 ? `Отправить ещё раз через ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`
        : <button type="button" className="site-link" disabled={busy} onClick={() => run(async () => setLeft((await site.resend(id)).resend_s))}>Отправить ещё раз</button>}
    </div>
  );
}
