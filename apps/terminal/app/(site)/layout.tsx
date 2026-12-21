import type { Metadata } from "next";
import "./site.css";

export const metadata: Metadata = {
  title: { default: "Swarm Trading", template: "%s · Swarm Trading" },
  description: "Рой AI-агентов торгует криптофьючерсами на вашем демо-счёте Bybit и показывает весь путь решения.",
};

export default function SiteLayout({ children }: { children: React.ReactNode }) {
  return children;
}
