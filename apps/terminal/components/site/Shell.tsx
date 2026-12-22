import Link from "next/link";
import { SwarmMark } from "@/components/Brand";

export function Logo({ href = "/welcome" }: { href?: string }) {
  return <Link href={href} className="site-logo"><span><SwarmMark size={21} /></span>Swarm Trading</Link>;
}

export function Footer() {
  return (
    <footer className="site-w site-foot">
      <p>Торговля идёт на демо-счетах Bybit с виртуальными деньгами. Фьючерсы связаны с риском, результаты на истории
        не гарантируют прибыль. Сервис не даёт инвестиционных рекомендаций.</p>
      <nav><Link href="/terms">Условия</Link><Link href="/privacy">Конфиденциальность</Link></nav>
    </footer>
  );
}

/** Page around a single form or text: logo on top, always dark like the landing. */
export function PlainPage({ children }: { children: React.ReactNode }) {
  return (
    <div className="site theme-dark">
      <header className="site-w site-top"><Logo /></header>
      <main className="site-w">{children}</main>
    </div>
  );
}
