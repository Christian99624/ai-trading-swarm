"use client";

import Link from "next/link";
import { useState } from "react";
import { type CodeSent, site } from "@/lib/siteApi";
import { CodeField, Field, Message, PasswordField, Resend, useAction } from "./Form";

export function ResetForm() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState<CodeSent | null>(null);
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const { busy, error, run } = useAction();
  if (!sent) {
    return (
      <form className="site-card form-card" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => { setSent(await site.reset(email)); });
      }}>
        <h1>Новый пароль</h1>
        <p>Пришлём код на почту, с которой вы регистрировались.</p>
        <Field label="Почта" type="email" autoComplete="email" required maxLength={254} value={email} onChange={(e) => setEmail(e.target.value)} />
        <Message error={error} />
        <button className="site-btn w-full" disabled={busy}>Получить код</button>
        <div className="form-alt"><Link className="site-link" href="/login">Вернуться ко входу</Link></div>
      </form>
    );
  }
  return (
    <form className="site-card form-card" onSubmit={(e) => {
      e.preventDefault();
      void run(async () => { await site.resetConfirm(sent.id, code, password); window.location.assign("/profile"); });
    }}>
      <h1>Введите код из письма</h1>
      <p>Если аккаунт с почтой {email.trim()} есть, код уже отправлен. Он действует 15 минут.</p>
      <CodeField value={code} onChange={setCode} />
      <PasswordField label="Новый пароль" value={password} onChange={setPassword} fresh />
      <Message error={error} />
      <button className="site-btn w-full" disabled={busy || code.length < 6}>Сохранить и войти</button>
      <Resend id={sent.id} wait={sent.resend_s} />
    </form>
  );
}
