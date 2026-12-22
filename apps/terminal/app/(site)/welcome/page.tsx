import Link from "next/link";
import { Fragment } from "react";
import { Footer, Logo } from "@/components/site/Shell";

/** One example trade, from the closed candle to the order. */
const PATH: { title: string; rows: [string, string, string?][]; hot?: boolean }[] = [
  { title: "Рынок", rows: [["BTCUSDT", "15m"], ["Свеча", "закрыта"]] },
  { title: "Агенты", rows: [["Рынок", "LONG 92%", "up"], ["Вход", "LONG 78%", "up"], ["Ликвидность", "LONG 95%", "up"], ["Новости", "55%"]] },
  { title: "Оркестратор", rows: [["Решение", "LONG", "up"], ["Уверенность", "81%"]], hot: true },
  { title: "Риск-движок", rows: [["Стоп", "98 410", "down"], ["Тейк", "104 820", "up"], ["Риск", "0.25%"]] },
  { title: "Bybit Demo", rows: [["Ордер", "исполнен", "up"], ["Цена", "101 284.5"]] },
];

const FEATURES = [
  ["Проверить", "Тест на истории с комиссиями и защитой от подгонки. Ответ: PASS, WATCH или REJECT."],
  ["Собрать", "Конструктор без кода: монеты, условия входа, стоп и цель. Тест в один клик."],
  ["Торговать", "Рой следит за рынком круглосуточно и ставит стоп и тейк сразу на бирже."],
];

const STEPS = [
  ["Создайте аккаунт", "Почта и пароль. Подтвердите адрес кодом из письма."],
  ["Вставьте ключ демо-счёта", "В Bybit включите Demo Trading, создайте API-ключ и вставьте его в профиль. Мы сразу проверим, что он от демо."],
  ["Включите рой", "Выберите риск на сделку и дневной лимит. Сделки появятся на вашем демо-счёте со стопом и тейком."],
];

export default function Welcome() {
  return (
    <div className="site theme-dark">
      <header className="site-w site-top">
        <Logo />
        <nav>
          <a className="wide" href="#features">Возможности</a>
          <a className="wide" href="#steps">Как подключиться</a>
          <a className="wide" href="#key">Безопасность</a>
          <Link href="/login">Войти</Link>
          <Link href="/join" className="site-btn small wide">Присоединиться</Link>
        </nav>
      </header>
      <main className="site-w">
        <section className="hero">
          <h1>Видно, почему открыта каждая сделка</h1>
          <p>Рой AI-агентов торгует криптофьючерсами на вашем демо-счёте Bybit и показывает весь путь решения.</p>
          <Link href="/join" className="site-btn">Присоединиться</Link>
        </section>
        <figure>
          <div className="path">
            {PATH.map((n, i) => (
              <Fragment key={n.title}>
                {i > 0 && <i aria-hidden />}
                <div className={`site-card path-node ${n.hot ? "hot" : ""}`}>
                  <b>{n.title}</b>
                  {n.rows.map(([k, v, tone]) => <div key={k}><span>{k}</span><span className={`mono ${tone ?? ""}`}>{v}</span></div>)}
                </div>
              </Fragment>
            ))}
          </div>
          <figcaption className="site-cap text-center">Пример сделки: от закрытой свечи до ордера</figcaption>
        </figure>

        <section id="features" className="three trio">
          {FEATURES.map(([t, d]) => <div key={t}><h3>{t}</h3><p>{d}</p></div>)}
        </section>
        <figure>
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <div className="shot"><img src="/site/home-dark.jpg" width={2880} height={1500} loading="lazy"
            alt="Главная платформы: сделки роя и путь решения выбранной сделки" /></div>
          <figcaption className="site-cap">Главная платформы, тёмная тема. Цифры для примера.</figcaption>
        </figure>

        <section id="steps" className="steps">
          <h2>Подключение за три шага</h2>
          <div className="three">
            {STEPS.map(([t, d], i) => <div key={t}><span className="step-n">{i + 1}</span><h3>{t}</h3><p>{d}</p></div>)}
          </div>
        </section>

        <section id="key">
          <div className="key-head">
            <h2>Что происходит с вашим ключом</h2>
            <p>Работает только с демо-счётом. Счёт, сделки и настройки видите только вы.</p>
          </div>
          <div className="key-path">
            <article className="site-card">
              <div className="key-pic" aria-hidden><div className="fake-input mono">k7Qx••••••Zr</div></div>
              <h3>Вы вставляете ключ</h3><p>Создаёте его в Bybit, в режиме Demo Trading.</p>
            </article>
            <i aria-hidden />
            <article className="site-card">
              <div className="key-pic" aria-hidden>
                <div><span>Демо-счёт</span><span className="pill pill-ok">✓ Принят</span></div>
                <div><span>Реальный счёт</span><span className="pill pill-no">✕ Отклонён</span></div>
              </div>
              <h3>Мы проверяем его</h3><p>Ключ от реального счёта не подойдёт: платформа обращается лишь к демо-серверу Bybit.</p>
            </article>
            <i aria-hidden />
            <article className="site-card">
              <div className="key-pic" aria-hidden><div className="secret">
                <svg width="18" height="20" viewBox="0 0 18 20" fill="none" stroke="currentColor" strokeWidth="2"><rect x="1.5" y="8.5" width="15" height="10" rx="2.5" /><path d="M5 8V5.5a4 4 0 0 1 8 0V8" /></svg>
                <span className="mono">••••••••••••</span></div></div>
              <h3>Секрет зашифрован</h3><p>На сайте его больше не показать, только заменить или удалить.</p>
            </article>
          </div>
          <div className="site-card stop-row">
            <div><h3>Остановить можно в любой момент</h3><p>Кнопка закрывает сделки роя на вашем счёте и запрещает новые.</p></div>
            <span className="stop-pic" aria-hidden>Стоп всё</span>
          </div>
        </section>

        <section className="final">
          <h2>Посмотрите, как рой решает на вашем счёте</h2>
          <Link href="/join" className="site-btn">Присоединиться</Link>
        </section>
      </main>
      <Footer />
    </div>
  );
}
