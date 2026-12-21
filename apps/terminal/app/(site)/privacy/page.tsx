import type { Metadata } from "next";
import { PlainPage } from "@/components/site/Shell";

export const metadata: Metadata = { title: "Конфиденциальность" };

/** Draft: a lawyer has to check it before sign-up opens (docs/accounts.md). Keep it in step with what is stored. */
export default function Page() {
  return (
    <PlainPage>
      <article className="legal">
        <h1>Конфиденциальность</h1>
        <h2>Что мы храним</h2>
        <p>Адрес почты, дату регистрации и согласия с условиями и хеш пароля. Сам пароль мы не храним. IP-адрес при входе попадает в журнал сервера, чтобы замечать подбор паролей.</p>
        <h2>Зачем</h2>
        <p>Почта нужна для входа и кодов подтверждения. Рекламу на неё мы не отправляем. Письма доставляет почтовый сервис, который видит адрес получателя.</p>
        <h2>Cookie</h2>
        <p>Используем одну cookie, которая помнит вход 30 дней. Рекламных и аналитических cookie нет.</p>
        <h2>Удаление</h2>
        <p>Кнопка «Удалить» в профиле сразу стирает почту, хеш пароля и сеансы входа.</p>
      </article>
    </PlainPage>
  );
}
