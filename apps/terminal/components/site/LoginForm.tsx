"use client";

import Link from "next/link";
import { useState } from "react";
import { site } from "@/lib/siteApi";
import { Field, Message, PasswordField, useAction } from "./Form";

export function LoginForm() {
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const { busy, error, run } = useAction();
  return (
    <form className="site-card form-card" onSubmit={(e) => {
      e.preventDefault();
      void run(async () => { window.location.assign((await site.login(login, password)).home); });
    }}>
      <h1>Войти</h1>
      <p>Нет аккаунта? <Link className="site-link" href="/join">Присоединиться</Link></p>
      <Field label="Почта или логин" name="username" autoComplete="username" autoCapitalize="none" spellCheck={false} required maxLength={254}
        value={login} onChange={(e) => setLogin(e.target.value)} />
      <PasswordField label="Пароль" value={password} onChange={setPassword} />
      <Message error={error} />
      <button className="site-btn w-full" disabled={busy}>{busy ? "Входим…" : "Войти"}</button>
      <div className="form-alt"><Link className="site-link" href="/reset">Забыли пароль?</Link></div>
    </form>
  );
}
