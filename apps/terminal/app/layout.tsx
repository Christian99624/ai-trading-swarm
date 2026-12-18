import type { Metadata } from "next";
// Fonts ship with the app (latin + cyrillic): Roboto for text, Roboto Mono for numbers and code
import "@fontsource/roboto/300.css";
import "@fontsource/roboto/400.css";
import "@fontsource/roboto/500.css";
import "@fontsource/roboto-mono/400.css";
import "@fontsource/roboto-mono/500.css";
import "./globals.css";

export const metadata: Metadata = { title: "Swarm. · Terminal", description: "Multi-agent trading terminal" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="ru">
      <body>{children}</body>
    </html>
  );
}
