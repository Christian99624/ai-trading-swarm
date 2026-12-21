"use client";

import { useEffect, useState } from "react";
import { ThemeToggle } from "@/components/TopNav";
import { type Me, site, SiteError } from "@/lib/siteApi";
import { initTheme } from "@/lib/theme";
import { Message, PasswordField, useAction } from "./Form";
import { Logo } from "./Shell";

export function Profile() {
  const [me, setMe] = useState<Me | null>(null);
  const { error, run } = useAction();
  useEffect(() => {
    initTheme();
    void run(async () => {
      try { setMe(await site.me()); } catch (e) {
        if (e instanceof SiteError && e.status === 401) window.location.replace("/login");
        else throw e;
      }
    });
  }, []);
  return (
    <div className="site">
      <header className="site-w site-top">
        <Logo href="/profile" />
        <nav>
          <ThemeToggle />
          <button className="cursor-pointer" onClick={() => run(async () => { await site.logout(); window.location.assign("/welcome"); })}>Выйти</button>
        </nav>
      </header>
      <main className="site-w profile">
        <h1>Профиль</h1>
        <Message error={error} />
        {me && (
          <div className="profile-grid">
            <section className="site-card">
              <h3>Демо-счёт Bybit</h3>
              <p>Подключение по API-ключу появится здесь на следующем этапе. Ничего делать пока не нужно.</p>
              <div className="kv mt-4"><span>Статус</span><span className="pill pill-off">Скоро</span></div>
            </section>
            <Account me={me} />
          </div>
        )}
      </main>
    </div>
  );
}

function Account({ me }: { me: Me }) {
  const [open, setOpen] = useState<"password" | "delete" | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const show = (v: "password" | "delete") => { setDone(null); setOpen(open === v ? null : v); };
  return (
    <section className="site-card">
      <h3 className="mb-3.5">Аккаунт</h3>
      <div className="kv"><span>Почта</span><b>{me.email}</b></div>
      <div className="kv"><span>Зарегистрирован</span><span>{new Date(me.created_at).toLocaleDateString("ru-RU")}</span></div>
      <div className="kv"><span>Пароль</span><button className="site-link" aria-expanded={open === "password"} onClick={() => show("password")}>Изменить</button></div>
      {open === "password" && <PasswordForm onDone={() => { setOpen(null); setDone("Пароль изменён. На других устройствах нужно войти заново."); }} />}
      <Message good={done} />
      <div className="kv"><span>Удалить аккаунт</span><button className="site-link !text-down" aria-expanded={open === "delete"} onClick={() => show("delete")}>Удалить</button></div>
      {open === "delete" && <DeleteForm />}
    </section>
  );
}

function PasswordForm({ onDone }: { onDone: () => void }) {
  const [cur, setCur] = useState("");
  const [next, setNext] = useState("");
  const { busy, error, run } = useAction();
  return (
    <form className="pb-4" onSubmit={(e) => { e.preventDefault(); void run(async () => { await site.password(cur, next); onDone(); }); }}>
      <PasswordField label="Текущий пароль" value={cur} onChange={setCur} />
      <PasswordField label="Новый пароль" value={next} onChange={setNext} fresh />
      <Message error={error} />
      <button className="site-btn small" disabled={busy}>Сохранить пароль</button>
    </form>
  );
}

function DeleteForm() {
  const [cur, setCur] = useState("");
  const { busy, error, run } = useAction();
  return (
    <form onSubmit={(e) => { e.preventDefault(); void run(async () => { await site.remove(cur); window.location.assign("/welcome"); }); }}>
      <p className="text-[14px] mb-3">Почта и пароль удалятся сразу. Вернуть аккаунт нельзя.</p>
      <PasswordField label="Пароль" value={cur} onChange={setCur} />
      <Message error={error} />
      <button className="site-btn small danger" disabled={busy}>Удалить навсегда</button>
    </form>
  );
}
