"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ThemeToggle } from "@/components/TopNav";
import { Avatar, AvatarPicker } from "@/components/Avatar";
import { useMe } from "@/lib/me";
import { site, SiteError, type UserMe } from "@/lib/siteApi";
import { initTheme } from "@/lib/theme";
import { DemoAccount } from "./DemoAccount";
import { Message, PasswordField, useAction } from "./Form";
import { Logo } from "./Shell";
import { UserGuide } from "./UserGuide";
import { slide } from "@/lib/motion";

export function Profile() {
  const user = useMe((s) => s.me);
  const me = user?.role === "user" ? user : null;
  const [guide, setGuide] = useState(false);
  const { error, run } = useAction();
  useEffect(() => {
    initTheme();
    void run(async () => {
      try {
        const m = await site.me();
        if (m.role === "owner") window.location.replace("/"); // the owner's account lives in the dashboard
        else useMe.getState().setMe(m);
      } catch (e) {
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
          <Link href="/strategies">Рейтинг</Link>
          <ThemeToggle />
          <button className="cursor-pointer" onClick={() => run(async () => { await site.logout(); window.location.assign("/welcome"); })}>Выйти</button>
        </nav>
      </header>
      <main className="site-w profile">
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3 mb-[22px]">
          <h1 className="!mb-0">Профиль</h1>
          <div className="flex bg-soft rounded-[9px] p-[3px] text-[13.5px] font-bold" role="group" aria-label="Раздел профиля">
            {([[false, "Счёт"], [true, "Как пользоваться"]] as const).map(([v, l]) => (
              <button key={l} aria-pressed={guide === v} onClick={() => setGuide(v)}
                ref={guide === v ? slide : undefined} className={`px-3.5 py-1.5 rounded-[7px] cursor-pointer ${guide === v ? "seg-on text-accent" : "text-muted hover:text-text"}`}>{l}</button>
            ))}
          </div>
        </div>
        <Message error={error} />
        {me && guide && <UserGuide toAccount={() => setGuide(false)} />}
        {me && (
          <div className={guide ? "hidden" : "profile-grid"}>
            <DemoAccount><Account me={me} /></DemoAccount>
          </div>
        )}
      </main>
    </div>
  );
}

function Account({ me }: { me: UserMe }) {
  const [open, setOpen] = useState<"password" | "delete" | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const show = (v: "password" | "delete") => { setDone(null); setOpen(open === v ? null : v); };
  return (
    <section className="site-card">
      <h3 className="mb-5">Аккаунт</h3>
      <AvatarPicker me={me} />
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
      <p className="text-[14px] mb-3">Почта, пароль и ключ Bybit удалятся сразу. Вернуть аккаунт нельзя.</p>
      <PasswordField label="Пароль" value={cur} onChange={setCur} />
      <Message error={error} />
      <button className="site-btn small danger" disabled={busy}>Удалить навсегда</button>
    </form>
  );
}
