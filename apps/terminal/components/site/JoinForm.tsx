"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { type CodeSent, site } from "@/lib/siteApi";
import { CodeField, Field, Message, PasswordField, Resend, useAction } from "./Form";

export function JoinForm() {
  const [open, setOpen] = useState<boolean | null>(null);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [terms, setTerms] = useState(false);
  const [risk, setRisk] = useState(false);
  const [sent, setSent] = useState<CodeSent | null>(null);
  const [code, setCode] = useState("");
  const { busy, error, run } = useAction();
  useEffect(() => { site.config().then((c) => setOpen(c.signup_open)).catch(() => setOpen(true)); }, []);

  if (open === null) return <div className="site-card form-card" aria-busy>Загрузка…</div>;
  if (!open) {
    return (
      <div className="site-card form-card">
        <h1>Регистрация скоро откроется</h1>
        <p>Платформа готовится к первым пользователям. Загляните сюда позже.</p>
        <Link href="/welcome" className="site-btn ghost w-full">На главную</Link>
        <div className="form-alt">Уже есть аккаунт? <Link className="site-link" href="/login">Войти</Link></div>
      </div>
    );
  }
  if (sent) {
    return (
      <form className="site-card form-card" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => { await site.verify(sent.id, code); window.location.assign("/profile"); });
      }}>
        <h1>Введите код из письма</h1>
        <p>Отправили 6 цифр на {email.trim()}. Код действует 15 минут.</p>
        <CodeField value={code} onChange={setCode} />
        <Message error={error} />
        <button className="site-btn w-full" disabled={busy || code.length < 6}>Подтвердить</button>
        <Resend id={sent.id} wait={sent.resend_s} />
        <div className="form-alt"><button type="button" className="site-link" onClick={() => { setSent(null); setCode(""); }}>Изменить почту</button></div>
      </form>
    );
  }
  return (
    <form className="site-card form-card" onSubmit={(e) => {
      e.preventDefault();
      void run(async () => { setSent(await site.signup({ email, password, adult_and_terms: terms, demo_risk: risk })); });
    }}>
      <h1>Создать аккаунт</h1>
      <p>Уже есть? <Link className="site-link" href="/login">Войти</Link></p>
      <Field label="Почта" type="email" autoComplete="email" placeholder="you@mail.com" required maxLength={254}
        value={email} onChange={(e) => setEmail(e.target.value)} />
      <PasswordField label="Пароль" value={password} onChange={setPassword} fresh />
      <label className="check"><input type="checkbox" required checked={terms} onChange={(e) => setTerms(e.target.checked)} />
        <span>Мне есть 18 лет, я принимаю <a href="/terms" target="_blank">условия</a> и <a href="/privacy" target="_blank">политику конфиденциальности</a></span></label>
      <label className="check"><input type="checkbox" required checked={risk} onChange={(e) => setRisk(e.target.checked)} />
        <span>Понимаю, что торговля идёт на демо-счёте, а прошлые результаты не гарантируют прибыль</span></label>
      <Message error={error} />
      <button className="site-btn w-full mt-2" disabled={busy}>{busy ? "Отправляем код…" : "Создать аккаунт"}</button>
    </form>
  );
}
